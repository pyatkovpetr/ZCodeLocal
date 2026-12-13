import { z } from "zod";

export const DexterRuntimeCommandSchema = z.discriminatedUnion("action", [
  z.object({ action: z.literal("install") }).strict(),
  z.object({ action: z.literal("repair") }).strict(),
  z.object({ action: z.literal("start") }).strict(),
  z.object({ action: z.literal("stop") }).strict(),
  z.object({ action: z.literal("test") }).strict(),
  z.object({ action: z.literal("cancel") }).strict(),
  z.object({ action: z.literal("set-autostart"), enabled: z.boolean() }).strict(),
]);
export type DexterRuntimeCommand = z.infer<typeof DexterRuntimeCommandSchema>;

export const DexterRuntimeCheckSchema = z
  .object({
    id: z.string(),
    status: z.enum(["pending", "running", "passed", "failed", "skipped"]),
    message: z.string(),
    latencyMs: z.number().nonnegative().optional(),
  })
  .strict();
export const DexterRuntimeStateSchema = z
  .object({
    revision: z.number().int().nonnegative(),
    operationId: z.string().nullable(),
    supported: z.boolean(),
    installed: z.boolean(),
    status: z.enum([
      "unsupported",
      "not-installed",
      "stopped",
      "installing",
      "starting",
      "ready",
      "stopping",
      "testing",
      "error",
    ]),
    stage: z.string(),
    message: z.string(),
    error: z.string().nullable(),
    autostart: z.boolean(),
    root: z.string(),
    path: z.string().nullable(),
    checks: z.array(DexterRuntimeCheckSchema),
  })
  .strict();
export type DexterRuntimeState = z.infer<typeof DexterRuntimeStateSchema>;
export type DexterRuntimeCheck = z.infer<typeof DexterRuntimeCheckSchema>;

/** Main owns revisions and accepted operations; commands resolve when their operation finishes. */
export interface DexterRuntimePlatform {
  getDexterRuntimeState(): Promise<DexterRuntimeState>;
  executeDexterRuntimeCommand(command: DexterRuntimeCommand): Promise<void>;
  onDexterRuntimeState(callback: (state: DexterRuntimeState) => void): () => void;
}
