import { spawn, type ChildProcess } from "node:child_process";
import { randomUUID } from "node:crypto";
import { mkdir, readFile, rename, realpath, writeFile } from "node:fs/promises";
import { isAbsolute, join, relative, resolve } from "node:path";
import { app, BrowserWindow, dialog, ipcMain, type IpcMainInvokeEvent } from "electron";
import { PlatformChannels } from "@zcode/shared";
import {
  DexterRuntimeCommandSchema,
  DexterRuntimeDownloadSchema,
  DexterRuntimeFailureSchema,
  type DexterRuntimeErrorCode,
  DexterRuntimeCheckSchema,
  DexterRuntimeStateSchema,
  type DexterRuntimeState,
  type DexterRuntimeCommand,
} from "@zcode/shared/dexter-runtime";

interface Manifest {
  schemaVersion: number;
  launchPath: string;
  mcpPath: string;
  pythonPath: string;
  scriptPath: string;
}
interface Operation {
  id: string;
  controller: AbortController;
}
type RecordValue = Record<string, unknown>;
class RuntimeFailure extends Error {
  constructor(
    readonly code: DexterRuntimeErrorCode | null,
    readonly httpStatus?: number,
  ) {
    super("Managed Dexter command failed; retry or repair the runtime");
  }
}
let disposeOwner: (() => Promise<void>) | undefined;
/** Await before the existing app.exit shutdown barrier; idempotent and bounded. */
export async function disposeDexterRuntime(): Promise<void> {
  await disposeOwner?.();
}

