import { useCallback, useEffect, useRef, useState } from "react";
import {
  AtSign, Bell, BellOff, BellRing, Download, ExternalLink, File, FolderDown, Heart, Image as ImageIcon,
  Loader2, MessageCircle, MessageSquareText, Pause, Play, Radio, RefreshCw, Send, ShieldCheck, Smile,
  Star, User, UserPlus, Users, Video,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { useAppStore } from "@/stores/app-store";
import { useSearchStore } from "@/stores/search-store";
import { mediaProxyUrl, openExternalUrl } from "@/lib/tauri";
import { pauseAllMediaElements } from "@/lib/media-arbiter";
import { cn, formatBytes } from "@/lib/utils";
import {
  exportConversationMedia, fmtAgo, fmtDateTime, getConversations, getExportStatus,
  getListenStatus, getMessageHistory, getNoticesV12, saveMessageMedia, sendMessage, setMessageListen,
  type ChatMessage, type Conversation, type ExportStatus, type ListenStatus, type NoticeRow,
} from "@/lib/v12-api";
import { Avatar, EmptyBox, ErrorBanner, PageHeader, Toggle, toastErr, toastOk } from "./shared";
import { DOUYIN_EMOJI, EmojiText, renderEmojiText } from "@/lib/emoji-text";

// 回复框表情面板（v1.4.12）：抖音内置表情以 [表情名] 文本码发送，
// 与网页版点表情插入输入框一致；另给一排常用 Unicode 表情。
const PICKER_EMOJI_NAMES = [
  "微笑", "呲牙", "大笑", "笑哭", "捂脸", "奸笑", "害羞", "可怜",
  "流泪", "大哭", "惊讶", "发呆", "白眼", "傲慢", "酷", "得意",
  "亲亲", "爱心", "比心", "点赞", "强", "鼓掌", "抱拳", "握手",
  "吃瓜", "狗头", "黑脸", "裂开", "无语", "思考", "疑问", "再见",
  "玫瑰", "蛋糕", "啤酒", "咖啡", "红包", "烟花", "OK", "666",
];
const PICKER_UNICODE = ["😂", "🤣", "😍", "🥰", "😭", "😅", "🙏", "👍", "❤️", "🔥", "🎉", "😴"];

function noticeMeta(n: NoticeRow): { icon: React.ElementType; tone: string; label: string } {
  const t = `${n.type} ${n.type_label}`.toLowerCase();
  if (/like|digg|赞|1$|^1\b|41/.test(t) && !/comment|评论/.test(t)) return { icon: Heart, tone: "text-danger bg-danger-soft", label: n.type_label || "赞了你的作品" };
  if (/collect|收藏/.test(t)) return { icon: Star, tone: "text-warning bg-warning-soft", label: n.type_label || "收藏了你的作品" };
  if (/follow|关注|33/.test(t)) return { icon: UserPlus, tone: "text-accent bg-accent-soft", label: n.type_label || "关注了你" };
  if (/mention|at|@|45/.test(t)) return { icon: AtSign, tone: "text-warning bg-warning-soft", label: n.type_label || "提到了你" };
  if (/comment|reply|评论|回复|31|41/.test(t)) return { icon: MessageCircle, tone: "text-success bg-success-soft", label: n.type_label || "评论了你的作品" };
  return { icon: Bell, tone: "text-text-muted bg-surface-raised", label: n.type_label || "通知" };
}

export function InboxView() {
  const [tab, setTab] = useState<"notices" | "messages">("notices");
  const [dmUnreadTotal, setDmUnreadTotal] = useState(0);
  return (
    <div className="mx-auto w-full max-w-[1120px]">
      <PageHeader icon={BellRing} title="通知与私信" desc="点赞、评论、关注通知与私信会话（私信可回复文字/表情，可保存图片/视频/语音）">
        <div className="flex items-center gap-1 rounded-[12px] border border-border bg-surface-solid/70 p-1">
          {([["notices", "通知", Bell], ["messages", "私信", MessageSquareText]] as const).map(([key, label, Icon]) => (
            <button
              key={key} type="button" onClick={() => setTab(key)}
              className={cn("flex h-8 items-center gap-1.5 rounded-[9px] px-3.5 text-[0.8rem] font-semibold transition-colors cursor-pointer",
                tab === key ? "bg-accent-soft text-accent" : "text-text-muted hover:text-text")}
            >
              <Icon className="h-3.5 w-3.5" /> {label}
              {key === "messages" && dmUnreadTotal > 0 && (
                <span className="flex h-4 min-w-4 items-center justify-center rounded-full bg-red-500 px-1 text-[0.62rem] font-bold leading-none text-white">
                  {dmUnreadTotal > 99 ? "99+" : dmUnreadTotal}
                </span>
              )}
            </button>
          ))}
        </div>
      </PageHeader>
      {tab === "notices" ? <NoticesPanel /> : <MessagesPanel onUnreadTotal={setDmUnreadTotal} />}
    </div>
  );
}

function NoticesPanel() {
  const openUser = useSearchStore((s) => s.openUser);
  const setNoticeUnreadCount = useAppStore((s) => s.setNoticeUnreadCount);
  const [items, setItems] = useState<NoticeRow[]>([]);
  const [cursor, setCursor] = useState("");
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState("");

  const load = useCallback(async (reset: boolean) => {
    if (reset) setLoading(true); else setLoadingMore(true);
    try {
      const data = await getNoticesV12(reset ? undefined : cursor || undefined);
      setItems((cur) => (reset ? data.items : [...cur, ...data.items]));
      setCursor(data.cursor);
      setHasMore(data.hasMore);
      if (reset) setNoticeUnreadCount(data.unread);
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "获取通知失败");
    } finally {
      setLoading(false);
      setLoadingMore(false);
    }
  }, [cursor, setNoticeUnreadCount]);

  useEffect(() => { void load(true); }, []); // eslint-disable-line react-hooks/exhaustive-deps

  const unreadCount = items.filter((n) => n.unread).length;
  const openNotice = (n: NoticeRow) => {
    if (n.unread) {
      setItems((cur) => cur.map((x) => (x === n ? { ...x, unread: false, has_read: true } : x)));
      setNoticeUnreadCount(Math.max(0, useAppStore.getState().noticeUnreadCount - 1));
    }
    if (n.aweme_id) void openExternalUrl(`https://www.douyin.com/video/${n.aweme_id}`);
    else if (n.actor_sec_uid) void openUser({ sec_uid: n.actor_sec_uid, nickname: n.actor_name } as never);
  };

  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <span className="text-[0.8rem] text-text-muted">
          {items.length > 0 ? `共 ${items.length} 条通知${unreadCount > 0 ? ` · ${unreadCount} 条未读` : ""}` : ""}
        </span>
        <Button variant="outline" size="sm" onClick={() => void load(true)} disabled={loading}>
          <RefreshCw className={loading ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"} /> 刷新通知
        </Button>
      </div>
      <ErrorBanner message={error} onRetry={() => void load(true)} />
      {loading && items.length === 0 ? (
        <div className="flex items-center justify-center gap-2 py-16 text-[0.85rem] text-text-muted">
          <Loader2 className="h-4 w-4 animate-spin" /> 正在加载通知…
        </div>
      ) : items.length === 0 && !error ? (
        <EmptyBox title="暂无通知" desc="有人点赞、评论或关注你时，通知会出现在这里。需要先登录账号。" />
      ) : (
        <div className="overflow-hidden rounded-[18px] border border-border bg-surface-solid/70 shadow-[var(--shadow-sm)]">
          {items.map((n, i) => {
            const meta = noticeMeta(n);
            const Icon = meta.icon;
            return (
              <div
                key={`${n.id}-${i}`}
                onClick={() => openNotice(n)}
                className={cn("flex items-center gap-3 px-4 py-3", i > 0 && "border-t border-border/50",
                  n.unread && "bg-accent-soft/40", (n.aweme_id || n.actor_sec_uid) && "cursor-pointer hover:bg-surface-raised/60")}
              >
                <button
                  type="button" className="relative shrink-0 cursor-pointer" title="进入对方主页"
                  onClick={(e) => { e.stopPropagation(); if (n.actor_sec_uid) void openUser({ sec_uid: n.actor_sec_uid, nickname: n.actor_name } as never); }}
                >
                  <Avatar src={n.actor_avatar} name={n.actor_name} className="h-11 w-11" />
                  <span className={cn("absolute -bottom-1 -right-1 flex h-5 w-5 items-center justify-center rounded-full border-2 border-surface-solid", meta.tone)}>
                    <Icon className="h-2.5 w-2.5" />
                  </span>
                </button>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                    <span className={cn("text-[0.85rem] text-text", n.unread ? "font-bold" : "font-semibold")}>{n.actor_name}</span>
                    <span className={cn("flex shrink-0 items-center gap-1 rounded-full px-1.5 py-0.5 text-[0.64rem] font-bold", meta.tone)}>
                      <Icon className="h-3 w-3" />{n.type_tag || "通知"}
                    </span>
                    {n.is_group && (
                      <span className="flex shrink-0 items-center gap-1 rounded-full bg-accent-soft px-1.5 py-0.5 text-[0.64rem] font-bold text-accent"
                        title={n.group_name ? `来自群聊「${n.group_name}」` : "来自群聊"}>
                        <Users className="h-3 w-3" />{n.group_name ? `群聊 · ${n.group_name}` : "群聊"}
                      </span>
                    )}
                    <span className={cn("text-[0.78rem] text-text-secondary", n.unread && "font-semibold text-text")}>{n.action_text || meta.label}</span>
                    {n.unread && <span className="h-2 w-2 shrink-0 self-center rounded-full bg-danger" title="未读" />}
                  </div>
                  {n.content_text ? (
                    <p className={cn("mt-0.5 line-clamp-2 text-[0.78rem] leading-relaxed", n.unread ? "font-medium text-text" : "text-text-secondary")}>
                      “<EmojiText text={n.content_text} />”
                    </p>
                  ) : n.content && n.content !== meta.label && n.content !== n.aweme_title ? (
                    <p className="mt-0.5 line-clamp-2 text-[0.78rem] leading-relaxed text-text-secondary"><EmojiText text={n.content} /></p>
                  ) : null}
                  {n.aweme_title && (
                    <p className="mt-0.5 truncate text-[0.72rem] text-text-muted">作品：<EmojiText text={n.aweme_title} /></p>
                  )}
                  <div className="mt-0.5 text-[0.68rem] text-text-muted" title={fmtDateTime(n.create_time)}>
                    {n.create_time ? fmtAgo(n.create_time) : ""}
                  </div>
                </div>
                {n.cover && (
                  <img src={mediaProxyUrl(n.cover, "image")} alt={n.aweme_title || "作品封面"} title={n.aweme_id ? "打开作品" : undefined}
                    className="h-14 w-11 shrink-0 rounded-[8px] object-cover" loading="lazy" />
                )}
              </div>
            );
          })}
        </div>
      )}
      {hasMore && (
        <div className="mt-4 flex justify-center">
          <Button variant="outline" size="sm" onClick={() => void load(false)} disabled={loadingMore}>
            {loadingMore && <Loader2 className="h-3.5 w-3.5 animate-spin" />} 加载更早的通知
          </Button>
        </div>
      )}
    </div>
  );
}


