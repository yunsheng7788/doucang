import { useCallback, useEffect, useState } from "react";
import { Loader2, Newspaper, RefreshCw } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { VideoCard, VIDEO_CARD_GRID_CLASS } from "@/components/search/video-card";
import { VideoDetailModal } from "@/components/modals/video-detail";
import { FullscreenPlayer } from "@/components/player/lazy-fullscreen-player";
import { useDownloads } from "@/hooks/use-downloads";
import { useSearchStore } from "@/stores/search-store";
import { videoAuthorToUserInfo } from "@/lib/video-author";
import type { VideoInfo } from "@/lib/tauri";
import { getFollowingFeed } from "@/lib/v12-api";
import { EmptyBox, ErrorBanner, PageHeader } from "./shared";

export function FollowingFeedView() {
  const { downloadVideo } = useDownloads();
  const openUser = useSearchStore((s) => s.openUser);
  const [videos, setVideos] = useState<VideoInfo[]>([]);
  const [cursor, setCursor] = useState("");
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState("");
  const [detail, setDetail] = useState<VideoInfo | null>(null);
  const [playerIndex, setPlayerIndex] = useState<number | null>(null);
  const [authorLoadingId, setAuthorLoadingId] = useState<string | null>(null);
  const [scope, setScope] = useState<"all" | "friends">("all");

  const load = useCallback(async (reset: boolean) => {
    if (reset) setLoading(true); else setLoadingMore(true);
    try {
      const data = await getFollowingFeed(reset ? undefined : cursor || undefined, scope, reset);
      setVideos((cur) => {
        if (reset) return data.videos;
        const seen = new Set(cur.map((v) => v.aweme_id));
        return [...cur, ...data.videos.filter((v) => !seen.has(v.aweme_id))];
      });
      setCursor(data.cursor);
      setHasMore(data.hasMore);
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载关注动态失败");
    } finally {
      setLoading(false);
      setLoadingMore(false);
    }
  }, [cursor, scope]);

  useEffect(() => { void load(true); }, [scope]); // eslint-disable-line react-hooks/exhaustive-deps // eslint-disable-line react-hooks/exhaustive-deps

  const openAuthor = async (video: VideoInfo) => {
    const user = videoAuthorToUserInfo(video);
    if (!user || authorLoadingId) return;
    setAuthorLoadingId(video.aweme_id);
    try { await openUser(user); } finally { setAuthorLoadingId(null); }
  };

  return (
    <div className="mx-auto w-full max-w-[1200px]">
      <PageHeader icon={Newspaper} title="关注动态" desc="你关注的作者最近发布的作品，按时间排列">
        {videos.length > 0 && <Badge variant="secondary">{videos.length} 个作品</Badge>}
        <Button variant="outline" size="sm" onClick={() => void load(true)} disabled={loading}>
          <RefreshCw className={loading ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"} /> 刷新
        </Button>
      </PageHeader>

      <div className="mb-4 flex gap-2">
        {([["all", "全部关注"], ["friends", "好友（互关）"]] as const).map(([key, label]) => (
          <Button key={key} size="sm" variant={scope === key ? "default" : "outline"}
            onClick={() => { setVideos([]); setCursor(""); setScope(key); }}>
            {label}
          </Button>
        ))}
      </div>

      <ErrorBanner message={error} onRetry={() => void load(true)} />

      {loading && videos.length === 0 ? (
        <div className="flex items-center justify-center gap-2 py-16 text-[0.85rem] text-text-muted">
          <Loader2 className="h-4 w-4 animate-spin" /> 正在加载关注动态…
        </div>
      ) : videos.length === 0 && !error ? (
        <EmptyBox title="暂时没有关注动态" desc="关注一些作者后，他们的新作会出现在这里。也可以把喜欢的作者加入「订阅监控」自动下载。" />
      ) : (
        <>
          <div className={VIDEO_CARD_GRID_CLASS}>
            {videos.map((video, i) => (
              <VideoCard
                key={video.aweme_id}
                video={video}
                index={i}
                onSelect={() => setPlayerIndex(i)}
                onDetail={setDetail}
                onDownload={(v) => void downloadVideo(v)}
                onAuthor={(v) => void openAuthor(v)}
                authorLoading={authorLoadingId === video.aweme_id}
              />
            ))}
          </div>
          {hasMore && (
            <div className="mt-6 flex justify-center">
              <Button variant="outline" onClick={() => void load(false)} disabled={loadingMore}>
                {loadingMore && <Loader2 className="h-4 w-4 animate-spin" />}
                加载更多动态
              </Button>
            </div>
          )}
        </>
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
