import type { DesktopDexterRuntimeContract, RegisterDexterMcp } from "./contract.js";

export function exampleDesktopDexterRuntime(
  contract: DesktopDexterRuntimeContract,
  registerMcp: RegisterDexterMcp,
  trustedToolsDirectory: string,
  rendererEntryUrl: string,
): void {
  contract.registerDexterRuntime(registerMcp, trustedToolsDirectory, rendererEntryUrl);
}