// ── 私信媒体（v1.3.0）：按 kind 渲染、单条保存/另存为、批量导出、实时监听 ──

const KIND_LABEL: Record<string, string> = {
  text: "文本", image: "图片", video: "视频", voice: "语音",
  emoji: "表情", share: "分享", file: "文件", other: "其他",
};

function fmtDuration(ms: number): string {
  if (!ms || ms <= 0) return "";
  const total = Math.max(1, Math.round(ms / 1000));
  return `${Math.floor(total / 60)}:${String(total % 60).padStart(2, "0")}`;
}

function ListenBar() {
  const [status, setStatus] = useState<ListenStatus | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const refresh = useCallback(async () => {
    try {
      setStatus(await getListenStatus());
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "获取监听状态失败");
    }
  }, []);

  useEffect(() => { void refresh(); }, [refresh]);
  useEffect(() => {
    if (!status?.enabled) return;
    const t = setInterval(() => { void refresh(); }, 5000);
    return () => clearInterval(t);
  }, [status?.enabled, refresh]);

  const apply = async (enabled: boolean, autoSave: boolean) => {
    setBusy(true);
    try {
      setStatus(await setMessageListen(enabled, autoSave));
      setError("");
      await refresh();
    } catch (e) {
      toastErr(e, "设置监听失败");
      await refresh();
    } finally {
      setBusy(false);
    }
  };

  const enabled = Boolean(status?.enabled);
  const autoSave = Boolean(status?.auto_save);
  return (
    <div className="mb-3 rounded-[18px] border border-border bg-surface-solid/70 px-4 py-3.5 shadow-[var(--shadow-sm)]">
      <div className="flex flex-wrap items-center gap-x-5 gap-y-3">
        <div className="flex min-w-[220px] flex-1 items-start gap-3">
          <span className={cn("flex h-9 w-9 shrink-0 items-center justify-center rounded-[11px]",
            enabled ? "bg-accent-soft text-accent" : "bg-surface-raised text-text-muted")}>
            <Radio className="h-4.5 w-4.5" />
          </span>
          <div className="min-w-0">
            <div className="text-[0.86rem] font-semibold text-text">实时监听新私信</div>
            <p className="mt-0.5 flex items-start gap-1 text-[0.7rem] leading-relaxed text-text-muted">
              <ShieldCheck className="mt-px h-3 w-3 shrink-0" />
              只读你自己账号的新私信，媒体只存到本机、不上传任何服务器；默认关闭，关掉即停止。
            </p>
          </div>
        </div>
        <label className="flex items-center gap-2 text-[0.78rem] font-medium text-text">
          开启监听
          <Toggle checked={enabled} disabled={busy} label="开启监听" onChange={(v) => void apply(v, autoSave)} />
        </label>
        <label className="flex items-center gap-2 text-[0.78rem] font-medium text-text">
          媒体自动保存
          <Toggle checked={autoSave} disabled={busy} label="媒体自动保存" onChange={(v) => void apply(enabled, v)} />
        </label>
      </div>
      {error ? (
        <div className="mt-2.5 flex flex-wrap items-center gap-2 text-[0.72rem] text-danger">
          <span>监听状态获取失败：{error}</span>
          <button type="button" onClick={() => void refresh()} className="font-semibold underline cursor-pointer">重试</button>
        </div>
      ) : status && (
        <div className="mt-2.5 flex flex-wrap items-center gap-x-4 gap-y-1 text-[0.72rem] text-text-muted">
          <span className="flex items-center gap-1.5">
            <span className={cn("h-1.5 w-1.5 rounded-full", status.connected ? "bg-success" : "bg-text-muted/50")} />
            {enabled ? (status.connected ? "已连接，监听中" : "已开启，等待连接…") : "未开启"}
          </span>
          <span>已接收 {status.received} 条</span>
          <span>已自动保存 {status.saved} 个媒体</span>
          {status.last_error && <span className="text-danger">最近错误：{status.last_error}</span>}
        </div>
      )}
      {status && status.recent.length > 0 && (
        <div className="mt-2 space-y-1 border-t border-border/50 pt-2">
          {status.recent.slice(0, 5).map((r, i) => (
            <div key={`${r.conversation_id}-${r.create_time}-${i}`} className="flex items-center gap-2 text-[0.72rem] text-text-secondary">
              <Badge variant="outline" size="sm">{KIND_LABEL[r.kind] || r.kind || "消息"}</Badge>
              <span className="min-w-0 flex-1 truncate">{r.text || "（无文本）"}</span>
              {r.create_time > 0 && <span className="shrink-0 text-text-muted">{fmtAgo(r.create_time)}</span>}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function VoiceBlock({ msg }: { msg: ChatMessage }) {
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const [playing, setPlaying] = useState(false);
  const [progress, setProgress] = useState(0);
  const [durationMs, setDurationMs] = useState(msg.media?.duration_ms || 0);
  const url = msg.media?.url || "";
  if (!url) return <p className="text-[0.82rem] text-text-secondary">[语音消息，暂无可播放地址]</p>;
  const toggle = () => {
    const el = audioRef.current;
    if (!el) return;
    if (playing) { el.pause(); return; }
    pauseAllMediaElements(); // 全局单声：先停掉其他视频/语音
    void el.play().catch((e) => toastErr(e, "语音播放失败"));
  };
  return (
    <div className="flex items-center gap-2.5 px-1 py-0.5">
      <button
        type="button" onClick={toggle} title={playing ? "暂停" : "播放语音"}
        className="flex h-9 w-9 shrink-0 items-center justify-center rounded-full bg-accent text-white transition-transform active:scale-95 cursor-pointer"
      >
        {playing ? <Pause className="h-4 w-4" /> : <Play className="ml-0.5 h-4 w-4" />}
      </button>
      <div className="h-1.5 w-28 overflow-hidden rounded-full bg-black/10">
        <div className="h-full rounded-full bg-accent transition-[width]" style={{ width: `${Math.round(progress * 100)}%` }} />
      </div>
      <span className="text-[0.74rem] tabular-nums text-text-secondary">{fmtDuration(durationMs) || "语音"}</span>
      <audio
        ref={audioRef} src={mediaProxyUrl(url, "audio")} preload="metadata"
        onPlay={() => setPlaying(true)}
        onPause={() => setPlaying(false)}
        onEnded={() => { setPlaying(false); setProgress(0); }}
        onTimeUpdate={(e) => {
          const el = e.currentTarget;
          if (el.duration > 0) setProgress(el.currentTime / el.duration);
        }}
        onLoadedMetadata={(e) => {
          if (!durationMs && e.currentTarget.duration > 0) setDurationMs(e.currentTarget.duration * 1000);
        }}
      />
    </div>
  );
}

function VideoBlock({ msg }: { msg: ChatMessage }) {
  const [playing, setPlaying] = useState(false);
  const media = msg.media;
  const url = media?.url || "";
  if (!url) return <p className="text-[0.82rem] text-text-secondary">[视频消息，暂无可播放地址]</p>;
  if (playing) {
    return (
      <video
        src={mediaProxyUrl(url, "video")}
        poster={media?.cover ? mediaProxyUrl(media.cover, "image") : undefined}
        controls autoPlay playsInline preload="metadata"
        className="max-h-[360px] w-full max-w-[320px] rounded-[12px] bg-black object-contain"
        onEnded={() => setPlaying(false)}
      />
    );
  }
  return (
    <button
      type="button" title="播放视频"
      onClick={() => { pauseAllMediaElements(); setPlaying(true); }}
      className="group relative block overflow-hidden rounded-[12px] bg-black cursor-pointer"
    >
      {media?.cover ? (
        <img src={mediaProxyUrl(media.cover, "image")} alt="视频封面" loading="lazy"
          className="max-h-[320px] w-full max-w-[280px] object-cover" />
      ) : (
        <span className="flex h-[160px] w-[240px] items-center justify-center text-[0.78rem] text-white/70">视频消息</span>
      )}
      <span className="absolute inset-0 flex items-center justify-center bg-black/25 transition-colors group-hover:bg-black/35">
        <span className="flex h-12 w-12 items-center justify-center rounded-full bg-black/55 text-white">
          <Play className="ml-0.5 h-5 w-5" />
        </span>
      </span>
      {media && media.duration_ms > 0 && (
        <span className="absolute bottom-2 right-2 rounded-[6px] bg-black/60 px-1.5 py-0.5 text-[0.66rem] tabular-nums text-white">
          {fmtDuration(media.duration_ms)}
        </span>
      )}
    </button>
  );
}

function MessageRow({ msg, conv, saving, onSave, onSaveAs, onOpenImage }: {
  msg: ChatMessage; conv: Conversation; saving: boolean;
  onSave: (m: ChatMessage) => void; onSaveAs: (m: ChatMessage) => void; onOpenImage: (m: ChatMessage) => void;
}) {
  const media = msg.media;
  const canSave = Boolean(media?.url) && msg.kind !== "text";
  const awemeUrl = msg.aweme_url || (msg.aweme_id ? `https://www.douyin.com/video/${msg.aweme_id}` : "");

  let body: React.ReactNode;
  if (msg.kind === "image" || msg.kind === "emoji") {
    const src = media?.url || media?.cover || "";
    body = src ? (
      <button type="button" title="点击放大" onClick={() => onOpenImage(msg)} className="block cursor-zoom-in">
        <img src={mediaProxyUrl(src, "image")} alt={msg.kind === "emoji" ? "表情" : "图片"} loading="lazy"
          className={cn("rounded-[12px] object-contain", msg.kind === "emoji" ? "max-h-[140px] max-w-[140px]" : "max-h-[320px] max-w-[280px]")} />
      </button>
    ) : msg.kind === "emoji" ? (
      // 无表情图片地址：后端已把 [黑脸] 等映射为 Unicode，大号渲染
      <span className="block px-1 text-[2.4rem] leading-none" title="表情">
        <EmojiText text={msg.text || "😊"} emojiImages={msg.emoji_images} />
      </span>
    ) : <p className="text-[0.82rem] text-text-secondary">[{KIND_LABEL[msg.kind]}消息，暂无图片地址]</p>;
  } else if (msg.kind === "video") {
    body = <VideoBlock msg={msg} />;
  } else if (msg.kind === "voice") {
    body = <VoiceBlock msg={msg} />;
  } else if (msg.kind === "share") {
    body = (
      <div className="flex items-center gap-3">
        {media?.cover && (
          <img src={mediaProxyUrl(media.cover, "image")} alt="" loading="lazy"
            className="h-[72px] w-[54px] shrink-0 rounded-[9px] object-cover" />
        )}
        <div className="min-w-0">
          <p className="line-clamp-2 text-[0.82rem] font-medium leading-relaxed text-text"><EmojiText text={msg.text || "分享的作品"} emojiImages={msg.emoji_images} /></p>
          {awemeUrl && (
            <button type="button" onClick={() => void openExternalUrl(awemeUrl)}
              className="mt-1.5 flex items-center gap-1 text-[0.74rem] font-semibold text-accent hover:underline cursor-pointer">
              <ExternalLink className="h-3.5 w-3.5" /> 打开作品
            </button>
          )}
        </div>
      </div>
    );
  } else if (msg.kind === "file") {
    body = (
      <div className="flex items-center gap-3">
        <span className="flex h-10 w-10 shrink-0 items-center justify-center rounded-[11px] bg-accent-soft text-accent">
          <File className="h-5 w-5" />
        </span>
        <div className="min-w-0">
          <p className="truncate text-[0.82rem] font-medium text-text">{media?.file_name || msg.text || "文件"}</p>
          {media && media.size > 0 && <p className="text-[0.7rem] text-text-muted">{formatBytes(media.size)}</p>}
        </div>
      </div>
    );
  } else {
    body = (
      <p className={cn("whitespace-pre-wrap break-words text-[0.82rem] leading-relaxed",
        msg.is_self && msg.kind === "text" ? "text-white" : "text-text")}>
        {msg.text
          ? <EmojiText text={msg.text} emojiImages={msg.emoji_images} />
          : `[暂不支持显示的消息${msg.message_type ? `（类型 ${msg.message_type}）` : ""}]`}
      </p>
    );
  }

  const isPlainText = msg.kind === "text";
  // 发送者头像：自己/对方都显示；后端没补到时单聊对方用会话头像兜底
  const senderAvatar = msg.sender_avatar
    || (!msg.is_self && !conv.is_group ? conv.avatar : "");
  const senderName = msg.sender_nickname
    || (msg.is_self ? "我" : conv.is_group ? "" : conv.nickname);
  return (
    <div className={cn("flex items-start gap-2.5", msg.is_self ? "flex-row-reverse" : "flex-row")}>
      <Avatar src={senderAvatar} name={senderName || "?"} className="mt-0.5 h-9 w-9" />
      <div className="min-w-0 max-w-[72%]">
        {conv.is_group && !msg.is_self && senderName && (
          <div className="mb-1 truncate text-[0.68rem] font-medium text-text-muted">{senderName}</div>
        )}
        <div className={cn("rounded-[16px]",
          isPlainText ? "px-3.5 py-2.5" : "p-2",
          msg.is_self
            ? isPlainText ? "rounded-br-[6px] bg-accent" : "rounded-br-[6px] bg-accent-soft"
            : "rounded-bl-[6px] bg-surface-raised")}>
          {body}
          {!isPlainText && msg.kind !== "share" && msg.kind !== "emoji" && msg.text && (
            <p className="mt-1.5 whitespace-pre-wrap break-words px-1 text-[0.78rem] leading-relaxed text-text-secondary"><EmojiText text={msg.text} emojiImages={msg.emoji_images} /></p>
          )}
        </div>
        <div className={cn("mt-1 flex flex-wrap items-center gap-x-2.5 gap-y-0.5", msg.is_self && "justify-end")}>
          {msg.create_time > 0 && <span className="text-[0.62rem] text-text-muted">{fmtDateTime(msg.create_time)}</span>}
          {canSave && (
            <>
              <button type="button" disabled={saving} onClick={() => onSave(msg)}
                className="flex items-center gap-1 text-[0.68rem] font-medium text-accent hover:underline disabled:opacity-50 cursor-pointer">
                {saving ? <Loader2 className="h-3 w-3 animate-spin" /> : <Download className="h-3 w-3" />}
                {saving ? "保存中…" : "保存"}
              </button>
              <button type="button" disabled={saving} onClick={() => onSaveAs(msg)}
                className="flex items-center gap-1 text-[0.68rem] font-medium text-text-muted hover:text-accent hover:underline disabled:opacity-50 cursor-pointer">
                <FolderDown className="h-3 w-3" /> 另存为
              </button>
            </>
          )}
        </div>
      </div>
    </div>
  );
}

interface ExportState { convId: string; jobId: string; status: ExportStatus | null; running: boolean }

function ChatTypeBadge({ conv }: { conv: Conversation }) {
  if (conv.is_group) {
    return (
      <span className="flex shrink-0 items-center gap-1 rounded-full bg-accent-soft px-1.5 py-0.5 text-[0.64rem] font-bold text-accent">
        <Users className="h-3 w-3" />群聊{conv.member_count > 2 ? ` · ${conv.member_count}人` : ""}
      </span>
    );
  }
  return (
    <span className="flex shrink-0 items-center gap-1 rounded-full bg-surface-raised px-1.5 py-0.5 text-[0.64rem] font-bold text-text-muted">
      <User className="h-3 w-3" />单聊
    </span>
  );
}

function ConvAvatar({ conv, className }: { conv: Conversation; className?: string }) {
  // 群聊无群头像：成员头像拼宫格（最多 9 张），不再是占位图标（v1.3.4）
  if (conv.is_group && !conv.avatar && conv.member_avatars.length > 0) {
    const avatars = conv.member_avatars.slice(0, 9);
    const cols = avatars.length <= 1 ? 1 : avatars.length <= 4 ? 2 : 3;
    return (
      <span
        className={cn("grid shrink-0 overflow-hidden rounded-full bg-surface-raised", className)}
        style={{ gridTemplateColumns: `repeat(${cols}, 1fr)` }}
        title={conv.group_name ? `群聊「${conv.group_name}」` : "群聊"}
      >
        {avatars.map((src, i) => (
          <img key={`${src}-${i}`} src={mediaProxyUrl(src, "image")} alt="" loading="lazy"
            className="h-full w-full object-cover" />
        ))}
      </span>
    );
  }
  if (conv.is_group && !conv.avatar) {
    return (
      <span className={cn("flex shrink-0 items-center justify-center rounded-full bg-accent-soft text-accent", className)}
        title={conv.group_name ? `群聊「${conv.group_name}」` : "群聊"}>
        <Users className="h-1/2 w-1/2" />
      </span>
    );
  }
  return (
    <span className="relative shrink-0">
      <Avatar src={conv.avatar} name={conv.display_name || conv.nickname} className={className} />
      {conv.is_group && (
        <span className="absolute -bottom-1 -right-1 flex h-4 w-4 items-center justify-center rounded-full border border-surface-solid bg-accent-soft text-accent">
          <Users className="h-2.5 w-2.5" />
        </span>
      )}
    </span>
  );
}

function MessagesPanel({ onUnreadTotal }: { onUnreadTotal?: (total: number) => void }) {
  const [convs, setConvs] = useState<Conversation[]>([]);
  const [chatFilter, setChatFilter] = useState<"all" | "single" | "group">("all");
  const [unreadTotal, setUnreadTotal] = useState(0);
  const [unreadMutedTotal, setUnreadMutedTotal] = useState(0);
  const [selected, setSelected] = useState<Conversation | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [cursor, setCursor] = useState("");
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [loadingEarlier, setLoadingEarlier] = useState(false);
  const [error, setError] = useState("");
  const [historyError, setHistoryError] = useState("");
  const [savingId, setSavingId] = useState("");
  const [saveDir, setSaveDir] = useState(() => {
    try { return localStorage.getItem("doucang-msg-save-dir") || ""; } catch { return ""; }
  });
  const [saveAsMsg, setSaveAsMsg] = useState<ChatMessage | null>(null);
  const [saveAsDir, setSaveAsDir] = useState("");
  const [lightbox, setLightbox] = useState<ChatMessage | null>(null);
  const [exportState, setExportState] = useState<ExportState | null>(null);
  // 回复框（v1.4.12）：草稿/发送中/表情面板/首发确认（写操作先提醒小号测）
  const [draft, setDraft] = useState("");
  const [sending, setSending] = useState(false);
  const [emojiOpen, setEmojiOpen] = useState(false);
  const [sendAcked, setSendAcked] = useState(false);
  const [confirmSendOpen, setConfirmSendOpen] = useState(false);
  const draftRef = useRef<HTMLTextAreaElement | null>(null);

  const scrollRef = useRef<HTMLDivElement | null>(null);
  const scrollModeRef = useRef<"bottom" | "prepend" | null>(null);
  const prependHeightRef = useRef(0);
  const exportTimerRef = useRef<ReturnType<typeof setInterval> | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const { items, unreadTotal: total, unreadMutedTotal: mutedTotal } = await getConversations();
      setConvs(items);
      setUnreadTotal(total);
      setUnreadMutedTotal(mutedTotal);
      onUnreadTotal?.(total);
      useAppStore.getState().setDmUnreadCount(total);
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "获取私信会话失败");
    } finally {
      setLoading(false);
    }
  }, [onUnreadTotal]);

  useEffect(() => { void load(); }, [load]);
  useEffect(() => () => {
    pauseAllMediaElements();
    if (exportTimerRef.current) clearInterval(exportTimerRef.current);
  }, []);

  // 消息变化后定位：打开会话滚到底；加载更早消息保持原阅读位置
  useEffect(() => {
    const el = scrollRef.current;
    if (!el || !scrollModeRef.current) return;
    if (scrollModeRef.current === "bottom") el.scrollTop = el.scrollHeight;
    else el.scrollTop += el.scrollHeight - prependHeightRef.current;
    scrollModeRef.current = null;
  }, [messages]);

  const openConv = async (conv: Conversation) => {
    pauseAllMediaElements(); // 切换会话停掉正在播放的视频/语音
    setDraft("");
    setEmojiOpen(false);
    setSelected(conv);
    setMessages([]);
    setCursor("");
    setHasMore(false);
    setHistoryError("");
    setLoadingHistory(true);
    try {
      const page = await getMessageHistory(conv);
      scrollModeRef.current = "bottom";
      setMessages(page.messages);
      setCursor(page.cursor);
      setHasMore(page.hasMore);
    } catch (e) {
      setHistoryError(e instanceof Error ? e.message : "获取对话记录失败");
    } finally {
      setLoadingHistory(false);
    }
  };

  const loadEarlier = async () => {
    if (!selected || loadingEarlier || !hasMore) return;
    setLoadingEarlier(true);
    try {
      const page = await getMessageHistory(selected, { cursor });
      prependHeightRef.current = scrollRef.current?.scrollHeight || 0;
      scrollModeRef.current = "prepend";
      setMessages((cur) => {
        const seen = new Set(cur.map((m) => `${m.id}-${m.index}`));
        return [...page.messages.filter((m) => !seen.has(`${m.id}-${m.index}`)), ...cur];
      });
      setCursor(page.cursor);
      setHasMore(page.hasMore);
      setHistoryError("");
    } catch (e) {
      setHistoryError(e instanceof Error ? e.message : "加载更早消息失败");
    } finally {
      setLoadingEarlier(false);
    }
  };

  const insertDraft = (snippet: string) => {
    const el = draftRef.current;
    if (!el) { setDraft((d) => d + snippet); return; }
    const start = el.selectionStart ?? draft.length;
    const end = el.selectionEnd ?? draft.length;
    const next = draft.slice(0, start) + snippet + draft.slice(end);
    setDraft(next);
    requestAnimationFrame(() => {
      el.focus();
      const pos = start + snippet.length;
      el.setSelectionRange(pos, pos);
    });
  };

  const doSend = async () => {
    if (!selected || sending) return;
    const text = draft;
    if (!text.trim()) return;
    if (text.length > 1000) { toastErr(new Error("消息太长，抖音文本私信上限 1000 字，请分段发送")); return; }
    const conv = selected;
    const clientId = `local-${Date.now()}-${Math.random().toString(36).slice(2, 8)}`;
    const optimistic: ChatMessage = {
      id: clientId, server_message_id: "", index: "", message_type: "7", type: "7",
      kind: "text", text: renderEmojiText(text), sender_uid: "", sender_sec_uid: "",
      sender_nickname: "", sender_avatar: "", emoji_images: null, is_self: true,
      create_time: Date.now(), media: null, aweme_id: "", aweme_url: "", raw: {},
    };
    setSending(true);
    scrollModeRef.current = "bottom";
    setMessages((cur) => [...cur, optimistic]);
    try {
      const res = await sendMessage(conv, text, clientId);
      setDraft("");
      setEmojiOpen(false);
      if (res.note) toastOk(`已发送（${res.note}）`);
      // 回读历史对账：服务端消息替换乐观消息，已加载的更早页保留
      try {
        const page = await getMessageHistory(conv);
        scrollModeRef.current = "bottom";
        setMessages((cur) => {
          const freshIds = new Set(page.messages.map((m) => `${m.id}-${m.index}`));
          const older = cur.filter((m) => m.id !== clientId && !freshIds.has(`${m.id}-${m.index}`));
          return [...older, ...page.messages];
        });
        setCursor(page.cursor);
        setHasMore(page.hasMore);
      } catch { /* 回读失败不算发送失败，乐观消息先留着 */ }
      void load();
    } catch (e) {
      setMessages((cur) => cur.filter((m) => m.id !== clientId));
      toastErr(e, "发送失败");
    } finally {
      setSending(false);
    }
  };

  const requestSend = () => {
    if (!draft.trim() || sending) return;
    if (!sendAcked) { setConfirmSendOpen(true); return; }
    void doSend();
  };

  const rememberDir = (dir: string) => {
    setSaveDir(dir);
    try { localStorage.setItem("doucang-msg-save-dir", dir); } catch { /* 忽略 */ }
  };

  const handleSave = async (msg: ChatMessage, dir?: string) => {
    const url = msg.media?.url || "";
    if (!url) { toastErr(new Error("这条消息没有可保存的媒体地址")); return; }
    setSavingId(msg.id);
    try {
      const res = await saveMessageMedia({
        url, kind: msg.kind,
        file_name: msg.media?.file_name || undefined,
        save_dir: (dir ?? saveDir).trim() || undefined,
        conversation_name: selected?.nickname,
        message_id: msg.server_message_id || msg.id,
        create_time: msg.create_time || undefined,
      });
      const where = res.path || res.file_name || "下载目录";
      toastOk(`已保存到 ${where}${res.note ? `（${res.note}）` : ""}`);
    } catch (e) {
      toastErr(e, "保存失败");
    } finally {
      setSavingId("");
    }
  };

  const openSaveAs = (msg: ChatMessage) => {
    setSaveAsDir(saveDir);
    setSaveAsMsg(msg);
  };

  const startExport = async () => {
    if (!selected || exportState?.running) return;
    const conv = selected;
    try {
      const { job_id } = await exportConversationMedia(conv, saveDir.trim() || undefined);
      if (!job_id) throw new Error("后端未返回导出任务 ID");
      setExportState({ convId: conv.id, jobId: job_id, status: null, running: true });
      const poll = async () => {
        try {
          const st = await getExportStatus(job_id);
          const terminal = /done|complete|finished|success|error|failed|cancel/i.test(st.status)
            || (st.total > 0 && st.done >= st.total);
          setExportState({ convId: conv.id, jobId: job_id, status: st, running: !terminal });
          if (terminal) {
            if (exportTimerRef.current) clearInterval(exportTimerRef.current);
            if (/error|failed|cancel/i.test(st.status)) {
              toastErr(new Error(st.message || "批量导出失败"));
            } else {
              toastOk(`批量导出完成：保存 ${st.saved} · 跳过 ${st.skipped} · 失败 ${st.failed}${st.dir ? `，目录 ${st.dir}` : ""}`);
            }
          }
        } catch (e) {
          if (exportTimerRef.current) clearInterval(exportTimerRef.current);
          setExportState((cur) => (cur ? { ...cur, running: false } : cur));
          toastErr(e, "查询导出进度失败");
        }
      };
      void poll();
      exportTimerRef.current = setInterval(() => { void poll(); }, 1500);
    } catch (e) {
      toastErr(e, "启动批量导出失败");
    }
  };

  const exportForSelected = exportState && selected && exportState.convId === selected.id ? exportState : null;
  const exportPct = exportForSelected?.status && exportForSelected.status.total > 0
    ? Math.min(100, Math.round((exportForSelected.status.done / exportForSelected.status.total) * 100))
    : 0;
  const groupCount = convs.filter((c) => c.is_group).length;
  const singleCount = convs.length - groupCount;
  const visibleConvs = chatFilter === "all" ? convs
    : convs.filter((c) => c.chat_type === chatFilter);

  return (
    <div>
      <ListenBar />
      <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1 rounded-[12px] border border-border bg-surface-solid/70 p-1">
          {([["all", "全部", convs.length], ["single", "单聊", singleCount], ["group", "群聊", groupCount]] as const).map(([key, label, count]) => (
            <button
              key={key} type="button" onClick={() => setChatFilter(key)}
              className={cn("flex h-7 items-center gap-1.5 rounded-[9px] px-3 text-[0.78rem] font-semibold transition-colors cursor-pointer",
                chatFilter === key ? "bg-accent-soft text-accent" : "text-text-muted hover:text-text")}
            >
              {key === "group" ? <Users className="h-3.5 w-3.5" /> : key === "single" ? <User className="h-3.5 w-3.5" /> : null}
              {label}
              <span className="text-[0.68rem] tabular-nums opacity-75">{count}</span>
            </button>
          ))}
        </div>
        <span className="text-[0.8rem] text-text-muted">
          {convs.length > 0 ? `共 ${convs.length} 个会话（单聊 ${singleCount} · 群聊 ${groupCount}）${unreadTotal > 0 ? ` · 未屏蔽未读 ${unreadTotal}` : ""}${unreadMutedTotal > 0 ? ` · 已屏蔽未读 ${unreadMutedTotal}（不计角标）` : ""} · 可回复文字/表情，可保存媒体` : "可回复文字/表情，可保存媒体"}
        </span>
        <Button variant="outline" size="sm" onClick={() => void load()} disabled={loading}>
          <RefreshCw className={loading ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"} /> 刷新会话
        </Button>
      </div>
      <ErrorBanner message={error} onRetry={() => void load()} />
      {loading && convs.length === 0 ? (
        <div className="flex items-center justify-center gap-2 py-16 text-[0.85rem] text-text-muted">
          <Loader2 className="h-4 w-4 animate-spin" /> 正在加载私信会话…
        </div>
      ) : convs.length === 0 && !error ? (
        <EmptyBox title="暂无私信会话" desc="抖音私信接口可能受登录态或风控影响；若后端返回错误，上面会直接显示原因。" />
      ) : (
        <div className="grid gap-3 lg:grid-cols-[340px_1fr]">
          <div className="max-h-[640px] overflow-y-auto rounded-[18px] border border-border bg-surface-solid/70 shadow-[var(--shadow-sm)]">
            {visibleConvs.length === 0 ? (
              <div className="px-4 py-10 text-center text-[0.8rem] text-text-muted">
                {chatFilter === "group" ? "暂无群聊会话" : chatFilter === "single" ? "暂无单聊会话" : "暂无会话"}
              </div>
            ) : visibleConvs.map((c) => (
              <button
                key={c.id} type="button" onClick={() => void openConv(c)}
                className={cn("flex w-full items-center gap-3 px-4 py-3 text-left transition-colors cursor-pointer hover:bg-surface-raised",
                  selected?.id === c.id && "bg-accent-soft/60")}
              >
                <ConvAvatar conv={c} className="h-11 w-11" />
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-1.5">
                    <span className="min-w-0 truncate text-[0.85rem] font-semibold text-text">
                      {c.remark_name || (c.is_group ? (c.group_name || c.display_name) : (c.display_name || c.nickname))}
                    </span>
                    {c.remark_name && c.nickname && c.remark_name !== c.nickname && (
                      <span className="min-w-0 truncate text-[0.68rem] text-text-muted">({c.nickname})</span>
                    )}
                    <ChatTypeBadge conv={c} />
                    {c.is_muted && (
                      <span className="flex shrink-0 items-center text-text-muted" title="已设为免打扰，未读不计入角标">
                        <BellOff className="h-3.5 w-3.5" />
                      </span>
                    )}
                    {c.unread_count > 0 && (c.is_muted || c.is_group ? (
                      // v1.4.5 样式互换：群聊未读灰色低调（免打扰灰逻辑不变）；
                      // 个人单聊未读才红色醒目
                      <span className="flex h-4 min-w-4 shrink-0 items-center justify-center rounded-full bg-text-muted/25 px-1 text-[0.62rem] font-bold leading-none text-text-muted"
                        title={c.is_muted ? `${c.unread_count} 条未读（已屏蔽，不计角标）` : `${c.unread_count} 条群聊未读`}>
                        {c.unread_count > 99 ? "99+" : c.unread_count}
                      </span>
                    ) : (
                      <span className="flex h-5 min-w-5 shrink-0 items-center justify-center rounded-full bg-red-500 px-1.5 text-[0.68rem] font-bold leading-none text-white shadow-[0_0_0_2px_rgba(239,68,68,0.25)]"
                        title={`${c.unread_count} 条个人消息未读`}>
                        {c.unread_count > 99 ? "99+" : c.unread_count}
                      </span>
                    ))}
                  </span>
                  <span className="mt-0.5 block truncate text-[0.74rem] text-text-muted">{c.last_message ? renderEmojiText(c.last_message) : "暂无消息预览"}</span>
                </span>
                {c.last_time > 0 && <span className="shrink-0 text-[0.66rem] text-text-muted">{fmtAgo(c.last_time)}</span>}
              </button>
            ))}
          </div>

          <div className="flex min-h-[420px] flex-col rounded-[18px] border border-border bg-surface-solid/70 shadow-[var(--shadow-sm)]">
            {!selected ? (
              <div className="flex flex-1 items-center justify-center px-6 text-center text-[0.82rem] text-text-muted">
                选择左侧会话查看对话记录并回复（可保存图片/视频/语音）
              </div>
            ) : (
              <>
                <div className="flex flex-wrap items-center gap-3 border-b border-border/60 px-4 py-3">
                  <ConvAvatar conv={selected} className="h-9 w-9" />
                  <div className="min-w-0 flex-1">
                    <div className="flex items-center gap-1.5">
                      <span className="min-w-0 truncate text-[0.88rem] font-semibold text-text">
                        {selected.remark_name || (selected.is_group ? (selected.group_name || selected.display_name) : (selected.display_name || selected.nickname))}
                      </span>
                      <ChatTypeBadge conv={selected} />
                    </div>
                    <div className="text-[0.68rem] text-text-muted">
                      {selected.is_group
                        ? `群聊对话${selected.member_count > 2 ? ` · ${selected.member_count} 位成员` : ""} · 历史范围以接口实际返回为准`
                        : "单聊对话 · 历史范围以接口实际返回为准"}
                    </div>
                  </div>
                  <input
                    value={saveDir} onChange={(e) => rememberDir(e.target.value)}
                    placeholder="保存目录（留空=下载目录）" title="单条保存与批量导出共用的保存目录，留空使用默认下载目录"
                    className="h-8 w-[190px] rounded-[9px] border border-border bg-background-soft px-2.5 text-[0.74rem] text-text outline-none focus:border-accent"
                  />
                  <Button variant="outline" size="sm" disabled={Boolean(exportState?.running)} onClick={() => void startExport()}>
                    {exportState?.running ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FolderDown className="h-3.5 w-3.5" />}
                    {exportState?.running ? "导出中…" : "批量导出全部媒体"}
                  </Button>
                </div>
                {exportForSelected && (
                  <div className="border-b border-border/60 px-4 py-2.5">
                    <div className="flex flex-wrap items-center gap-x-3 gap-y-1 text-[0.72rem] text-text-secondary">
                      <span className="font-medium">
                        {exportForSelected.running ? "正在导出全部媒体…" : "批量导出已结束"}
                      </span>
                      {exportForSelected.status ? (
                        <span>
                          已保存 {exportForSelected.status.saved} · 跳过 {exportForSelected.status.skipped} ·
                          失败 {exportForSelected.status.failed} / 共 {exportForSelected.status.total}
                        </span>
                      ) : <span>正在统计媒体数量…</span>}
                      {exportForSelected.status?.dir && (
                        <span className="break-all text-text-muted">目录：{exportForSelected.status.dir}</span>
                      )}
                      {!exportForSelected.running && exportForSelected.status?.message && (
                        <span className="text-text-muted">{exportForSelected.status.message}</span>
                      )}
                    </div>
                    <div className="mt-1.5 h-1.5 overflow-hidden rounded-full bg-surface-raised">
                      <div className="h-full rounded-full bg-accent transition-[width]" style={{ width: `${exportPct}%` }} />
                    </div>
                  </div>
                )}
                <div ref={scrollRef} className="max-h-[560px] flex-1 overflow-y-auto px-4 py-4">
                  <ErrorBanner message={historyError} onRetry={() => void openConv(selected)} />
                  {loadingHistory ? (
                    <div className="flex items-center justify-center gap-2 py-14 text-[0.82rem] text-text-muted">
                      <Loader2 className="h-4 w-4 animate-spin" /> 正在加载对话…
                    </div>
                  ) : messages.length === 0 && !historyError ? (
                    <div className="py-14 text-center text-[0.82rem] text-text-muted">这个会话暂无可显示的消息</div>
                  ) : (
                    <>
                      <div className="mb-3 flex flex-col items-center gap-1">
                        {hasMore ? (
                          <Button variant="outline" size="sm" onClick={() => void loadEarlier()} disabled={loadingEarlier}>
                            {loadingEarlier && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
                            {loadingEarlier ? "加载中…" : "加载更早消息"}
                          </Button>
                        ) : messages.length > 0 ? (
                          <span className="text-[0.68rem] text-text-muted">已到接口返回的最早一条</span>
                        ) : null}
                        <span className="text-[0.66rem] text-text-muted">能翻到多早以抖音接口实际返回为准，过期媒体可能已失效</span>
                      </div>
                      <div className="space-y-3">
                        {messages.map((m) => (
                          <MessageRow
                            key={`${m.id}-${m.index}`} msg={m} conv={selected} saving={savingId === m.id}
                            onSave={(msg) => void handleSave(msg)}
                            onSaveAs={openSaveAs}
                            onOpenImage={setLightbox}
                          />
                        ))}
                      </div>
                    </>
                  )}
                </div>
                {/* 回复框（v1.4.12）：文字+表情真发；图片/视频上传链未经
                    真机验证，禁用并说明，不做假按钮 */}
                <div className="border-t border-border/60 px-4 py-3">
                  {emojiOpen && (
                    <div className="mb-2 rounded-[12px] border border-border bg-background-soft p-2">
                      <div className="grid grid-cols-8 gap-1">
                        {PICKER_EMOJI_NAMES.map((name) => (
                          <button key={name} type="button" title={`[${name}]`}
                            onClick={() => insertDraft(`[${name}]`)}
                            className="flex h-9 items-center justify-center rounded-[8px] text-[1.15rem] transition-colors hover:bg-surface-raised cursor-pointer">
                            {DOUYIN_EMOJI[name] || "😊"}
                          </button>
                        ))}
                      </div>
                      <div className="mt-1 flex flex-wrap gap-1 border-t border-border/50 pt-1.5">
                        {PICKER_UNICODE.map((e) => (
                          <button key={e} type="button" title={e}
                            onClick={() => insertDraft(e)}
                            className="flex h-8 w-8 items-center justify-center rounded-[8px] text-[1.05rem] transition-colors hover:bg-surface-raised cursor-pointer">
                            {e}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}
                  <div className="flex items-end gap-2">
                    <div className="flex shrink-0 flex-col gap-1">
                      <button type="button" title="表情"
                        onClick={() => setEmojiOpen((v) => !v)}
                        className={cn("flex h-9 w-9 items-center justify-center rounded-[10px] border border-border transition-colors cursor-pointer",
                          emojiOpen ? "bg-accent-soft text-accent" : "text-text-muted hover:text-text")}>
                        <Smile className="h-4.5 w-4.5" />
                      </button>
                      <div className="flex gap-1">
                        <button type="button" disabled
                          title="图片发送暂未开通：抖音媒体上传链未经真机验证，不做假按钮，请在抖音 App/网页版发图片"
                          className="flex h-8 w-[17px] items-center justify-center rounded-[8px] border border-border text-text-muted opacity-40 cursor-not-allowed">
                          <ImageIcon className="h-3.5 w-3.5" />
                        </button>
                        <button type="button" disabled
                          title="视频发送暂未开通：抖音媒体上传链未经真机验证，不做假按钮，请在抖音 App/网页版发视频"
                          className="flex h-8 w-[17px] items-center justify-center rounded-[8px] border border-border text-text-muted opacity-40 cursor-not-allowed">
                          <Video className="h-3.5 w-3.5" />
                        </button>
                      </div>
                    </div>
                    <textarea
                      ref={draftRef} value={draft} rows={2}
                      onChange={(e) => setDraft(e.target.value)}
                      onKeyDown={(e) => {
                        if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                          e.preventDefault();
                          requestSend();
                        }
                      }}
                      placeholder={selected.has_ticket
                        ? `回复${selected.is_group ? "群聊" : ""}…（Enter 发送，Shift+Enter 换行）`
                        : "这个会话暂无发送凭据，请先点「刷新会话」再打开回复"}
                      disabled={sending || !selected.has_ticket}
                      className="min-h-[64px] flex-1 resize-y rounded-[12px] border border-border bg-background-soft px-3 py-2 text-[0.85rem] leading-relaxed text-text outline-none focus:border-accent disabled:opacity-50"
                    />
                    <Button size="sm" className="h-9 shrink-0"
                      disabled={sending || !draft.trim() || !selected.has_ticket}
                      onClick={requestSend}>
                      {sending ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Send className="h-3.5 w-3.5" />}
                      {sending ? "发送中…" : "发送"}
                    </Button>
                  </div>
                  <div className="mt-1.5 flex flex-wrap items-center justify-between gap-2 text-[0.66rem] text-text-muted">
                    <span>图片/视频发送暂未开通（抖音上传链未经真机验证，不做假按钮），请在抖音 App/网页版发；文字与表情可直接回复。</span>
                    <span className={cn("tabular-nums", draft.length > 1000 && "font-bold text-danger")}>
                      {draft.length}/1000
                    </span>
                  </div>
                </div>
              </>
            )}
          </div>
        </div>
      )}

      {/* 首发确认（v1.4.12）：发送是写操作，本次打开软件只提醒一次 */}
      <Dialog open={confirmSendOpen} onOpenChange={setConfirmSendOpen}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>发送私信确认</DialogTitle>
            <DialogDescription>
              这会以你当前登录的抖音账号真实发出一条私信。发送功能刚上线、
              尚未真机验证，建议先用小号给自己发一条测试，确认对方能收到、
              没有风控提示，再正常使用。不要连点发送。
            </DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="ghost" size="sm" onClick={() => setConfirmSendOpen(false)}>取消</Button>
            <Button size="sm" onClick={() => {
              setConfirmSendOpen(false);
              setSendAcked(true);
              void doSend();
            }}>
              <Send className="h-3.5 w-3.5" /> 确认发送
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 另存为：桌面端无目录选择桥接，用可编辑路径（留空=下载目录） */}
      <Dialog open={Boolean(saveAsMsg)} onOpenChange={(open) => { if (!open) setSaveAsMsg(null); }}>
        <DialogContent className="max-w-md">
          <DialogHeader>
            <DialogTitle>另存为</DialogTitle>
            <DialogDescription>
              把这条{KIND_LABEL[saveAsMsg?.kind || ""] || "媒体"}消息保存到指定目录；留空则保存到默认下载目录。
            </DialogDescription>
          </DialogHeader>
          <input
            value={saveAsDir} onChange={(e) => setSaveAsDir(e.target.value)} autoFocus
            placeholder="例如 D:\私信媒体（留空=下载目录）"
            className="h-10 w-full rounded-[10px] border border-border bg-background-soft px-3 text-[0.85rem] text-text outline-none focus:border-accent"
          />
          <DialogFooter>
            <Button variant="ghost" size="sm" onClick={() => setSaveAsMsg(null)}>取消</Button>
            <Button size="sm" disabled={!saveAsMsg || savingId === saveAsMsg.id}
              onClick={() => {
                if (!saveAsMsg) return;
                rememberDir(saveAsDir.trim());
                const msg = saveAsMsg;
                setSaveAsMsg(null);
                void handleSave(msg, saveAsDir);
              }}>
              <Download className="h-3.5 w-3.5" /> 保存到此目录
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      {/* 图片/表情放大 */}
      <Dialog open={Boolean(lightbox)} onOpenChange={(open) => { if (!open) setLightbox(null); }}>
        <DialogContent className="max-w-2xl">
          <DialogHeader>
            <DialogTitle>{lightbox?.kind === "emoji" ? "表情" : "图片"}</DialogTitle>
            <DialogDescription>
              {lightbox && lightbox.create_time > 0 ? fmtDateTime(lightbox.create_time) : "私信图片"}
            </DialogDescription>
          </DialogHeader>
          {lightbox && (lightbox.media?.url || lightbox.media?.cover) && (
            <img src={mediaProxyUrl(lightbox.media.url || lightbox.media.cover, "image")} alt=""
              className="max-h-[68vh] w-full rounded-[12px] object-contain" />
          )}
          <DialogFooter>
            <Button variant="ghost" size="sm"
              onClick={() => lightbox && void openExternalUrl(mediaProxyUrl(lightbox.media?.url || lightbox.media?.cover || "", "image"))}>
              <ExternalLink className="h-3.5 w-3.5" /> 新窗口打开
            </Button>
            <Button variant="outline" size="sm" disabled={!lightbox}
              onClick={() => { if (lightbox) { const m = lightbox; setLightbox(null); openSaveAs(m); } }}>
              <FolderDown className="h-3.5 w-3.5" /> 另存为
            </Button>
            <Button size="sm" disabled={!lightbox || savingId === lightbox.id}
              onClick={() => lightbox && void handleSave(lightbox)}>
              {lightbox && savingId === lightbox.id
                ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
              保存
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </div>
  );
}
