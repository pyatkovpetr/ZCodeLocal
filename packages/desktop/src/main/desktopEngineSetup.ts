import { execFile } from "node:child_process";
import { basename, join } from "node:path";
import { promisify } from "node:util";
import { pathToFileURL } from "node:url";
import { app, BrowserWindow, dialog, ipcMain } from "electron";
import { PlatformChannels } from "@zcode/shared";
import { getDataBaseDir } from "@zcode/services/node";

import { registerDexterRuntime } from "./dexter-runtime/index.js";

const execute = promisify(execFile);

export function registerDesktopEngineSetup() {
  // 用户切换数据目录时，安装和 MCP 注册必须遵守同一 canonical base，不能写回系统 home。
  const dataBaseDir = getDataBaseDir();
  registerDexterRuntime(
    async (python, executable, signal) => {
      const script = app.isPackaged
        ? join(process.resourcesPath, "tools", "computer_use.py")
        : join(import.meta.dirname, "../../../../scripts/computer_use.py");
      // 中文：复用唯一 MCP 配置写入者，保持已有 enabled 与不相关配置，不另建写入路径。
      try {
        await execute(python, ["-I", script, "dexter", executable], {
          cwd: app.getPath("home"),
          signal,
          timeout: 30_000,
          env: {
            HOME: dataBaseDir,
            PATH: "/usr/bin:/bin:/usr/sbin:/sbin",
          },
        });
      } catch {
        // 中文：execFile 错误含 stdout/stderr；不能将配置或私钥相关输出发给 renderer。
        throw new Error("Dexter MCP registration failed; existing configuration was preserved");
      }
    },
    app.isPackaged
      ? join(process.resourcesPath, "tools")
      : join(import.meta.dirname, "../../../../scripts"),
    !app.isPackaged && process.env["ELECTRON_RENDERER_URL"]
      ? process.env["ELECTRON_RENDERER_URL"]
      : pathToFileURL(join(import.meta.dirname, "../renderer/index.html")).href,
    join(dataBaseDir, ".zcode", "cli", "computer-use", "dexter"),
  );
  let busy = false;
  ipcMain.handle(PlatformChannels.SetupDesktopEngine, async (event, action: unknown) => {
    const owner = BrowserWindow.fromWebContents(event.sender);
    if (!owner || event.senderFrame !== event.sender.mainFrame || busy) {
      throw new Error("Desktop setup unavailable");
    }
    busy = true;
    try {
      const script = app.isPackaged
        ? join(process.resourcesPath, "tools", "computer_use.py")
        : join(import.meta.dirname, "../../../../scripts/computer_use.py");
      const windows = process.platform === "win32";
      const args = windows ? ["-3", "-I", script] : ["-I", script];
      if (action === "install") {
        const answer = await dialog.showMessageBox(owner, {
          type: "question",
          message: "Install local Computer Use drivers from GitHub?",
          detail:
            "Cua Driver 0.73.7 and Munim 0.17.1 where supported. Requires Python 3.12+. On macOS grant permissions to CuaDriver.app.",
          buttons: ["Cancel", "Install"],
          cancelId: 0,
          defaultId: 0,
        });
        if (answer.response !== 1) return null;
        args.push("install");
      } else if (action === "dexter" && (windows || process.platform === "darwin")) {
        const expected = windows ? "dexter.exe" : "dexter-mcp";
        const { canceled, filePaths } = await dialog.showOpenDialog(owner, {
          title: `Select installed ${expected}`,
          properties: ["openFile"],
        });
        const selected = filePaths[0];
        if (canceled || !selected) return null;
        if (basename(selected) !== expected) throw new Error(`Expected ${expected}`);
        args.push("dexter", selected);
      } else {
        throw new Error("Unsupported setup action");
      }
      const result = await execute(windows ? "py.exe" : "python3", args, {
        cwd: app.getPath("home"),
        windowsHide: true,
        timeout: 240_000,
      });
      return result.stdout.trim();
    } finally {
      busy = false;
    }
  });
}
