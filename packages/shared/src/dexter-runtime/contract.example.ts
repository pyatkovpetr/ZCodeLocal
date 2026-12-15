import type { DexterRuntimePlatform } from "./contract.js";

export async function exampleDexterRuntimeContract(platform: DexterRuntimePlatform): Promise<void> {
  let revision = -1;
  const unsubscribe = platform.onDexterRuntimeState((state) => {
    if (state.revision <= revision) return;
    revision = state.revision;
    // 下载只作为主进程投影消费；未知总量不能被当成 0% 或完成。
    if (state.download?.totalBytes && state.download.mode !== "wait") {
      const percent = (state.download.downloadedBytes / state.download.totalBytes) * 100;
      void percent;
    }
    if (state.errorCode === "exhausted") {
      // 下一次显式 repair 可复用已校验缓存或续传部分文件，不自动重复安装。
    }
  });
  try {
    const state = await platform.getDexterRuntimeState();
    if (state.supported && state.installed)
      await platform.executeDexterRuntimeCommand({ action: "start" });
  } finally {
    unsubscribe();
  }
}
