/** The durable DispatchEngine: runs each attempt as a durable task in this session's harness. */
import type { ExtensionContext } from "@earendil-works/pi-coding-agent";
import type { TaskId, TaskRecord } from "@earendil-works/pi-durable";
import { createChildGate } from "./child-gate.ts";
import type { DispatchCall, DurableDispatchEngine, DurableTaskDetail } from "./dispatch-engine.ts";
import { loadDurableSdk, PI_DURABLE_VERSION, type DurableSdk } from "./durable-sdk.ts";
import { openDurableSession, scanDispatches, type DispatchRecord, type DurableSession } from "./durable-session.ts";
import { durableRoot, sessionStorageKey, storeExists, sweepOrphans } from "./durable-store.ts";
import { DISPATCH_KIND, type DispatchInput, type DispatchResult } from "./durable-task.ts";
import type { RunGuard } from "./guard-runner.ts";
import { extractPhase } from "./phase-policy.ts";
import { TASK_TIMEOUT_MS, type AttemptInput, type AttemptResult } from "./subagent-attempt.ts";
import { parseNestedTaskJson } from "./subagent-json.ts";
import { capOutput } from "./subagent-output.ts";

export interface DurableEngineOptions {
  readonly root: string;
  readonly env?: NodeJS.ProcessEnv;
  readonly loadSdk?: () => Promise<DurableSdk>;
  readonly runGuard?: RunGuard;
  readonly timeoutMs?: number;
  readonly pageSize?: number;
}

type AnyRecord = TaskRecord<unknown, unknown, unknown>;

function detailOf(record: AnyRecord): DurableTaskDetail {
  const input = record.input as DispatchInput;
  const base = {
    id: record.id as number, agent: input.agent,
    background: record.background === true, outputCapChars: input.outputCapChars,
  };
  const outcome = record.state.status === "terminal" ? record.state.outcome : undefined;
  if (!outcome) return { ...base, status: "running" };
  if (outcome.status === "completed") return { ...base, status: "completed", text: (outcome.result as DispatchResult).text };
  if (outcome.status === "aborted") return { ...base, status: "aborted" };
  const error = (outcome as { error?: { message?: string } }).error?.message ?? outcome.status;
  return { ...base, status: "failed", error: capOutput(error) };
}

/** One synthetic `message_end` line, so a retry concatenates and parses like a child's stdout. */
function attemptResult(result: DispatchResult): AttemptResult {
  const content = result.text ? [{ type: "text", text: result.text }] : [];
  const stdout = JSON.stringify({
    type: "message_end", message: { role: "assistant", content, usage: result.usage, stopReason: "stop" },
  });
  return { stdout, ...parseNestedTaskJson(stdout) };
}

