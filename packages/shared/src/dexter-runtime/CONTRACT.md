# dexter-runtime-contract

Typed commands and revisioned snapshots for the app-scoped managed Dexter runtime. Main is the only state owner; renderer and UI only submit commands and display snapshots.

- Subscribe before reading; ignore revisions older than the most recently accepted snapshot.
- `operationId` identifies the currently admitted operation, not a server PID. Only one conflicting command runs at a time; cancellation targets that operation.
- Snapshots never contain authentication keys, inherited credentials or raw subprocess output.
- Installing, probing and autostart are independent from MCP enablement and OS permission grants.
- Integration is through the optional `IPlatformService` capability and the desktop preload bridge. Unsupported platforms expose `supported: false`.
