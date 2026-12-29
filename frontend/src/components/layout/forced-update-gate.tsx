// 强制更新门：启动必查最新版（跨多个版本直接升最新），有新版
// 全屏拦截、不可关闭、不更新不能用；只能「立即更新」或「退出
// 软件」。更新失败留在弹窗里报具体原因并可重试（断点续传），
// 绝不跳浏览器下载。检查本身失败（断网等）不锁死：静默稍后
// 自动重查，查到新版再拦截。
import { useCallback, useEffect, useRef, useState } from "react";
import { Loader2, Power, RefreshCw, TriangleAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import { checkUpdate, downloadUpdate, waitForPyApi } from "@/lib/tauri";
import { normalizeUpdateNotes } from "@/lib/update-notes";
import { formatBytes } from "@/lib/utils";
import { useLogStore, useUpdateStore } from "@/stores/app-store";

type GateInfo = {
  version?: string;
  current_version?: string;
  notes?: string;
  asset_name?: string;
  asset_size?: number;
  download_url?: string;
  manual_only?: boolean;
  source_label?: string;
  update_failure_detail?: string;
};

type Phase = "idle" | "blocked" | "downloading" | "error" | "restarting";

const RECHECK_AFTER_FAIL_MS = 60_000;

function formatSpeed(bps: number) {
  if (!bps || bps <= 0) return "";
  return `${(bps / 1024 / 1024).toFixed(1)} MB/s`;
}

export function ForcedUpdateGate() {
  const [phase, setPhase] = useState<Phase>("idle");
  const [info, setInfo] = useState<GateInfo | null>(null);
  const [error, setError] = useState("");
  const [progress, setProgress] = useState(0);
  const [progressText, setProgressText] = useState("");
  const [sourceLabel, setSourceLabel] = useState("");
  const checkingRef = useRef(false);
  const timerRef = useRef<number | null>(null);

  const check = useCallback(async () => {
    if (checkingRef.current) return;
    checkingRef.current = true;
    try {
      const result = await checkUpdate();
      if (!result.success) {
        // 查不到（断网/镜像全挂）不锁死，稍后自动重查
        useLogStore.getState().addLog(
          result.message || "检查更新失败，稍后自动重试", "warning");
        timerRef.current = window.setTimeout(
          () => void check(), RECHECK_AFTER_FAIL_MS);
        return;
      }
      if (result.has_update) {
        setInfo(result);
        setError(result.update_failure_detail
          ? `上次更新未成功：${result.update_failure_detail}`
          : "");
        setPhase((p) => (p === "downloading" || p === "restarting"
          ? p : "blocked"));
        const store = useUpdateStore.getState();
        store.setStatus("available");
        store.setInfo({
          version: result.version,
          current_version: result.current_version,
          notes: normalizeUpdateNotes(result.notes) || undefined,
          asset_name: result.asset_name,
          asset_size: result.asset_size,
          asset_digest: result.asset_digest,
          download_url: result.download_url,
          install_mode: result.install_mode,
          portable: result.portable,
          manual_only: result.manual_only,
          source_label: result.source_label,
        });
        store.setMessage(
          `发现新版本 v${result.version || ""}，必须更新后才能继续使用`);
      }
    } catch {
      timerRef.current = window.setTimeout(
        () => void check(), RECHECK_AFTER_FAIL_MS);
    } finally {
      checkingRef.current = false;
    }
  }, []);

  useEffect(() => {
    void check();
    return () => {
      if (timerRef.current !== null) window.clearTimeout(timerRef.current);
    };
  }, [check]);

  const startUpdate = useCallback(async () => {
    if (phase === "downloading" || phase === "restarting") return;
    if (info?.manual_only || !info?.download_url) {
      setPhase("error");
      setError("新版本已发布，但更新包（DouCang.exe）还没挂到发布页，"
        + "暂时无法内置更新。请稍后点「重新检查」，或先退出软件稍后再打开。");
      return;
    }
    setPhase("downloading");
    setError("");
    setProgress(0);
    setProgressText("正在连接更新源…");
    const store = useUpdateStore.getState();
    store.setStatus("downloading");
    store.resetProgress();
    try {
      // downloadUpdate 内部重新查最新版再下：跨版本直升最新，
      // 桌面版全程内置下载/校验/静默重启，失败透传具体原因
      const result = await downloadUpdate((p) => {
        setProgress(Math.max(0, Math.min(100, p.percent || 0)));
        setSourceLabel(p.source_label || "");
        const speed = formatSpeed(p.speed_bps || 0);
        setProgressText(
          [p.message || "正在下载更新…", speed].filter(Boolean).join(" · "));
        useUpdateStore.getState().setProgress({
          progress: p.percent, speed_bps: p.speed_bps,
          downloaded: p.downloaded, total: p.total,
          status: p.status, message: p.message,
          source_label: p.source_label,
        });
      });
      if (!result.success) {
        throw new Error(result.message || "更新失败（未返回具体原因）");
      }
      setProgress(100);
      setPhase("restarting");
      setProgressText(result.message || "更新完成，正在重启到新版本…");
      useUpdateStore.getState().setMessage(result.message || "更新完成");
    } catch (e) {
      const message = e instanceof Error ? e.message : "更新失败";
      setPhase("error");
      setError(message);
      useUpdateStore.getState().setStatus("error");
      useUpdateStore.getState().setMessage(message);
      useLogStore.getState().addLog(message, "error");
    }
  }, [phase, info]);

  const quit = useCallback(async () => {
    const api = await waitForPyApi(3000);
    if (api?.quit_app) {
      await api.quit_app();
      return;
    }
    setPhase("error");
    setError("桌面接口未就绪，无法自动退出；请点窗口右上角关闭按钮，"
      + "在弹窗里选择「退出软件」。");
  }, []);

  if (phase === "idle") return null;

  const notes = normalizeUpdateNotes(info?.notes);
  const busy = phase === "downloading" || phase === "restarting";

  return (
    <div
      role="alertdialog"
      aria-modal="true"
      aria-label="必须更新后才能继续使用"
      className="fixed inset-0 z-[11000] flex items-center justify-center bg-black/55 p-4 backdrop-blur-[2px]"
    >
      <div className="w-[min(480px,100%)] rounded-[18px] bg-surface-solid px-6 py-6 shadow-[0_28px_70px_rgba(0,0,0,0.45),0_0_0_1px_var(--color-border)]">
        <div className="flex items-start gap-4">
          <div className="flex h-12 w-12 shrink-0 items-center justify-center rounded-[14px] bg-accent-soft text-accent">
            {busy
              ? <Loader2 className="h-5 w-5 animate-spin" />
              : <RefreshCw className="h-5 w-5" />}
          </div>
          <div className="min-w-0 flex-1">
            <h2 className="text-[1.05rem] font-bold text-text">
              发现新版本 v{info?.version || ""}
            </h2>
            <p className="mt-1 text-[0.82rem] leading-relaxed text-text-secondary">
              当前 v{info?.current_version || ""} 已停止使用，必须更新到
              v{info?.version || ""} 后才能继续
              {info?.asset_size
                ? `（更新包 ${formatBytes(info.asset_size)}，软件内下载并自动重启，配置和登录状态不受影响）`
                : "（软件内下载并自动重启，配置和登录状态不受影响）"}
              。
            </p>
          </div>
        </div>

        {notes && phase !== "downloading" && (
          <div className="mt-4 rounded-lg border border-border/50 bg-surface-raised p-3">
            <div className="mb-1.5 text-[0.68rem] font-semibold uppercase tracking-[0.12em] text-text-muted">
              新版本内容
            </div>
            <div className="max-h-[180px] overflow-y-auto whitespace-pre-wrap text-[0.76rem] leading-relaxed text-text-secondary">
              {notes}
            </div>
          </div>
        )}

        {busy && (
          <div className="mt-4">
            <div className="h-2 overflow-hidden rounded-full bg-white/[0.08]">
              <div
                className="h-full rounded-full bg-accent transition-[width] duration-300"
                style={{ width: `${progress}%` }}
              />
            </div>
            <div className="mt-2 flex items-center justify-between gap-3 text-[0.74rem] text-text-muted">
              <span className="min-w-0 truncate">{progressText}</span>
              <span className="shrink-0 font-mono">{Math.round(progress)}%</span>
            </div>
            {sourceLabel && (
              <div className="mt-1 text-[0.7rem] text-text-muted">
                下载源：{sourceLabel}
              </div>
            )}
          </div>
        )}

        {error && (
          <div className="mt-4 flex items-start gap-2 rounded-lg border border-danger/30 bg-danger/10 p-3 text-[0.78rem] leading-relaxed text-danger">
            <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" />
            <span className="min-w-0 break-words">{error}</span>
          </div>
        )}

        <div className="mt-5 flex gap-2.5">
          <Button
            type="button"
            variant="outline"
            disabled={phase === "restarting"}
            onClick={() => void quit()}
            className="h-11 flex-1 rounded-[14px] font-bold"
          >
            <Power className="h-4 w-4" />
            退出软件
          </Button>
          {phase === "error" && (info?.manual_only || !info?.download_url) ? (
            <Button
              type="button"
              onClick={() => void check()}
              className="h-11 flex-[2] rounded-[14px] font-bold"
            >
              <RefreshCw className="h-4 w-4" />
              重新检查
            </Button>
          ) : (
            <Button
              type="button"
              disabled={busy}
              onClick={() => void startUpdate()}
              className="h-11 flex-[2] rounded-[14px] font-bold"
            >
              {busy
                ? <Loader2 className="h-4 w-4 animate-spin" />
                : <RefreshCw className="h-4 w-4" />}
              {phase === "restarting"
                ? "正在重启…"
                : phase === "downloading"
                  ? "正在更新…"
                  : phase === "error"
                    ? "重新更新"
                    : "立即更新"}
            </Button>
          )}
        </div>
      </div>
    </div>
  );
}
