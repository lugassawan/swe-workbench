/**
 * The tools a durable child may call: an explicit allowlist, never the host's registry, so
 * `task`, `subagent` and the memory tools cannot appear by omission.
 *
 * Mutating tools ask the gate before running and are never replayed after a restart; read-only
 * tools are safe to rerun.
 */
import type { Context } from "@earendil-works/chord/context";
import type { ToolExecutionApi, ToolRegistration } from "@earendil-works/pi-durable";
import { NO_UI_MESSAGE, QUESTIONS_SCHEMA } from "./ask-user.ts";
import type { DurableSdk } from "./durable-sdk.ts";

/** Resolves to the block reason, or undefined to allow. */
export type ToolGate = (
  toolName: string,
  args: unknown,
  api: ToolExecutionApi,
  context: Context,
) => Promise<string | undefined>;

function gated(base: ToolRegistration, gate: ToolGate): ToolRegistration {
  return {
    ...base,
    replay: "unsafe",
    async execute(args, api, context) {
      const reason = await gate(base.name, args, api, context);
      if (reason !== undefined) throw new Error(reason);
      return base.execute(args, api, context);
    },
  };
}

type HostToolFactory = (cwd: string) => {
  readonly name: string;
  readonly description: string;
  readonly parameters: unknown;
  execute(callId: string, args: never, signal?: AbortSignal): Promise<{ content: unknown }>;
};

/** The host's own grep/find/ls, which an exec child uses too, rebound to the child's cwd per call. */
function hostTool(factory: HostToolFactory): ToolRegistration {
  const { name, description, parameters } = factory(process.cwd());
  return {
    name,
    description,
    parameters: parameters as ToolRegistration["parameters"],
    replay: "safe",
    async execute(args, api, context) {
      const cwd = (await api.agent(context)).cwd;
      if (!cwd) throw new Error(`${name}: the durable child has no working directory`);
      const result = await factory(cwd).execute(api.callId, args as never, context.abortSignal);
      return { output: result.content as never };
    },
  };
}

function askUserStub(): ToolRegistration {
  return {
    name: "ask_user_question",
    description: "Ask the user fixed-option questions. Unavailable to a dispatched agent.",
    parameters: QUESTIONS_SCHEMA as unknown as ToolRegistration["parameters"],
    replay: "safe",
    async execute() {
      throw new Error(NO_UI_MESSAGE);
    },
  };
}

export function buildDurableTools(sdk: DurableSdk, gate: ToolGate): ToolRegistration[] {
  const { createBashTool, createEditTool, createReadTool, createWriteTool } = sdk.tools;
  const mutating = [createBashTool(), createWriteTool(), createEditTool()] as unknown as ToolRegistration[];
  const { createFindTool, createGrepTool, createLsTool } = sdk.host;
  const hostTools = [createGrepTool, createFindTool, createLsTool] as unknown as HostToolFactory[];
  return [
    ...mutating.map((tool) => gated(tool, gate)),
    { ...(createReadTool() as unknown as ToolRegistration), replay: "safe" },
    ...hostTools.map(hostTool),
    askUserStub(),
  ];
}

export function selectDurableTools(tools: readonly ToolRegistration[], names: readonly string[]): ToolRegistration[] {
  return tools.filter((tool) => names.includes(tool.name));
}
