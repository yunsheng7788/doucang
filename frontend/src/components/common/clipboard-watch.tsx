import { useEffect, useRef, useState } from "react";
import { ClipboardPaste, Download, Loader2, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { useToastStore } from "@/components/ui/toast";
import { useDownloads } from "@/hooks/use-downloads";
import { getConfig, parseLink } from "@/lib/tauri";

/**
 * 剪贴板监听（桌面版可选，设置里默认关）：
 * 轮询 pywebview 剪贴板，复制到新的抖音链接时右下角提示一键下载。
 * 剪贴板内容只在本机比对，不上传、不保存。
 */
const LINK_RE = /https?:\/\/[^\s"'<>，。；、）】]+/gi;

function extractDouyinLink(text: string): string {
  for (const match of text.match(LINK_RE) || []) {
    const link = match.replace(/[)\]}>，。；、.!?]+$/, "");
    try {
      const host = new URL(link).hostname.toLowerCase();
      if (host.includes("douyin.com") || host.includes("iesdouyin.com")) return link;
    } catch {
      // 不是合法 URL，跳过
    }
  }
  return "";
}

export function ClipboardWatch() {
  const toast = useToastStore((s) => s.toast);
  const { downloadVideo } = useDownloads();
  const [pendingLink, setPendingLink] = useState("");
  const [busy, setBusy] = useState(false);
  const lastSeenRef = useRef<string | null>(null);
  const dismissedRef = useRef<Set<string>>(new Set());

  useEffect(() => {
    let disposed = false;
    let timer: ReturnType<typeof setTimeout> | undefined;

    const tick = async () => {
      try {
        const api = (window as any).pywebview?.api;
        if (api?.get_clipboard_text) {
          const config = await getConfig();
          if (config.clipboard_watch) {
            const result = await api.get_clipboard_text();
            const link = extractDouyinLink(String(result?.text || ""));
            if (lastSeenRef.current === null) {
              // 刚开启/启动时剪贴板里已有的链接不打扰，只记下来
              lastSeenRef.current = link;
            } else if (
              link &&
              link !== lastSeenRef.current &&
              !dismissedRef.current.has(link)
            ) {
              lastSeenRef.current = link;
              if (!disposed) setPendingLink(link);
            } else if (link) {
              lastSeenRef.current = link;
            }
          } else {
            lastSeenRef.current = null;
          }
        }
      } catch {
        // 剪贴板被占用等瞬时失败，下轮再试
      }
      if (!disposed) timer = setTimeout(tick, 1500);
    };
    timer = setTimeout(tick, 1500);
    return () => {
      disposed = true;
      if (timer) clearTimeout(timer);
    };
  }, []);

  if (!pendingLink) return null;

  const dismiss = () => {
    dismissedRef.current.add(pendingLink);
    setPendingLink("");
  };

  const oneClickDownload = async () => {
    if (busy) return;
    setBusy(true);
    try {
      const result = await parseLink(pendingLink);
      const videos = result.videos || [];
      if (!videos.length) {
        toast(result.message || "没解析到作品，链接可能已失效", "error", "剪贴板链接");
        return;
      }
      for (const video of videos) {
        await downloadVideo(video);
      }
      dismissedRef.current.add(pendingLink);
      setPendingLink("");
    } catch (error) {
      toast(error instanceof Error ? error.message : "一键下载失败", "error", "剪贴板链接");
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="fixed bottom-5 right-5 z-[90] w-[320px] rounded-[16px] border border-border bg-surface-solid p-4 shadow-[0_20px_56px_rgba(0,0,0,0.35)]">
      <div className="flex items-start gap-2.5">
        <span className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[11px] bg-accent/15 text-accent">
          <ClipboardPaste className="h-4.5 w-4.5" />
        </span>
        <div className="min-w-0 flex-1">
          <div className="text-[0.86rem] font-semibold text-text">检测到抖音链接</div>
          <div className="mt-0.5 truncate text-[0.72rem] text-text-muted">{pendingLink}</div>
        </div>
        <button
          type="button"
          onClick={dismiss}
          className="flex h-7 w-7 shrink-0 items-center justify-center rounded-[8px] text-text-muted transition-colors hover:bg-surface-raised hover:text-text"
          title="忽略"
          aria-label="忽略"
        >
          <X className="h-3.5 w-3.5" />
        </button>
      </div>
      <div className="mt-3 flex gap-2">
        <Button className="flex-1" onClick={() => void oneClickDownload()} disabled={busy}>
          {busy ? <Loader2 className="h-4 w-4 animate-spin" /> : <Download className="h-4 w-4" />}
          {busy ? "解析中" : "一键下载"}
        </Button>
        <Button variant="outline" onClick={dismiss} disabled={busy}>
          忽略
        </Button>
      </div>
    </div>
  );
}
