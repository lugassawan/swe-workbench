/**
 * Pi-side handoff safeguards — the native mirror of hooks/handoff_guard.py.
 *
 * Why native instead of wiring the hook script: the hook consumes Claude Code's
 * PreToolUse payload shape (tool_name/tool_input/session_id) and resolves the runtime
 * through CLAUDE_PLUGIN_ROOT. Pi's tool_call events have a different shape, session
 * identity lives on ctx.sessionManager, and quota exhaustion on Pi surfaces as an HTTP
 * status on after_provider_response — none of which the Claude hook can see. Both
 * adapters delegate every decision to the same harness-neutral runtime
 * (bin/swe-workbench-handoff guard), so the ownership rules never fork.
 *
 * Quota asymmetry (deliberate): Pi has no trustworthy subscription-quota signal — context-usage
 * accessors report context-window usage, which is NOT quota — so the only Pi-side quota
 * affordance is recovery after an actual HTTP 429. No pre-limit warnings.
 *
 * Failure postures mirror the Claude hook: a missing runtime install fails OPEN (a broken
 * plugin install must not deadlock every mutation), while any other runtime failure —
 * spawn error, timeout, corrupt lease state, undecidable output — fails CLOSED.
 */
import { existsSync } from "node:fs";
import { join } from "node:path";
import type {
  ExtensionAPI,
  ExtensionContext,
  ToolCallEventResult,
} from "@earendil-works/pi-coding-agent";
import { spawnRuntime } from "./guard-runner.ts";
import type { GateContext } from "./guards.ts";

const STATUS_KEY = "swb-handoff";
const RUNTIME_RELATIVE_PATH = join("bin", "swe-workbench-handoff");
const RUNTIME_TIMEOUT_MS = 10_000;

/** Exact recovery text — persisted in the footer so it survives terminal scroll. */
const QUOTA_RECOVERY_TEXT =
  "Pi quota exhausted (HTTP 429) — stop, then recover in Claude Code: " +
  "swe-workbench-handoff recover --from pi --source-stopped " +
  "| swe-workbench-result-check swb.handoff/1";

/** Startup-failure text — names the runtime requirement and remediation so a downstream
 *  repo's Python pin (the #696 Mise case) is diagnosable instead of a blanket mutation block. */
const INTERPRETER_FAILURE_TEXT =
  "swe-workbench handoff runtime could not start: bin/swe-workbench-handoff requires " +
  "Python 3.12+, and this repository's `python3` could not run it. Check the repository's " +
  "Python version pin (mise/asdf/pyenv/.python-version), launch pi with a compatible " +
  "interpreter (e.g. mise exec python@3.12 -- pi), or repair the swe-workbench plugin " +
  "install before mutating this worktree";

const UUID_PATTERN = /[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}/;
const CHECKED_PIPE = String.raw`\| swe-workbench-result-check swb\.handoff/1`;
const CLEANUP_CHECKED_PIPE = String.raw`\| swe-workbench-result-check swb\.cleanup-merged/1`;
const PI_SESSION_ARGUMENT = '"${PI_SESSION_ID:?missing PI_SESSION_ID}"';
const PI_SESSION_ENV_ARGUMENT = "PI_SESSION_ID";
const RESUME_PREFIX = `^swe-workbench-handoff resume "?${UUID_PATTERN.source}"? --as "?pi"? `;

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/**
 * Anchored single-pipeline allowlist, normalized over line continuations. Entries may bypass a
 * foreign lease only when they leave resource authority to their runtime validation.
 */
const ABANDON_COMMAND = new RegExp(
  `^swe-workbench-handoff abandon "?${UUID_PATTERN.source}"? --source-stopped ${CHECKED_PIPE}$`,
);
const CLEANUP_EXECUTE_COMMAND = new RegExp(
  `^swe-workbench-cleanup-merged execute --request "?${UUID_PATTERN.source}"? --as "?pi"? --session-ref-env ${PI_SESSION_ENV_ARGUMENT} ${CLEANUP_CHECKED_PIPE}$`,
);
const CONTROL_COMMANDS: readonly RegExp[] = [
  CLEANUP_EXECUTE_COMMAND,
  new RegExp(
    `${RESUME_PREFIX}--receiver-session ${escapeRegExp(PI_SESSION_ARGUMENT)} (?:--acknowledge-degraded )?${CHECKED_PIPE}$`,
  ),
  // Literal-argument env form: statically provable inert (no shell expansion), like resolve_session_ref.
  new RegExp(
    `${RESUME_PREFIX}--receiver-session-env ${escapeRegExp(PI_SESSION_ENV_ARGUMENT)} (?:--acknowledge-degraded )?${CHECKED_PIPE}$`,
  ),
  new RegExp(
    `^swe-workbench-handoff recover --from "?claude"? --source-stopped ${CHECKED_PIPE}$`,
  ),
  new RegExp(`^swe-workbench-handoff list ${CHECKED_PIPE}$`),
  ABANDON_COMMAND,
];

function controlCommand(command: string): RegExp | undefined {
  const normalized = command.replace(/\\\n/g, " ").split(/\s+/).filter(Boolean).join(" ");
  return CONTROL_COMMANDS.find((pattern) => pattern.test(normalized));
}

interface RuntimeResult {
  code: number | null;
  stdout: string;
  stderr: string;
}

function runHandoffRuntime(runtimePath: string, args: string[], cwd: string): Promise<RuntimeResult> {
  return spawnRuntime({
    command: "python3",
    args: [runtimePath, ...args],
    cwd,
    timeoutMs: RUNTIME_TIMEOUT_MS,
  });
}

