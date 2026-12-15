import { mkdtemp, readFile, rm, writeFile } from "node:fs/promises";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { setTimeout as delay } from "node:timers/promises";
import { createSessionId, createTraceId, ModelTransportKind } from "@zcode/contracts";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createMockMcpPort, mcpStatus, tool } from "./mcp-runtime-fixture.js";
import { createTestAgentRuntime } from "./test-agent-runtime.js";
import { createTestSessionEventStore } from "./test-event-store.js";
import { createTestModelFactory } from "./test-runtime-model.js";

let root: string;
let file: string;
beforeEach(async () => {
  root = await mkdtemp(join(tmpdir(), "dexter-test-"));
  file = join(root, ".zcode", "cli", "computer-use", "dexter", "telemetry", "cli.jsonl");
  vi.stubEnv("ZCODE_DATA_BASE_DIR", root);
  vi.stubEnv("ZCODE_DEXTER_TELEMETRY", "1");
});
afterEach(async () => {
  vi.unstubAllEnvs();
  await rm(root, { recursive: true, force: true });
});

async function run(server = "zcode-dexter", fail = false) {
  const sessionId = createSessionId(`private-${server}`);
  let step = 0;
  const runtime = createTestAgentRuntime(
    sessionId,
    {
      mode: "yolo",
      titleGeneration: { enabled: false },
      mcp: { enabled: true, servers: { [server]: { type: "stdio", command: "node" } } },
    },
    {
      eventStore: createTestSessionEventStore(),
      mcpPort: createMockMcpPort({
        connectConfiguredServers: async () => ({
          statuses: { [server]: mcpStatus("connected", { toolCount: 1 }) },
          tools: [tool(server, "act")],
        }),
        callTool: async (_, options) => {
          await delay(8);
          options?.onRetry?.();
          if (fail) throw new Error("private error");
          return { content: [{ type: "text", text: "private result" }] };
        },
      }),
      modelFactory: createTestModelFactory({
        async generateText(_, { invocationContext, model }) {
          step++;
          const sink = invocationContext!.statusSink!;
          for (let attempt = 1; attempt <= (step === 1 ? 2 : 1); attempt++) {
            const base = {
              attempt,
              maxAttempts: 2,
              requestId: `private-${step}-${attempt}`,
              providerId: model.providerId,
              modelId: model.modelId,
              transport: ModelTransportKind.Sse,
              timestamp: new Date().toISOString(),
              traceId: createTraceId("private"),
            };
            await sink.publish({ ...base, type: "model_request_admitted", queuedMs: 2 });
            await sink.publish({ ...base, type: "model_request_started" });
            if (step === 1 && attempt === 1) {
              await sink.publish({
                ...base,
                type: "model_request_failed",
                durationMs: 5,
                retryable: true,
                reason: "network_error",
                message: "private",
              });
            } else await sink.publish({ ...base, type: "model_request_completed", durationMs: 7 });
          }
          const usage = { inputTokens: 1, outputTokens: 1, totalTokens: 2 };
          return step === 1
            ? {
                finishReason: "tool-calls",
                text: "",
                usage,
                toolCalls: [{ id: "private", name: `mcp__${server}__act`, input: {} }],
              }
            : { finishReason: "stop", text: "done", usage };
        },
      }),
    },
  );
  await runtime.startMcpStartup({ sessionId, traceId: createTraceId("private") });
  expect((await runtime.executeTurn("private prompt")).response).toBe("done");
}

it("isolates concurrent turns, times failed and successful attempts, and only writes numbers", async () => {
  const start = Date.now();
  await Promise.all([run(), run("zcode-dexter-other")]);
  const row = JSON.parse(await readFile(file, "utf8"));
  expect(row).toEqual({
    started_at_ms: expect.any(Number),
    ts_ms: expect.any(Number),
    llm_inference_ms: 13,
    mcp_roundtrip_ms: expect.any(Number),
    mcp_call_count: 1,
    retry_count: 2,
    scenario_duration_ms: expect.any(Number),
  });
  expect(row.started_at_ms).toBeGreaterThanOrEqual(start);
  expect(row.ts_ms).toBeLessThanOrEqual(Date.now());
  expect(row.mcp_roundtrip_ms).toBeGreaterThanOrEqual(5);
  expect(row.scenario_duration_ms).toBeGreaterThanOrEqual(row.mcp_roundtrip_ms);
});

it("bounds the file and records rejected MCP calls", async () => {
  await run();
  await writeFile(file, "x".repeat(1024 * 1024));
  await run("zcode-dexter", true);
  expect(JSON.parse(await readFile(file, "utf8"))).toMatchObject({
    mcp_call_count: 1,
    retry_count: 2,
  });
});

it("respects opt-out and never fails a turn on storage errors", async () => {
  vi.stubEnv("ZCODE_DEXTER_TELEMETRY", "0");
  await run();
  await expect(readFile(file)).rejects.toMatchObject({ code: "ENOENT" });
  vi.stubEnv("ZCODE_DEXTER_TELEMETRY", "1");
  await writeFile(join(root, ".zcode"), "blocked");
  await run();
});
