/**
 * The flag-on surface for work that outlives its tool call: the `task_status` tool, completion
 * notices, and the session hooks that resume unfinished work and release storage.
 */
import type { ExtensionAPI, ExtensionContext, ToolDefinition } from "@earendil-works/pi-coding-agent";
import type { DurableDispatchEngine, DurableTaskDetail } from "./dispatch-engine.ts";
import type { createSessionOutputStore } from "./subagent-output.ts";
import { sanitizeAgentId } from "./task-call-line.ts";

export const TASK_STATUS_TOOL_NAME = "task_status";
export const TASKS_COMMAND_NAME = "swe-workbench-tasks";
const NOTICE_TYPE = "swe-workbench:task-status";

type Outputs = ReturnType<typeof createSessionOutputStore>;

const PARAMS_SCHEMA = {
  type: "object",
  properties: {
    action: { type: "string", enum: ["list", "get", "cancel"], description: "What to do." },
    id: { type: "integer", description: "The task id; required for get and cancel." },
  },
  required: ["action"], additionalProperties: false,
} as ToolDefinition["parameters"];

const label = (task: DurableTaskDetail) =>
  `#${task.id} ${sanitizeAgentId(task.agent)}${task.background ? " (background)" : ""}`;

const text = (value: string, details: object) => ({ content: [{ type: "text" as const, text: value }], details });

const post = (pi: ExtensionAPI, content: string) =>
  pi.sendMessage({ customType: NOTICE_TYPE, content, display: true }, { deliverAs: "followUp" });

/**
 * Posts one notice when `id` settles. It names the task and its state only: Pi hands a custom
 * message to the model with the user's authority, so child text goes through `task_status`.
 * Silent if the session closes first.
 */
export function announceWhenSettled(
  pi: ExtensionAPI, engine: DurableDispatchEngine, ctx: ExtensionContext, id: number,
): void {
  engine.wait(ctx, id)
    .then((task) => post(pi, `Task ${label(task)} ${task.status}. Fetch the result with task_status get ${task.id}.`))
    .catch(() => {});
}

export function registerTaskStatus(pi: ExtensionAPI, engine: DurableDispatchEngine, outputs: Outputs): void {
  pi.registerTool({
    name: TASK_STATUS_TOOL_NAME,
    label: "Task status",
    description: "List, fetch or cancel durable task dispatches of this session.",
    promptSnippet: "task_status(action, id?): list, fetch or cancel durable task dispatches.",
    parameters: PARAMS_SCHEMA,
    async execute(_toolCallId, rawParams, _signal, _onUpdate, ctx) {
      const { action, id } = rawParams as unknown as { action: "list" | "get" | "cancel"; id?: number };
      if (action === "list") {
        const tasks = await engine.list(ctx);
        const lines = tasks.map((task) => `${label(task)} ${task.status}`);
        return text(lines.join("\n") || "No durable tasks in this session.", { count: tasks.length });
      }
      if (id === undefined) throw new Error(`task_status: ${action} needs an id`);
      const task = await engine.get(ctx, id);
      if (!task) throw new Error(`task_status: no durable task #${id} in this session`);
      if (action === "cancel") {
        const cancelled = await engine.cancel(ctx, id);
        return text(`Task ${label(task)} ${cancelled ? "cancelled" : "is not running"}.`, { taskId: id, cancelled });
      }
      if (task.status !== "completed") {
        const reason = task.error ? ` — ${task.error}` : "";
        return text(`Task ${label(task)} is ${task.status}${reason}`, { taskId: id, status: task.status });
      }
      const projection = outputs.project(task.text ?? "", task.outputCapChars);
      return text(projection.text, {
        taskId: id, status: task.status, outputChars: projection.totalChars, truncated: projection.truncated,
        artifactPresent: projection.fullOutputPath !== undefined, fullOutputPath: projection.fullOutputPath,
      });
    },
  });
}

async function tasksCommand(engine: DurableDispatchEngine, args: string, ctx: ExtensionContext): Promise<string> {
  const [action = "list", target] = args.trim().split(/\s+/).filter(Boolean);
  if (action === "list" && target === undefined) {
    const lines = (await engine.list(ctx)).map((task) => `${label(task)} ${task.status}`);
    return lines.join("\n") || "No durable tasks in this session.";
  }
  if (action === "cancel" && (target === "all" || /^\d+$/.test(target ?? ""))) {
    const ids = target === "all"
      ? (await engine.list(ctx)).filter((task) => task.status === "running").map((task) => task.id)
      : [Number(target)];
    const outcomes: string[] = [];
    for (const id of ids) outcomes.push(`#${id} ${(await engine.cancel(ctx, id)) ? "cancelled" : "is not running"}`);
    return outcomes.join("\n") || "Nothing is running.";
  }
  return `Usage: /${TASKS_COMMAND_NAME} [list | cancel <id> | cancel all]`;
}

/** Session hooks, plus the user's own way to see and stop work without going through the model. */
export function registerDurableLifecycle(pi: ExtensionAPI, engine: DurableDispatchEngine): void {
  pi.registerCommand(TASKS_COMMAND_NAME, {
    description: "List or cancel durable swe-workbench tasks",
    handler: async (args, ctx) => ctx.ui.notify(await tasksCommand(engine, args, ctx), "info"),
  });
  engine.onResumed((ctx, tasks) => {
    post(
      pi,
      `Resumed unfinished durable task(s): ${tasks.map(label).join(", ")}. They can run bash, write and edit. ` +
        `Stop them with /${TASKS_COMMAND_NAME} cancel <id> or cancel all.`,
    );
    tasks.forEach((task) => announceWhenSettled(pi, engine, ctx, task.id));
  });
  pi.on("session_start", (_event, ctx) => {
    // Not awaited: resuming must never hold up the session.
    engine.resume(ctx).catch((error) => {
      const reason = error instanceof Error ? error.message : String(error);
      if (ctx.hasUI) ctx.ui.notify(`swe-workbench: durable tasks not resumed — ${reason}`, "warning");
    });
  });
  pi.on("session_shutdown", async () => {
    await engine.close();
  });
}