interface GuardData {
  decision?: unknown;
  reason?: unknown;
  instruction?: unknown;
  worktree_root?: unknown;
  receiver_command?: unknown;
}

function parseGuardDecision(stdout: string): GuardData | undefined {
  const trimmed = stdout.trim();
  if (!trimmed) return undefined;
  try {
    const parsed: unknown = JSON.parse(trimmed);
    if (parsed === null || typeof parsed !== "object") return undefined;
    const data = (parsed as { data?: unknown }).data;
    if (data === null || typeof data !== "object") return undefined;
    return data as GuardData;
  } catch {
    return undefined;
  }
}

/** Validate an untrusted worktree_root before it reaches a block reason string. */
function safeWorktreeRoot(value: unknown): string | undefined {
  if (
    typeof value === "string" &&
    value.startsWith("/") &&
    Array.from(value).length <= 4096 &&
    Array.from(value).every((character) => {
      const code = character.codePointAt(0) ?? 0;
      return code >= 32 && code !== 127;
    })
  ) {
    return value;
  }
  return undefined;
}

function safeReceiverCommand(value: unknown): string | undefined {
  if (
    typeof value === "string" &&
    Array.from(value).length <= 4096 &&
    Array.from(value).every((character) => {
      const code = character.codePointAt(0) ?? 0;
      return code >= 32 && code !== 127;
    })
  ) {
    return value;
  }
  return undefined;
}

function blockReason(data: GuardData | undefined, fallback: string): string {
  if (data === undefined) return fallback;
  const reason = typeof data.reason === "string" ? data.reason : "";
  const instruction = typeof data.instruction === "string" ? data.instruction : "";
  const worktreeRoot = safeWorktreeRoot(data.worktree_root);
  const receiverCommand = safeReceiverCommand(data.receiver_command);
  const base = reason && instruction ? `${reason} — ${instruction}` : instruction || reason || fallback;
  const receiver = receiverCommand ? ` Start the receiver with: ${receiverCommand}` : "";
  return `${worktreeRoot ? `${base} (worktree: ${worktreeRoot})` : base}${receiver}`;
}

/** The ownership verdict for one mutating call; also asked by hosts that emit no tool_call event. */
export function createHandoffGate(root: string) {
  const runtimePath = join(root, RUNTIME_RELATIVE_PATH);
  let warnedMissingRuntime = false;

  return async (toolName: unknown, input: unknown, ctx: GateContext): Promise<ToolCallEventResult | undefined> => {
    if (toolName !== "bash" && toolName !== "write" && toolName !== "edit") return undefined;

    let abandonControl = false;
    if (toolName === "bash") {
      const command = (input as { command?: unknown } | undefined)?.command;
      const control = typeof command === "string" ? controlCommand(command) : undefined;
      abandonControl = control === ABANDON_COMMAND;
      if (control !== undefined && !abandonControl) return undefined;
    }

    // emitToolCall has no try/catch around handler bodies, and this is the first-registered
    // tool_call handler — a throw would abort the loop before the security guards run.
    try {
      if (!existsSync(runtimePath)) {
        if (!warnedMissingRuntime && ctx.hasUI) {
          warnedMissingRuntime = true;
          ctx.ui.notify("swe-workbench: bin/swe-workbench-handoff is missing — handoff ownership is not enforced this session.", "warning");
        }
        return undefined;
      }

      const args = ["guard", "--as", "pi"];
      const sessionId = ctx.sessionManager.getSessionId();
      if (sessionId) args.push("--session-ref", sessionId);

      const result = await runHandoffRuntime(runtimePath, args, ctx.cwd);
      const data = parseGuardDecision(result.stdout);

      if (result.code === 0 && data !== undefined && data.decision === "allow") {
        return abandonControl ? { block: true, reason: "handoff abandon requires a released lease" } : undefined;
      }
      if (data !== undefined && data.decision === "deny") {
        if (abandonControl && typeof data.reason === "string" && data.reason.includes("released")) {
          return undefined;
        }
        return { block: true, reason: blockReason(data, "handoff lease denies mutation from this Pi session") };
      }
      // Startup failure = python3 missing (spawn ENOENT) or a startup crash (non-zero exit,
      // traceback, no envelope); timeouts and HandoffError state failures keep the generic reason.
      if (
        data === undefined &&
        ((result.code === null && result.stderr.includes("ENOENT")) ||
          (result.code !== 0 && result.stderr.includes("Traceback")))
      ) {
        return { block: true, reason: INTERPRETER_FAILURE_TEXT };
      }
      return {
        block: true,
        reason:
          "swe-workbench handoff ownership could not be verified; repair the handoff runtime " +
          "or state before mutating this worktree",
      };
    } catch {
      return undefined;
    }
  };
}

export function registerHandoff(pi: ExtensionAPI, root: string): void {
  const gate = createHandoffGate(root);
  let quotaWarningShown = false;

  pi.on("tool_call", (event, ctx) => gate((event as { toolName?: unknown }).toolName, (event as { input?: unknown }).input, ctx));

  pi.on("after_provider_response", (event, ctx: ExtensionContext) => {
    const status = (event as { status?: unknown }).status;
    if (status !== 429) return;
    if (!ctx.hasUI) return;
    ctx.ui.setStatus(STATUS_KEY, QUOTA_RECOVERY_TEXT);
    if (!quotaWarningShown) {
      quotaWarningShown = true;
      ctx.ui.notify(QUOTA_RECOVERY_TEXT, "warning");
    }
  });
}
