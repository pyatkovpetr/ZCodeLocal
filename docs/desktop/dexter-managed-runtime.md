# Managed Dexter MLX runtime

Managed macOS MCP checks screen recording and accessibility once per session opening. Missing permissions stop the action without opening System Settings, requesting OS consent or eliciting repeated confirmations. Grant access manually to the active build in Privacy & Security, then reconnect MCP. Ad-hoc signing can bind existing grants to a previous build hash. A new attempt checks again; no permission decision is cached.

## Scope

macOS Apple Silicon can install/repair a pinned Dexter runtime from Settings → Computer Use, launch/stop its local server, cancel setup, run synthetic verification and opt into app-scoped autostart. Windows retains executable selection. Installation and testing never enable MCP or grant OS permissions.

## Ownership and ordering

```text
UI → IPlatformService command → main owner → trusted installer / owned server
UI ← revisioned snapshot + operationId ← main owner ← bounded progress events
```

Main owns mutable operation state and child handles. UI subscribes then obtains a snapshot, accepts only increasing revisions, and discards results after unmount. Only one conflicting operation is admitted. Stop/cancel affects owned process groups only, never a PID found by port scan. A busy port fails without attaching to its listener. Closing the settings page does not stop the app-scoped server. Window destruction cancels its install/probe. Application exit disposes all owned processes. Autostart defaults off and is explicitly persisted by the owner; enabling MCP is separate.

## Installation contract

Explicit native consent describes GitHub/Hugging Face downloads and disk/runtime requirements. Managed Python 3.13 and environments live in an app-owned directory; no sudo or system Python mutation. Sources and model revisions plus content hashes are pinned; dependencies use upstream frozen locks. Each archive has a separate staging directory, safe extraction and atomic promotion. Failed or cancelled repair retains the previous installation. Protected local key files are never sent to renderer or logged. MCP registration preserves unrelated entries and enabled state and refuses replacement of unmanaged servers.

## Resumable downloads

Main remains the sole installer owner. Trusted installer stores downloads outside disposable candidates at `cache/downloads/<expected-sha256>`; metadata contains only pinned artifact identity, strong ETag and byte counts, never redirected/signed URLs or credentials. Existing verified downloads are reused. Partial files survive process cancellation and candidate failure, are never executed/extracted, and are promoted atomically only after SHA-256 verification. Symlinked cache files/directories are rejected. Cleanup is restricted to obsolete digest entries and bounded by age/size, never active pinned partials.

Each file has at most six attempts with exponential backoff and jitter; Retry-After is respected with a bounded delay. Only transient transport failures and HTTP 408/429/5xx are retried. Authentication/not-found/local storage errors fail promptly. A redirected signed-link 403 may refresh from the original pinned HTTPS URL within the same budget, never from a saved redirected URL. Checksum failure discards corrupt data and permits only one complete retry; exhausted budget is explicit. SSL verification is never disabled.

Resume uses Range and strong ETag/If-Range when available. Before append, validate 206 Content-Range offset, end/total and response length. A 200 response restarts from zero. A 416 accepts existing bytes only after matching SHA-256; otherwise restart within budget. Reject inconsistent encodings/ranges and oversize/truncated responses. Downloads have per-request inactivity timeouts and a total operation deadline. Cancellation interrupts backoff without retrying and retains resumable parts.

Bootstrap Python download follows bounded retries/resume and mandatory pinned hashing without requiring system Python. Frozen uv dependency installation uses uv-native network retries; arbitrary build errors never trigger whole-install retry loops.

Progress exposes a validated artifact name, downloaded/total bytes (nullable total), attempt/maxAttempts, retry delay and mode (download/resume/reuse/wait). Main validates bounded fields, correlates with the active operation and forwards only allowlisted error codes (network, timeout, http, checksum, disk, cancelled, exhausted); no raw stderr or URLs. UI shows progress and recovery guidance through localized messages. Percentages require known totals. Operation revision ordering and MCP enablement remain unchanged.

