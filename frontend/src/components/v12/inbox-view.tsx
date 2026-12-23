import { useCallback, useEffect, useState } from "react";
import { AtSign, Bell, BellRing, Heart, Loader2, MessageCircle, MessageSquareText, RefreshCw, Star, UserPlus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { useAppStore } from "@/stores/app-store";
import { useSearchStore } from "@/stores/search-store";
import { mediaProxyUrl } from "@/lib/tauri";
import { cn } from "@/lib/utils";
import {
  fmtAgo, fmtDateTime, getConversations, getMessageHistory, getNoticesV12,
  type ChatMessage, type Conversation, type NoticeRow,
} from "@/lib/v12-api";
import { Avatar, EmptyBox, ErrorBanner, PageHeader } from "./shared";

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
  return (
    <div className="mx-auto w-full max-w-[1120px]">
      <PageHeader icon={BellRing} title="通知与私信" desc="点赞、评论、关注通知与私信会话（私信为只读查看）">
        <div className="flex items-center gap-1 rounded-[12px] border border-border bg-surface-solid/70 p-1">
          {([["notices", "通知", Bell], ["messages", "私信", MessageSquareText]] as const).map(([key, label, Icon]) => (
            <button
              key={key} type="button" onClick={() => setTab(key)}
              className={cn("flex h-8 items-center gap-1.5 rounded-[9px] px-3.5 text-[0.8rem] font-semibold transition-colors cursor-pointer",
                tab === key ? "bg-accent-soft text-accent" : "text-text-muted hover:text-text")}
            >
              <Icon className="h-3.5 w-3.5" /> {label}
            </button>
          ))}
        </div>
      </PageHeader>
      {tab === "notices" ? <NoticesPanel /> : <MessagesPanel />}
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

  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <span className="text-[0.8rem] text-text-muted">{items.length > 0 ? `共 ${items.length} 条通知` : ""}</span>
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
              <div key={`${n.id}-${i}`} className={cn("flex items-center gap-3 px-4 py-3", i > 0 && "border-t border-border/50", !n.has_read && "bg-accent-soft/40")}>
                <button
                  type="button" className="relative shrink-0 cursor-pointer" title="进入对方主页"
                  onClick={() => n.actor_sec_uid && void openUser({ sec_uid: n.actor_sec_uid, nickname: n.actor_name } as never)}
                >
                  <Avatar src={n.actor_avatar} name={n.actor_name} className="h-11 w-11" />
                  <span className={cn("absolute -bottom-1 -right-1 flex h-5 w-5 items-center justify-center rounded-full border-2 border-surface-solid", meta.tone)}>
                    <Icon className="h-2.5 w-2.5" />
                  </span>
                </button>
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-baseline gap-x-2">
                    <span className="text-[0.85rem] font-semibold text-text">{n.actor_name}</span>
                    <span className="text-[0.78rem] text-text-secondary">{meta.label}</span>
                    {!n.has_read && <span className="h-1.5 w-1.5 rounded-full bg-accent" />}
                  </div>
                  {n.content && n.content !== meta.label && (
                    <p className="mt-0.5 line-clamp-2 text-[0.78rem] leading-relaxed text-text-secondary">{n.content}</p>
                  )}
                  <div className="mt-0.5 text-[0.68rem] text-text-muted" title={fmtDateTime(n.create_time)}>
                    {n.create_time ? fmtAgo(n.create_time) : ""}
                  </div>
                </div>
                {n.cover && (
                  <img src={mediaProxyUrl(n.cover, "image")} alt="" className="h-14 w-11 shrink-0 rounded-[8px] object-cover" loading="lazy" />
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

function MessagesPanel() {
  const [convs, setConvs] = useState<Conversation[]>([]);
  const [selected, setSelected] = useState<Conversation | null>(null);
  const [messages, setMessages] = useState<ChatMessage[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [error, setError] = useState("");
  const [historyError, setHistoryError] = useState("");

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const list = await getConversations();
      setConvs(list);
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "获取私信会话失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const openConv = async (conv: Conversation) => {
    setSelected(conv);
    setMessages([]);
    setHistoryError("");
    setLoadingHistory(true);
    try {
      setMessages(await getMessageHistory(conv));
    } catch (e) {
      setHistoryError(e instanceof Error ? e.message : "获取对话记录失败");
    } finally {
      setLoadingHistory(false);
    }
  };

  return (
    <div>
      <div className="mb-3 flex items-center justify-between">
        <span className="text-[0.8rem] text-text-muted">{convs.length > 0 ? `共 ${convs.length} 个会话 · 只读查看，不发送消息` : "只读查看，不发送消息"}</span>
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
            {convs.map((c) => (
              <button
                key={c.id} type="button" onClick={() => void openConv(c)}
                className={cn("flex w-full items-center gap-3 px-4 py-3 text-left transition-colors cursor-pointer hover:bg-surface-raised",
                  selected?.id === c.id && "bg-accent-soft/60")}
              >
                <Avatar src={c.avatar} name={c.nickname} className="h-11 w-11" />
                <span className="min-w-0 flex-1">
                  <span className="flex items-center gap-2">
                    <span className="truncate text-[0.85rem] font-semibold text-text">{c.nickname}</span>
                    {c.unread_count > 0 && <Badge variant="default" size="sm">{c.unread_count}</Badge>}
                  </span>
                  <span className="mt-0.5 block truncate text-[0.74rem] text-text-muted">{c.last_message || "暂无消息预览"}</span>
                </span>
                {c.last_time > 0 && <span className="shrink-0 text-[0.66rem] text-text-muted">{fmtAgo(c.last_time)}</span>}
              </button>
            ))}
          </div>

          <div className="flex min-h-[420px] flex-col rounded-[18px] border border-border bg-surface-solid/70 shadow-[var(--shadow-sm)]">
            {!selected ? (
              <div className="flex flex-1 items-center justify-center px-6 text-center text-[0.82rem] text-text-muted">
                选择左侧会话查看对话记录（只读）
              </div>
            ) : (
              <>
                <div className="flex items-center gap-3 border-b border-border/60 px-4 py-3">
                  <Avatar src={selected.avatar} name={selected.nickname} className="h-9 w-9" />
                  <div>
                    <div className="text-[0.88rem] font-semibold text-text">{selected.nickname}</div>
                    <div className="text-[0.68rem] text-text-muted">只读对话查看</div>
                  </div>
                </div>
                <div className="max-h-[560px] flex-1 overflow-y-auto px-4 py-4">
                  <ErrorBanner message={historyError} onRetry={() => void openConv(selected)} />
                  {loadingHistory ? (
                    <div className="flex items-center justify-center gap-2 py-14 text-[0.82rem] text-text-muted">
                      <Loader2 className="h-4 w-4 animate-spin" /> 正在加载对话…
                    </div>
                  ) : messages.length === 0 && !historyError ? (
                    <div className="py-14 text-center text-[0.82rem] text-text-muted">这个会话暂无可显示的消息</div>
                  ) : (
                    <div className="space-y-3">
                      {messages.map((m) => (
                        <div key={m.id} className={cn("flex", m.is_self ? "justify-end" : "justify-start")}>
                          <div className={cn("max-w-[75%] rounded-[16px] px-3.5 py-2.5",
                            m.is_self ? "rounded-br-[6px] bg-accent text-white" : "rounded-bl-[6px] bg-surface-raised text-text")}>
                            <p className="whitespace-pre-wrap break-words text-[0.82rem] leading-relaxed">{m.text}</p>
                            {m.create_time > 0 && (
                              <div className={cn("mt-1 text-[0.62rem]", m.is_self ? "text-white/70" : "text-text-muted")}>
                                {fmtDateTime(m.create_time)}
                              </div>
                            )}
                          </div>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              </>
            )}
          </div>
        </div>
      )}
    </div>
  );
}
