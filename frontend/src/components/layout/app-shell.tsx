import { Suspense, lazy, useEffect, useState, type ReactNode } from "react";
import { useAppStore } from "@/stores/app-store";
import { Sidebar } from "./sidebar";
import { BottomBar } from "./bottom-bar";
import { CommandPopover } from "./command-popover";
import { Hero } from "@/components/home/hero";
import { SearchView } from "@/components/search/search-view";
import { VideoGrid } from "@/components/search/video-grid";
import { UserDetail } from "@/components/search/user-detail";
import { AnimatePresence, motion } from "framer-motion";
import { cn } from "@/lib/utils";
import { useGlobalNoticeMonitor } from "@/hooks/use-global-notice-monitor";

const RecommendedFeed = lazy(() => import("@/components/recommended/feed").then((module) => ({ default: module.RecommendedFeed })));
const DownloadsView = lazy(() => import("@/components/downloads/downloads-view").then((module) => ({ default: module.DownloadsView })));
const SettingsView = lazy(() => import("@/components/settings/settings-view").then((module) => ({ default: module.SettingsView })));
const LikedView = lazy(() => import("@/components/liked/liked-view").then((module) => ({ default: module.LikedView })));
const CollectedView = lazy(() => import("@/components/collected/collected-view").then((module) => ({ default: module.CollectedView })));
const FriendsStatusView = lazy(() => import("@/components/friends/friends-status-view").then((module) => ({ default: module.FriendsStatusView })));
const NoticesView = lazy(() => import("@/components/notices/notices-view").then((module) => ({ default: module.NoticesView })));
const CaptureView = lazy(() => import("@/components/capture/capture-view").then((module) => ({ default: module.CaptureView })));
const AutomationView = lazy(() => import("@/components/automation/automation-view").then((module) => ({ default: module.AutomationView })));
const SubscriptionsView = lazy(() => import("@/components/v12/subscriptions-view").then((module) => ({ default: module.SubscriptionsView })));
const LibraryView = lazy(() => import("@/components/v12/library-view").then((module) => ({ default: module.LibraryView })));
const FollowingFeedView = lazy(() => import("@/components/v12/following-feed-view").then((module) => ({ default: module.FollowingFeedView })));
const InboxView = lazy(() => import("@/components/v12/inbox-view").then((module) => ({ default: module.InboxView })));




function ViewFallback({ compact = false }: { compact?: boolean }) {
  return (
    <div className={cn("animate-pulse", compact ? "h-full w-full" : "min-h-[360px] rounded-[var(--radius-xl)] border border-border/50 bg-surface-solid/40")} />
  );
}

function LazyView({ children, compact = false }: { children: ReactNode; compact?: boolean }) {
  return <Suspense fallback={<ViewFallback compact={compact} />}>{children}</Suspense>;
}

const VIEWS = [
  { id: "home", scroll: true },
  { id: "search", scroll: true },
  { id: "link", scroll: true },
  { id: "user", scroll: true },
  { id: "recommended", scroll: true },
  { id: "downloads", scroll: true },
  { id: "liked", scroll: true },
  { id: "collected", scroll: true },
  { id: "friends-status", scroll: false },
  { id: "notices", scroll: false },
  { id: "subscriptions", scroll: true },
  { id: "library", scroll: true },
  { id: "following-feed", scroll: true },
  { id: "inbox", scroll: true },
  { id: "automation", scroll: true },
  { id: "capture", scroll: true },
  { id: "settings", scroll: true },
] as const;

export function AppShell() {
  useGlobalNoticeMonitor();
  const currentView = useAppStore((s) => s.currentView);
  const commandOpen = useAppStore((s) => s.commandOpen);
  // 已访问过的视图保持挂载（display:none 切换），避免反复卸载导致
  // 骨架屏闪烁、滚动位置丢失和重放入场动画。
  const [visitedViews, setVisitedViews] = useState<Set<string>>(() => new Set([currentView]));

  useEffect(() => {
    setVisitedViews((prev) => {
      if (prev.has(currentView)) return prev;
      const next = new Set(prev);
      next.add(currentView);
      return next;
    });
  }, [currentView]);

  return (
    <div className="relative flex h-screen w-screen overflow-hidden">
      {/* Sidebar */}
      <Sidebar />

      {/* Main Content Area */}
      <main className="relative flex min-w-0 flex-1 flex-col pt-4">
        <div className="relative flex-1 overflow-hidden rounded-t-[24px]">
          {VIEWS.filter((view) => visitedViews.has(view.id)).map((view) => (
            <div
              key={view.id}
              className={cn(
                "absolute inset-0",
                view.scroll
                  ? "overflow-x-hidden overflow-y-auto pb-16 pt-2 [scrollbar-gutter:stable]"
                  : "overflow-hidden pb-1 pt-2",
                currentView === view.id ? "" : "hidden"
              )}
            >
              {renderView(view.id)}
            </div>
          ))}
        </div>
        {currentView !== "friends-status" && currentView !== "notices" && <BottomBar />}
      </main>

      {/* Command Popover (Raycast-style) */}
      <AnimatePresence>
        {commandOpen && <CommandPopover />}
      </AnimatePresence>
    </div>
  );
}

