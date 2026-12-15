# dexter-runtime-contract

Typed commands and revisioned snapshots for the app-scoped managed Dexter runtime. Main is the only state owner; renderer and UI only submit commands and display snapshots.

- Subscribe before reading; ignore revisions older than the most recently accepted snapshot.
- `operationId` identifies the currently admitted operation, not a server PID. Only one conflicting command runs at a time; cancellation targets that operation.
- Snapshots never contain authentication keys, inherited credentials or raw subprocess output.
- `download` and `errorCode` default to `null` when omitted by older snapshot producers. Main resets both on admission and clears download on completion; stale operations cannot publish progress.
- Download progress is `{artifact, downloadedBytes, totalBytes, attempt, maxAttempts: 6, retryAfterMs, mode}`. Artifact is a 1–128 character ASCII basename beginning with an alphanumeric character, containing only alphanumerics, dots, underscores or hyphens, and no `..`. Byte counts are nonnegative safe integers; total is nullable and cannot be less than downloaded. Attempt is 1–6, delay is 0–300000 ms, mode is `download|resume|reuse|wait`. Invalid nested progress is ignored as a whole; percentages require a known positive total.
- Trusted process download progress must have `type: progress`, `stage: download`. Failure results require `type: result`, `version: 1`, `ok: false` and an allowlisted `errorCode` (`network|timeout|http|checksum|disk|cancelled|exhausted`); optional `httpStatus` is an integer 100–599 and optional artifact obeys the basename rule. Invalid failure metadata is rejected as a whole, falling back to a fixed generic failure. Arbitrary process messages are never forwarded. UI maps safe error codes to localized recovery guidance; HTTP metadata is not exposed as raw text.
- Installing, probing and autostart are independent from MCP enablement and OS permission grants.
- Integration is through the optional `IPlatformService` capability and the desktop preload bridge. Unsupported platforms expose `supported: false`.
