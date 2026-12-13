import type { DexterRuntimePlatform } from "./contract.js";

export async function exampleDexterRuntimeContract(platform: DexterRuntimePlatform): Promise<void> {
  let revision = -1;
  const unsubscribe = platform.onDexterRuntimeState((state) => {
    if (state.revision > revision) revision = state.revision;
  });
  try {
    const state = await platform.getDexterRuntimeState();
    if (state.supported && state.installed)
      await platform.executeDexterRuntimeCommand({ action: "start" });
  } finally {
    unsubscribe();
  }
}
