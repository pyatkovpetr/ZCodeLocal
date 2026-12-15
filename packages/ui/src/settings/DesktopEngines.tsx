import { useCallback, useEffect, useRef, useState } from "react";
import type { DexterRuntimeCommand, DexterRuntimeState } from "@zcode/shared/dexter-runtime";
import type { NativeMcpServerRecord } from "@zcode/shared";
import { Button } from "@/components/ui/button.js";
import { Switch } from "@/components/ui/switch.js";
import { usePlatform } from "@/hooks/usePlatform.js";
import { useZCodeIntl } from "@/i18n/IntlProvider.js";
import { useMcpStore } from "@/store/mcpStore.js";

function DexterRuntimePanel({ onInstalled }: { onInstalled: () => Promise<void> }) {
  const platform = usePlatform();
  const { intl, locale } = useZCodeIntl();
  const text = (key: string) => intl.formatMessage({ id: `settings.dexterRuntime.${key}` });
  const [state, setState] = useState<DexterRuntimeState | null>(null);
  const [commandPending, setCommandPending] = useState(false);
  const [error, setError] = useState("");
  const mounted = useRef(false);
  const commandInFlight = useRef(false);
  // Desktop 的注入对象在入口创建一次；仅依赖本面板使用的稳定能力。
  const { getDexterRuntimeState, onDexterRuntimeState, executeDexterRuntimeCommand } = platform;
  useEffect(() => {
    mounted.current = true;
    let active = true;
    if (!getDexterRuntimeState || !onDexterRuntimeState || !executeDexterRuntimeCommand) {
      return () => {
        active = false;
        mounted.current = false;
      };
    }
    const accept = (next: DexterRuntimeState) => {
      // 先订阅再读快照：迟到的快照不得覆盖事件；排队的 updater 也检查卸载。
      if (active)
        setState((current) =>
          active && (!current || next.revision > current.revision) ? next : current,
        );
    };
    const unsubscribe = onDexterRuntimeState(accept);
    void getDexterRuntimeState()
      .then(accept)
      .catch(() => {
        if (active) setError(() => (active ? "failed" : ""));
      });
    return () => {
      active = false;
      mounted.current = false;
      unsubscribe();
    };
  }, [getDexterRuntimeState, onDexterRuntimeState, executeDexterRuntimeCommand]);

  async function command(value: DexterRuntimeCommand) {
    if (!executeDexterRuntimeCommand || (commandInFlight.current && value.action !== "cancel"))
      return;
    const cancellation = value.action === "cancel";
    if (!cancellation) {
      commandInFlight.current = true;
      setCommandPending(true);
    }
    setError("");
    try {
      await executeDexterRuntimeCommand(value);
      if (mounted.current && (value.action === "install" || value.action === "repair"))
        await onInstalled();
    } catch {
      if (mounted.current) setError(() => (mounted.current ? "failed" : ""));
    } finally {
      if (!cancellation) {
        commandInFlight.current = false;
        if (mounted.current) setCommandPending(false);
      }
    }
  }
  const available = Boolean(
    getDexterRuntimeState && onDexterRuntimeState && executeDexterRuntimeCommand,
  );
  const working = commandPending || Boolean(state?.operationId);
  const installed = state?.installed === true;
  const ready = state?.status === "ready";
  const download = state?.download;
  const bytes = (value: number) =>
    new Intl.NumberFormat(locale, { maximumFractionDigits: 0 }).format(value);
  return (
    <div
      className="space-y-3 rounded-xl border border-card-border bg-card p-4"
      data-testid="dexter-runtime"
      data-revision={state?.revision ?? -1}
      data-supported={state?.supported ?? false}
      data-installed={installed}
    >
      <strong className="text-ui-base">{text("title")}</strong>
      <p className="text-ui-sm text-foreground-subtle">{text("description")}</p>
      <p data-testid="dexter-runtime-safety" className="text-ui-sm text-foreground-subtle">
        {text("safety")}
      </p>
      <div role="status" aria-live="polite" className="space-y-1 text-ui-sm">
        <p>
          {!available
            ? text("unavailable")
            : !state
              ? text("loading")
              : intl.formatMessage({
                  id: `settings.dexterRuntime.status.${state.status}`,
                })}
        </p>
        {state?.message && <p className="break-words text-foreground-subtle">{state.message}</p>}
        {state?.stage && working && (
          <p className="break-words text-foreground-subtle">{state.stage}</p>
        )}
      </div>
      {download && (
        <div
          data-testid="dexter-runtime-download"
          className="space-y-1 text-ui-sm text-foreground-subtle"
          role="status"
        >
          <p className="break-all">
            {download.artifact} · {text(`download.${download.mode}`)}
          </p>
          <p className="tabular-nums">
            {download.totalBytes === null
              ? intl.formatMessage(
                  { id: "settings.dexterRuntime.download.bytes" },
                  { downloaded: bytes(download.downloadedBytes) },
                )
              : intl.formatMessage(
                  { id: "settings.dexterRuntime.download.total" },
                  {
                    downloaded: bytes(download.downloadedBytes),
                    total: bytes(download.totalBytes),
                  },
                )}
            {download.totalBytes !== null && download.totalBytes > 0 && (
              <>
                {" "}
                ·{" "}
                {new Intl.NumberFormat(locale, {
                  style: "percent",
                  maximumFractionDigits: 1,
                }).format(download.downloadedBytes / download.totalBytes)}
              </>
            )}
          </p>
          <p>
            {intl.formatMessage(
              { id: "settings.dexterRuntime.download.attempt" },
              { attempt: download.attempt, max: download.maxAttempts },
            )}
          </p>
          {download.retryAfterMs > 0 && (
            <p>
              {intl.formatMessage(
                { id: "settings.dexterRuntime.download.delay" },
                { seconds: Math.ceil(download.retryAfterMs / 1000) },
              )}
            </p>
          )}
        </div>
      )}
      {state?.supported && available && (
        <>
          <div className="flex flex-wrap gap-2">
            {(["install", "repair", "start", "stop", "test"] as const).map((action) => (
              <Button
                key={action}
                data-testid={`dexter-runtime-${action}`}
                variant={action === "install" && !installed ? "default" : "outline"}
                disabled={
                  working ||
                  (action === "install"
                    ? installed
                    : action === "repair"
                      ? !installed
                      : action === "start"
                        ? !installed || ready
                        : !installed)
                }
                onClick={() => void command({ action })}
              >
                {text(action)}
              </Button>
            ))}
            {state.operationId && (
              <Button
                variant="outline"
                data-testid="dexter-runtime-cancel"
                onClick={() => void command({ action: "cancel" })}
              >
                {text("cancel")}
              </Button>
            )}
          </div>
          <div className="flex items-center justify-between gap-4">
            <label htmlFor="dexter-runtime-autostart" className="text-ui-base">
              {text("autostart")}
            </label>
            <Switch
              id="dexter-runtime-autostart"
              data-testid="dexter-runtime-autostart"
              checked={state.autostart}
              disabled={working || !installed}
              onCheckedChange={(enabled) => void command({ action: "set-autostart", enabled })}
            />
          </div>
          <p className="text-ui-sm text-foreground-subtle">{text("autostartHint")}</p>
        </>
      )}
      {state && !state.supported && (
        <p className="text-ui-sm text-foreground-subtle">{text("unsupported")}</p>
      )}
      {state?.path && <p className="break-all font-mono text-ui-sm">{state.path}</p>}
      {Boolean(state?.checks.length) && (
        <ul className="space-y-2" aria-label={text("checks")}>
          {state?.checks.map((check) => (
            <li key={check.id} className="text-ui-sm">
              <span
                className={
                  check.status === "failed"
                    ? "text-destructive"
                    : check.status === "passed"
                      ? "text-success"
                      : "text-foreground-subtle"
                }
              >
                {intl.formatMessage({
                  id: `settings.dexterRuntime.check.${check.status}`,
                })}
              </span>
              {" · "}
              <span className="break-words">{check.message || check.id}</span>
              {check.latencyMs !== undefined && (
                <span className="ml-2 tabular-nums text-foreground-subtle">
                  {intl.formatMessage(
                    { id: "settings.dexterRuntime.latency" },
                    { ms: Math.round(check.latencyMs) },
                  )}
                </span>
              )}
            </li>
          ))}
        </ul>
      )}
      {(error || state?.error || state?.errorCode) && (
        <p role="alert" className="break-words text-ui-sm text-destructive">
          {text(`error.${state?.errorCode ?? "failed"}`)}
        </p>
      )}
    </div>
  );
}

