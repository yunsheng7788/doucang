// 账号登录态统一数据源（v1.4.2 CK 过期检测）：
// 左下角、设置→账号管理、自检登录项都以这里刷新的状态为准，
// 登录/切换/退出后发 ACCOUNTS_CHANGED_EVENT，三处同步刷新。
// 后端带 5 分钟缓存：启动校验一次、进设置走缓存、手动刷新才 force，
// 避免频繁打抖音接口触发风控。
import { getAccountStatus, type AccountStatusResponse } from "@/lib/tauri";
import { useAppStore } from "@/stores/app-store";

let inFlight: Promise<AccountStatusResponse> | null = null;

async function doRefresh(force: boolean): Promise<AccountStatusResponse> {
  const store = useAppStore.getState();
  if (store.accountStatus === "unknown") {
    store.setAccountState({ status: "checking", message: "正在校验登录状态…" });
  }
  try {
    const res = await getAccountStatus(force);
    useAppStore.getState().setAccountState({
      status: res.state,
      message: res.message,
      nickname: res.nickname || undefined,
      secUid: res.sec_uid || res.current_sec_uid || undefined,
    });
    return res;
  } catch (error) {
    // 本地后端暂时连不上：不误报过期，保留既有状态
    const message = error instanceof Error ? error.message : "登录状态暂时无法确认";
    useAppStore.getState().setAccountState({ status: "unknown", message });
    throw error;
  }
}

export function refreshAccountState(force = false): Promise<AccountStatusResponse> {
  if (inFlight && !force) return inFlight;
  const run = inFlight && force
    ? inFlight.catch(() => undefined).then(() => doRefresh(true))
    : doRefresh(force);
  inFlight = run.finally(() => {
    if (inFlight === run) inFlight = null;
  });
  return inFlight;
}
