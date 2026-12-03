/**
 * A pi-ai `Models` holding only the providers a dispatch resolved to.
 *
 * Credentials are asked from Pi's model registry at request time and handed straight to the
 * request, so no key is ever part of anything the durable engine stores.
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

  const upstream = (providerId: string): Provider => {
    const provider = registry().getProvider(providerId);
    if (!provider) throw new Error(`task: provider ${providerId} is not available to this Pi session`);
    return provider as unknown as Provider;
  };

  const bridged = (providerId: string, entries: Map<string, Model<Api>>): Provider => ({
    id: providerId,
    name: upstream(providerId).name,
    auth: {
      apiKey: {
        name: `${providerId} (resolved by Pi)`,
        async resolve() {
          const model = [...entries.values()].at(-1);
          if (!model) return undefined;
          const resolved = await registry().getApiKeyAndHeaders(model as never);
          if (!resolved.ok) throw new Error(resolved.error);
          const { apiKey, headers, baseUrl, env } = resolved;
          return { auth: { apiKey, headers, baseUrl }, env, source: "Pi" };
        },
      },
    },
    getModels: () => [...entries.values()],
    stream: (model, transcript, options) => upstream(providerId).stream(model, transcript, options),
    streamSimple: (model, transcript, options) => upstream(providerId).streamSimple(model, transcript, options),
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
