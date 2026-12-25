import { useState, useEffect, useCallback } from "react";
import { useAppStore, useDownloadStore } from "@/stores/app-store";
import type { ViewType } from "@/types";
import { Badge } from "@/components/ui/badge";
import { switchAccount, deleteAccount, mediaProxyUrl, type AccountInfo } from "@/lib/tauri";
import { refreshAccountState } from "@/lib/account-status";
import { emitAccountsChanged, emitOpenAccountSettings, onAccountsChanged } from "@/lib/app-events";
import { readBoolean, writeBoolean } from "@/lib/storage";
import { ThemeLogo } from "@/components/common/theme-logo";
import {
  Home,
  Search,
  UserRound,
  Link2,
  Sparkles,
  FolderOpen,
  Heart,
  Settings,
  Star,
  Circle,
  Users,
  Bell,
  Activity,
  Radar,
  LibraryBig,
  Newspaper,
  BellRing,
  PanelLeftClose,
  PanelLeftOpen,
  RefreshCw,
} from "lucide-react";
import { motion, AnimatePresence } from "framer-motion";
import { cn } from "@/lib/utils";

interface NavItem {
  id: ViewType;
  label: string;
  icon: React.ElementType;
}

const navItems: NavItem[] = [
  { id: "home", label: "首页", icon: Home },
  { id: "search", label: "搜索", icon: Search },
  { id: "user", label: "用户主页", icon: UserRound },
  { id: "recommended", label: "推荐视频", icon: Sparkles },
  { id: "following-feed", label: "关注动态", icon: Newspaper },
  { id: "subscriptions", label: "订阅监控", icon: Radar },
  { id: "downloads", label: "我的下载", icon: FolderOpen },
  { id: "library", label: "本地媒体库", icon: LibraryBig },
  { id: "liked", label: "点赞视频", icon: Heart },
  { id: "collected", label: "收藏视频", icon: Star },
  { id: "inbox", label: "通知与私信", icon: BellRing },
  { id: "settings", label: "设置", icon: Settings },
];

const SIDEBAR_COLLAPSED_KEY = "bd_sidebar_collapsed";
const SIDEBAR_COLLAPSED_WIDTH = 72;
const SIDEBAR_EXPANDED_WIDTH = 200;

function readSidebarCollapsed() {
  return readBoolean(SIDEBAR_COLLAPSED_KEY, false);
}

function SidebarHint({ children }: { children: React.ReactNode }) {
  return (
    <span className="pointer-events-none absolute left-[calc(100%+10px)] top-1/2 z-[60] -translate-y-1/2 translate-x-0 whitespace-nowrap rounded-[10px] border border-black/[0.08] bg-white px-3 py-1.5 text-[0.75rem] font-semibold leading-none text-[#1f2937] opacity-0 shadow-[0_8px_20px_rgba(15,23,42,0.14)] transition-[opacity,transform] duration-150 ease-out group-hover:translate-x-1 group-hover:opacity-100 dark:border-white/[0.10] dark:bg-white dark:text-[#1f2937]">
      {children}
    </span>
  );
}

function AccountAvatar({ account, className }: { account: AccountInfo; className: string }) {
  const [failed, setFailed] = useState(false);
  const source = account.avatar_thumb ? mediaProxyUrl(account.avatar_thumb, "image") : "";

  useEffect(() => {
    setFailed(false);
  }, [source]);

  return (
    <div className={cn("flex shrink-0 items-center justify-center overflow-hidden rounded-full bg-accent-soft", className)}>
      {source && !failed ? (
        <img
          src={source}
          alt={account.nickname}
          className="h-full w-full object-cover"
          onError={() => setFailed(true)}
        />
      ) : (
        <span className="text-[0.62rem] font-bold text-accent">
          {(account.nickname || "用").slice(0, 1).toUpperCase()}
        </span>
      )}
    </div>
  );
}

