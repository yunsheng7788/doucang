import { useCallback, useEffect, useRef, useState } from "react";
import { CheckSquare, Download, Hash, Loader2, Music, Pause, Play, Search, ShieldCheck, Square } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { VideoCard, VIDEO_CARD_GRID_CLASS } from "@/components/search/video-card";
import { VideoDetailModal } from "@/components/modals/video-detail";
import { FullscreenPlayer } from "@/components/player/lazy-fullscreen-player";
import { useDownloads } from "@/hooks/use-downloads";
import { useSearchStore } from "@/stores/search-store";
import { markSearchVerifyDone, mediaProxyUrl, openVerifyBrowser, type VideoInfo } from "@/lib/tauri";
import { videoAuthorToUserInfo } from "@/lib/video-author";
import { formatDuration, formatNumber } from "@/lib/utils";
import { searchMusic, searchTopics, searchVideos, type MusicItem, type TopicItem } from "@/lib/v12-api";
import { EmptyBox, ErrorBanner } from "./shared";

export type SearchExtraKind = "videos" | "topics" | "music";

const META: Record<SearchExtraKind, { label: string; placeholder: string }> = {
  videos: { label: "视频", placeholder: "输入关键词搜索视频" },
  topics: { label: "话题", placeholder: "输入关键词搜索话题" },
  music: { label: "音乐", placeholder: "输入歌名 / 歌手搜索音乐" },
};