Acceptance adds deterministic HTTP-server cases for midstream disconnect+byte-range recovery, ignored ranges, mismatched Content-Range/ETag, 416, truncated/oversize responses, 429/5xx Retry-After, nonretryable 404, repeated checksum failure, cancellation during backoff, persisted resume after process restart and reuse without downloading. Assert request counts and transmitted bytes, not just eventual success. User install and secrets remain unchanged by tests.

## Server and probes

Only loopback binding, with authentication. Readiness is an acknowledged protocol handshake, not a sleep or listening socket alone. Start warms the real model on synthetic input. Test reports prerequisites/integrity, authenticated synthetic inference and MCP initialize/catalog separately; it never calls action tools or captures real pixels. Measurements distinguish cold startup from warmed latency. Permission status is not inferred from inference success. Machine-specific GPU compatibility settings must not be unconditional on other hardware. Requests have deadlines, cancellation and stale-operation protection.

## Acceptance

1. Install consent cancellation produces no downloads; successful install is registered disabled and shows paths and versions, not secrets.
2. Repeated install reuses a verified current version. Repair failure/cancel preserves working state; config changes are serialized.
3. Start/stop is idempotent and only affects the owned server. Busy ports and incompatible platforms have actionable errors.
4. Test exercises real local inference and MCP catalog with no capture/input APIs; reports individual failures and elapsed time.
5. Autostart survives app restart only when opted in; shutdown leaves no managed children.
6. UI survives settings close/reopen, shows current progress, ignores stale events and does not change remote MCP authority.
7. Clean macOS packaged install works without any dependency on the development lab or workspace source paths.

## Validation

Rapid stop/start and app restart must tolerate TCP TIME_WAIT without accepting an existing listener. The preflight bind uses SO_REUSEADDR, matching the websocket server; a live listener still fails. Managed root and MCP registration both follow the canonical application data base, including custom directories.

Installer/CLI regressions for hashes, extraction, interrupted repair, cancellation and config preservation; fake-process lifecycle checks; UI/E2E acceptance for controls, progress and unsupported platforms; real model probe in isolated home. Run typecheck, lint (including hook diagnostics), formatting for changed files, architecture check and packaged DMG/ZIP validation. Never claim real desktop input success from synthetic tests.

## Local performance telemetry

Only numeric samples are retained under `<managed root>/telemetry/`. Disable collection before starting ZCodeLocal with `ZCODE_DEXTER_TELEMETRY=0`. No image, OCR output, action payload, URL, prompt, credential or account identifier is recorded. No telemetry upload. Application launch → isolated MCP / server hooks → bounded background writer → JSONL. Failed writes and overflow must not block actions. Install, permission checks and catalog validation are not action tests.

`cli.jsonl` summarizes one model turn using Dexter: `started_at_ms` and `ts_ms` (Unix milliseconds), `scenario_duration_ms`, `llm_inference_ms`, `mcp_roundtrip_ms`, `mcp_call_count`, `retry_count`. `client.jsonl` and `server.jsonl` hold `ts_ms` and one measured field: `screen_capture_ms`, `image_encode_ms`, `image_bytes`, `queue_wait_ms`, `action_execution_ms`, `dexter_inference_ms` or `ocr_ms`. Each runtime file rotates at 4 MiB with one previous copy. No OCR timing is fabricated if no recognizer runs. Use monotonic durations; timestamps only align observations. Concurrent scenarios can overlap; nested timings are not additive. Warmup should not be counted as user inference.

`ZCODE_DEXTER_OCR_BENCHMARK=1` on the MCP process explicitly opts into synchronous local Apple Vision fast OCR on each fitted JPEG. It records only `ocr_ms` on success, never reads or persists recognized text, and adds latency to MCP. Off by default. `image_bytes` counts the final JPEG returned to MCP, excluding base64 and transport overhead. A resize adds an encoding sample but does not count the intermediate JPEG as transferred. `screen_capture_ms` includes capture IPC. CLI history resets at 1 MiB. Use `python3 -I scripts/dexter_runtime.py --root "$HOME/.zcode/cli/computer-use/dexter" metrics` for the latest completed turn, with count, total, median and nearest-rank p95 for runtime stages. `available:false` means no completed CLI sample; `null` means no matching observation. The report matches by time window, not by reading any user content.
