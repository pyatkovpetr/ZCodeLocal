import { describe, expect, it } from "vitest";
import type { ModelInputMessage, RuntimeMessageEntry } from "../src/agent/message-history.js";
import { buildProviderRequestMessages } from "../src/runtime/helpers/provider-request-messages.js";
import {
  projectRepeatedSafeReadResults,
  SAFE_READ_ONLY_TOOL_NAMES,
} from "../src/runtime/helpers/repeated-safe-read-projection.js";
import { READ_FILE_UNCHANGED_STUB } from "../src/tool/handlers/read-text.js";

const SAFE_NAMES = new Set(SAFE_READ_ONLY_TOOL_NAMES);

function assistantCall(
  callId: string,
  name: string,
  input: unknown,
  content = "",
  extraCalls: Array<{ id: string; name: string; input: unknown }> = [],
): RuntimeMessageEntry {
  return {
    message: {
      role: "assistant",
      content,
      toolCalls: [{ id: callId, name, input }, ...extraCalls],
    },
  };
}

function toolResult(
  callId: string,
  name: string,
  content: string,
  options: { isError?: boolean; modelCallWrapper?: unknown } = {},
): RuntimeMessageEntry {
  return {
    message: {
      role: "tool",
      content,
      toolCallId: callId,
      toolName: name,
      isError: options.isError ?? false,
      ...(options.modelCallWrapper ? { modelCallWrapper: options.modelCallWrapper } : {}),
    },
  };
}

function userInput(text: string): RuntimeMessageEntry {
  return { message: { role: "user", content: text }, metadata: { source: "real_user" } };
}

function readPair(callId: string, file = "notes.txt", content = "one\ntwo\n"): RuntimeMessageEntry[] {
  return [
    assistantCall(callId, "Read", { file_path: file }),
    toolResult(callId, "Read", content),
  ];
}

function project(entries: RuntimeMessageEntry[], names: ReadonlySet<string> = SAFE_NAMES) {
  return projectRepeatedSafeReadResults(entries, names);
}

