/**
 * One Pi session's durable runtime: its storage and writer lock, harness, registry and root.
 *
 * Sessions without a session file cannot be found again after a restart, so they get memory
 * storage and nothing on disk.
 */
import { resolve } from "node:path";
import type { Context } from "@earendil-works/chord/context";
import type { ExtensionContext } from "@earendil-works/pi-coding-agent";
import type { Conversation, Harness } from "@earendil-works/pi-durable";
import type { ChildGate } from "./child-gate.ts";
import { createModelBridge, type ModelBridge } from "./durable-models.ts";
import { PI_DURABLE_VERSION, type DurableSdk } from "./durable-sdk.ts";
import { durableRoot, openStore, type DurableStore } from "./durable-store.ts";
import { DISPATCH_KIND, dispatchPolicy, dispatchTask, type DispatchInput } from "./durable-task.ts";
import { buildDurableTools } from "./durable-tools.ts";

export type DispatchTask = ReturnType<typeof dispatchTask>;

export interface DurableSession {
  readonly sdk: DurableSdk;
  readonly harness: Harness;
  readonly root: Conversation;
  readonly task: DispatchTask;
  readonly bridge: ModelBridge;
  /** The latest context of this session; replaced on every call into the engine. */
  ctx: ExtensionContext;
  close(): Promise<void>;
}

export interface SessionOptions {
  readonly sdk: DurableSdk;
  readonly gate: ChildGate;
  readonly key: string;
  readonly env: NodeJS.ProcessEnv;
  /** Records read per storage scan. */
  readonly pageSize: number;
}

export type DispatchRecord = Awaited<ReturnType<typeof scanDispatches>>[number];

/** Every dispatch this session has stored, following the scan across its pages. */
export function scanDispatches(harness: Harness, context: Context, pageSize: number) {
  return harness.commit(async (tx) => {
    let page = await tx.scanTasks({ kind: DISPATCH_KIND }, pageSize);
    const records = [...page.items];
    while (page.next !== undefined) {
      page = await tx.scanTasks({ kind: DISPATCH_KIND }, pageSize, page.next);
      records.push(...page.items);
    }
    return records;
  }, context);
}

export async function openDurableSession(options: SessionOptions, ctx: ExtensionContext): Promise<DurableSession> {
  const { sdk, gate, key, env } = options;
  const background = sdk.context.BACKGROUND_CONTEXT;
  const sessionId = ctx.sessionManager.getSessionId();
  const sessionFile = ctx.sessionManager.getSessionFile();
  let store: DurableStore | undefined;
  if (sessionFile) {
    // Pi can hand out a relative path, and the sweep that reads it may run from another directory.
    store = openStore(durableRoot(env), key, { sessionFile: resolve(sessionFile), piDurableVersion: PI_DURABLE_VERSION });
  } else if (ctx.hasUI) {
    ctx.ui.notify("swe-workbench: this session has no session file, so durable tasks cannot resume after a restart.", "warning");
  }

  try {
    const holder = { ctx };
    const bridge = createModelBridge(sdk, () => holder.ctx.modelRegistry);
    const policy = dispatchPolicy(sdk);
    const tools = buildDurableTools(sdk, async (name, args, api, context) => {
      const cwd = (await api.agent(context)).cwd;
      if (!cwd) return `${name}: the durable child has no working directory`;
      const planPhase = (await api.snapshot(policy, api.conversationId, context))?.planPhase === true;
      const { hasUI, ui } = holder.ctx;
      // The parent's session id: the child acts on its behalf for ownership checks.
      const sessionManager = { getSessionId: () => sessionId };
      return gate(name, args, { cwd, hasUI, ui, signal: context.abortSignal, sessionManager }, { planPhase });
    });
    const task = dispatchTask(sdk, tools, policy);
    const registry = sdk.durable.createRegistry();
    registry.install(sdk.durable.defineExtension({ name: "swe-workbench", tools, tasks: [task] }));

    const storage = store
      ? await sdk.jsonl.openNodeJsonlStorage(store.storageDirectory, background)
      : new sdk.durable.MemoryStorage();
    const harness = await sdk.durable.Harness.open(storage, {
      models: bridge.models,
      registry,
      env: ({ cwd }) => (cwd ? new sdk.env.NodeExecutionEnv({ cwd }) : undefined),
      onReport: (report) => {
        const reason = report.error instanceof Error ? report.error.message : String(report.error);
        if (holder.ctx.hasUI) holder.ctx.ui.notify(`swe-workbench durable ${report.kind}: ${reason}`, "warning");
      },
    }, background);
    const root = await harness.root(background);

    // Unfinished tasks run as soon as anything enables scheduling, so their models come first.
    for (const record of await scanDispatches(harness, background, options.pageSize)) {
      if (record.state.status === "terminal") continue;
      const { provider, modelId } = record.input as DispatchInput;
      try {
        bridge.register(provider, modelId);
      } catch (error) {
        if (ctx.hasUI) ctx.ui.notify(error instanceof Error ? error.message : String(error), "warning");
      }
    }

    return {
      sdk, harness, root, task, bridge,
      get ctx() { return holder.ctx; },
      set ctx(next) { holder.ctx = next; },
      async close() {
        try {
          await harness.close(background);
        } finally {
          store?.release();
        }
      },
    };
  } catch (error) {
    store?.release();
    throw error;
  }
}