export function createDurableEngine(options: DurableEngineOptions): DurableDispatchEngine {
  const env = options.env ?? process.env;
  const timeoutMs = options.timeoutMs ?? TASK_TIMEOUT_MS;
  const gate = createChildGate(options.root, { runGuard: options.runGuard });
  const sessions = new Map<string, Promise<DurableSession>>();
  const deadlines = new Set<NodeJS.Timeout>();
  const pageSize = options.pageSize ?? 500;
  let loading: Promise<DurableSdk> | undefined;
  let resumed: (ctx: ExtensionContext, tasks: DurableTaskDetail[]) => void = () => {};

  const records = async (open: DurableSession): Promise<AnyRecord[]> =>
    (await scanDispatches(open.harness, background(open), pageSize)) as DispatchRecord[] as AnyRecord[];

  /** Arms the deadline a resumed foreground task lost with its caller; background work has none. */
  function bound(open: DurableSession, record: AnyRecord): void {
    const deadline = setTimeout(() => {
      open.harness.abortTask(record.id, background(open)).catch(() => {});
    }, timeoutMs);
    deadlines.add(deadline);
    open.harness.waitForTask(record.id, background(open))
      .finally(() => { clearTimeout(deadline); deadlines.delete(deadline); })
      .catch(() => {});
  }

  /**
   * Runs once, when a session's storage is first opened, over what an earlier process left behind.
   * It is reported before anything can run (waiting on a task also starts scheduling), and a
   * failure closes the session so nothing runs unreported and the storage lock is released.
   */
  async function adopt(open: DurableSession, ctx: ExtensionContext): Promise<DurableSession> {
    try {
      const unfinished = (await records(open)).filter((record) => record.state.status !== "terminal");
      if (unfinished.length === 0) return open;
      resumed(ctx, unfinished.map(detailOf));
      unfinished.filter((record) => record.background !== true).forEach((record) => bound(open, record));
      open.harness.resume();
      return open;
    } catch (error) {
      await open.close().catch(() => {});
      throw error;
    }
  }

  async function session(ctx: ExtensionContext): Promise<DurableSession> {
    const key = sessionStorageKey(ctx.sessionManager.getSessionId());
    let opening = sessions.get(key);
    if (!opening) {
      loading ??= (options.loadSdk ?? loadDurableSdk)();
      opening = loading
        .then((sdk) => openDurableSession({ sdk, gate, key, env, pageSize }, ctx))
        .then((open) => adopt(open, ctx));
      sessions.set(key, opening);
      opening.catch(() => { sessions.delete(key); loading = undefined; });
    }
    const opened = await opening;
    opened.ctx = ctx;
    return opened;
  }

  async function create(input: AttemptInput, call: DispatchCall, background: boolean) {
    const open = await session(call.ctx);
    const ref = input.model ?? (call.ctx.model ? `${call.ctx.model.provider}/${call.ctx.model.id}` : "");
    const slash = ref.indexOf("/");
    if (slash < 1) throw new Error("task: no model resolved for the durable child");
    const provider = ref.slice(0, slash);
    const modelId = ref.slice(slash + 1);
    open.bridge.register(provider, modelId);
    if (input.signal?.aborted) throw new Error("task: child was aborted before it started");
    const record: DispatchInput = {
      toolCallId: call.toolCallId, agent: call.agent, prompt: input.prompt, systemPrompt: input.systemPrompt,
      toolNames: [...input.toolNames], provider, modelId, thinking: input.thinking ?? "off", cwd: input.cwd,
      planPhase: extractPhase(input.prompt) === "plan", outputCapChars: call.outputCapChars,
    };
    const id = await open.root.commit(
      (tx) => tx.createTask(open.task, record, {
        ownership: { kind: "conversation" }, conversationId: open.root.id, background,
      }),
      open.sdk.context.BACKGROUND_CONTEXT,
    );
    return { open, id };
  }

  const background = (open: DurableSession) => open.sdk.context.BACKGROUND_CONTEXT;

  async function find(open: DurableSession, id: number): Promise<AnyRecord | undefined> {
    const record = (await open.harness.getTask(id as unknown as TaskId, background(open))) as AnyRecord | undefined;
    return record?.kind === DISPATCH_KIND ? record : undefined;
  }

  return {
    async dispatch(input, call) {
      const { open, id } = await create(input, call, false);
      let timedOut = false;
      // Esc reaches every sibling through the one owner; a failed abort leaves the wait to report.
      const abortTree = () => { open.root.abort(background(open)).catch(() => {}); };
      const timer = setTimeout(() => {
        timedOut = true;
        open.harness.abortTask(id, background(open)).catch(() => {});
      }, timeoutMs);
      input.signal?.addEventListener("abort", abortTree, { once: true });
      if (input.signal?.aborted) abortTree();
      let settled: AnyRecord;
      try {
        settled = (await open.harness.waitForTask(id, background(open))) as AnyRecord;
      } finally {
        clearTimeout(timer);
        input.signal?.removeEventListener("abort", abortTree);
      }
      const detail = detailOf(settled);
      if (detail.status === "completed") {
        const outcome = settled.state.status === "terminal" ? settled.state.outcome : undefined;
        return attemptResult((outcome as { result: DispatchResult }).result);
      }
      if (detail.status === "aborted") throw new Error(`task: child was aborted${timedOut ? " (timed out)" : ""}`);
      throw new Error(`task: child failed — ${detail.error}`);
    },

    async submit(input, call) {
      const { open, id } = await create(input, call, true);
      open.harness.resume();
      return id as number;
    },

    async list(ctx) {
      return (await records(await session(ctx))).map(detailOf);
    },

    async get(ctx, id) {
      const record = await find(await session(ctx), id);
      return record && detailOf(record);
    },

    async cancel(ctx, id) {
      const open = await session(ctx);
      const record = await find(open, id);
      if (!record || record.state.status === "terminal") return false;
      await open.harness.abortTask(record.id, background(open));
      return true;
    },

    async wait(ctx, id) {
      const open = await session(ctx);
      if (!(await find(open, id))) throw new Error(`task: no durable task ${id}`);
      return detailOf((await open.harness.waitForTask(id as unknown as TaskId, background(open))) as AnyRecord);
    },

    onResumed(listener) {
      resumed = listener;
    },

    async resume(ctx) {
      const key = sessionStorageKey(ctx.sessionManager.getSessionId());
      sweepOrphans(durableRoot(env), { piDurableVersion: PI_DURABLE_VERSION, currentKey: key });
      if (ctx.sessionManager.getSessionFile() && storeExists(durableRoot(env), key)) await session(ctx);
    },

    async close() {
      deadlines.forEach(clearTimeout);
      deadlines.clear();
      const open = [...sessions.values()];
      sessions.clear();
      await Promise.allSettled(open.map(async (opening) => (await opening).close()));
    },
  };
}
