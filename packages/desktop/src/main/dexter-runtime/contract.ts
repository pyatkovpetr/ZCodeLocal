import type { Abortable } from "node:events";

/** Native registration writes through computer_use.py; never changes MCP enabled state. */
export type RegisterDexterMcp = (
  python: string,
  executable: string,
  signal: NonNullable<Abortable["signal"]>,
) => Promise<void>;

/** Register once after Electron is ready; root/process/state ownership lasts until app exit. */
export interface DesktopDexterRuntimeContract {
  registerDexterRuntime(
    registerMcp: RegisterDexterMcp,
    tools: string,
    rendererEntryUrl: string,
  ): void;
}
