import { useToastStore } from "@/components/ui/toast";
import { emitCookieInvalid } from "@/lib/app-events";
import { markSearchVerifyDone, openVerifyBrowser, verifyCookie } from "@/lib/tauri";
import { useLogStore, useVerifyRecoveryStore } from "@/stores/app-store";

interface VerifyRecoveryOptions {
  verifyUrl?: string;
  keyword?: string;
  message?: string;
  title?: string;
  actionLabel?: string;
  onResume: () => void;
}

/**
 * 搜索人机验证恢复（v1.3.4）：横幅「打开验证窗口」→ 桌面版弹抖音
 * 搜索页完成滑块/验证，关窗后自动重试原搜索；网页版新标签打开，
 * 回来点「已完成验证」解除冷却再重试。不自动弹窗，避免打扰。
 */
export function requestVerifyRecovery({
  verifyUrl,
  keyword,
  message = "搜索被抖音人机验证拦下，完成一次验证后可继续",
  title = "需要人机验证",
  onResume,
}: VerifyRecoveryOptions) {
  const addLog = useLogStore.getState().addLog;
  const toast = useToastStore.getState().toast;
  const store = useVerifyRecoveryStore.getState();

  const resumeAfterVerify = async () => {
    await markSearchVerifyDone();
    try {
      const status = await verifyCookie();
      if (!status.valid && !status.need_verify && status.need_login) {
        emitCookieInvalid({ message: status.message || "Cookie 已失效，请重新登录" });
        return;
      }
    } catch {
      // 登录态检查失败不阻断重试，搜索结果会如实报错
    }
    onResume();
  };

  const openWindow = async () => {
    addLog("已打开抖音验证窗口，请完成验证后关闭窗口", "info");
    const result = await openVerifyBrowser(verifyUrl, keyword);
    addLog(result.message, result.success ? "success" : "warning");
    if (result.success) {
      store.dismiss();
      await resumeAfterVerify();
      return;
    }
    // 网页版/窗口未完成：横幅切换为「已完成验证」手动重试
    store.showRecovery({
      title,
      message: result.message,
      actionLabel: "已完成验证",
      onResume: () => void resumeAfterVerify(),
    });
  };

  store.showRecovery({
    title,
    message,
    actionLabel: "打开验证窗口",
    onResume: () => void openWindow(),
  });
  toast(message, "warning", title, {
    label: "打开验证窗口",
    onClick: () => void openWindow(),
  });
}
