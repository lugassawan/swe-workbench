/**
 * One dispatch as a durable task.
 *
 * The root conversation owns every dispatch task and each task owns its child conversation, so
 * aborting the root cancels the whole fan-out bottom-up while `background` tasks stay outside
 * it. A rerun after a restart finds the same child and resubmits the same request id.
 */
import type { ConversationId, ToolRegistration } from "@earendil-works/pi-durable";
import type { ModelThinkingLevel, Usage } from "@earendil-works/pi-ai";
import type { DurableSdk } from "./durable-sdk.ts";
import { selectDurableTools } from "./durable-tools.ts";

export const DISPATCH_KIND = "swe.dispatch";

export type DispatchInput = {
  toolCallId: string;
  agent: string;
  prompt: string;
  systemPrompt: string;
  toolNames: string[];
  provider: string;
  modelId: string;
  thinking: string;
  cwd: string;
  planPhase: boolean;
  outputCapChars: number;
};

export type DispatchResult = { text: string; usage: Usage };

export function dispatchPolicy(sdk: DurableSdk) {
  return sdk.durable.defineDoc<{ planPhase: boolean }>({
    kind: "swe.dispatch.policy", version: 1, scope: "conversation", history: "latest", fork: "initial",
    initial: () => ({ planPhase: false }), checkpointWhen: () => false,
  });
}

function sumUsage(entries: readonly Usage[]): Usage {
  const total: Usage = {
    input: 0, output: 0, cacheRead: 0, cacheWrite: 0, totalTokens: 0,
    cost: { input: 0, output: 0, cacheRead: 0, cacheWrite: 0, total: 0 },
  };
  for (const usage of entries) {
    for (const key of ["input", "output", "cacheRead", "cacheWrite", "totalTokens"] as const) total[key] += usage[key];
    for (const key of ["input", "output", "cacheRead", "cacheWrite", "total"] as const) total.cost[key] += usage.cost[key];
  }
  return total;
}

export function dispatchTask(
  sdk: DurableSdk,
  tools: readonly ToolRegistration[],
  policy: ReturnType<typeof dispatchPolicy>,
) {
  const { configure, defineTask, UsageDoc } = sdk.durable;
  return defineTask<DispatchInput, { phase: "run" }, DispatchResult>({
    name: DISPATCH_KIND,
    version: 1,
    initial: () => ({ phase: "run" }),
    phases: {
      async run(self, runtime, context) {
        const input = self.input;
        let child: ConversationId | undefined;
        await runtime.commit(async (tx) => {
          const existing = (await tx.scanConversations({ ownerTaskId: self.id }, 1)).items[0];
          if (existing) {
            child = existing.id;
            return undefined;
          }
          child = (await tx.createConversation({ ownership: { kind: "task", taskId: self.id } })).id;
          await configure(tx, child, {
            model: { provider: input.provider, modelId: input.modelId },
            thinkingLevel: input.thinking as ModelThinkingLevel,
            instructions: input.systemPrompt,
            tools: selectDurableTools(tools, input.toolNames),
            cwd: input.cwd,
          });
          (await tx.doc(policy, child)).planPhase = input.planPhase;
          return undefined;
        }, context);

        const handle = await runtime.conversation(child!, context);
        if (!handle) throw new Error("the durable child conversation is missing");
        const submission = await handle.submit(
          { type: "input", content: input.prompt, requestId: `dispatch:${self.id}` },
          context,
        );
        const settled = await submission.wait(context);

        let text = "";
        if (settled.status === "done" && settled.type === "input") {
          await runtime.commit(async (tx) => {
            const answer = await tx.entry(settled.answer);
            text = (answer?.model ?? [])
              .flatMap((message) => (message.role === "assistant" ? message.content : []))
              .flatMap((block) => (block.type === "text" ? [block.text] : []))
              .join("\n");
            return undefined;
          }, context);
        }
        const spent = await runtime.snapshot(UsageDoc, child!, context);
        const usage = sumUsage(Object.values(spent?.models ?? {}) as Usage[]);
        const failure = settled.status === "done"
          ? undefined
          : [settled.reason, settled.detail === undefined ? "" : JSON.stringify(settled.detail)].filter(Boolean).join(" ");
        await runtime.commit(() => ({
          status: "terminal",
          outcome: failure === undefined
            ? { status: "completed", result: { text, usage } }
            : { status: "failed", error: { message: failure } },
        }), context);
      },
    },
    async abort(_self, runtime, context) {
      await runtime.commit(() => ({ status: "terminal", outcome: { status: "aborted" } }), context);
    },
  });
}