function renderView(view: string) {
  const variants = {
    initial: { opacity: 0, y: 6 },
    animate: { opacity: 1, y: 0 },
    exit: { opacity: 0, y: -6 },
  };

  const transition = {
    duration: 0.16,
    ease: "easeOut" as const,
  };

  switch (view) {
    case "home":
      return (
        <motion.div key="home" {...variants} transition={transition} className="h-full">
          <Hero />
        </motion.div>
      );
    case "search":
    case "link":
      return (
        <motion.div key="search" {...variants} transition={transition} className="p-6">
          <SearchView />
        </motion.div>
      );
    case "user":
      return (
        <motion.div key="user" {...variants} transition={transition} className="p-6">
          <UserDetail />
          <VideoGrid />
        </motion.div>
      );
    case "recommended":
      return (
        <motion.div key="recommended" {...variants} transition={transition} className="p-6">
          <LazyView>
            <RecommendedFeed />
          </LazyView>
        </motion.div>
      );
    case "downloads":
      return (
        <motion.div key="downloads" {...variants} transition={transition} className="p-6">
          <LazyView>
            <DownloadsView />
          </LazyView>
        </motion.div>
      );
    case "liked":
      return (
        <motion.div key="liked" {...variants} transition={transition} className="p-6">
          <LazyView>
            <LikedView />
          </LazyView>
        </motion.div>
      );
    case "collected":
      return (
        <motion.div key="collected" {...variants} transition={transition} className="p-6">
          <LazyView>
            <CollectedView />
          </LazyView>
        </motion.div>
      );
    case "friends-status":
      return (
        <motion.div key="friends-status" {...variants} transition={transition} className="box-border h-full min-h-0 pt-2 pb-0 px-4">
          <LazyView compact>
            <FriendsStatusView />
          </LazyView>
        </motion.div>
      );
    case "notices":
      return (
        <motion.div key="notices" {...variants} transition={transition} className="box-border h-full min-h-0 pt-2 pb-0 px-4">
          <LazyView compact>
            <NoticesView />
          </LazyView>
        </motion.div>
      );
    case "subscriptions":
      return (
        <motion.div key="subscriptions" {...variants} transition={transition} className="p-6">
          <LazyView>
            <SubscriptionsView />
          </LazyView>
        </motion.div>
      );
    case "library":
      return (
        <motion.div key="library" {...variants} transition={transition} className="p-6">
          <LazyView>
            <LibraryView />
          </LazyView>
        </motion.div>
      );
    case "following-feed":
      return (
        <motion.div key="following-feed" {...variants} transition={transition} className="p-6">
          <LazyView>
            <FollowingFeedView />
          </LazyView>
        </motion.div>
      );
    case "inbox":
      return (
        <motion.div key="inbox" {...variants} transition={transition} className="p-6">
          <LazyView>
            <InboxView />
          </LazyView>
        </motion.div>
      );
    case "automation":
      return (
        <motion.div key="automation" {...variants} transition={transition} className="p-4">
          <LazyView>
            <AutomationView />
          </LazyView>
        </motion.div>
      );
    case "capture":
      return (
        <motion.div key="capture" {...variants} transition={transition} className="p-6">
          <LazyView>
            <CaptureView />
          </LazyView>
        </motion.div>
      );
    case "settings":
      return (
        <motion.div key="settings" {...variants} transition={transition}>
          <LazyView>
            <SettingsView />
          </LazyView>
        </motion.div>
      );
    default:
      return (
        <motion.div key="home" {...variants} transition={transition} className="h-full">
          <Hero />
        </motion.div>
      );
  }
}
