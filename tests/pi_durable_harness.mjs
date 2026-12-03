/**
 * Shared fixture for the durable engine drivers: a Pi context stub whose model registry serves
 * pi-ai's faux provider, and a scripted model that reacts to each conversation's prompt.
 *
 * Prompts: `say:<text>` answers; `bash:<command>` and `<tool>:<json>` call one tool and then
 * report its result; `both:[[tool,args],...]` calls them in one round and reports every result as
 * JSON; `boom` returns a provider error.
 */
import { readdirSync, readFileSync, writeFileSync } from "node:fs";
import { join } from "node:path";
import { pathToFileURL } from "node:url";

/** `behaviour.hang` makes every model request wait until aborted. */
export async function fixture(config, overrides = {}, behaviour = {}) {
  const load = (path) => import(pathToFileURL(path).href);
  const faux = await load(join(config.repo, "node_modules/@earendil-works/pi-ai/dist/providers/faux.js"));
  const provider = faux.fauxProvider({ models: [{ id: "faux-1" }, { id: "faux-2" }] });
  const seenKeys = new Set();
  const requests = [];
  // Auth is per model, as with a models.json entry that sets its own headers or base URL.
  const keyFor = (model) => `${config.credential}:${model.id}`;

  const textOf = (content) =>
    typeof content === "string" ? content : (content ?? []).map((block) => block.text ?? "").join("");

  const respond = (context, options, _state, requested) => {
    seenKeys.add(options?.apiKey);
    const system = context.messages.filter((message) => message.role === "system");
    requests.push({
      model: requested.id,
      matches: options?.apiKey === keyFor(requested),
      system: system.map((message) => [textOf(message.content), ...Object.values(message.sections ?? {})].join("\n")).join("\n"),
      tools: system.flatMap((message) => (message.toolsAdded ?? []).map((tool) => tool.name)),
    });
    const prompt = textOf(context.messages.find((message) => message.role === "user")?.content);
    const last = context.messages.at(-1);
    if (prompt === "boom" || prompt === "boom:huge") {
      const errorMessage = prompt === "boom" ? "faux exploded" : `faux exploded ${"x".repeat(200_000)}`;
      return faux.fauxAssistantMessage("", { stopReason: "error", errorMessage });
    }
    if (prompt.startsWith("say:")) return faux.fauxAssistantMessage(prompt.slice(4));
    if (prompt.startsWith("both:")) {
      const results = context.messages.filter((message) => message.role === "toolResult");
      if (results.length === 0) {
        const calls = JSON.parse(prompt.slice(5)).map(([name, args]) => faux.fauxToolCall(name, args));
        return faux.fauxAssistantMessage(calls, { stopReason: "toolUse" });
      }
      return faux.fauxAssistantMessage(JSON.stringify(
        results.map((result) => ({ name: result.toolName, isError: result.isError, text: textOf(result.content) })),
      ));
    }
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
  const hang = (_context, options) =>
    new Promise((_resolve, reject) => options?.signal?.addEventListener("abort", () => reject(new Error("aborted"))));
  provider.setResponses(Array.from({ length: 200 }, () => (behaviour.hang ? hang : respond)));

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
      find: (providerId, modelId) => (providerId === model.provider ? provider.getModel(modelId) : undefined),
      getProvider: (providerId) => (providerId === model.provider ? provider.provider : undefined),
      getApiKeyAndHeaders: async (requested) => ({ ok: true, apiKey: keyFor(requested) }),
      streamSimple: (requested, context, options) =>
        provider.provider.streamSimple(requested, context, { ...options, apiKey: keyFor(requested) }),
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

  return { engine, ctx, input, call, notices, seenKeys, requests, model };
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
