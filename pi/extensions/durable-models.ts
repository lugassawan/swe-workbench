/**
 * A pi-ai `Models` holding only the providers a dispatch resolved to.
 *
 * Every request is handed to Pi's model registry, which authenticates it for the exact model
 * being called. This adapter never holds a key, so none can reach what the engine stores.
 */
import type { Api, Model, MutableModels, Provider } from "@earendil-works/pi-ai";
import type { ExtensionContext } from "@earendil-works/pi-coding-agent";
import type { DurableSdk } from "./durable-sdk.ts";

type Registry = ExtensionContext["modelRegistry"];

export interface ModelBridge {
  readonly models: MutableModels;
  register(providerId: string, modelId: string): void;
}

export function createModelBridge(sdk: DurableSdk, registry: () => Registry): ModelBridge {
  const models = sdk.ai.createModels();
  const known = new Map<string, Map<string, Model<Api>>>();

  const bridged = (providerId: string, entries: Map<string, Model<Api>>): Provider => ({
    id: providerId,
    name: providerId,
    // "Configured, with nothing to add": the real credentials are resolved per request below.
    // Resolving them here would not know which model is being called.
    auth: { apiKey: { name: `${providerId} (authenticated by Pi)`, resolve: async () => ({ auth: {}, source: "Pi" }) } },
    getModels: () => [...entries.values()],
    stream: (model, transcript, options) => registry().stream(model as never, transcript, options as never),
    streamSimple: (model, transcript, options) => registry().streamSimple(model as never, transcript, options),
  });

  return {
    models,
    register(providerId, modelId) {
      const model = registry().find(providerId, modelId) as Model<Api> | undefined;
      if (!model) throw new Error(`task: model ${providerId}/${modelId} is not available to this Pi session`);
      let entries = known.get(providerId);
      if (!entries) {
        entries = new Map();
        models.setProvider(bridged(providerId, entries));
        known.set(providerId, entries);
      }
      entries.set(modelId, model);
    },
  };
}