export function DesktopEngines({ linux }: { linux: boolean }) {
  const platform = usePlatform();
  // intl 只提供格式化方法，语言由同一上下文的 locale 字段提供。
  const { locale } = useZCodeIntl();
  const ru = locale.startsWith("ru");
  const [records, setRecords] = useState<NativeMcpServerRecord[]>([]);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const load = useCallback(async () => {
    if (!platform.loadMcpFromUserDirectory) throw new Error("Desktop MCP unavailable");
    const result = await platform.loadMcpFromUserDirectory({});
    setRecords(
      result.servers.filter(
        (s) =>
          s.scope === "user" &&
          s.source === "zcodeagentmcp" &&
          s.config.env?.ZCODE_LOCAL_CUA === s.name,
      ),
    );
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
      setMessage(
        result || (ru ? "Сохранено. Откройте новую сессию." : "Saved. Open a new session."),
      );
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
        ...(mode
          ? {
              action: "upsert" as const,
              config: {
                ...record.config,
                enabled,
                env: { ...record.config.env, ZCODE_DESKTOP_ENGINE: mode },
              },
            }
          : {
              action: "set-enabled" as const,
              enabled,
              location: record.location,
            }),
      });
      if (!result?.success) throw new Error(result?.error || "MCP save failed");
      // The MCP list preserves toggle overrides across reloads. Sync only the local user entry.
      useMcpStore.setState((state) => {
        if (state.currentAuthorityKey || state.currentWorkspaceIdentity) return state;
        const current = state.servers.find(
          (s) =>
            s.source === record.source &&
            s.scope === "user" &&
            s.name === record.name &&
            s.config.env?.ZCODE_LOCAL_CUA === record.name,
        );
        if (!current) return state;
        return {
          enabledStates: { ...state.enabledStates, [current.id]: enabled },
          servers: state.servers.map((s) => (s.id === current.id ? { ...s, enabled } : s)),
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
          <Switch
            aria-label="Computer Use"
            disabled={!desktop || busy}
            checked={desktop?.enabled === true}
            onCheckedChange={(value) => desktop && save(desktop, value)}
          />
        </div>
        <select
          className="w-full rounded-md border bg-background p-2"
          disabled={!desktop || busy}
          aria-label={ru ? "Движок" : "Engine"}
          value={desktop?.config.env?.ZCODE_DESKTOP_ENGINE ?? "auto"}
          onChange={(event) =>
            desktop && save(desktop, desktop.enabled === true, event.target.value)
          }
        >
          <option value="auto">{ru ? "Авто" : "Auto"} · Cua Driver → Munim</option>
          <option value="cua">Cua Driver</option>
          <option value="munim">Munim</option>
        </select>
        <p className="text-muted-foreground">
          {ru
            ? "Доступ к экрану, мыши и клавиатуре для локальных сессий. Резервный движок запускается только при ошибке подключения. Нужен Python 3.12+, на macOS разрешите CuaDriver.app запись экрана и универсальный доступ."
            : "Screen, pointer and keyboard access for local sessions. Fallback only on startup failure. Requires Python 3.12+ and Accessibility and Screen Recording permissions for CuaDriver.app on macOS."}
        </p>
        <Button disabled={busy} onClick={() => setup("install")}>
          {ru ? "Установить или восстановить движки" : "Install or repair drivers"}
        </Button>
      </div>
      <DexterRuntimePanel onInstalled={load} />
      {!linux && (
        <div className="rounded-lg border p-4 space-y-3">
          <div className="flex items-center justify-between">
            <strong>Dexter-1 0.8B</strong>
            <Switch
              aria-label="Dexter"
              disabled={!dexter || busy}
              checked={dexter?.enabled === true}
              onCheckedChange={(value) => dexter && save(dexter, value)}
            />
          </div>
          <p className="text-muted-foreground">
            {ru
              ? "Необязательно. Выберите установленный dexter.exe (Windows) или dexter-mcp (macOS, локальный сервер MLX на порту 8765). Модель не входит в сборку."
              : "Optional. Select an installed dexter.exe (Windows) or dexter-mcp (macOS, local MLX server on port 8765). Model not bundled."}
          </p>
          <Button disabled={busy} onClick={() => setup("dexter")}>
            {ru ? "Подключить Dexter" : "Connect Dexter"}
          </Button>
        </div>
      )}
      <div role="status">{busy ? (ru ? "Подождите…" : "Working…") : message}</div>
      {error && (
        <p role="alert" className="break-words text-destructive">
          {error}
        </p>
      )}
    </div>
  );
}
