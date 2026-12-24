import { useCallback, useEffect, useState } from "react";
import { Download, FileSpreadsheet, Flame, ImageDown, Loader2, MessageCircle, Send, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { getComments, mediaProxyUrl, type CommentInfo } from "@/lib/tauri";
import { cn, formatNumber } from "@/lib/utils";
import {
  actionComment, downloadCommentImages, exportCommentsCsv, fmtAgo, getHotComments, type HotComment,
} from "@/lib/v12-api";
import { Avatar, EmptyBox, ErrorBanner, RiskHint, toastErr, toastOk } from "./shared";
import { EmojiText } from "@/lib/emoji-text";

/** 评论工具条：导出 CSV / 热评排行 / 评论图片批量下载（播放器评论区与详情评论区共用） */
export function CommentToolsBar({ awemeId, compact = false }: { awemeId: string; compact?: boolean }) {
  const [busy, setBusy] = useState("");
  const [hot, setHot] = useState<HotComment[] | null>(null);
  const [hotLoading, setHotLoading] = useState(false);

  const run = async (key: string, fn: () => Promise<string>) => {
    if (busy) return;
    setBusy(key);
    try {
      toastOk(await fn());
    } catch (e) {
      toastErr(e);
    } finally {
      setBusy("");
    }
  };

  const openHot = async () => {
    setHot([]);
    setHotLoading(true);
    try {
      setHot(await getHotComments(awemeId));
    } catch (e) {
      toastErr(e, "获取热评失败");
      setHot(null);
    } finally {
      setHotLoading(false);
    }
  };

  const btnCls = compact
    ? "flex h-7 shrink-0 items-center gap-1 rounded-full bg-white/[0.07] px-2.5 text-[0.64rem] font-semibold text-white/75 transition-colors hover:bg-white/[0.14] hover:text-white disabled:opacity-50 cursor-pointer"
    : undefined;

  return (
    <>
      <div className={cn("flex flex-wrap items-center gap-1.5", !compact && "gap-2")}>
        <button
          type="button" disabled={Boolean(busy)} className={btnCls}
          title="把该作品评论导出为 CSV 文件"
          onClick={() => void run("export", () => exportCommentsCsv(awemeId))}
        >
          {compact ? (
            <>{busy === "export" ? <Loader2 className="h-3 w-3 animate-spin" /> : <FileSpreadsheet className="h-3 w-3" />} 导出CSV</>
          ) : (
            <Button variant="outline" size="sm" asChild><span>{busy === "export" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <FileSpreadsheet className="h-3.5 w-3.5" />} 导出 CSV</span></Button>
          )}
        </button>
        <button
          type="button" disabled={Boolean(busy)} className={btnCls}
          title="按点赞数看热评排行"
          onClick={() => void openHot()}
        >
          {compact ? (
            <><Flame className="h-3 w-3" /> 热评</>
          ) : (
            <Button variant="outline" size="sm" asChild><span><Flame className="h-3.5 w-3.5" /> 热评排行</span></Button>
          )}
        </button>
        <button
          type="button" disabled={Boolean(busy)} className={btnCls}
          title="批量下载评论区图片到本地"
          onClick={() => void run("images", async () => {
            const res = await downloadCommentImages(awemeId);
            return res.message ? String(res.message) : "评论图片已开始下载";
          })}
        >
          {compact ? (
            <>{busy === "images" ? <Loader2 className="h-3 w-3 animate-spin" /> : <ImageDown className="h-3 w-3" />} 评论图片</>
          ) : (
            <Button variant="outline" size="sm" asChild><span>{busy === "images" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ImageDown className="h-3.5 w-3.5" />} 评论图片下载</span></Button>
          )}
        </button>
      </div>

      <Dialog open={hot !== null} onOpenChange={(open) => { if (!open) setHot(null); }}>
        <DialogContent className="max-w-lg">
          <DialogHeader>
            <DialogTitle className="flex items-center gap-2"><Flame className="h-4.5 w-4.5 text-accent" /> 热评排行</DialogTitle>
          </DialogHeader>
          <div className="max-h-[60vh] overflow-y-auto pr-1">
            {hotLoading ? (
              <div className="flex items-center justify-center gap-2 py-12 text-[0.82rem] text-text-muted">
                <Loader2 className="h-4 w-4 animate-spin" /> 正在统计热评…
              </div>
            ) : !hot || hot.length === 0 ? (
              <EmptyBox title="暂无热评数据" desc="该作品可能还没有评论，或后端未返回热评。" />
            ) : (
              <div className="space-y-1">
                {hot.map((c, i) => (
                  <div key={c.cid || i} className="flex items-start gap-3 rounded-[13px] px-3 py-2.5 hover:bg-surface-raised">
                    <span className={cn("flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[0.72rem] font-[800]",
                      i === 0 ? "bg-accent text-white" : i < 3 ? "bg-accent-soft text-accent" : "bg-surface-raised text-text-muted")}>
                      {i + 1}
                    </span>
                    <Avatar src={c.avatar} name={c.nickname} className="h-8 w-8" />
                    <div className="min-w-0 flex-1">
                      <div className="text-[0.74rem] font-semibold text-text">{c.nickname}
                        {c.create_time > 0 && <span className="ml-2 font-normal text-text-muted">{fmtAgo(c.create_time)}</span>}
                      </div>
                      <p className="mt-0.5 whitespace-pre-wrap break-words text-[0.8rem] leading-relaxed text-text-secondary"><EmojiText text={c.text} /></p>
                    </div>
                    <span className="shrink-0 text-[0.72rem] font-semibold text-accent">♥ {formatNumber(c.digg_count)}</span>
                  </div>
                ))}
              </div>
            )}
          </div>
        </DialogContent>
      </Dialog>
    </>
  );
}

interface ReplyTarget { cid: string; nickname: string }

/** 详情评论区：列表 + 发表/回复输入框 + 评论工具条 */
export function CommentSection({ awemeId }: { awemeId: string }) {
  const [comments, setComments] = useState<CommentInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState("");
  const [cursor, setCursor] = useState(0);
  const [hasMore, setHasMore] = useState(false);
  const [draft, setDraft] = useState("");
  const [replyTarget, setReplyTarget] = useState<ReplyTarget | null>(null);
  const [submitting, setSubmitting] = useState(false);

  const load = useCallback(async (reset: boolean) => {
    if (reset) setLoading(true); else setLoadingMore(true);
    try {
      const res = await getComments(awemeId, 20, reset ? 0 : cursor);
      if (!res.success) throw new Error(res.message || "获取评论失败");
      const incoming = res.comments || [];
      setComments((cur) => (reset ? incoming : [...cur, ...incoming.filter((c) => !cur.some((x) => x.cid === c.cid))]));
      setCursor(Number(res.cursor || 0));
      setHasMore(Boolean(res.has_more));
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "获取评论失败");
    } finally {
      setLoading(false);
      setLoadingMore(false);
    }
  }, [awemeId, cursor]);

  useEffect(() => {
    setComments([]);
    setReplyTarget(null);
    setDraft("");
    void load(true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [awemeId]);

  const submit = async () => {
    const text = draft.trim();
    if (!text || submitting) return;
    setSubmitting(true);
    try {
      const res = await actionComment({
        aweme_id: awemeId, text,
        reply_id: replyTarget?.cid || "",
      });
      toastOk(res.message ? String(res.message) : replyTarget ? "回复已发表" : "评论已发表");
      setDraft("");
      setReplyTarget(null);
      void load(true);
    } catch (e) {
      toastErr(e, "发表失败");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="min-w-0">
      <div className="mb-2 flex flex-wrap items-center justify-between gap-2">
        <div className="flex items-center gap-1.5 text-[0.72rem] font-bold uppercase tracking-wider text-text-muted">
          <MessageCircle className="h-3.5 w-3.5 text-accent" /> 评论区
        </div>
        <CommentToolsBar awemeId={awemeId} />
      </div>

      {/* 发表 / 回复 */}
      <div className="rounded-[14px] border border-border bg-white/[0.02] p-3">
        {replyTarget && (
          <div className="mb-2 flex items-center gap-2 rounded-[9px] bg-accent-soft px-2.5 py-1.5 text-[0.72rem] text-accent">
            <span className="min-w-0 flex-1 truncate">回复 {replyTarget.nickname}</span>
            <button type="button" aria-label="取消回复" onClick={() => setReplyTarget(null)}
              className="rounded-full p-0.5 hover:bg-accent/15 cursor-pointer"><X className="h-3.5 w-3.5" /></button>
          </div>
        )}
        <div className="flex items-end gap-2">
          <textarea
            value={draft}
            onChange={(e) => setDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); void submit(); }
            }}
            rows={2}
            placeholder={replyTarget ? `回复 ${replyTarget.nickname}…` : "写下你的评论…（Enter 发送）"}
            className="min-h-[44px] flex-1 resize-none rounded-[11px] border border-border bg-background-soft px-3 py-2 text-[0.82rem] leading-relaxed text-text outline-none focus:border-accent"
          />
          <Button size="sm" disabled={!draft.trim() || submitting} onClick={() => void submit()} className="h-11 px-4">
            {submitting ? <Loader2 className="h-4 w-4 animate-spin" /> : <Send className="h-4 w-4" />}
            {replyTarget ? "回复" : "发表"}
          </Button>
        </div>
        <RiskHint className="mt-2.5" text="评论由你手动发表。请勿短时间内密集评论/回复，频繁操作可能触发抖音风控验证。" />
      </div>

      <div className="mt-3">
        <ErrorBanner message={error} onRetry={() => void load(true)} />
        {loading && comments.length === 0 ? (
          <div className="flex items-center justify-center gap-2 py-10 text-[0.8rem] text-text-muted">
            <Loader2 className="h-4 w-4 animate-spin" /> 正在加载评论…
          </div>
        ) : comments.length === 0 && !error ? (
          <div className="py-8 text-center text-[0.8rem] text-text-muted">暂无评论，来发表第一条吧</div>
        ) : (
          <div className="space-y-1">
            {comments.map((c) => (
              <div key={c.cid} className="flex gap-2.5 rounded-[13px] px-2 py-2.5 hover:bg-white/[0.03]">
                <Avatar src={c.user?.avatar_thumb} name={c.user?.nickname} className="h-9 w-9" />
                <div className="min-w-0 flex-1">
                  <div className="flex flex-wrap items-baseline gap-x-2">
                    <span className="text-[0.78rem] font-semibold text-text">{c.user?.nickname || "抖音用户"}</span>
                    <span className="text-[0.66rem] text-text-muted">{c.create_time ? fmtAgo(c.create_time * 1000) : ""}{c.ip_label ? ` · ${c.ip_label}` : ""}</span>
                  </div>
                  {c.text && <p className="mt-0.5 whitespace-pre-wrap break-words text-[0.82rem] leading-relaxed text-text-secondary"><EmojiText text={c.text} emojiImages={c.emoji_images} /></p>}
                  {c.sticker_url && (
                    <img src={mediaProxyUrl(c.sticker_url, "image")} alt="评论图片" className="mt-1.5 max-h-32 rounded-[10px] object-contain" loading="lazy" />
                  )}
                  <div className="mt-1.5 flex items-center gap-3 text-[0.7rem] text-text-muted">
                    <span>♥ {formatNumber(c.digg_count || 0)}</span>
                    {(c.reply_comment_total || 0) > 0 && <span>{c.reply_comment_total} 条回复</span>}
                    <button
                      type="button"
                      className="font-semibold text-accent hover:underline cursor-pointer"
                      onClick={() => setReplyTarget({ cid: c.cid, nickname: c.user?.nickname || "抖音用户" })}
                    >
                      回复
                    </button>
                  </div>
                </div>
              </div>
            ))}
          </div>
        )}
        {hasMore && (
          <div className="mt-3 flex justify-center">
            <Button variant="outline" size="sm" disabled={loadingMore} onClick={() => void load(false)}>
              {loadingMore ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
              加载更多评论
            </Button>
          </div>
        )}
      </div>
    </div>
  );
}