export function Sidebar() {
  const currentView = useAppStore((s) => s.currentView);
  const setView = useAppStore((s) => s.setView);
  const accountStatus = useAppStore((s) => s.accountStatus);
  const friendUnreadCount = useAppStore((s) => s.friendUnreadCount);
  const noticeUnreadCount = useAppStore((s) => s.noticeUnreadCount);
  const dmUnreadCount = useAppStore((s) => s.dmUnreadCount);
  // 「通知与私信」角标 = 通知未读 + 私信未读；私信侧取不到时降级只显示通知未读
  const inboxUnreadCount = (Number.isFinite(noticeUnreadCount) ? Math.max(0, noticeUnreadCount) : 0)
    + (Number.isFinite(dmUnreadCount) ? Math.max(0, dmUnreadCount) : 0);
  const activeCount = useDownloadStore((s) => s.activeCount);
  const [activeAccount, setActiveAccount] = useState<AccountInfo | null>(null);
  const [allAccounts, setAllAccounts] = useState<AccountInfo[]>([]);
  const [currentSecUid, setCurrentSecUid] = useState("");
  const [accountActionPending, setAccountActionPending] = useState(false);
  const [collapsed, setCollapsed] = useState(readSidebarCollapsed);
  const [compactViewport, setCompactViewport] = useState(
    () => typeof window !== "undefined" && window.matchMedia("(max-width: 720px)").matches
  );
  const [showPopover, setShowPopover] = useState(false);
  const isCollapsed = collapsed || compactViewport;

  useEffect(() => {
    const media = window.matchMedia("(max-width: 720px)");
    const syncViewport = () => setCompactViewport(media.matches);
    syncViewport();
    media.addEventListener("change", syncViewport);
    return () => media.removeEventListener("change", syncViewport);
  }, []);

  const fetchActiveAccount = useCallback(async (force = false) => {
    try {
      // CK 过期检测统一数据源：后端带缓存，启动/事件同步时校验，
      // 不再只看本地有没有账号记录（过期仍显示已登录的根因）。
      const res = await refreshAccountState(force);
      setAllAccounts(res.accounts || []);
      setCurrentSecUid(res.current_sec_uid || "");
      const activeAcc = res.accounts?.find((a) => a.sec_uid === res.current_sec_uid);
      setActiveAccount(activeAcc || null);
    } catch {
      console.warn("校验登录状态失败");
    }
  }, []);

  const handleSwitchAccount = async (secUid: string) => {
    if (accountActionPending) return;
    setAccountActionPending(true);
    try {
      const res = await switchAccount(secUid);
      if (res.success) {
        emitAccountsChanged({ action: "switch", sec_uid: secUid });
        await fetchActiveAccount();
      }
    } catch {
      console.warn("切换账号失败");
    } finally {
      setAccountActionPending(false);
    }
  };

  const handleLogout = async (secUid: string) => {
    if (accountActionPending) return;
    setAccountActionPending(true);
    try {
      const res = await deleteAccount(secUid);
      if (res.success) {
        // 同步设置→账号管理：此前只刷左下角，设置页仍显示原账号当前激活
        emitAccountsChanged({ action: "logout", sec_uid: secUid });
        await fetchActiveAccount();
      }
    } catch {
      console.warn("删除账号失败");
    } finally {
      setAccountActionPending(false);
    }
  };

  useEffect(() => {
    void fetchActiveAccount();
  }, [fetchActiveAccount]);

  useEffect(() => {
    const handleAccountsChanged = () => {
      void fetchActiveAccount();
    };
    return onAccountsChanged(handleAccountsChanged);
  }, [fetchActiveAccount]);

  const handleNavClick = (item: NavItem) => {
    setView(item.id);
  };

  const toggleCollapsed = () => {
    setCollapsed((value) => {
      const next = !value;
      writeBoolean(SIDEBAR_COLLAPSED_KEY, next);
      return next;
    });
  };

  const isExpired = accountStatus === "expired" && Boolean(activeAccount);
  const hasAccount = Boolean(activeAccount) && accountStatus !== "logged_out";
  const goAccountSettings = () => {
    emitOpenAccountSettings();
    setView("settings");
    setShowPopover(false);
  };
  const isTauri = typeof window !== "undefined" && Boolean((window as any).__TAURI_INTERNALS__);
  const isMacOS = typeof navigator !== "undefined" && /Mac|iPhone|iPad|iPod/i.test(navigator.platform || "");

  return (
    <motion.aside
      className="relative z-20 flex h-full shrink-0 flex-col overflow-visible bg-surface-solid/60 backdrop-blur-2xl shadow-[1px_0_0_0_var(--color-border),16px_0_40px_rgba(0,0,0,0.04)]"
      initial={false}
      animate={{ width: isCollapsed ? SIDEBAR_COLLAPSED_WIDTH : SIDEBAR_EXPANDED_WIDTH }}
      transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
    >
      {/* Brand */}
      <div
        className={cn(
          "flex items-center gap-3 pb-5 select-none cursor-default",
          isCollapsed ? "justify-center px-3" : "px-4",
          isTauri && isMacOS ? "pt-12" : "py-5"
        )}
        style={{ WebkitAppRegion: "no-drag" } as React.CSSProperties & { WebkitAppRegion: string }}
      >
        {isCollapsed ? (
          <button
            type="button"
            aria-label="展开侧边栏"
            title="展开侧边栏"
            onClick={toggleCollapsed}
            onPointerDown={(event) => event.stopPropagation()}
            className="group relative flex h-10 w-10 items-center justify-center overflow-visible rounded-[14px] transition-transform active:scale-95"
            style={{ WebkitAppRegion: "no-drag" } as React.CSSProperties & { WebkitAppRegion: string }}
          >
            <ThemeLogo label="抖藏" className="w-10 h-10" />
            <SidebarHint>展开侧边栏</SidebarHint>
          </button>
        ) : (
          <div className="relative flex h-10 w-10 items-center justify-center overflow-visible rounded-[14px] pointer-events-none">
            <ThemeLogo label="抖藏" className="w-10 h-10" />
          </div>
        )}
        <div
          className={cn(
            "flex min-w-0 flex-col overflow-hidden pointer-events-none transition-opacity duration-100",
            isCollapsed ? "w-0 opacity-0" : "flex-1 opacity-100"
          )}
        >
          <span className="truncate text-[0.9rem] font-[780] tracking-tight text-text">
            抖藏 DouCang
          </span>
          <span className="whitespace-nowrap text-[0.7rem] font-semibold text-text-muted tracking-wide">
            本地媒体工作台
          </span>
        </div>
      </div>

      {/* Navigation */}
      <nav
        className={cn(
          "flex-1 flex flex-col gap-1 overflow-visible px-[14px]",
          isCollapsed ? "items-center" : "overflow-y-auto"
        )}
      >
        <div className={cn("mb-2 flex h-8 shrink-0 items-center", isCollapsed ? "justify-center" : "justify-between px-[3px]")}>
          {isCollapsed ? (
            <button
              type="button"
              aria-label="展开侧边栏"
              title="展开侧边栏"
              onClick={toggleCollapsed}
              className="flex h-8 w-8 items-center justify-center rounded-[9px] text-text-muted transition-[background-color,color,transform] hover:bg-surface-raised hover:text-text active:scale-95"
            >
              <PanelLeftOpen className="h-4 w-4" />
            </button>
          ) : (
            <>
              <span className="text-[0.68rem] font-bold uppercase tracking-[0.08em] text-text-muted">
                导航
              </span>
              <button
                type="button"
                aria-label="收起侧边栏"
                title="收起侧边栏"
                onClick={toggleCollapsed}
                className="flex h-7 w-7 items-center justify-center rounded-[9px] text-text-muted transition-[background-color,color,transform] hover:bg-surface-raised hover:text-text active:scale-95"
              >
                <PanelLeftClose className="h-4 w-4" />
              </button>
            </>
          )}
        </div>

        {navItems.map((item) => {
          const isActive = currentView === item.id;
          const Icon = item.icon;

          return (
            <button
              key={item.label}
              onClick={() => handleNavClick(item)}
              title={item.label}
              aria-label={item.label}
              className={cn(
                "group relative flex h-[38px] shrink-0 items-center rounded-[13px] text-left transition-[background-color,color,box-shadow,transform] duration-[var(--duration-fast)] ease-[var(--ease-spring)] cursor-pointer hover:translate-x-[2px] active:scale-[0.98]",
                isCollapsed ? "w-[44px] justify-center px-0" : "w-full gap-3 px-[13px]",
                isActive
                  ? "bg-gradient-to-r from-accent-soft via-accent-soft to-transparent text-accent shadow-[inset_3px_0_0_var(--color-accent),0_8px_24px_var(--color-accent-soft)]"
                  : "text-text-muted hover:text-text hover:bg-surface-raised"
              )}
            >
              <Icon className="w-[18px] h-[18px] shrink-0" />
              {isCollapsed && <SidebarHint>{item.label}</SidebarHint>}
              <span
                className={cn(
                  "min-w-0 truncate text-[0.8125rem] font-semibold transition-opacity duration-100",
                  isCollapsed ? "w-0 opacity-0" : "flex-1 opacity-100"
                )}
              >
                {item.label}
              </span>

              {item.id === "downloads" && activeCount > 0 && (
                <Badge variant="default" size="sm" className={cn(isCollapsed ? "absolute -right-1 -top-1" : "ml-auto")}>
                  {activeCount}
                </Badge>
              )}
              {item.id === "friends-status" && friendUnreadCount > 0 && (
                <Badge variant="default" size="sm" className={cn(isCollapsed ? "absolute -right-1 -top-1" : "ml-auto")}>
                  {friendUnreadCount > 99 ? "99+" : friendUnreadCount}
                </Badge>
              )}
              {item.id === "inbox" && inboxUnreadCount > 0 && (
                <Badge variant="default" size="sm" className={cn(isCollapsed ? "absolute -right-1 -top-1" : "ml-auto")}
                  title={`通知未读 ${Math.max(0, noticeUnreadCount || 0)} · 私信未读 ${Math.max(0, dmUnreadCount || 0)}`}>
                  {inboxUnreadCount > 99 ? "99+" : inboxUnreadCount}
                </Badge>
              )}
              {item.id === "notices" && noticeUnreadCount > 0 && (
                <Badge variant="default" size="sm" className={cn(isCollapsed ? "absolute -right-1 -top-1" : "ml-auto")}>
                  {noticeUnreadCount > 99 ? "99+" : noticeUnreadCount}
                </Badge>
              )}
            </button>
          );
        })}
      </nav>

      {/* Status — pinned to bottom */}
      <div 
        onMouseEnter={() => setShowPopover(true)}
        onMouseLeave={() => setShowPopover(false)}
        className={cn("relative px-[14px] py-3", isCollapsed && "flex justify-center")}
      >
        <AnimatePresence>
          {showPopover && (
            <motion.div
              initial={{ opacity: 0, scale: 0.95, y: 10 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
              exit={{ opacity: 0, scale: 0.95, y: 10 }}
              transition={{ duration: 0.15, ease: "easeOut" }}
              className={cn(
                "absolute bottom-[calc(100%-4px)] left-[14px] z-50 rounded-2xl border border-white/[0.08] bg-surface-solid/95 p-3.5 shadow-[0_12px_36px_rgba(0,0,0,0.3)] backdrop-blur-xl text-left flex flex-col gap-3",
                isCollapsed ? "w-[220px]" : "w-[172px]"
              )}
            >
              {hasAccount && activeAccount ? (
                <div className="flex items-center gap-2.5 pb-2.5 border-b border-white/[0.06]">
                  <AccountAvatar account={activeAccount} className="h-9 w-9 border border-accent/20" />
                  <div className="flex-1 min-w-0">
                    <div className="text-[0.78rem] font-bold text-text truncate">{activeAccount.nickname}</div>
                    {isExpired ? (
                      <div className="text-[0.62rem] text-danger font-semibold flex items-center gap-1">
                        <span className="w-1 h-1 rounded-full bg-danger" /> 登录已过期，点击重新扫码
                      </div>
                    ) : accountStatus === "valid" ? (
                      <div className="text-[0.62rem] text-success font-semibold flex items-center gap-1">
                        <span className="w-1 h-1 rounded-full bg-success animate-pulse" /> 已登录
                      </div>
                    ) : (
                      <div className="text-[0.62rem] text-text-muted font-semibold flex items-center gap-1">
                        <span className="w-1 h-1 rounded-full bg-warning animate-pulse" /> 正在校验登录状态…
                      </div>
                    )}
                  </div>
                </div>
              ) : (
                <div className="flex items-center gap-2.5 pb-2.5 border-b border-white/[0.06]">
                  <div className="w-9 h-9 rounded-full bg-white/5 border border-white/10 flex items-center justify-center">
                    <UserRound className="w-4 h-4 text-text-muted" />
                  </div>
                  <div className="flex-1 min-w-0">
                    <div className="text-[0.78rem] font-bold text-text-muted">未登录</div>
                    <div className="text-[0.62rem] text-text-muted">点击扫码登录</div>
                  </div>
                </div>
              )}

              {allAccounts.length > 1 && (
                <div className="flex flex-col gap-1 max-h-[120px] overflow-y-auto pr-1">
                  <span className="text-[0.58rem] font-bold text-text-muted uppercase tracking-wider mb-1">切换账号</span>
                  {allAccounts.map((acc) => {
                    if (acc.sec_uid === currentSecUid) return null;
                    return (
                      <button
                        key={acc.sec_uid}
                        onClick={() => handleSwitchAccount(acc.sec_uid)}
                        disabled={accountActionPending}
                        className="flex items-center gap-2 rounded-lg p-1.5 hover:bg-white/5 text-left transition-colors cursor-pointer disabled:cursor-not-allowed disabled:opacity-50"
                      >
                        <AccountAvatar account={acc} className="h-6 w-6" />
                        <span className="text-[0.7rem] font-semibold text-text truncate flex-1">{acc.nickname}</span>
                      </button>
                    );
                  })}
                </div>
              )}

              <div className="flex flex-col gap-0.5">
                {isExpired && (
                  <button
                    onClick={goAccountSettings}
                    className="flex items-center gap-2 rounded-lg px-2.5 py-1.5 hover:bg-danger/10 text-[0.7rem] font-semibold text-danger transition-colors cursor-pointer"
                  >
                    <UserRound className="w-3.5 h-3.5" />
                    <span>重新扫码登录</span>
                  </button>
                )}
                <button
                  onClick={() => { void fetchActiveAccount(true); }}
                  className="flex items-center gap-2 rounded-lg px-2.5 py-1.5 hover:bg-white/5 text-[0.7rem] font-semibold text-text transition-colors cursor-pointer"
                >
                  <RefreshCw className="w-3.5 h-3.5 text-text-muted" />
                  <span>检测登录状态</span>
                </button>
                <button
                  onClick={() => { setView("settings"); setShowPopover(false); }}
                  className="flex items-center gap-2 rounded-lg px-2.5 py-1.5 hover:bg-white/5 text-[0.7rem] font-semibold text-text transition-colors cursor-pointer"
                >
                  <Settings className="w-3.5 h-3.5 text-text-muted" />
                  <span>账号与设置</span>
                </button>
                {hasAccount && activeAccount && (
                  <button
                    onClick={() => { handleLogout(activeAccount.sec_uid); setShowPopover(false); }}
                    disabled={accountActionPending}
                    className="flex items-center gap-2 rounded-lg px-2.5 py-1.5 hover:bg-red-500/10 hover:text-red-400 text-[0.7rem] font-semibold text-red-400/80 transition-colors cursor-pointer disabled:cursor-not-allowed disabled:opacity-50"
                  >
                    <UserRound className="w-3.5 h-3.5" />
                    <span>退出当前账号</span>
                  </button>
                )}
              </div>
            </motion.div>
          )}
        </AnimatePresence>

        <button
          onClick={goAccountSettings}
          className={cn(
            "group relative flex h-[48px] items-center rounded-[14px] hover:bg-surface-raised active:scale-95 transition-[background-color,transform] cursor-pointer",
            isCollapsed ? "w-[44px] justify-center px-0" : "w-full gap-3 px-[13px]"
          )}
          title={isExpired && activeAccount ? `${activeAccount.nickname} 登录已过期，点击重新扫码` : hasAccount && activeAccount ? `当前账号: ${activeAccount.nickname} (点击进入设置)` : "未登录，点击扫码登录"}
        >
          {hasAccount && activeAccount ? (
            <>
              <AccountAvatar account={activeAccount} className="h-7 w-7 border border-accent/20" />
              {isCollapsed && <SidebarHint>{isExpired ? "登录已过期，点击重新扫码" : activeAccount.nickname}</SidebarHint>}
              <div
                className={cn(
                  "flex min-w-0 items-center gap-1.5 overflow-hidden transition-opacity duration-100",
                  isCollapsed ? "w-0 opacity-0" : "flex-1 opacity-100"
                )}
              >
                <span className="flex min-w-0 flex-col">
                  <span className="flex items-center gap-1.5">
                    <span className="text-[0.72rem] font-semibold text-text truncate max-w-[100px]">
                      {activeAccount.nickname}
                    </span>
                    <span className={cn("w-1.5 h-1.5 rounded-full shrink-0", isExpired ? "bg-danger" : accountStatus === "valid" ? "bg-success" : "bg-warning animate-pulse")} title={isExpired ? "登录已过期" : accountStatus === "valid" ? "已登录" : "校验中"} />
                  </span>
                  {isExpired && (
                    <span className="truncate text-[0.62rem] font-semibold text-danger">登录已过期，点击重新扫码</span>
                  )}
                </span>
              </div>
            </>
          ) : (
            <>
              <div className="w-7 h-7 rounded-full overflow-hidden flex items-center justify-center border border-white/10 bg-white/5 shrink-0">
                <UserRound className="w-4 h-4 text-text-muted" />
              </div>
              {isCollapsed && <SidebarHint>未登录，点击扫码登录</SidebarHint>}
              <div
                className={cn(
                  "flex min-w-0 items-center gap-1.5 overflow-hidden transition-opacity duration-100",
                  isCollapsed ? "w-0 opacity-0" : "flex-1 opacity-100"
                )}
              >
                <span className="text-[0.72rem] font-medium text-text-muted truncate max-w-[100px]">
                  未登录
                </span>
                <span className="w-1.5 h-1.5 rounded-full bg-warning shrink-0" title="未登录" />
              </div>
            </>
          )}
        </button>
      </div>
    </motion.aside>
  );
}