export function SearchExtraPanel({ kind, initialKeyword }: { kind: SearchExtraKind; initialKeyword?: string }) {
  const [keyword, setKeyword] = useState(initialKeyword || "");
  const [submitted, setSubmitted] = useState("");
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState("");
  const [verifyUrl, setVerifyUrl] = useState("");
  const [verifying, setVerifying] = useState(false);
  const [videos, setVideos] = useState<VideoInfo[]>([]);
  const [topics, setTopics] = useState<TopicItem[]>([]);
  const [musics, setMusics] = useState<MusicItem[]>([]);
  const [cursor, setCursor] = useState("");
  const [hasMore, setHasMore] = useState(false);
  const [selectedIds, setSelectedIds] = useState<Set<string>>(new Set());
  const [detail, setDetail] = useState<VideoInfo | null>(null);
  const [playerIndex, setPlayerIndex] = useState<number | null>(null);
  const [authorLoadingId, setAuthorLoadingId] = useState<string | null>(null);
  const { downloadVideo, downloadBatch } = useDownloads();
  const openUser = useSearchStore((s) => s.openUser);
  const requestRef = useRef(0);

  const run = useCallback(async (kw: string, reset: boolean) => {
    const keywordTrim = kw.trim();
    if (!keywordTrim) return;
    const req = ++requestRef.current;
    if (reset) { setLoading(true); setSubmitted(keywordTrim); } else setLoadingMore(true);
    try {
      if (kind === "videos") {
        const data = await searchVideos(keywordTrim, reset ? undefined : cursor || undefined);
        if (req !== requestRef.current) return;
        setVideos((cur) => {
          if (reset) return data.videos;
          const seen = new Set(cur.map((v) => v.aweme_id));
          return [...cur, ...data.videos.filter((v) => !seen.has(v.aweme_id))];
        });
        setCursor(data.cursor);
        setHasMore(data.hasMore);
      } else if (kind === "topics") {
        const data = await searchTopics(keywordTrim);
        if (req !== requestRef.current) return;
        setTopics(data);
      } else {
        const data = await searchMusic(keywordTrim);
        if (req !== requestRef.current) return;
        setMusics(data);
      }
      setError("");
      setVerifyUrl("");
    } catch (e) {
      if (req === requestRef.current) {
        setError(e instanceof Error ? e.message : `搜索${META[kind].label}失败`);
        const err = e as Error & { need_verify?: boolean; verify_url?: string };
        setVerifyUrl(err.need_verify
          ? err.verify_url || `https://www.douyin.com/search/${encodeURIComponent(keywordTrim)}?type=${kind === "videos" ? "video" : "general"}`
          : "");
      }
    } finally {
      if (req === requestRef.current) { setLoading(false); setLoadingMore(false); }
    }
  }, [kind, cursor]);

  // 从用户搜索切过来时，若已有关键词自动搜一次
  useEffect(() => {
    if (initialKeyword?.trim()) void run(initialKeyword, true);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [kind]);

  const toggleSelected = (id: string) => setSelectedIds((cur) => {
    const next = new Set(cur);
    if (next.has(id)) next.delete(id); else next.add(id);
    return next;
  });
  const selectedVideos = videos.filter((v) => selectedIds.has(v.aweme_id));

  const openAuthor = async (video: VideoInfo) => {
    const user = videoAuthorToUserInfo(video);
    if (!user || authorLoadingId) return;
    setAuthorLoadingId(video.aweme_id);
    try { await openUser(user); } finally { setAuthorLoadingId(null); }
  };

  const resultCount = kind === "videos" ? videos.length : kind === "topics" ? topics.length : musics.length;

  return (
    <div>
      <section className="mb-4 rounded-[20px] bg-surface-solid/78 p-5 shadow-[0_18px_52px_rgba(0,0,0,0.16),inset_0_0_0_1px_rgba(255,255,255,0.04)]">
        <div className="mb-4 flex items-center justify-between gap-3">
          <div className="flex items-center gap-2">
            <Search className="h-4 w-4 text-accent" />
            <h3 className="text-[0.95rem] font-semibold text-text">搜索{META[kind].label}</h3>
          </div>
          {submitted && resultCount > 0 && <Badge variant="secondary">{resultCount} 个结果</Badge>}
        </div>
        <div className="flex items-center gap-2">
          <input
            value={keyword}
            onChange={(e) => setKeyword(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") void run(keyword, true); }}
            placeholder={META[kind].placeholder}
            className="h-12 min-w-0 flex-1 rounded-[14px] border border-border bg-background-soft px-4 text-[0.9rem] text-text outline-none focus:border-accent"
          />
          <Button onClick={() => void run(keyword, true)} disabled={loading || !keyword.trim()} className="h-12 px-5">
            {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />}
            搜索
          </Button>
        </div>
        {error && verifyUrl ? (
          <div className="mt-3 flex flex-col gap-3 rounded-[16px] bg-warning-soft px-3.5 py-3 text-warning shadow-[inset_0_0_0_1px_rgba(245,158,11,0.22)] sm:flex-row sm:items-center sm:justify-between">
            <div className="flex min-w-0 items-start gap-3">
              <div className="flex h-9 w-9 shrink-0 items-center justify-center rounded-[11px] bg-warning/15">
                <ShieldCheck className="h-4.5 w-4.5" />
              </div>
              <div className="min-w-0">
                <div className="text-[0.82rem] font-semibold text-text">搜索被抖音人机验证拦下</div>
                <div className="mt-0.5 text-[0.74rem] leading-relaxed text-text-secondary">
                  点「打开验证窗口」完成一次验证，关窗后自动重试；网页版在浏览器完成验证后点「已完成验证」。
                </div>
              </div>
            </div>
            <div className="flex shrink-0 flex-wrap items-center gap-2">
              <Button size="sm" disabled={loading || verifying} onClick={() => void (async () => {
                setVerifying(true);
                try {
                  const result = await openVerifyBrowser(verifyUrl, submitted || keyword);
                  if (result.success) {
                    await markSearchVerifyDone();
                    await run(submitted || keyword, true);
                  }
                } finally { setVerifying(false); }
              })()}>
                {verifying ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <ShieldCheck className="h-3.5 w-3.5" />}
                {verifying ? "等待验证完成…" : "打开验证窗口"}
              </Button>
              <Button size="sm" variant="success-outline" disabled={loading || verifying}
                onClick={() => void (async () => {
                  await markSearchVerifyDone();
                  await run(submitted || keyword, true);
                })()}>
                已完成验证
              </Button>
            </div>
          </div>
        ) : error ? (
          <div className="mt-3"><ErrorBanner message={error} onRetry={() => void run(submitted || keyword, true)} /></div>
        ) : null}
      </section>

      {loading && resultCount === 0 ? (
        <div className="flex items-center justify-center gap-2 py-16 text-[0.85rem] text-text-muted">
          <Loader2 className="h-4 w-4 animate-spin" /> 正在搜索{META[kind].label}…
        </div>
      ) : !submitted ? (
        <EmptyBox title={`输入关键词搜索${META[kind].label}`} desc={kind === "videos" ? "搜索结果可勾选批量下载，也可点开播放、点赞、收藏。" : undefined} />
      ) : resultCount === 0 && !error ? (
        <EmptyBox title={`没有找到相关${META[kind].label}`} desc="换个关键词试试；若频繁无结果，可能是登录态或风控问题。" />
      ) : kind === "videos" ? (
        <>
          <div className="mb-3 flex flex-wrap items-center gap-2">
            <Button variant="outline" size="sm" onClick={() => setSelectedIds(new Set(videos.map((v) => v.aweme_id)))}>
              <CheckSquare className="h-3.5 w-3.5" /> 全选本页
            </Button>
            <Button variant="ghost" size="sm" onClick={() => setSelectedIds(new Set())} disabled={selectedIds.size === 0}>
              <Square className="h-3.5 w-3.5" /> 清空选择
            </Button>
            <Button
              size="sm" disabled={selectedVideos.length === 0}
              onClick={() => void downloadBatch(selectedVideos, `搜索「${submitted}」`)}
            >
              <Download className="h-3.5 w-3.5" /> 批量下载选中（{selectedVideos.length}）
            </Button>
            <span className="text-[0.72rem] text-text-muted">点卡片左上角勾选框选择，点封面播放</span>
          </div>
          <div className={VIDEO_CARD_GRID_CLASS}>
            {videos.map((video, i) => (
              <div key={video.aweme_id} className="relative">
                <VideoCard
                  video={video}
                  index={i}
                  selected={selectedIds.has(video.aweme_id)}
                  onSelect={() => setPlayerIndex(i)}
                  onDetail={setDetail}
                  onDownload={(v) => void downloadVideo(v)}
                  onAuthor={(v) => void openAuthor(v)}
                  authorLoading={authorLoadingId === video.aweme_id}
                />
                <button
                  type="button"
                  aria-label={selectedIds.has(video.aweme_id) ? "取消选择" : "选择这个视频"}
                  onClick={(e) => { e.stopPropagation(); toggleSelected(video.aweme_id); }}
                  className={`absolute left-2.5 top-2.5 z-30 flex h-7 w-7 items-center justify-center rounded-[9px] border backdrop-blur-md transition-colors cursor-pointer ${
                    selectedIds.has(video.aweme_id)
                      ? "border-accent bg-accent text-white"
                      : "border-white/30 bg-black/45 text-white/85 hover:bg-black/65"
                  }`}
                >
                  {selectedIds.has(video.aweme_id) ? <CheckSquare className="h-4 w-4" /> : <Square className="h-4 w-4" />}
                </button>
              </div>
            ))}
          </div>
          {hasMore && (
            <div className="mt-6 flex justify-center">
              <Button variant="outline" onClick={() => void run(submitted, false)} disabled={loadingMore}>
                {loadingMore && <Loader2 className="h-4 w-4 animate-spin" />} 加载更多
              </Button>
            </div>
          )}
        </>
      ) : kind === "topics" ? (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(300px,1fr))] gap-3">
          {topics.map((t) => (
            <button
              key={t.id} type="button"
              onClick={() => { setKeyword(t.name); }}
              className="flex items-start gap-3 rounded-[18px] border border-border bg-surface-solid/70 p-4 text-left shadow-[var(--shadow-sm)] transition-shadow hover:shadow-[var(--shadow-md)] cursor-pointer"
              title="点击填入话题名，可切到视频 tab 搜相关视频"
            >
              {t.cover ? (
                <img src={mediaProxyUrl(t.cover, "image")} alt={t.name} className="h-12 w-12 shrink-0 rounded-[13px] object-cover" loading="lazy" />
              ) : (
                <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-[13px] bg-accent-soft text-accent"><Hash className="h-5 w-5" /></span>
              )}
              <span className="min-w-0 flex-1">
                <span className="block truncate text-[0.92rem] font-semibold text-text">#{t.name}</span>
                {t.desc && <span className="mt-0.5 line-clamp-2 block text-[0.74rem] leading-relaxed text-text-secondary">{t.desc}</span>}
                <span className="mt-1.5 block text-[0.7rem] text-text-muted">
                  {t.view_count > 0 && `${formatNumber(t.view_count)} 次播放`}
                  {t.view_count > 0 && t.video_count > 0 && " · "}
                  {t.video_count > 0 && `${formatNumber(t.video_count)} 个视频`}
                </span>
              </span>
            </button>
          ))}
        </div>
      ) : (
        <MusicList musics={musics} />
      )}

      <FullscreenPlayer
        key={playerIndex ?? "closed"}
        videos={videos}
        initialIndex={playerIndex ?? 0}
        open={playerIndex !== null}
        onClose={() => setPlayerIndex(null)}
        onDownload={(v) => downloadVideo(v)}
        onShowDetail={(v) => { setPlayerIndex(null); setDetail(v); }}
        onAuthor={(v) => { setPlayerIndex(null); void openAuthor(v); }}
      />
      <VideoDetailModal
        video={detail}
        open={Boolean(detail)}
        onOpenChange={(open) => { if (!open) setDetail(null); }}
        onDownload={(v) => downloadVideo(v)}
      />
    </div>
  );
}

function MusicList({ musics }: { musics: MusicItem[] }) {
  const [playingId, setPlayingId] = useState<string>("");
  const audioRef = useRef<HTMLAudioElement | null>(null);
  const toggle = (m: MusicItem) => {
    if (!m.play_url) return;
    if (playingId === m.id) {
      audioRef.current?.pause();
      setPlayingId("");
      return;
    }
    if (audioRef.current) {
      audioRef.current.src = mediaProxyUrl(m.play_url, "audio");
      void audioRef.current.play().catch(() => setPlayingId(""));
    }
    setPlayingId(m.id);
  };
  return (
    <div className="overflow-hidden rounded-[18px] border border-border bg-surface-solid/70 shadow-[var(--shadow-sm)]">
      <audio ref={audioRef} onEnded={() => setPlayingId("")} />
      {musics.map((m, i) => (
        <div key={`${m.id}-${i}`} className={`flex items-center gap-3 px-4 py-3 ${i > 0 ? "border-t border-border/50" : ""}`}>
          {m.cover ? (
            <img src={mediaProxyUrl(m.cover, "image")} alt={m.title} className="h-11 w-11 shrink-0 rounded-[11px] object-cover" loading="lazy" />
          ) : (
            <span className="flex h-11 w-11 shrink-0 items-center justify-center rounded-[11px] bg-accent-soft text-accent"><Music className="h-5 w-5" /></span>
          )}
          <div className="min-w-0 flex-1">
            <div className="truncate text-[0.88rem] font-semibold text-text">{m.title}</div>
            <div className="truncate text-[0.72rem] text-text-muted">
              {m.author || "未知作者"}
              {m.duration > 0 && ` · ${formatDuration(m.duration > 10000 ? m.duration / 1000 : m.duration)}`}
              {m.use_count > 0 && ` · ${formatNumber(m.use_count)} 人使用`}
            </div>
          </div>
          <Button variant="outline" size="sm" disabled={!m.play_url} onClick={() => toggle(m)}>
            {playingId === m.id ? <Pause className="h-3.5 w-3.5" /> : <Play className="h-3.5 w-3.5" />}
            {m.play_url ? (playingId === m.id ? "暂停" : "试听") : "无音频"}
          </Button>
        </div>
      ))}
    </div>
  );
}
