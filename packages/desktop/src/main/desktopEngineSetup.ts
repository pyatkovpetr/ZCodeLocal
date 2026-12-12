import { execFile } from "node:child_process";
import { basename, join } from "node:path";
import { promisify } from "node:util";
import { app, BrowserWindow, dialog, ipcMain } from "electron";
import { PlatformChannels } from "@zcode/shared";

const execute = promisify(execFile);

export function registerDesktopEngineSetup() {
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
          detail: "Cua Driver 0.73.7 and Munim 0.17.1 where supported. Requires Python 3.12+. On macOS grant permissions to CuaDriver.app.",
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
