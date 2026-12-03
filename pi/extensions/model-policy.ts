/**
 * Model-dispatch policy: maps a Claude-Code-style tier name (an agent's `model:` frontmatter
 * value — haiku/sonnet/opus) plus a portable reasoning effort (an agent's `effort:` frontmatter
 * value) to an exact Pi model id and an effective thinking level, per provider.
 *
 * Layer: domain, same SDK-free posture as agent-spec.ts and tool-vocab.ts — only plain data and
 * pure functions here, no Pi SDK import, not even as a type. subagent.ts supplies real SDK
 * `Model` objects (mapped to the local ModelCandidate shape) and owns everything that actually
 * queries ctx.modelRegistry.
 *
 * Model selection here is EXACT id equality, never a substring or shortest-match heuristic (see
 * docs/task-dispatch.md for why the earlier substring-match design was replaced) —
 * a catalog reshuffle or a new sibling id can never silently re-point a tier at the wrong model.
 */

/** The only `model:` values agents/*.md frontmatter uses today (ratcheted against the live
 *  inventory in tests/test_pi_contract.py's MODEL_TIERS, the same pattern as TOOL_TOKENS). */
export const KNOWN_MODEL_TIERS = ["haiku", "sonnet", "opus"] as const;
export type ModelTier = (typeof KNOWN_MODEL_TIERS)[number];

export function isKnownModelTier(value: string | undefined): value is ModelTier {
  return value !== undefined && (KNOWN_MODEL_TIERS as readonly string[]).includes(value);
}

/** The only `effort:` values agents/*.md frontmatter uses today (ratcheted against the live
 *  inventory in tests/test_pi_contract.py's EFFORTS, the same pattern as MODEL_TIERS). Portable
 *  across harnesses: Claude Code reads this directly as reasoning effort; Pi resolves it (via
 *  MODEL_POLICY) into a provider-effective thinking level. */
export const KNOWN_EFFORTS = ["low", "medium", "high", "xhigh", "max"] as const;
export type Effort = (typeof KNOWN_EFFORTS)[number];

export function isKnownEffort(value: string | undefined): value is Effort {
  return value !== undefined && (KNOWN_EFFORTS as readonly string[]).includes(value);
}

/** The providers this policy has a row for. Any other `ctx.model.provider` degrades to the
 *  parent's own current model — see resolveDispatch's `provider-unsupported` FallbackReason. */
export const SUPPORTED_PROVIDERS = ["anthropic", "openai-codex", "zai", "google", "antigravity"] as const;
export type SupportedProvider = (typeof SUPPORTED_PROVIDERS)[number];

export function isSupportedProvider(value: string): value is SupportedProvider {
  return (SUPPORTED_PROVIDERS as readonly string[]).includes(value);
}

/** A subset of Pi's own `off | minimal | low | medium | high | xhigh | max` thinking-level
 *  vocabulary — this policy never emits `off` or `minimal` on the success path, since no agent's
 *  portable `effort:` maps to either. */
export type ThinkingLevel = "low" | "medium" | "high" | "xhigh" | "max";

/** The parent session's own thinking level as Pi reports it — the full 7-value vocabulary
 *  (ThinkingLevel is this policy's narrower 5-value subset). Forwarded verbatim on every
 *  fallback path, never pattern-matched, so `off`/`minimal` are real, reachable values here.
 *  Kept distinct from ThinkingLevel so dispatch-resolver.ts's call site never needs an
 *  unchecked narrowing cast. */
export type ParentThinkingLevel = ThinkingLevel | "off" | "minimal";

/** Structurally shaped like the Pi SDK's `Model<Api>` (provider/id) but NOT imported from it —
 *  this file stays SDK-free (see header). subagent.ts maps real SDK `Model` objects into this
 *  shape before calling resolveDispatch. */
export interface ModelCandidate {
  readonly provider: string;
  readonly id: string;
}

/** Portable effort passes straight through as the effective thinking level — the identity table
 *  seven of the nine (provider, tier) cells share below. */
const IDENTITY: Readonly<Record<Effort, ThinkingLevel>> = {
  low: "low",
  medium: "medium",
  high: "high",
  xhigh: "xhigh",
  max: "max",
};

