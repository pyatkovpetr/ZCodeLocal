import { useCallback, useEffect, useState } from "react";
import type { NativeMcpServerRecord } from "@zcode/shared";
import { Button } from "@/components/ui/button.js";
import { Switch } from "@/components/ui/switch.js";
import { usePlatform } from "@/hooks/usePlatform.js";
import { useZCodeIntl } from "@/i18n/IntlProvider.js";
import { useMcpStore } from "@/store/mcpStore.js";

export function DesktopEngines({ linux }: { linux: boolean }) {
  const platform = usePlatform();
  const { intl } = useZCodeIntl();
  const ru = intl.locale.startsWith("ru");
  const [records, setRecords] = useState<NativeMcpServerRecord[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    if (!platform.loadMcpFromUserDirectory) throw new Error("Desktop MCP unavailable");
    const result = await platform.loadMcpFromUserDirectory({});
    setRecords(result.servers.filter((s) => s.scope === "user" && s.source === "zcodeagentmcp" &&
      s.config.env?.ZCODE_LOCAL_CUA === s.name));
  }, [platform]);
  useEffect(() => {
    void load().catch((err) => setError(String(err)));
  }, [load]);

  const desktop = records.find((s) => s.name === "zcode-desktop");
  const dexter = records.find((s) => s.name === "zcode-dexter");
  async function change(task: () => Promise<string | null>) {
    setBusy(true);
    setMessage("");
    setError("");
    try {
      const result = await task();
      if (result === null) return;
      await load();
      const store = useMcpStore.getState();
      if (!store.currentAuthorityKey && !store.currentWorkspaceIdentity) {
        await store.loadMcpFromUserDirectory();
      }
      setMessage(result || (ru ? "Сохранено. Откройте новую сессию." : "Saved. Open a new session."));
    } catch (err) {
      setError(String(err));
    } finally {
      setBusy(false);
    }
  }
  function save(record: NativeMcpServerRecord, enabled: boolean, mode?: string) {
    void change(async () => {
      const result = await platform.saveMcpToUserDirectory?.({
        source: "zcodeagentmcp",
        name: record.name,
        ...(mode ? {
          action: "upsert" as const,
          config: { ...record.config, enabled, env: { ...record.config.env, ZCODE_DESKTOP_ENGINE: mode } },
        } : { action: "set-enabled" as const, enabled, location: record.location }),
      });
      if (!result?.success) throw new Error(result?.error || "MCP save failed");
      // The MCP list preserves toggle overrides across reloads. Sync only the local user entry.
      useMcpStore.setState((state) => {
        if (state.currentAuthorityKey || state.currentWorkspaceIdentity) return state;
        const current = state.servers.find((s) =>
          s.source === record.source && s.scope === "user" && s.name === record.name &&
          s.config.env?.ZCODE_LOCAL_CUA === record.name);
        if (!current) return state;
        return {
          enabledStates: { ...state.enabledStates, [current.id]: enabled },
          servers: state.servers.map((s) => s.id === current.id ? { ...s, enabled } : s),
        };
      });
      return "";
    });
  }
  function setup(action: "install" | "dexter") {
    void change(async () => {
      if (!platform.setupDesktopEngine) throw new Error("Desktop installer unavailable");
      return platform.setupDesktopEngine(action);
    });
  }
  return (
    <div className="space-y-4 text-ui-base">
      <div className="rounded-lg border p-4 space-y-3">
        <div className="flex items-center justify-between">
          <strong>Computer Use · MCP</strong>
          <Switch aria-label="Computer Use" disabled={!desktop || busy} checked={desktop?.enabled === true}
            onCheckedChange={(value) => desktop && save(desktop, value)} />
        </div>
        <select className="w-full rounded-md border bg-background p-2" disabled={!desktop || busy}
          aria-label={ru ? "Движок" : "Engine"} value={desktop?.config.env?.ZCODE_DESKTOP_ENGINE ?? "auto"}
          onChange={(event) => desktop && save(desktop, desktop.enabled === true, event.target.value)}>
          <option value="auto">{ru ? "Авто" : "Auto"} · Cua Driver → Munim</option>
          <option value="cua">Cua Driver</option>
          <option value="munim">Munim</option>
        </select>
        <p className="text-muted-foreground">{ru
          ? "Доступ к экрану, мыши и клавиатуре для локальных сессий. Резервный движок запускается только при ошибке подключения. Нужен Python 3.12+, на macOS разрешите CuaDriver.app запись экрана и универсальный доступ."
          : "Screen, pointer and keyboard access for local sessions. Fallback only on startup failure. Requires Python 3.12+ and Accessibility and Screen Recording permissions for CuaDriver.app on macOS."}</p>
        <Button disabled={busy} onClick={() => setup("install")}>
          {ru ? "Установить или восстановить движки" : "Install or repair drivers"}
        </Button>
      </div>
      {!linux && <div className="rounded-lg border p-4 space-y-3">
        <div className="flex items-center justify-between">
          <strong>Dexter-1 0.8B</strong>
          <Switch aria-label="Dexter" disabled={!dexter || busy} checked={dexter?.enabled === true}
            onCheckedChange={(value) => dexter && save(dexter, value)} />
        </div>
        <p className="text-muted-foreground">{ru
          ? "Необязательно. Выберите установленный dexter.exe (Windows) или dexter-mcp (macOS, локальный сервер MLX на порту 8765). Модель не входит в сборку."
          : "Optional. Select an installed dexter.exe (Windows) or dexter-mcp (macOS, local MLX server on port 8765). Model not bundled."}</p>
        <Button disabled={busy} onClick={() => setup("dexter")}>{ru ? "Подключить Dexter" : "Connect Dexter"}</Button>
      </div>}
      <div role="status">{busy ? (ru ? "Подождите…" : "Working…") : message}</div>
      {error && <p role="alert" className="break-words text-destructive">{error}</p>}
    </div>
  );
}
