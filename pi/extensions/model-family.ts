/**
 * Picks a model id from the ids on offer, given preference-ordered selectors. A selector is an
 * exact id, or a template holding `{v}` for a version — `claude-opus-{v}` takes the newest
 * claude-opus on offer. `{preview?}` admits an optional `-preview`, so a family's previews and
 * releases compete on version, and the release wins a tie.
 *
 * Layer: domain, same SDK-free posture as model-policy.ts — pure functions over strings.
 *
 * `{v}` is at most two short numeric parts, and the template is anchored at both ends, so dated,
 * `-latest` and (without `{preview?}`) `-preview` siblings are never mistaken for a newer version.
 */

const VERSION_SLOT = "{v}";
const VERSION_PATTERN = "(\\d{1,2}(?:[.-]\\d{1,2})?)";
const PREVIEW_SLOT = "{preview?}";

function escapeRegExp(text: string): string {
  return text.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

/** Numeric, part by part; a missing minor counts as older (`5` < `5-5` < `5-6`, `5.9` < `5.10`). */
function compareVersions(a: string, b: string): number {
  const [aMajor, aMinor = -1] = a.split(/[.-]/).map(Number);
  const [bMajor, bMinor = -1] = b.split(/[.-]/).map(Number);
  return aMajor - bMajor || aMinor - bMinor;
}

function newestMatch(selector: string, ids: readonly string[]): string | undefined {
  if (!selector.includes(VERSION_SLOT)) return ids.find((id) => id === selector);

  const literal = (part: string) => part.split(PREVIEW_SLOT).map(escapeRegExp).join("(?:-preview)?");
  const pattern = new RegExp(`^${selector.split(VERSION_SLOT).map(literal).join(VERSION_PATTERN)}$`);
  let best: { id: string; version: string } | undefined;
  for (const id of ids) {
    const version = pattern.exec(id)?.[1];
    if (version === undefined) continue;
    if (best !== undefined) {
      const order = compareVersions(version, best.version);
      // Equal versions differ only by `-preview`: the shorter id is the release.
      if (order < 0 || (order === 0 && id.length >= best.id.length)) continue;
    }
    best = { id, version };
  }
  return best?.id;
}

/** The newest id matching the first selector that matches anything; `undefined` when none do. */
export function pickModel(selectors: readonly string[], ids: readonly string[]): string | undefined {
  for (const selector of selectors) {
    const match = newestMatch(selector, ids);
    if (match !== undefined) return match;
  }
  return undefined;
}
