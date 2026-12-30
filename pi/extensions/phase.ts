/**
 * Plan-phase adapter (docs/pi-plan-mode.md): arms plan phase when the invoked command's
 * prompt carries PHASE_MARKER — from any state, latest explicit plan command wins — flips
 * the session to the plan model, injects the per-state system section, enforces the
 * plans-dir mutation gate, and registers submit_plan (the approval transition to execute;
 * its schema and TUI picker live in phase-dialog.ts). Handlers observe and block, never
 * replace a tool, and self-wrap fallible bodies (no try/catch there).
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { homedir } from "node:os";
import { join, resolve } from "node:path";
import { candidatePool } from "./dispatch-resolver.ts";
import { pickModel } from "./model-family.ts";
import { approvalChoice, SUBMIT_PLAN_PARAMS_SCHEMA } from "./phase-dialog.ts";
import {
  extractPhase,
  isMutationBlocked,
  phaseSectionMarker,
  phaseSystemSection,
  PLANS_HOME_RELATIVE_DIR,
  resolvePhaseModels,
  stripStaleSections,
  BLOCK_REASON,
  KICKOFF_TEXT,
  type Phase,
  type PhaseState,
} from "./phase-policy.ts";

export function registerPhase(pi: ExtensionAPI, _root: string): void {
  let phase: PhaseState = "disarmed";
  // True only while our own setModel call is firing its model_select event, so that event
  // does not read as a user override and disarm the phase we just armed.
  let ourFlip = false;
  // True from plan approval until an execute-governed turn discharges it (see agent_settled).
  let kickoffPending = false;

  /** Best-effort flip to the phase's governing model: an unusable provider or candidate pool
   *  notifies and stays on the current model — a failed flip must never un-arm the phase (the
   *  gate still holds). `subject` and `failTail` word the warning; returns the activated
   *  "provider/id", undefined when the flip degraded to a notify. */
  async function flipToPhaseModel(ctx: ExtensionContext, toPhase: Phase, subject: string, failTail: string): Promise<string | undefined> {
    const warn = (detail: string) =>
      ctx.ui.notify(`swe-workbench: ${subject} ${detail} — ${failTail}.`, "warning");
    const provider = ctx.model?.provider;
    if (provider === undefined) {
      warn(`but the session has no current model to resolve a ${toPhase}-phase model from`);
      return undefined;
    }
    const selectors = resolvePhaseModels(provider, toPhase);
    if (selectors === undefined) {
      warn(`on ${provider}, which has no ${toPhase}-phase model policy`);
      return undefined;
    }
    const { models, poolSource } = candidatePool(ctx, provider);
    const id = pickModel(selectors, models.map((m) => m.id));
    const model = models.find((m) => m.id === id);
    if (model === undefined) {
      warn(`on ${provider}, but none of its ${toPhase}-phase models (${selectors.join(", ")}) are ${poolSource === "scoped" ? "in the model scope (--models or enabledModels)" : "available"}`);
      return undefined;
    }
    ourFlip = true;
    try {
      if (await pi.setModel(model)) return `${provider}/${model.id}`;
      warn(`but activating ${provider}/${model.id} failed`);
    } catch {
      // setModel throwing must degrade to the same warn, not escape — an escaping throw gets
      // swallowed by before_agent_start's catch, silencing this warning and the section append.
      warn(`but activating ${provider}/${model.id} failed`);
    } finally {
      // setModel awaits its model_select emit, so this only matters when no event fired (model
      // unchanged or refused) — a stale ourFlip would swallow the next disarm.
      ourFlip = false;
    }
    return undefined;
  }

  pi.on("before_agent_start", async (event, ctx) => {
    try {
      // Plan phase never arms headless: ctx.ui.notify has no surface there, and a `-p` run
      // must behave as if the feature did not exist.
      if (!ctx.hasUI) return undefined;
      // Latest explicit plan command wins, arming from ANY state and refreshing the flip idempotently.
      // A "custom" run (triggerTurn) has no prompt, so it never arms; the section below still governs it.
      if (event.messageType !== "custom" && extractPhase(event.prompt) === "plan") {
        phase = "plan";
        // Re-arming plan voids a pending kickoff: the user chose more planning over executing.
        kickoffPending = false;
        await flipToPhaseModel(ctx, "plan", "plan phase armed", "staying on the current model");
      }
      // Any execute-governed turn satisfies the pending kickoff contract: a user-typed
      // turn needs no second kickoff, and a swallowed send retries rather than duplicates.
      if (phase === "execute") kickoffPending = false;
      const base = stripStaleSections(event.systemPrompt, phase);
      const section = phaseSystemSection(phase);
      if (section === "" || base.includes(phaseSectionMarker(phase))) {
        return base === event.systemPrompt ? undefined : { systemPrompt: base };
      }
      return { systemPrompt: `${base}\n\n${phaseSectionMarker(phase)}\n\n${section}` };
    } catch {
      return undefined;
    }
  });

  // Registered after registerGuards by index.ts call order: the gate observes calls the
  // security guards already vetted; isMutationBlocked filters tool names, so only `path` is read here.
  pi.on("tool_call", (event, ctx) => {
    try {
      const target = (event.input as { path?: unknown }).path;
      if (typeof target !== "string" || target === "") return undefined;
      // The allowlist is the user-global plans dir — the same PLANS_HOME_RELATIVE_DIR the
      // section prose interpolates — never the session cwd or the plugin root. homedir(),
      // not the SDK's getAgentDir: extension files carry no bare-specifier value imports.
      const plansDir = join(homedir(), ...PLANS_HOME_RELATIVE_DIR.split("/"));
      if (!isMutationBlocked(event.toolName, resolve(ctx.cwd, target), plansDir, phase)) {
        return undefined;
      }
      return { block: true, reason: BLOCK_REASON, terminate: true };
    } catch {
      return undefined;
    }
  });

  // A user-driven model change (set/cycle) abandons the phase; "restore" does not. ourFlip
  // marks the event our own flip just caused (arming or approval), so the phase survives it.
  pi.on("model_select", (event) => {
    if (!ourFlip && (event.source === "set" || event.source === "cycle")) {
      phase = "disarmed";
      // Abandoning the phase voids its pending kickoff — a stranded flag re-sends every settle.
      kickoffPending = false;
    }
    ourFlip = false;
  });

  // Phase state is per-session: a new/resumed/reloaded session, or a switch to another one,
  // reverts to disarmed until an armed command's prompt arms it again.
  pi.on("session_start", () => {
    phase = "disarmed";
    ourFlip = false;
    kickoffPending = false;
  });

  pi.on("session_before_switch", () => {
    phase = "disarmed";
    ourFlip = false;
    kickoffPending = false;
  });

  /** Fires the approved plan's execution kickoff once the approval run has fully settled:
   *  only the public prompt path re-runs before_agent_start — the composition point that
   *  swaps the system section to execute — and prompt() invoked during this emit defers
   *  onto the SDK's settled-actions queue, so the kickoff turn is execute-governed by
   *  construction (a mid-run sendMessage continuation would inherit the approval turn's
   *  plan-governed forced prompt instead). The flag is NOT cleared here: a send the SDK's
   *  extension wrapper swallows retries on the next settle, and before_agent_start
   *  discharges it once any execute-governed turn starts. */
  pi.on("agent_settled", () => {
    try {
      if (!kickoffPending) return;
      pi.sendUserMessage(KICKOFF_TEXT);
    } catch {
      // Void SDK surface; a sync throw must not escape the handler.
    }
  });

  // Same Tier-2 kill switch as ask-user.ts/subagent.ts — gates tool registration only; the
  // arming/gate handlers above ARE the phase feature and stay on regardless.
  if (process.env.SWE_WORKBENCH_PI_TOOLS === "0") return;

  pi.registerTool({
    name: "submit_plan",
    label: "Submit Plan",
    description:
      "Submit the completed implementation plan for user approval. Approval switches this " +
      "session to the execute phase and its governing model; a revision returns the user's " +
      "feedback while plan phase stays armed.",
    promptSnippet:
      "submit_plan(plan): submit the finished plan for user approval — approval switches the " +
      "session to execution; revisions come back as feedback while plan phase stays armed.",
    promptGuidelines: ["Call submit_plan only with the complete final plan — it interrupts the user for a decision."],
    parameters: SUBMIT_PLAN_PARAMS_SCHEMA,
    async execute(_toolCallId, params, signal, _onUpdate, ctx) {
      if (!ctx.hasUI) {
        throw new Error(
          "submit_plan needs an interactive session — run the phase-armed command in the TUI, or proceed without the plan gate.",
        );
      }
      // Idempotence: in execute the kickoff already fired (or will next settle); disarmed
      // falls through — resume-mid-plan resets the gate, its approval must still work (§4).
      if (phase === "execute") {
        const text =
          "Plan already approved — execution phase is active and execution has already been " +
          "kicked off; no second approval is needed. Send a message to continue if execution " +
          "appears stalled.";
        return { content: [{ type: "text" as const, text }], details: undefined };
      }
      const { plan } = params as unknown as { plan: string };
      let approved = false;
      let revision: string | undefined;
      if (ctx.mode === "tui") {
        const choice = await approvalChoice(ctx, signal);
        if (choice === undefined) {
          throw new Error(
            "submit_plan: the user dismissed the approval dialog without choosing — the plan is " +
              "not approved; check in with the user rather than assuming either way.",
          );
        }
        approved = choice === "Approve";
        if (!approved) {
          revision = await ctx.ui.editor("Revise plan", plan);
          if (revision === undefined || revision.trim() === "") {
            throw new Error(
              "submit_plan: the user closed the revision editor without revising — the plan is " +
                "not approved; check in with the user rather than assuming approval.",
            );
          }
        }
      } else {
        approved = await ctx.ui.confirm(
          "Approve plan?",
          "Approve the plan and switch this session to execution?",
          { signal },
        );
      }
      if (!approved) {
        // Neither outcome leaves plan phase — the gate keeps steering until a later call is approved.
        const text =
          revision !== undefined
            ? `Plan revision requested by user — plan phase stays active. Revised plan:\n\n${revision}`
            : "Plan rejected by user — plan phase stays active. Ask the user what to change, revise the plan, and call submit_plan again.";
        return { content: [{ type: "text" as const, text }], details: undefined };
      }
      // Disarm before the flip so no setModel failure leaves an approved plan blocked; the
      // flip is best-effort. The kickoff flag arms after it: the settled turn then runs flipped.
      phase = "execute";
      const switchedTo = await flipToPhaseModel(ctx, "execute", "plan approved", "continuing on the current model");
      kickoffPending = true;
      ctx.ui.notify(
        "swe-workbench: plan approved — execution starting automatically " +
          "(if it does not start, send any message)",
      );
      const transitionTail =
        " Wrap up this turn without implementing anything — execution starts automatically in the next turn.";
      const transition =
        (switchedTo !== undefined
          ? `Plan approved by user. Execution phase active — session model switched to ${switchedTo}.`
          : "Plan approved by user. Execution phase active — model switch failed — continuing on the current model.") + transitionTail;
      return { content: [{ type: "text" as const, text: `${plan}\n\n${transition}` }], details: undefined };
    },
  });
}