describe("projectRepeatedSafeReadResults", () => {
  it("keeps only the last pair of a consecutive duplicate segment", () => {
    const entries = [
      userInput("read it"),
      ...readPair("a1"),
      ...readPair("a2"),
      ...readPair("a3"),
    ];
    const snapshot = structuredClone(entries);

    const result = project(entries);

    expect(result.removedToolCallIds).toEqual(["a1", "a2"]);
    expect(result.entries).toEqual([userInput("read it"), ...readPair("a3")]);
    // 请求投影绝不修改 canonical history。
    expect(entries).toEqual(snapshot);
  });

  it("keeps a single pair and matches differing input or result", () => {
    const single = project(readPair("a1"));
    expect(single.removedToolCallIds).toEqual([]);
    expect(single.entries).toHaveLength(2);

    const differentInput = project([
      ...readPair("a1", "notes.txt"),
      ...readPair("a2", "other.txt"),
    ]);
    expect(differentInput.removedToolCallIds).toEqual([]);

    const differentResult = project([
      ...readPair("a1", "notes.txt", "one\n"),
      ...readPair("a2", "notes.txt", "one\ntwo\n"),
    ]);
    expect(differentResult.removedToolCallIds).toEqual([]);
  });

  it("matches input maps independent of key order", () => {
    const entries: RuntimeMessageEntry[] = [
      assistantCall("a1", "Grep", { pattern: "x", path: "." }),
      toolResult("a1", "Grep", "match"),
      assistantCall("a2", "Grep", { path: ".", pattern: "x" }),
      toolResult("a2", "Grep", "match"),
    ];
    expect(project(entries).removedToolCallIds).toEqual(["a1"]);
  });

  it("does not fold errors, unchanged stubs or blank results", () => {
    for (const [label, result] of [
      ["error", toolResult("a2", "Read", "boom", { isError: true })],
      ["unchanged", toolResult("a2", "Read", READ_FILE_UNCHANGED_STUB)],
      ["blank", toolResult("a2", "Read", "   ")],
    ] as const) {
      const entries = [...readPair("a1", "notes.txt", "boom"), assistantCall("a2", "Read", { file_path: "notes.txt" }), result];
      // 错误对与成功对正文不同也不会折叠；这里再验证各自形态都不丢唯一正文。
      const projected = project(entries);
      expect(projected.entries, label).toHaveLength(4);
    }

    // 连续 file_unchanged 占位同样保留：每个占位都引用更早结果。
    const stubs = [...readPair("a1"), ...readPair("a2")].map((entry) => structuredClone(entry));
    stubs[1]!.message.content = READ_FILE_UNCHANGED_STUB;
    stubs[3]!.message.content = READ_FILE_UNCHANGED_STUB;
    expect(project(stubs).entries).toHaveLength(4);
  });

  it("keeps assistant turns with visible text, multiple calls or provider wrapper", () => {
    const withText = [
      assistantCall("a1", "Read", { file_path: "a" }, "looking"),
      toolResult("a1", "Read", "body"),
      assistantCall("a2", "Read", { file_path: "a" }),
      toolResult("a2", "Read", "body"),
    ];
    expect(project(withText).removedToolCallIds).toEqual([]);

    const parallel = [
      assistantCall("a1", "Read", { file_path: "a" }, "", [
        { id: "a1b", name: "Glob", input: { pattern: "*" } },
      ]),
      toolResult("a1", "Read", "body"),
      assistantCall("a2", "Read", { file_path: "a" }, "", [
        { id: "a2b", name: "Glob", input: { pattern: "*" } },
      ]),
      toolResult("a2", "Read", "body"),
    ];
    expect(project(parallel).removedToolCallIds).toEqual([]);

    const providerCalls = [
      assistantCall("a1", "Read", { file_path: "a" }),
      toolResult("a1", "Read", "body", { modelCallWrapper: "webReader" }),
      assistantCall("a2", "Read", { file_path: "a" }),
      toolResult("a2", "Read", "body", { modelCallWrapper: "webReader" }),
    ];
    expect(project(providerCalls).removedToolCallIds).toEqual([]);
  });

  it("does not cross user turns or other intervening entries", () => {
    const acrossUser = [...readPair("a1"), userInput("now again"), ...readPair("a2")];
    expect(project(acrossUser).removedToolCallIds).toEqual([]);

    const acrossReminder: RuntimeMessageEntry[] = [
      ...readPair("a1"),
      { message: { role: "user", content: "note" }, metadata: { source: "todo_reminder" } },
      ...readPair("a2"),
    ];
    expect(project(acrossReminder).removedToolCallIds).toEqual([]);
  });

  it("only folds registry-approved built-in reads", () => {
    for (const name of ["Bash", "mcp__srv__Read", "Read"]) {
      const entries = [
        assistantCall("a1", name, { file_path: "a" }),
        toolResult("a1", name, "body"),
        assistantCall("a2", name, { file_path: "a" }),
        toolResult("a2", name, "body"),
      ];
      // 名单之外的工具不动；Read 也要 registry 给出同一内置 entry 才折叠。
      const expected = name === "Read" ? ["a1"] : [];
      expect(project(entries).removedToolCallIds, name).toEqual(expected);
    }

    const namesWithoutRegistryIdentity = new Set<string>();
    expect(project(readPair("a1").concat(readPair("a2")), namesWithoutRegistryIdentity).entries).toHaveLength(4);
    // 固定名单之外的名称即使传入也不折叠（防调用方放行任意工具）。
    const leaked = new Set(["Bash"]);
    expect(project(readPair("a1").concat(readPair("a2")), leaked).entries).toHaveLength(4);
  });

  it("folds Glob and Grep with exact stable arguments", () => {
    for (const name of ["Glob", "Grep"] as const) {
      const entries = [
        assistantCall("a1", name, { pattern: "*.ts", path: "src" }),
        toolResult("a1", name, "hits"),
        assistantCall("a2", name, { path: "src", pattern: "*.ts" }),
        toolResult("a2", name, "hits"),
      ];
      expect(project(entries).removedToolCallIds, name).toEqual(["a1"]);
    }
  });
});

describe("buildProviderRequestMessages with AntiLoop projection", () => {
  it("drops duplicate pairs only in the request and keeps provenance aligned", () => {
    const entries = [userInput("read it"), ...readPair("a1"), ...readPair("a2"), ...readPair("a3")];
    const plain = buildProviderRequestMessages({ entries });
    const projected = buildProviderRequestMessages({
      entries,
      safeReadOnlyToolNames: SAFE_NAMES,
    });

    expect(plain.messages).toHaveLength(1 + 3 * 2);
    expect(projected.messages).toHaveLength(1 + 2);
    expect(projected.sourceEntries).toHaveLength(projected.messages.length);
    expect(projected.originEntries).toHaveLength(projected.messages.length);
    expect(collectDanglingToolCallIds(projected.messages)).toEqual([]);
    expect(collectDanglingToolCallIds(plain.messages)).toEqual([]);
  });
});

function collectDanglingToolCallIds(messages: readonly ModelInputMessage[]): string[] {
  const issued = new Set<string>();
  const dangling: string[] = [];
  for (const message of messages) {
    for (const call of message.toolCalls ?? []) issued.add(call.id);
    if (message.role === "tool" && message.toolCallId && !issued.has(message.toolCallId)) {
      dangling.push(message.toolCallId);
    }
  }
  return dangling;
}
