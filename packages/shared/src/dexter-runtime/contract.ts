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

const ArtifactSchema = z
  .string()
  .regex(/^[A-Za-z0-9][A-Za-z0-9._-]{0,127}$/)
  .refine((value) => !value.includes(".."));
const ByteCountSchema = z.number().int().min(0).max(Number.MAX_SAFE_INTEGER);
export const DexterRuntimeErrorCodeSchema = z.enum([
  "network",
  "timeout",
  "http",
  "checksum",
  "disk",
  "cancelled",
  "exhausted",
]);
export const DexterRuntimeDownloadSchema = z
  .object({
    artifact: ArtifactSchema,
    downloadedBytes: ByteCountSchema,
    totalBytes: ByteCountSchema.nullable(),
    attempt: z.number().int().min(1).max(6),
    maxAttempts: z.literal(6),
    retryAfterMs: z.number().int().min(0).max(300_000),
    mode: z.enum(["download", "resume", "reuse", "wait"]),
  })
  .strict()
  .refine((value) => value.totalBytes === null || value.downloadedBytes <= value.totalBytes);
export type DexterRuntimeDownload = z.infer<typeof DexterRuntimeDownloadSchema>;
export type DexterRuntimeErrorCode = z.infer<typeof DexterRuntimeErrorCodeSchema>;
// 只解析受信字段；第三方 message/checks 不在失败元数据中回传，避免 URL/凭据泄露。
export const DexterRuntimeFailureSchema = z.object({
  type: z.literal("result"),
  version: z.literal(1),
  ok: z.literal(false),
  errorCode: DexterRuntimeErrorCodeSchema,
  httpStatus: z.number().int().min(100).max(599).optional(),
  artifact: ArtifactSchema.optional(),
});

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
    download: DexterRuntimeDownloadSchema.nullable().default(null),
    errorCode: DexterRuntimeErrorCodeSchema.nullable().default(null),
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
