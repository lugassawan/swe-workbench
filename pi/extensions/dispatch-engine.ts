/**
 * The port between `task` and whatever executes a child.
 *
 * subagent.ts stays the only place that picks a model, composes prompts and projects output; an
 * engine only runs one already-composed attempt. The exec engine is the default.
 */
import type { ExtensionAPI, ExtensionContext } from "@earendil-works/pi-coding-agent";
import { runSubagentAttempt, type AttemptInput, type AttemptResult } from "./subagent-attempt.ts";

export interface DispatchCall {
  readonly toolCallId: string;
  readonly ctx: ExtensionContext;
  readonly agent: string;
  readonly outputCapChars: number;
}

export interface DispatchEngine {
  dispatch(input: AttemptInput, call: DispatchCall): Promise<AttemptResult>;
}

export type DurableTaskStatus = "running" | "completed" | "failed" | "aborted";

export interface DurableTaskDetail {
  readonly id: number;
  readonly agent: string;
  readonly background: boolean;
  readonly status: DurableTaskStatus;
  readonly outputCapChars: number;
  readonly text?: string;
  readonly error?: string;
}

/** What only a durable engine can offer: work that outlives the tool call that started it. */
export interface DurableDispatchEngine extends DispatchEngine {
  submit(input: AttemptInput, call: DispatchCall): Promise<number>;
  list(ctx: ExtensionContext): Promise<DurableTaskDetail[]>;
  get(ctx: ExtensionContext, id: number): Promise<DurableTaskDetail | undefined>;
  cancel(ctx: ExtensionContext, id: number): Promise<boolean>;
  wait(ctx: ExtensionContext, id: number): Promise<DurableTaskDetail>;
  /** Hears about work an earlier process left unfinished, however its storage came to be opened. */
  onResumed(listener: (ctx: ExtensionContext, tasks: DurableTaskDetail[]) => void): void;
  /** Sweeps orphaned storage and reopens this session's, if it has any. */
  resume(ctx: ExtensionContext): Promise<void>;
  close(): Promise<void>;
}

export function durableDispatchEnabled(env: NodeJS.ProcessEnv = process.env): boolean {
  return env.SWE_WORKBENCH_PI_DURABLE === "1";
}

export function execEngine(pi: ExtensionAPI): DispatchEngine {
  return { dispatch: (input) => runSubagentAttempt(pi, input) };
}
