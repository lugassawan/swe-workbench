/**
 * Lazy loader for the packages the durable engine needs.
 *
 * pi-durable is an optional peer and experimental, so nothing here is imported until the engine
 * is actually used: the specifiers are held in variables and resolved with a dynamic import. The
 * version must match exactly, because the API changes between releases without notice.
 */
import { createRequire } from "node:module";

export const PI_DURABLE_VERSION = "1.11.0";

const DURABLE = "@earendil-works/pi-durable";

export interface DurableSdk {
  readonly durable: typeof import("@earendil-works/pi-durable");
  readonly jsonl: typeof import("@earendil-works/pi-durable/storage/jsonl/node");
  readonly tools: typeof import("@earendil-works/pi-durable/tools");
  readonly env: typeof import("@earendil-works/pi-durable/env/node");
  readonly ai: typeof import("@earendil-works/pi-ai");
  readonly context: typeof import("@earendil-works/chord/context");
  readonly host: typeof import("@earendil-works/pi-coding-agent");
}

export type Importer = (specifier: string) => Promise<unknown>;

function installedVersion(): string | undefined {
  try {
    const manifest = createRequire(import.meta.url)(`${DURABLE}/package.json`) as { version?: string };
    return manifest.version;
  } catch {
    return undefined;
  }
}

function unavailable(detail: string): Error {
  return new Error(
    `SWE_WORKBENCH_PI_DURABLE=1 needs ${DURABLE}@${PI_DURABLE_VERSION}, but ${detail}. ` +
      `Install that exact version above this package (npm install --prefix ~/.pi/agent ${DURABLE}@${PI_DURABLE_VERSION}), ` +
      "or unset the flag to use the default dispatcher.",
  );
}

export async function loadDurableSdk(
  importer: Importer = (specifier) => import(specifier),
  readVersion: () => string | undefined = installedVersion,
): Promise<DurableSdk> {
  const version = readVersion();
  if (version !== undefined && version !== PI_DURABLE_VERSION) throw unavailable(`version ${version} is installed`);
  const specifiers = {
    durable: DURABLE,
    jsonl: `${DURABLE}/storage/jsonl/node`,
    tools: `${DURABLE}/tools`,
    env: `${DURABLE}/env/node`,
    ai: "@earendil-works/pi-ai",
    context: "@earendil-works/chord/context",
    host: "@earendil-works/pi-coding-agent",
  };
  const entries = await Promise.all(
    Object.entries(specifiers).map(async ([name, specifier]) => {
      try {
        return [name, await importer(specifier)];
      } catch (error) {
        const reason = error instanceof Error ? error.message.split("\n")[0] : String(error);
        throw unavailable(`${specifier} could not be loaded (${reason})`);
      }
    }),
  );
  return Object.fromEntries(entries) as DurableSdk;
}
