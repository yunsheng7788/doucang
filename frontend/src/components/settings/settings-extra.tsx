// v1.4.0 设置新增：播放设置 / 缓存清理 / 启动自动检查更新。
// 播放与自动更新偏好存 localStorage（lib/preferences），播放器与启动流程直接读；
// 缓存清理调后端接口（防御式，见 lib/v12-api clearCache），同时清前端本地列表缓存。
import { useCallback, useEffect, useState } from "react";
import { Eraser, Loader2, PlayCircle, RefreshCw, Trash2, Volume2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { cn, formatBytes } from "@/lib/utils";
import { removeStorageKey } from "@/lib/storage";
import {
  DEFAULT_QUALITY_OPTIONS,
  getPlaybackSettings,
  savePlaybackSettings,
  type DefaultQuality,
  type PlaybackSettings,
} from "@/lib/preferences";
import { clearCache, getCacheStats, type CacheStats } from "@/lib/v12-api";
import { getConfig, saveConfig } from "@/lib/tauri";
import { SettingGroup } from "./settings-components";

function ToggleRow({
  label,
  hint,
  checked,
  onChange,
}: {
  label: string;
  hint?: string;
  checked: boolean;
  onChange: (value: boolean) => void;
}) {
  return (
    <button
      type="button"
      onClick={() => onChange(!checked)}
      aria-pressed={checked}
      className={cn(
        "flex min-h-9 w-full items-center justify-between gap-3 rounded-[8px] border px-2.5 py-2 text-left transition-[background-color,border-color]",
        checked ? "border-accent/25 bg-accent/5" : "border-border bg-white/[0.01]"
      )}
    >
      <span className="min-w-0">
        <span className="block text-[0.76rem] font-semibold text-text">{label}</span>
        {hint && <span className="mt-0.5 block text-[0.68rem] leading-relaxed text-text-muted">{hint}</span>}
      </span>
      <span
        className={cn(
          "relative h-4.5 w-8.5 shrink-0 rounded-full transition-colors",
          checked ? "bg-accent" : "bg-white/[0.12]"
        )}
      >
        <span
          className={cn(
            "absolute left-0 top-0.5 h-3.5 w-3.5 rounded-full bg-white transition-transform",
            checked ? "translate-x-4.5" : "translate-x-0.5"
          )}
        />
      </span>
    </button>
  );
}

// ── 播放设置 ──
export function PlaybackSettingsGroup() {
  const [settings, setSettings] = useState<PlaybackSettings>(() => getPlaybackSettings());

  const patch = (next: Partial<PlaybackSettings>) => {
    setSettings(savePlaybackSettings(next));
  };

  return (
    <SettingGroup icon={PlayCircle} label="播放设置">
      <div className="space-y-2">
        <div className="flex items-center justify-between gap-3 rounded-[8px] border border-border bg-white/[0.01] px-2.5 py-2">
          <span className="min-w-0">
            <span className="block text-[0.76rem] font-semibold text-text">默认清晰度</span>
            <span className="mt-0.5 block text-[0.68rem] text-text-muted">
              打开作品时自动选档，播放中手动切换不受影响
            </span>
          </span>
          <Select
            value={settings.defaultQuality}
            onValueChange={(value) => patch({ defaultQuality: value as DefaultQuality })}
          >
            <SelectTrigger className="h-9 w-[150px] shrink-0 rounded-[8px] text-[0.76rem]">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {DEFAULT_QUALITY_OPTIONS.map((option) => (
                <SelectItem key={option.value} value={option.value}>
                  {option.label}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>

        <ToggleRow
          label="打开播放器自动播放"
          hint="关掉后打开作品先停在封面，点一下才播（图集轮播同理）"
          checked={settings.autoPlay}
          onChange={(value) => patch({ autoPlay: value })}
        />
        <ToggleRow
          label="播完自动播下一个"
          hint="与播放器里的连播开关同步"
          checked={settings.autoPlayNext}
          onChange={(value) => patch({ autoPlayNext: value })}
        />
        <ToggleRow
          label="记住音量"
          hint="开启时下次打开沿用上次音量与静音状态；关闭则每次用下面的默认音量"
          checked={settings.rememberVolume}
          onChange={(value) => patch({ rememberVolume: value })}
        />

        <div className="flex items-center gap-3 rounded-[8px] border border-border bg-white/[0.01] px-2.5 py-2">
          <Volume2 className="h-4 w-4 shrink-0 text-text-muted" />
          <span className="shrink-0 text-[0.76rem] font-semibold text-text">默认音量</span>
          <input
            type="range"
            min={0}
            max={100}
            step={1}
            value={settings.defaultVolume}
            aria-label="默认音量"
            onChange={(event) => patch({ defaultVolume: Number(event.target.value) })}
            className="min-w-0 flex-1 accent-[var(--color-accent,#fe2c55)]"
          />
          <span className="w-10 shrink-0 text-right font-mono text-[0.74rem] text-text-muted">
            {settings.defaultVolume}%
          </span>
        </div>
        <p className="text-[0.68rem] leading-relaxed text-text-muted">
          播放设置保存在本机，立即生效，下次打开播放器按此执行。
        </p>
      </div>
    </SettingGroup>
  );
}

// ── 强制更新（启动必查，有新版不更新不能用，不可关闭）──
export function AutoCheckUpdateRow() {
  return (
    <div className="flex min-h-9 w-full items-center justify-between gap-3 rounded-[8px] border border-accent/25 bg-accent/5 px-2.5 py-2">
      <span className="min-w-0">
        <span className="block text-[0.76rem] font-semibold text-text">启动强制检查更新</span>
        <span className="mt-0.5 block text-[0.68rem] leading-relaxed text-text-muted">
          已强制开启：启动查最新版（跨版本直接升最新），有新版必须更新后才能继续使用
        </span>
      </span>
      <span className="relative h-4.5 w-8.5 shrink-0 rounded-full bg-accent opacity-70" aria-label="强制开启，不可关闭">
        <span className="absolute left-0 top-0.5 h-3.5 w-3.5 translate-x-4.5 rounded-full bg-white" />
      </span>
    </div>
  );
}

// ── 关闭行为：每次询问 / 直接退出 / 最小化到托盘（记住选择，可改）──
type CloseAction = "ask" | "exit" | "tray";
const CLOSE_ACTION_OPTIONS: { value: CloseAction; label: string; hint: string }[] = [
  { value: "ask", label: "每次询问", hint: "点关闭弹窗选退出或最小化到托盘" },
  { value: "exit", label: "直接退出", hint: "点关闭退出软件，清全部进程不留托盘/后台" },
  { value: "tray", label: "最小化到托盘", hint: "点关闭只隐藏到右下角托盘，托盘右键退出" },
];

export function TrayMinimizeRow() {
  const [action, setAction] = useState<CloseAction>("ask");
  const [loaded, setLoaded] = useState(false);
  useEffect(() => {
    let disposed = false;
    void getConfig()
      .then((cfg) => {
        if (disposed) return;
        const value = (cfg as { close_action?: string }).close_action;
        if (value === "ask" || value === "exit" || value === "tray") {
          setAction(value);
        }
      })
      .catch(() => {})
      .finally(() => { if (!disposed) setLoaded(true); });
    return () => { disposed = true; };
  }, []);
  const change = (value: CloseAction) => {
    setAction(value);
    void saveConfig({ close_action: value } as never).catch(() => {});
  };
  return (
    <div className="rounded-[8px] border border-border bg-white/[0.01] px-2.5 py-2">
      <span className="block text-[0.76rem] font-semibold text-text">关闭窗口时</span>
      <span className="mt-0.5 block text-[0.68rem] leading-relaxed text-text-muted">
        {loaded
          ? CLOSE_ACTION_OPTIONS.find((o) => o.value === action)?.hint
          : "正在读取当前设置…"}
      </span>
      <div className="mt-2 grid grid-cols-3 gap-1.5" role="radiogroup" aria-label="关闭窗口时">
        {CLOSE_ACTION_OPTIONS.map((option) => (
          <button
            key={option.value}
            type="button"
            role="radio"
            aria-checked={action === option.value}
            onClick={() => change(option.value)}
            className={cn(
              "min-h-9 rounded-[8px] border px-2 py-1.5 text-[0.74rem] font-semibold transition-[background-color,border-color]",
              action === option.value
                ? "border-accent/40 bg-accent/10 text-text"
                : "border-border bg-white/[0.01] text-text-muted hover:text-text"
            )}
          >
            {option.label}
          </button>
        ))}
      </div>
    </div>
  );
}

// ── 缓存清理 ──
// 前端本地列表缓存 key（不含登录态与设置，清理安全）
const LOCAL_CACHE_KEYS = [
  "collected_videos_cache",
  "collected_mixes_cache",
  "liked_videos_cache",
  "liked_authors_cache",
  "dy_recent_searches",
  "dy_recent_search_users",
  "dy_recent_links",
];

function localCacheBytes(): number {
  try {
    let total = 0;
    for (const key of LOCAL_CACHE_KEYS) {
      const value = window.localStorage.getItem(key);
      if (value) total += new Blob([value]).size;
    }
    return total;
  } catch {
    return 0;
  }
}

export function CacheSettingsGroup() {
  const [stats, setStats] = useState<CacheStats | null>(null);
  const [localBytes, setLocalBytes] = useState(() => localCacheBytes());
  const [loading, setLoading] = useState(false);
  const [clearing, setClearing] = useState(false);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");

  const refresh = useCallback(async () => {
    setLoading(true);
    setError("");
    setLocalBytes(localCacheBytes());
    try {
      setStats(await getCacheStats());
    } catch (e) {
      setStats(null);
      setError(
        `后端缓存接口暂不可用（${e instanceof Error ? e.message : "请求失败"}），仍可清理本机前端缓存。`
      );
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void refresh();
  }, [refresh]);

  const clear = async () => {
    if (clearing) return;
    setClearing(true);
    setMessage("");
    setError("");
    // 先清前端本地缓存（一定能清），再调后端清理（防御式）
    for (const key of LOCAL_CACHE_KEYS) removeStorageKey(key);
    const freedLocal = localBytes;
    setLocalBytes(localCacheBytes());
    try {
      const result = await clearCache();
      const freed = result.freedBytes > 0 ? `，释放 ${formatBytes(result.freedBytes)}` : "";
      setMessage(`${result.message}${freed}${freedLocal > 0 ? `；前端缓存已清 ${formatBytes(freedLocal)}` : ""}`);
      await refresh();
    } catch (e) {
      setError(
        `前端缓存已清理${freedLocal > 0 ? `（${formatBytes(freedLocal)}）` : ""}；后端缓存清理暂不可用：${
          e instanceof Error ? e.message : "请求失败"
        }`
      );
    } finally {
      setClearing(false);
    }
  };

  const backendBytes = stats?.totalBytes ?? 0;
  const totalBytes = backendBytes + localBytes;

  return (
    <SettingGroup icon={Eraser} label="缓存清理">
      <div className="space-y-2">
        <div className="flex items-center justify-between gap-3 rounded-[8px] border border-border bg-white/[0.01] px-2.5 py-2">
          <span className="min-w-0">
            <span className="block text-[0.76rem] font-semibold text-text">
              缓存大小 {loading ? "读取中…" : formatBytes(totalBytes)}
            </span>
            <span className="mt-0.5 block text-[0.68rem] leading-relaxed text-text-muted">
              {stats
                ? `后端缓存 ${formatBytes(backendBytes)} · 前端列表缓存 ${formatBytes(localBytes)}`
                : `前端列表缓存 ${formatBytes(localBytes)}（后端大小暂未取到）`}
              ，不含已下载作品与登录态
            </span>
          </span>
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void refresh()}
            disabled={loading || clearing}
            className="h-8 shrink-0 rounded-[8px] px-2.5 text-[0.74rem]"
          >
            <RefreshCw className={cn("h-3.5 w-3.5", loading && "animate-spin")} />
            刷新
          </Button>
        </div>

        {stats && stats.items.length > 0 && (
          <div className="space-y-1 rounded-[8px] border border-border bg-white/[0.01] px-2.5 py-2">
            {stats.items.map((item) => (
              <div key={item.name} className="flex items-center justify-between text-[0.72rem]">
                <span className="truncate text-text-secondary">{item.name}</span>
                <span className="shrink-0 font-mono text-text-muted">{formatBytes(item.bytes)}</span>
              </div>
            ))}
          </div>
        )}

        <Button
          type="button"
          variant="outline"
          onClick={() => void clear()}
          disabled={clearing}
          className="h-9 w-full rounded-[8px] text-[0.76rem]"
        >
          {clearing ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Trash2 className="h-3.5 w-3.5" />}
          {clearing ? "正在清理…" : "一键清理缓存"}
        </Button>

        {message && (
          <div className="rounded-[8px] border border-success/20 bg-success-soft px-2.5 py-1.5 text-[0.72rem] text-success">
            {message}
          </div>
        )}
        {error && (
          <div className="rounded-[8px] border border-white/[0.06] bg-danger-soft px-2.5 py-1.5 text-[0.72rem] leading-relaxed text-danger">
            {error}
          </div>
        )}
      </div>
    </SettingGroup>
  );
}
