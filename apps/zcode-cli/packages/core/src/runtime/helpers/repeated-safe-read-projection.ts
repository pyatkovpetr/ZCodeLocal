import type { ModelMessageContent } from "@zcode/contracts";
import {
  isRuntimeAttachmentEntry,
  type RuntimeMessageEntry,
} from "../../agent/message-history.js";
import { READ_FILE_UNCHANGED_STUB } from "../../tool/handlers/read-text.js";

/**
 * 请求投影内折叠连续重复的安全只读工具结果；不改 canonical history。
 * 规则见 docs/design/v2/model/repeated-safe-read-projection.md。
 */
export const SAFE_READ_ONLY_TOOL_NAMES: ReadonlySet<string> = new Set(["Read", "Glob", "Grep"]);

interface SafeReadPair {
  callId: string;
  /** 段签名：name + 稳定入参 + 稳定结果正文。 */
  signature: string;
}

export interface RepeatedSafeReadProjection<T extends RuntimeMessageEntry> {
  entries: T[];
  removedToolCallIds: string[];
}

/** 只折叠请求投影副本；输入数组与条目本身绝不修改。 */
export function projectRepeatedSafeReadResults<T extends RuntimeMessageEntry>(
  entries: readonly T[],
  safeReadOnlyToolNames: ReadonlySet<string>,
): RepeatedSafeReadProjection<T> {
  const pairs = new Map<number, SafeReadPair>();
  for (let index = 0; index + 1 < entries.length; index += 1) {
    const pair = pairAt(entries, index, safeReadOnlyToolNames);
    if (pair) pairs.set(index, pair);
  }
  const removedIndexes = new Set<number>();
  const removedToolCallIds: string[] = [];
  for (const [index, pair] of pairs) {
    if (removedIndexes.has(index)) continue;
    // 只有紧邻的成对轮才是一段；任何其它条目都会切断，避免跨 user turn 合并。
    let segmentEnd = index;
    for (let next = index + 2; next + 1 < entries.length; next += 2) {
      const following = pairs.get(next);
      if (!following || following.signature !== pair.signature) break;
      segmentEnd = next;
    }
    if (segmentEnd <= index) continue;
    for (let drop = index; drop < segmentEnd; drop += 2) {
      removedIndexes.add(drop);
      removedIndexes.add(drop + 1);
      removedToolCallIds.push(pairs.get(drop)!.callId);
    }
  }
  return {
    entries: removedIndexes.size
      ? entries.filter((_, position) => !removedIndexes.has(position))
      : [...entries],
    removedToolCallIds,
  };
}

function pairAt<T extends RuntimeMessageEntry>(
  entries: readonly T[],
  index: number,
  safeReadOnlyToolNames: ReadonlySet<string>,
): SafeReadPair | undefined {
  const assistant = entries[index];
  const result = entries[index + 1];
  if (!assistant || !result) return undefined;
  if (isRuntimeAttachmentEntry(assistant) || isRuntimeAttachmentEntry(result)) return undefined;
  const assistantMessage = assistant.message;
  const resultMessage = result.message;
  if (assistantMessage.role !== "assistant" || resultMessage.role !== "tool") return undefined;
  if (!isBlankContent(assistantMessage.content)) return undefined;
  const calls = assistantMessage.toolCalls ?? [];
  if (calls.length !== 1) return undefined;
  const call = calls[0]!;
  if (call.modelCallWrapper !== undefined) return undefined;
  if (!SAFE_READ_ONLY_TOOL_NAMES.has(call.name) || !safeReadOnlyToolNames.has(call.name)) {
    return undefined;
  }
  if (resultMessage.toolCallId !== call.id || resultMessage.toolName !== call.name) return undefined;
  if (resultMessage.isError === true || resultMessage.modelCallWrapper !== undefined) return undefined;
  const content = resultMessage.content;
  // 保留唯一正文副本；file_unchanged 占位引用更早结果，折叠后引用会失效。
  if (isBlankContent(content) || isUnchangedStub(content)) return undefined;
  return {
    callId: call.id,
    signature: `${call.name}\u0000${stableJson(call.input)}\u0000${stableJson(content)}`,
  };
}

function isBlankContent(content: ModelMessageContent): boolean {
  return typeof content === "string" ? content.trim().length === 0 : content.length === 0;
}

function isUnchangedStub(content: ModelMessageContent): boolean {
  return stableJson(content) === stableJson(READ_FILE_UNCHANGED_STUB);
}

/** 与 model-anomaly 的重复签名同口径：对象键排序、数组保序。 */
function stableJson(value: unknown): string {
  if (Array.isArray(value)) return `[${value.map((item) => stableJson(item)).join(",")}]`;
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${stableJson(record[key])}`)
      .join(",")}}`;
  }
  return JSON.stringify(value) ?? "undefined";
}
