/**
 * What stops an exec child's tool calls, composed for a child that emits no Pi tool_call event.
 *
 * An exec child is a fresh `pi` process, so it runs this plugin's own handlers; an in-process
 * durable child runs none of them. This re-applies them in registration order (handoff, guards,
 * plan phase). The plan-phase gate arms when the child's prompt carries the marker. That is
 * stricter than an exec child, which is headless and so never arms it.
 */
import { homedir } from "node:os";
import { join, resolve } from "node:path";
import type { RunGuard } from "./guard-runner.ts";
import { createGuardEvaluator, type GateContext } from "./guards.ts";
import { createHandoffGate } from "./handoff.ts";
import { isMutationBlocked, PLANS_HOME_RELATIVE_DIR } from "./phase-policy.ts";

/** The parent's reason names submit_plan, which a child does not have. */
const CHILD_BLOCK_REASON =
  `Plan phase is active — edit/write are blocked outside ~/${PLANS_HOME_RELATIVE_DIR}. ` +
  "Report your plan in your final answer. Do not mutate other files via bash during plan phase.";

export type ChildGate = (
  toolName: string,
  input: unknown,
  ctx: GateContext,
  options: { readonly planPhase: boolean },
) => Promise<string | undefined>;

/** Resolves to the block reason, or undefined to allow. */
export function createChildGate(root: string, options: { runGuard?: RunGuard } = {}): ChildGate {
  const handoff = createHandoffGate(root);
  const guards = createGuardEvaluator(root, options.runGuard);

  return async (toolName, input, ctx, { planPhase }) => {
    const verdict = (await handoff(toolName, input, ctx)) ?? (await guards(toolName, input, ctx));
    if (verdict?.block) return verdict.reason ?? `${toolName}: blocked`;
    const target = (input as { path?: unknown } | undefined)?.path;
    if (planPhase && typeof target === "string" && target !== "") {
      const plansDir = join(homedir(), ...PLANS_HOME_RELATIVE_DIR.split("/"));
      if (isMutationBlocked(toolName, resolve(ctx.cwd, target), plansDir, "plan")) return CHILD_BLOCK_REASON;
    }
    return undefined;
  };
}
