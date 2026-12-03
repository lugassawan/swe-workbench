/**
 * Shared fixture for the durable engine drivers: a Pi context stub whose model registry serves
 * pi-ai's faux provider, and a scripted model that reacts to each conversation's prompt.
 *
 * Prompts: `say:<text>` answers; `bash:<command>` and `<tool>:<json>` call one tool and then
 * report its result; `boom` returns a provider error.
 */
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

export async function fixture(config, overrides = {}) {
  const load = (path) => import(pathToFileURL(path).href);
  const faux = await load(join(config.repo, "node_modules/@earendil-works/pi-ai/dist/providers/faux.js"));
  const provider = faux.fauxProvider();
  const seenKeys = new Set();

  const textOf = (content) =>
    typeof content === "string" ? content : (content ?? []).map((block) => block.text ?? "").join("");

  const respond = (context, options) => {
    seenKeys.add(options?.apiKey);
    const prompt = textOf(context.messages.find((message) => message.role === "user")?.content);
    const last = context.messages.at(-1);
    if (prompt === "boom") return faux.fauxAssistantMessage("", { stopReason: "error", errorMessage: "faux exploded" });
    if (prompt.startsWith("say:")) return faux.fauxAssistantMessage(prompt.slice(4));
    if (last.role === "toolResult") {
      return faux.fauxAssistantMessage(`${last.isError ? "error" : "ok"}: ${textOf(last.content)}`);
    }
    const [first] = prompt.split("\n");
    const colon = first.indexOf(":");
    const name = first.slice(0, colon);
    const rest = first.slice(colon + 1);
    const args = name === "bash" ? { command: rest } : JSON.parse(rest);
    return faux.fauxAssistantMessage([faux.fauxToolCall(name, args)], { stopReason: "toolUse" });
  };
  provider.setResponses(Array.from({ length: 200 }, () => respond));

  const notices = [];
  const model = provider.getModel();
  const sessionFile = config.sessionFile;
  if (sessionFile) writeFileSync(sessionFile, "{}", { flag: "a" });
  const ctx = {
    cwd: config.cwd,
    model,
    thinkingLevel: "off",
    hasUI: true,
    ui: { notify: (message, level) => notices.push({ message, level }) },
    signal: undefined,
    sessionManager: {
      getSessionId: () => config.sessionId ?? "sess-durable-test",
      getSessionFile: () => sessionFile,
    },
    modelRegistry: {
      find: (providerId, modelId) => (providerId === model.provider && modelId === model.id ? model : undefined),
      getProvider: (providerId) => (providerId === model.provider ? provider.provider : undefined),
      getApiKeyAndHeaders: async () => ({ ok: true, apiKey: config.credential }),
      getAvailable: () => [model],
    },
  };

  const { createDurableEngine } = await load(join(config.repo, "pi/extensions/durable-engine.ts"));
  const engine = createDurableEngine({ root: config.repo, env: { PI_CODING_AGENT_DIR: config.agentDir }, ...overrides });

  let calls = 0;
  const input = (prompt, extra = {}) => ({
    prompt,
    systemPrompt: "You are a test child.",
    toolNames: ["read", "bash", "write", "ask_user_question"],
    model: `${model.provider}/${model.id}`,
    thinking: "off",
    cwd: config.cwd,
    signal: undefined,
    ...extra,
  });
  const call = () => ({ toolCallId: `call-${++calls}`, ctx, agent: "reviewer", outputCapChars: 1000 });

  return { engine, ctx, input, call, notices, seenKeys, model };
}

/** Every byte the engine left on disk, as one string. */
export function diskContents(directory) {
  return readdirSync(directory, { recursive: true, withFileTypes: true })
    .filter((entry) => entry.isFile())
    .map((entry) => readFileSync(join(entry.parentPath, entry.name), "utf8"))
    .join("\n");
}

export async function until(predicate, ms = 15000) {
  const deadline = Date.now() + ms;
  while (!(await predicate())) {
    if (Date.now() > deadline) throw new Error("condition not reached in time");
    await new Promise((resolve) => setTimeout(resolve, 25));
  }
}
