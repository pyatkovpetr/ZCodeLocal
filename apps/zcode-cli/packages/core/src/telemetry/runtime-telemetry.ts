import { AsyncLocalStorage } from "node:async_hooks";
import { constants } from "node:fs";
import { mkdir, open } from "node:fs/promises";
import { homedir } from "node:os";
import { join } from "node:path";
import type {
  AgentExecutionTelemetryPort,
  AgentStepSpanWriter,
  AgentTelemetryActorKind,
  AgentTelemetryCausation,
  AgentTelemetryLaunchSurface,
  AgentTurnSpanWriter,
  CommandExecutionSpanWriter,
  CompactionTraceStart,
  ContextCompactionSpanWriter,
  DetachedOperationSpanWriter,
  DetachedOperationTraceStart,
  MessageId,
  ModelAttemptSpanWriter,
  ModelCallSpanWriter,
  ModelNetworkStatusEvent,
  SessionId,
  SessionTaskType,
  SyntheticUserMessageSource,
  ToolExecutionSpanWriter,
  TraceContext,
} from "@zcode/contracts";

interface RuntimeTelemetryFacadeOptions {
  agentName?: string;
  causation?: AgentTelemetryCausation;
  causationMode?: "child" | "linked_root";
  launchSurface?: AgentTelemetryLaunchSurface;
  parentSessionId?: SessionId;
  port?: AgentExecutionTelemetryPort;
  sessionId: SessionId;
  taskType?: SessionTaskType;
}

export class RuntimeTelemetryFacade {
  readonly port: AgentExecutionTelemetryPort;
  readonly actorKind: AgentTelemetryActorKind;
  private readonly agentName?: string;
  private readonly causation?: AgentTelemetryCausation;
  private readonly causationMode?: "child" | "linked_root";
  private readonly launchSurface: AgentTelemetryLaunchSurface;
  private readonly parentSessionId?: string;
  private readonly parentTurnId?: string;
  private readonly sessionId: SessionId;

  constructor(options: RuntimeTelemetryFacadeOptions) {
    this.port = options.port ?? NOOP_AGENT_EXECUTION_TELEMETRY;
    this.actorKind = actorKindFromTaskType(options.taskType);
    this.agentName = options.agentName;
    this.causation = options.causation;
    this.causationMode = options.causationMode;
    this.launchSurface = options.launchSurface ?? "standalone_cli";
    this.parentSessionId = options.parentSessionId ?? options.causation?.sessionId;
    this.parentTurnId = options.causation?.turnId;
    this.sessionId = options.sessionId;
  }

  captureCausation(): AgentTelemetryCausation | undefined {
    return this.port.captureCausation();
  }

  turn(input: {
    inputSource?: SyntheticUserMessageSource;
    traceContext: TraceContext;
    turnNumber: number;
  }): AgentTurnSpanWriter {
    return this.port.startTurn({
      causation: this.causation,
      causationMode: this.causationMode,
      context: this.executionContext(input.traceContext),
      inputSource: normalizeInputSource(input.inputSource),
      turnNumber: input.turnNumber,
    });
  }

  step(input: { stepId: MessageId; stepIndex: number }): AgentStepSpanWriter {
    return this.port.startStep({
      stepId: input.stepId,
      stepIndex: input.stepIndex,
    });
  }

  compaction(
    input: CompactionTraceStart & { traceContext?: TraceContext },
  ): ContextCompactionSpanWriter {
    return this.port.startCompaction(input);
  }

  detached(
    input: Omit<DetachedOperationTraceStart, "causation" | "context"> & {
      causation?: AgentTelemetryCausation;
      traceContext: TraceContext;
    },
  ): DetachedOperationSpanWriter {
    return this.port.startDetachedOperation({
      ...input,
      causation: input.causation ?? this.captureCausation(),
      context: this.executionContext(input.traceContext),
    });
  }

  private executionContext(traceContext: TraceContext) {
    return {
      actorKind: this.actorKind,
      agentName: this.agentName,
      launchSurface: this.launchSurface,
      parentSessionId: this.parentSessionId,
      parentTurnId: this.parentTurnId,
      queryId: traceContext.queryId,
      sessionId: traceContext.sessionId ?? this.sessionId,
      turnId: traceContext.turnId,
    };
  }
}