/** Z.AI's `glm-5.3` serves both the opus and sonnet tier, so thinking level is the only axis
 *  left to keep opus's dispatch strictly deeper than sonnet's for the same nominal effort. The
 *  pinned catalog's `glm-5.3` (and `glm-5.3-highspeed`) only declare THREE real thinking rungs —
 *  `low`/`high`/`max`, no `medium`/`xhigh` (see tests/test_pi_contract.py's pinned-catalog test)
 *  — so this table, unlike IDENTITY/GOOGLE_NEAREST_REAL_RUNG below, is deliberately biased
 *  rather than a plain per-effort clamp: every emitted value is one of those three real rungs,
 *  biased toward the deeper end so opus's nominal default ("high", per DEFAULT_TIER_EFFORT)
 *  dispatches as real `max`. */
const ZAI_OPUS_THINKING: Readonly<Record<Effort, ThinkingLevel>> = {
  low: "high",
  medium: "max",
  high: "max",
  xhigh: "max",
  max: "max",
};

/** Sonnet's half of the same real-rung bias: every value is `low` or `high`, biased toward the
 *  shallower end so sonnet's nominal default ("xhigh") dispatches as real `high` — strictly
 *  shallower than opus's `max` at every matching nominal effort. Nominal `max` is deliberately
 *  capped at real `high` here rather than let through as `max`: the Full dispatch profile forces
 *  every declared effort to portable `max` (pi/extensions/dispatch-profile.ts), and zai opus and
 *  zai sonnet share the same underlying model, so letting sonnet's `max` reach real `max` too
 *  would collapse the one axis that keeps the two tiers distinguishable under Full. */
const ZAI_SONNET_THINKING: Readonly<Record<Effort, ThinkingLevel>> = {
  low: "low",
  medium: "low",
  high: "high",
  xhigh: "high",
  max: "high",
};

/** Z.AI's haiku tier is a distinct model (`glm-5.3-highspeed`) with the same three real rungs as
 *  glm-5.3 — free of the opus/sonnet depth-separation constraint, so it uses the full real
 *  ladder (nearest-real-rung passthrough), reproducing the ticket-pinned default `high -> high`
 *  translation (haiku's default effort is "high") while covering all five portable efforts. */
const ZAI_HAIKU_THINKING: Readonly<Record<Effort, ThinkingLevel>> = {
  low: "low",
  medium: "high",
  high: "high",
  xhigh: "max",
  max: "max",
};

/** Nearest *real* rung to the portable effort — what the SDK's own clampThinkingLevel resolves
 *  an unreal level to, so every emitted level is catalog-real (no depth bias: google has a
 *  distinct model per tier). Tests pin table ≡ clamp; see docs/cost-tiers.md's google note. */
const GOOGLE_NEAREST_REAL_RUNG: Readonly<Record<Effort, ThinkingLevel>> = {
  low: "low",
  medium: "medium",
  high: "high",
  xhigh: "high",
  max: "high",
};

interface TierPolicy {
  /** Exact catalog id(s) — never a pattern. If multiple, tried in order until one is available in candidates. */
  readonly model: string | readonly string[];
  /** Exhaustive portable-effort -> provider-effective-thinking-level map, all 5 efforts. */
  readonly thinking: Readonly<Record<Effort, ThinkingLevel>>;
}

/** One Gemini row for google and antigravity — both resolve through the pinned google.json
 *  catalog. To diverge one, spread and override a tier: `{ ...GEMINI_TIERS, haiku: … }`. */
const GEMINI_TIERS: Readonly<Record<ModelTier, TierPolicy>> = {
  opus: { model: ["gemini-4-argon", "gemini-3.1-pro-preview"], thinking: GOOGLE_NEAREST_REAL_RUNG },
  sonnet: { model: ["gemini-3.8-flash", "gemini-3.7-flash"], thinking: GOOGLE_NEAREST_REAL_RUNG },
  haiku: { model: "gemini-3.5-flash-lite", thinking: GOOGLE_NEAREST_REAL_RUNG },
};

/** One cell per (provider, tier). See ZAI_OPUS_THINKING/ZAI_SONNET_THINKING above for why zai's
 *  two rows diverge, GEMINI_TIERS for the row google and antigravity share, and
 *  docs/cost-tiers.md's "On the Pi Coding Agent" section for the full 3x3 matrix. */
