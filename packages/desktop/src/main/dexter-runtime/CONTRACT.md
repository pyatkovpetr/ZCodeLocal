# desktop-dexter-runtime

The Electron main singleton owns operation admission, snapshots, autostart persistence and spawned process groups. Registration occurs once through desktopEngineSetup, which supplies the existing MCP registration writer and trusted packaged tools directory.

```text
trusted main-frame command -> singleton admission -> owned child -> protocol result -> revision
window destroyed -> abort installer/probe -> terminate owned group -> release admission
app quit -> abort operation + terminate owned groups -> bounded force -> resume quit
```

- Native consent precedes every installer/repair side effect. Installation uses the packaged bootstrap script, never sudo or system Python mutation.
- Manifest paths must resolve inside the managed root, including symlinks. No process discovered through a port scan or external PID is adopted or terminated.
- Only authenticated warm-up `ready` on loopback port 8765 marks readiness. Probe requires integrity, synthetic inference and MCP catalog checks; permission success is never inferred.
- Progress publishes bounded stage identifiers, not raw third-party messages or secrets. Stale callbacks cannot publish operation progress.
- Repair never mutates MCP enabled state. The Python installer owns atomic manifest promotion; main owns the separate default-off autostart JSON.