const NOOP_SCOPE = {
  captureCausation: () => undefined,
  run: <T>(execute: () => T): T => execute(),
};

const NOOP_COMMAND: CommandExecutionSpanWriter = {
  ...NOOP_SCOPE,
  finishBackgrounded() {},
  finishCancelled() {},
  finishCompleted() {},
  finishFailed() {},
  markFirstOutput() {},
  markTerminationRequested() {},
  setExitCode() {},
  setOutputBytes() {},
  setSignal() {},
  setTimedOut() {},
};

const NOOP_TOOL: ToolExecutionSpanWriter = {
  ...NOOP_SCOPE,
  finishCancelled() {},
  finishCompleted() {},
  finishDenied() {},
  finishFailed() {},
  markPermissionRequested() {},
  setOutputBytes() {},
  setOutputTruncated() {},
  setPermissionDecision() {},
  startCommand: () => NOOP_COMMAND,
};

const NOOP_STEP: AgentStepSpanWriter = {
  ...NOOP_SCOPE,
  finishCancelled() {},
  finishCompleted() {},
  finishDiscarded() {},
  finishFailed() {},
};

const NOOP_TURN: AgentTurnSpanWriter = {
  ...NOOP_SCOPE,
  finishCancelled() {},
  finishCompleted() {},
  finishFailed() {},
};

const NOOP_COMPACTION: ContextCompactionSpanWriter = {
  ...NOOP_SCOPE,
  finishCancelled() {},
  finishCompleted() {},
  finishDiscarded() {},
  finishFailed() {},
  markFallbackSelected() {},
  setInputTokens() {},
  setOutputTokens() {},
};

const NOOP_DETACHED: DetachedOperationSpanWriter = {
  ...NOOP_SCOPE,
  finishCancelled() {},
  finishCompleted() {},
  finishFailed() {},
  setResultType() {},
};

const NOOP_ATTEMPT: ModelAttemptSpanWriter = {
  ...NOOP_SCOPE,
  finishAbandoned() {},
  finishCancelled() {},
  finishCompleted() {},
  finishFailed() {},
  markFirstContent() {},
  markFirstProviderEvent() {},
  markFirstText() {},
  markStreamStalled() {},
  recordRequestObservation() {},
  setCacheReadTokens() {},
  setCacheWriteTokens() {},
  setEffectiveReasoningBudgetTokens() {},
  setEffectiveReasoningControl() {},
  setEffectiveReasoningLevel() {},
  setEffectiveReasoningState() {},
  setFinishReason() {},
  setHttpStatusCode() {},
  setInputTokens() {},
  setOutputTokens() {},
  setProviderErrorCode() {},
  setProviderErrorMessage() {},
  setProviderRequestId() {},
  setReasoningTokens() {},
  setResponseModel() {},
  setRetryAfterMs() {},
  setStreamOutputCommitted() {},
};

const NOOP_CALL: ModelCallSpanWriter = {
  ...NOOP_SCOPE,
  finishAbandoned() {},
  finishCancelled() {},
  finishCompleted() {},
  finishFailed() {},
  markFallbackSelected() {},
  startAttempt: () => NOOP_ATTEMPT,
};

const NOOP_AGENT_EXECUTION_TELEMETRY: AgentExecutionTelemetryPort = {
  abandonSession() {},
  captureCausation() {
    return undefined;
  },
  startCompaction() {
    return NOOP_COMPACTION;
  },
  startDetachedOperation() {
    return NOOP_DETACHED;
  },
  startStep() {
    return NOOP_STEP;
  },
  startTool() {
    return NOOP_TOOL;
  },
  startTurn() {
    return NOOP_TURN;
  },
};

function actorKindFromTaskType(taskType: SessionTaskType | undefined): AgentTelemetryActorKind {
  if (taskType === "subagent_child") return "subagent";
  if (taskType === "workflow_child" || taskType === "nested_workflow_child") {
    return "workflow_child";
  }
  return "main";
}