export const MODEL_POLICY: Readonly<Record<SupportedProvider, Readonly<Record<ModelTier, TierPolicy>>>> = {
  anthropic: {
    opus: { model: "claude-opus-5-5", thinking: IDENTITY },
    sonnet: { model: "claude-sonnet-5-5", thinking: IDENTITY },
    haiku: { model: "claude-haiku-5-5", thinking: IDENTITY },
  },
  "openai-codex": {
    opus: { model: "gpt-6-astra", thinking: IDENTITY },
    sonnet: { model: "gpt-6.1-terra", thinking: IDENTITY },
    haiku: { model: "gpt-6-luna", thinking: IDENTITY },
  },
  zai: {
    opus: { model: "glm-5.3", thinking: ZAI_OPUS_THINKING },
    sonnet: { model: "glm-5.3", thinking: ZAI_SONNET_THINKING },
    haiku: { model: "glm-5.3-highspeed", thinking: ZAI_HAIKU_THINKING },
  },
  google: GEMINI_TIERS,
  antigravity: GEMINI_TIERS,
};

/** Default portable effort per tier — what every agents/*.md declares today. Feeding this
 *  through MODEL_POLICY reproduces docs/cost-tiers.md's 3x3 default matrix exactly; that
 *  identity is the matrix test (tests/test_pi_contract.py), so the matrix has one source of
 *  truth, not two. */
export const DEFAULT_TIER_EFFORT: Readonly<Record<ModelTier, Effort>> = {
  opus: "high",
  sonnet: "xhigh",
  haiku: "high",
};

/** Every way resolveDispatch degrades to the parent's own model/thinking level unchanged. */
export const KNOWN_FALLBACK_REASONS = [
  "provider-unsupported",
  "tier-unknown",
  "effort-unknown",
  "model-unavailable",
] as const;
export type FallbackReason = (typeof KNOWN_FALLBACK_REASONS)[number];

export interface DispatchParent {
  readonly provider: string;
  readonly id: string;
  /** The parent session's own current thinking level, used unchanged on every fallback path. */
  readonly thinking: ParentThinkingLevel | undefined;
}

export interface DispatchResult {
  readonly model: { readonly provider: string; readonly id: string };
  /** A real ThinkingLevel on the success path (from a TierPolicy's own thinking map); the
   *  parent's own (possibly off/minimal) ParentThinkingLevel unchanged on any fallback path. */
  readonly thinking: ParentThinkingLevel | undefined;
  readonly tier: ModelTier | undefined;
  readonly portableEffort: Effort | undefined;
  readonly policySource: "model-policy" | "parent-fallback";
  readonly fallbackReason: FallbackReason | undefined;
}

/** Resolves a Claude-Code-style (tier, effort) pair to an exact model id + effective thinking
 *  level via MODEL_POLICY. `candidates` should already be filtered to one provider (subagent.ts
 *  filters to the parent session's active provider) — model selection is exact id equality
 *  against `candidates`, never a substring or shortest-match heuristic, so a neighbouring tier's
 *  id is structurally unreachable. Every failure path returns the parent's own model and
 *  thinking level unchanged, with a structured `fallbackReason` — this function never throws.
 *  Pure. */
export function resolveDispatch(params: {
  readonly parent: DispatchParent;
  readonly tier: string | undefined;
  readonly effort: string | undefined;
  readonly candidates: readonly ModelCandidate[];
}): DispatchResult {
  const { parent, tier, effort, candidates } = params;

  const fallback = (fallbackReason: FallbackReason): DispatchResult => ({
    model: { provider: parent.provider, id: parent.id },
    thinking: parent.thinking,
    tier: isKnownModelTier(tier) ? tier : undefined,
    portableEffort: isKnownEffort(effort) ? effort : undefined,
    policySource: "parent-fallback",
    fallbackReason,
  });

  if (!isSupportedProvider(parent.provider)) return fallback("provider-unsupported");
  if (!isKnownModelTier(tier)) return fallback("tier-unknown");
  if (!isKnownEffort(effort)) return fallback("effort-unknown");

  const policy = MODEL_POLICY[parent.provider][tier];
  const models = typeof policy.model === "string" ? [policy.model] : policy.model;
  let match: ModelCandidate | undefined;
  for (const modelId of models) {
    match = candidates.find((c) => c.provider === parent.provider && c.id === modelId);
    if (match) break;
  }
  if (!match) return fallback("model-unavailable");

  return {
    model: { provider: match.provider, id: match.id },
    thinking: policy.thinking[effort],
    tier,
    portableEffort: effort,
    policySource: "model-policy",
    fallbackReason: undefined,
  };
}
