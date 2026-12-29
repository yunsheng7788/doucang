// 关闭选择弹窗：桌面端点窗口关闭且 close_action=ask 时，
// desktop.py 派发 doucang-close-request 事件唤起本弹窗。
// 选「退出软件」清所有进程不留托盘/后台；选「最小化到托盘」
// 只隐藏窗口。勾选「记住我的选择」后下次按此执行，设置里可改。
import { useCallback, useEffect, useState } from "react";
import { Loader2, Minus, Power, TriangleAlert } from "lucide-react";
import { Button } from "@/components/ui/button";
import { waitForPyApi } from "@/lib/tauri";

declare global {
  interface Window {
    __doucangCloseReady?: boolean;
  }
}

export function CloseChoiceDialog() {
  const [open, setOpen] = useState(false);
  const [remember, setRemember] = useState(true);
  const [busy, setBusy] = useState<"exit" | "tray" | null>(null);
  const [error, setError] = useState("");

  useEffect(() => {
    const onRequest = () => {
      setError("");
      setBusy(null);
      setOpen(true);
    };
    window.__doucangCloseReady = true;
    window.addEventListener("doucang-close-request", onRequest);
    return () => {
      window.__doucangCloseReady = false;
      window.removeEventListener("doucang-close-request", onRequest);
    };
  }, []);

  const choose = useCallback(async (action: "exit" | "tray" | "cancel") => {
    if (busy) return;
    if (action !== "cancel") setBusy(action);
    setError("");
    try {
      const api = await waitForPyApi(3000);
      if (!api?.resolve_close_choice) {
        setError("桌面接口未就绪，无法执行关闭选择；请稍后再点关闭。");
        setBusy(null);
        return;
      }
      const result = await api.resolve_close_choice(action, remember);
      if (!result?.success) {
        // 托盘不可用等：留在弹窗报具体原因，可改选退出
        setError(result?.message || "关闭选择执行失败");
        setBusy(null);
        return;
      }
      setOpen(false);
      setBusy(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "关闭选择执行失败");
      setBusy(null);
    }
  }, [busy, remember]);

  if (!open) return null;

  return (
    <div
      role="alertdialog"
      aria-modal="true"
      aria-label="关闭抖藏"
      className="fixed inset-0 z-[12000] flex items-center justify-center bg-black/55 p-4 backdrop-blur-[2px]"
      onClick={() => void choose("cancel")}
    >
      <div
        className="w-[min(420px,100%)] rounded-[18px] bg-surface-solid px-6 py-6 shadow-[0_28px_70px_rgba(0,0,0,0.45),0_0_0_1px_var(--color-border)]"
        onClick={(e) => e.stopPropagation()}
      >
        <h2 className="text-[1.05rem] font-bold text-text">关闭抖藏</h2>
        <p className="mt-1.5 text-[0.82rem] leading-relaxed text-text-secondary">
          退出软件会清掉全部进程，不留托盘和后台；最小化到托盘则在
          右下角后台继续运行，点托盘图标恢复窗口。
        </p>

        {error && (
          <div className="mt-4 flex items-start gap-2 rounded-lg border border-danger/30 bg-danger/10 p-3 text-[0.78rem] leading-relaxed text-danger">
            <TriangleAlert className="mt-0.5 h-4 w-4 shrink-0" />
            <span className="min-w-0 break-words">{error}</span>
          </div>
        )}

        <label className="mt-4 flex cursor-pointer items-center gap-2 text-[0.8rem] text-text-secondary">
          <input
            type="checkbox"
            checked={remember}
            onChange={(e) => setRemember(e.target.checked)}
            className="h-4 w-4 accent-[var(--color-accent,#fe2c55)]"
          />
          记住我的选择（之后可在设置里修改）
        </label>

        <div className="mt-5 flex gap-2.5">
          <Button
            type="button"
            variant="outline"
            disabled={busy !== null}
            onClick={() => void choose("tray")}
            className="h-11 flex-1 rounded-[14px] font-bold"
          >
            {busy === "tray"
              ? <Loader2 className="h-4 w-4 animate-spin" />
              : <Minus className="h-4 w-4" />}
            最小化到托盘
          </Button>
          <Button
            type="button"
            disabled={busy !== null}
            onClick={() => void choose("exit")}
            className="h-11 flex-1 rounded-[14px] font-bold"
          >
            {busy === "exit"
              ? <Loader2 className="h-4 w-4 animate-spin" />
              : <Power className="h-4 w-4" />}
            退出软件
          </Button>
        </div>
        <button
          type="button"
          disabled={busy !== null}
          onClick={() => void choose("cancel")}
          className="mt-3 w-full text-center text-[0.78rem] text-text-muted transition-colors hover:text-text"
        >
          取消，继续使用
        </button>
      </div>
    </div>
  );
}