/** App-scoped single owner. Only children spawned here can be signalled. */
export function registerDexterRuntime(
  registerMcp: (python: string, executable: string, signal: AbortSignal) => Promise<void>,
  tools: string,
  rendererEntryUrl: string,
  root: string,
) {
  const supported = process.platform === "darwin" && process.arch === "arm64";
  let state: DexterRuntimeState = {
    revision: 0,
    operationId: null,
    supported,
    installed: false,
    status: supported ? "not-installed" : "unsupported",
    stage: "idle",
    message: "",
    error: null,
    errorCode: null,
    download: null,
    autostart: false,
    root,
    path: null,
    checks: [],
  };
  let operation: Operation | undefined;
  let server: ChildProcess | undefined;
  let closing = false;
  const children = new Set<ChildProcess>();
  const subscribers = new Set<Electron.WebContents>();

  function update(patch: Partial<DexterRuntimeState>) {
    state = DexterRuntimeStateSchema.parse({
      ...state,
      ...patch,
      revision: state.revision + 1,
    });
    for (const sender of subscribers)
      if (!sender.isDestroyed()) sender.send(PlatformChannels.DexterRuntimeState, state);
  }
  function authorize(event: IpcMainInvokeEvent) {
    const window = BrowserWindow.fromWebContents(event.sender);
    if (!window || event.sender.isDestroyed() || event.senderFrame !== event.sender.mainFrame)
      throw new Error("Dexter runtime requires an application main frame");
    const actual = new URL(event.senderFrame.url);
    const expected = new URL(rendererEntryUrl);
    if (
      actual.protocol !== expected.protocol ||
      actual.host !== expected.host ||
      actual.pathname !== expected.pathname
    )
      throw new Error("Untrusted Dexter IPC sender");
    if (!subscribers.has(event.sender)) {
      subscribers.add(event.sender);
      event.sender.once("destroyed", () => {
        subscribers.delete(event.sender);
      });
    }
    return window;
  }
  async function managedPath(path: string) {
    if (!path || isAbsolute(path)) throw new Error("Invalid Dexter manifest path");
    const target = resolve(root, path);
    const inside = (value: string) =>
      value !== ".." && !value.startsWith("../") && !isAbsolute(value);
    if (!inside(relative(root, target))) throw new Error("Dexter manifest escapes managed root");
    if (!inside(relative(await realpath(root), await realpath(target))))
      throw new Error("Dexter manifest symlink escapes managed root");
    return target;
  }
  async function manifest(): Promise<Manifest> {
    const value = JSON.parse(await readFile(join(root, "manifest.json"), "utf8")) as Manifest;
    if (value.schemaVersion !== 1) throw new Error("Unsupported Dexter manifest");
    for (const path of [value.launchPath, value.mcpPath, value.pythonPath, value.scriptPath])
      await managedPath(path);
    return value;
  }
  async function refresh() {
    try {
      const value = await manifest();
      update({ installed: true, path: await managedPath(value.launchPath) });
    } catch {
      update({ installed: false, path: null });
    }
  }
  function signalChild(child: ChildProcess, signal: NodeJS.Signals) {
    if (!children.has(child) || !child.pid || child.exitCode !== null || child.signalCode !== null)
      return;
    try {
      process.kill(-child.pid, signal);
    } catch {
      /* 子进程可能已退出；不能按端口或外部 PID 补杀。 */
    }
  }
  async function terminate(child: ChildProcess) {
    if (!children.has(child)) return;
    signalChild(child, "SIGTERM");
    await new Promise<void>((done) => {
      let settled = false;
      const finish = () => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        child.removeListener("close", finish);
        done();
      };
      const timer = setTimeout(() => {
        signalChild(child, "SIGKILL");
        finish();
      }, 4000);
      child.once("close", finish);
      if (!children.has(child)) finish();
    });
  }
  function launch(
    executable: string,
    args: string[],
    op: Operation,
    serving: boolean,
    timeoutMs: number,
  ): Promise<RecordValue> {
    return new Promise((accept, reject) => {
      // 不继承凭据或 DEXTER_* 环境回退；认证只由受管脚本读取私有 key 文件。
      const child = spawn(executable, args, {
        cwd: app.getPath("home"),
        detached: true,
        stdio: ["ignore", "pipe", "pipe"],
        env: {
          HOME: app.getPath("home"),
          PATH: "/usr/bin:/bin:/usr/sbin:/sbin",
          LANG: "en_US.UTF-8",
          PYTHONUNBUFFERED: "1",
          ...(process.env.ZCODE_DEXTER_TELEMETRY === "0" ? { ZCODE_DEXTER_TELEMETRY: "0" } : {}),
        },
      });
      children.add(child);
      let buffer = "";
      let result: RecordValue | undefined;
      let settled = false;
      let deadlineExceeded = false;
      const active = () =>
        operation === op && !op.controller.signal.aborted && !closing && !deadlineExceeded;
      const finish = (error?: Error, value: RecordValue = {}) => {
        if (settled) return;
        settled = true;
        clearTimeout(timer);
        if (!serving || error) op.controller.signal.removeEventListener("abort", abort);
        if (error) reject(error);
        else accept(value);
      };
      const abort = () => {
        void terminate(child).then(() => finish(new RuntimeFailure("cancelled")));
      };
      const timer = setTimeout(() => {
        // close 可能先于 terminate.then；先标记截止，避免超时被误报为普通失败或成功。
        deadlineExceeded = true;
        void terminate(child).then(() => finish(new RuntimeFailure("timeout")));
      }, timeoutMs);
      op.controller.signal.addEventListener("abort", abort, { once: true });
      child.stderr?.resume(); // 原始第三方输出可能含敏感信息，禁止转发至 snapshot/log。
      child.stdout?.on("data", (chunk: Buffer) => {
        if (settled || !active()) return;
        buffer += chunk.toString("utf8");
        if (buffer.length > 65536) {
          void terminate(child);
          finish(new Error("Invalid Dexter progress stream"));
          return;
        }
        let newline: number;
        while ((newline = buffer.indexOf("\n")) >= 0) {
          const line = buffer.slice(0, newline);
          buffer = buffer.slice(newline + 1);
          let value: RecordValue;
          try {
            value = JSON.parse(line) as RecordValue;
          } catch {
            continue;
          }
          if (!value || typeof value !== "object" || Array.isArray(value)) continue;
          if (value.type === "progress") {
            if (value.stage === "download") {
              const download = DexterRuntimeDownloadSchema.safeParse(value.download);
              // 下载是独立受校验投影；非法事件不能覆盖上一份有效状态。
              if (download.success)
                update({
                  stage: "download",
                  message: "",
                  download: download.data,
                });
              continue;
            }
            // 只映射阶段，不暴露脚本任意 message（包含 URL、key 或第三方错误的风险）。
            const stage =
              typeof value.stage === "string" && /^[a-zA-Z0-9_-]{1,64}$/.test(value.stage)
                ? value.stage
                : "working";
            update({ stage, message: `Dexter: ${stage}`, download: null });
          } else if (
            value.type === "ready" &&
            serving &&
            value.version === 1 &&
            value.host === "127.0.0.1" &&
            value.port === 8765
          ) {
            server = child;
            update({
              status: "ready",
              stage: "ready",
              message: "Authenticated model warm-up completed",
              checks: [
                {
                  id: "coldStartup",
                  status: "passed",
                  message: "Authenticated cold startup",
                  ...(typeof value.coldStartupMs === "number" && value.coldStartupMs >= 0
                    ? { latencyMs: value.coldStartupMs }
                    : {}),
                },
              ],
            });
            finish(undefined, value);
          } else if (value.type === "result" && value.version === 1) result = value;
        }
      });
      child.once("error", () => {
        children.delete(child);
        finish(new Error("Unable to launch the managed Dexter process"));
      });
      child.once("close", (code) => {
        children.delete(child);
        op.controller.signal.removeEventListener("abort", abort);
        if (server === child) {
          server = undefined;
          if (!closing)
            update({
              status: code === 0 ? "stopped" : "error",
              stage: "stopped",
              message: "Dexter server exited",
              error: code === 0 ? null : "Managed server exited unexpectedly",
            });
        }
        if (!settled) {
          if (deadlineExceeded) finish(new RuntimeFailure("timeout"));
          else if (!active()) finish(new RuntimeFailure("cancelled"));
          else if (code !== 0 || !result || result.ok !== true) {
            const checks = DexterRuntimeCheckSchema.array().safeParse(result?.checks);
            if (checks.success) update({ checks: checks.data });
            const failure = DexterRuntimeFailureSchema.safeParse(result);
            finish(
              new RuntimeFailure(
                failure.success ? failure.data.errorCode : null,
                failure.success ? failure.data.httpStatus : undefined,
              ),
            );
          } else finish(undefined, result);
        }
      });
      if (op.controller.signal.aborted) abort();
    });
  }
  async function start(op: Operation) {
    if (server) return;
    const value = await manifest();
    update({
      status: "starting",
      stage: "warmup",
      error: null,
      message: "Warming the managed model",
    });
    await launch(await managedPath(value.launchPath), [], op, true, 600_000);
  }
  async function execute(command: DexterRuntimeCommand, window?: BrowserWindow) {
    await initialized;
    if (closing) throw new Error("Application is shutting down");
    if (!supported) throw new Error("Managed Dexter requires macOS Apple Silicon");
    if (command.action === "cancel") {
      operation?.controller.abort();
      return;
    }
    if (operation) throw new Error("Another Dexter operation is running");
    const op: Operation = {
      id: randomUUID(),
      controller: new AbortController(),
    };
    operation = op;
    const cancelOnClose = () => {
      op.controller.abort();
    };
    const windowScoped =
      command.action === "install" || command.action === "repair" || command.action === "test";
    if (windowScoped) window?.once("closed", cancelOnClose);
    // 新操作必须清掉旧下载与错误；迟到子进程事件仍受 active/op 身份约束。
    update({
      operationId: op.id,
      error: null,
      errorCode: null,
      download: null,
    });
    try {
      if (command.action === "install" || command.action === "repair") {
        if (!window) throw new Error("Installation requires a native consent window");
        const answer = await dialog.showMessageBox(window, {
          type: "question",
          message: "Install the local Dexter MLX runtime?",
          detail:
            "Downloads pinned code and dependencies from GitHub and model weights from Hugging Face. Requires several GB of disk space and Apple Silicon memory. Installs managed Python 3.13 without modifying system Python. Does not enable MCP or grant screen/input permissions.",
          buttons: ["Cancel", "Install"],
          defaultId: 0,
          cancelId: 0,
        });
        if (answer.response !== 1 || op.controller.signal.aborted) return;
        if (server) throw new Error("Stop the managed server before installing or repairing");
        update({ status: "installing", stage: "download", checks: [] });
        await launch(
          "/bin/sh",
          [join(tools, "dexter_bootstrap.sh"), "--root", root, "install"],
          op,
          false,
          3_600_000,
        );
        if (op.controller.signal.aborted) throw new Error("Dexter operation cancelled");
        const value = await manifest();
        await registerMcp(
          await managedPath(value.pythonPath),
          await managedPath(value.mcpPath),
          op.controller.signal,
        );
        await refresh();
        update({
          status: "stopped",
          stage: "installed",
          message: "Managed runtime installed; MCP enablement is unchanged",
        });
      } else if (command.action === "start") await start(op);
      else if (command.action === "stop") {
        update({ status: "stopping", stage: "stopping" });
        if (server) await terminate(server);
        update({
          status: state.installed ? "stopped" : "not-installed",
          stage: "idle",
          message: "Managed server stopped",
        });
      } else if (command.action === "test") {
        if (!server) await start(op);
        const value = await manifest();
        update({ status: "testing", stage: "probe", checks: [] });
        const result = await launch(
          await managedPath(value.pythonPath),
          ["-I", await managedPath(value.scriptPath), "--root", root, "probe"],
          op,
          false,
          180_000,
        );
        const checks = DexterRuntimeCheckSchema.array().safeParse(result.checks);
        if (
          !checks.success ||
          !server ||
          !["integrity", "syntheticInference", "mcpCatalog"].every((id) =>
            checks.data.some((check) => check.id === id && check.status === "passed"),
          )
        )
          throw new Error("Dexter verification incomplete or managed server exited");
        update({
          status: "ready",
          stage: "verified",
          message: "Synthetic inference and MCP catalog verified; OS permissions not tested",
          checks: checks.data,
        });
      } else {
        await mkdir(root, { recursive: true, mode: 0o700 });
        const file = join(root, "autostart.json");
        await writeFile(`${file}.tmp`, JSON.stringify({ enabled: command.enabled }), {
          mode: 0o600,
        });
        await rename(`${file}.tmp`, file);
        update({ autostart: command.enabled });
      }
    } catch (error) {
      if (operation === op && !closing)
        update({
          status: op.controller.signal.aborted
            ? server
              ? "ready"
              : state.installed
                ? "stopped"
                : "not-installed"
            : "error",
          stage: op.controller.signal.aborted ? "cancelled" : "failed",
          errorCode: op.controller.signal.aborted
            ? "cancelled"
            : error instanceof RuntimeFailure
              ? error.code
              : null,
          // 文件/第三方异常可能含原生 URL，不能把任意 Error.message 发给 renderer。
          error: op.controller.signal.aborted
            ? null
            : "Managed Dexter operation failed; retry or repair the runtime",
        });
      if (!op.controller.signal.aborted) throw new Error("Managed Dexter operation failed");
    } finally {
      window?.removeListener("closed", cancelOnClose);
      if (operation === op) {
        operation = undefined;
        update({ operationId: null, download: null });
      }
    }
  }
  const initialized = (async () => {
    if (!supported) return;
    await refresh();
    try {
      const config: unknown = JSON.parse(await readFile(join(root, "autostart.json"), "utf8"));
      if (
        typeof config === "object" &&
        config !== null &&
        "enabled" in config &&
        config.enabled === true
      )
        update({ autostart: true });
    } catch {
      /* 首次启动默认关闭；损坏配置不能触发下载或启动。 */
    }
    update({ status: state.installed ? "stopped" : "not-installed" });
  })();
  ipcMain.handle(PlatformChannels.GetDexterRuntimeState, async (event) => {
    authorize(event);
    await initialized;
    return state;
  });
  ipcMain.handle(PlatformChannels.ExecuteDexterRuntimeCommand, async (event, input: unknown) =>
    execute(DexterRuntimeCommandSchema.parse(input), authorize(event)),
  );
  void initialized
    .then(() => {
      if (state.autostart && state.installed) return execute({ action: "start" });
    })
    .catch(() => {
      /* 状态已包含安全错误；禁止记录第三方原始输出。 */
    });
  let disposed = false;
  let disposal: Promise<void> | undefined;
  disposeOwner = () => {
    if (disposal) return disposal;
    closing = true;
    operation?.controller.abort();
    disposal = Promise.all([...children].map(terminate)).then(() => {
      disposed = true;
    });
    return disposal;
  };
  app.on("before-quit", (event) => {
    if (disposed || event.defaultPrevented) return;
    if (children.size === 0) return;
    event.preventDefault();
    void disposeDexterRuntime().finally(() => {
      app.quit();
    });
  });
}