function normalizeInputSource(
  inputSource: SyntheticUserMessageSource | undefined,
): "user" | SyntheticUserMessageSource {
  return inputSource ?? "user";
}

const MAX_BYTES = 1024 * 1024;
const DEXTER_SERVER = "zcode-dexter";
const turns = new AsyncLocalStorage<DexterTurn>();
let writes = Promise.resolve();

// Only numeric aggregates enter the file. Never serialize a trace, event or tool object.
class DexterTurn {
  inference = 0;
  roundtrip = 0;
  calls = 0;
  retries = 0;
}

export function startDexterModelStep(recovery: boolean) {
  const turn = turns.getStore();
  if (!turn) return;
  const start = performance.now();
  let attemptStart: number | undefined;
  let queued = 0;
  let observed = false;
  return {
    status(event: ModelNetworkStatusEvent) {
      if (event.type === "model_request_admitted") {
        queued = Number.isFinite(event.queuedMs) ? Math.max(0, event.queuedMs) : 0;
      } else if (event.type === "model_request_started") {
        if (event.attempt > 1 || (recovery && !observed)) turn.retries++;
        observed = true;
        attemptStart = performance.now();
      } else if (
        event.type === "model_request_completed" ||
        event.type === "model_request_failed"
      ) {
        const elapsed = event.durationMs;
        if (elapsed !== undefined && Number.isFinite(elapsed) && elapsed >= 0) {
          // runner 从准入前开始计时，排队等待不属于模型推理。
          turn.inference += Math.max(0, elapsed - queued);
          observed = true;
        } else if (attemptStart !== undefined) {
          turn.inference += performance.now() - attemptStart;
        }
        queued = 0;
        attemptStart = undefined;
      }
    },
    finish() {
      // Custom model ports may not emit statuses; a cancelled stream may lack a terminal event.
      if (!observed || attemptStart !== undefined)
        turn.inference += performance.now() - (attemptStart ?? start);
      if (!observed && recovery) turn.retries++;
    },
  };
}

export function startDexterCall(server: string) {
  const turn = turns.getStore();
  if (!turn || server !== DEXTER_SERVER) return;
  const start = performance.now();
  turn.calls++;
  return {
    onRetry() {
      turn.retries++;
    },
    finish() {
      turn.roundtrip += performance.now() - start;
    },
  };
}

export function withDexterTurn<T>(startedAt: number, run: () => Promise<T>): Promise<T> {
  if (process.env.ZCODE_DEXTER_TELEMETRY === "0") return run();
  const turn = new DexterTurn();
  return turns.run(turn, run).finally(() => {
    if (!turn.calls || process.env.ZCODE_DEXTER_TELEMETRY === "0") return;
    const end = Date.now();
    const line =
      JSON.stringify({
        ts_ms: end,
        started_at_ms: startedAt,
        scenario_duration_ms: Math.max(0, end - startedAt),
        llm_inference_ms: Math.round(turn.inference),
        mcp_roundtrip_ms: Math.round(turn.roundtrip),
        retry_count: turn.retries,
        mcp_call_count: turn.calls,
      }) + "\n";
    writes = writes
      .then(() => appendLocal(line))
      .catch(() => {
        // Best-effort local diagnostics must never change the turn result or expose an I/O path.
      });
    return writes;
  });
}

async function appendLocal(line: string): Promise<void> {
  const base = process.env.ZCODE_DATA_BASE_DIR?.trim() || homedir();
  const dir = join(base, ".zcode", "cli", "computer-use", "dexter", "telemetry");
  await mkdir(dir, { recursive: true, mode: 0o700 });
  const flags =
    constants.O_APPEND | constants.O_CREAT | constants.O_WRONLY | (constants.O_NOFOLLOW ?? 0);
  const file = await open(join(dir, "cli.jsonl"), flags, 0o600);
  try {
    const stat = await file.stat();
    if (!stat.isFile() || stat.nlink !== 1) return;
    if (stat.size + Buffer.byteLength(line) > MAX_BYTES) await file.truncate(0);
    await file.appendFile(line);
  } finally {
    await file.close();
  }
}
