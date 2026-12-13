# Managed Dexter MLX runtime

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
