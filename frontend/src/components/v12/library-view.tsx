import { useCallback, useEffect, useMemo, useState } from "react";
import { ArrowDownWideNarrow, ArrowUpNarrowWide, Copy, FolderOpen, Image as ImageIcon, LibraryBig, Loader2, Music, Play, RefreshCw, Search, Trash2, Video, X } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Dialog, DialogContent, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { localFileAssetUrl, mediaProxyUrl, openFileLocation } from "@/lib/tauri";
import { cn, formatBytes, formatDuration } from "@/lib/utils";
import {
  cleanLibraryDuplicates, deleteLibraryItem, fmtDateTime, getLibrary, getLibraryStats,
  type LibraryItem, type LibraryStats,
} from "@/lib/v12-api";
import { ConfirmHost, EmptyBox, ErrorBanner, PageHeader, toastErr, toastOk, type ConfirmReq } from "./shared";

type SortKey = "date" | "size" | "title";

function mediaKind(item: LibraryItem): "video" | "image" | "audio" | "other" {
  const t = `${item.media_type} ${item.path}`.toLowerCase();
  if (/image|photo|jpg|jpeg|png|webp|gif/.test(t) && !/mp4|mov|webm/.test(t)) return "image";
  if (/audio|mp3|m4a|wav|aac/.test(t)) return "audio";
  if (/video|mp4|mov|webm|mkv/.test(t)) return "video";
  return "other";
}

export function LibraryView() {
  const [items, setItems] = useState<LibraryItem[]>([]);
  const [stats, setStats] = useState<LibraryStats | null>(null);
  const [query, setQuery] = useState("");
  const [author, setAuthor] = useState("");
  const [sort, setSort] = useState<SortKey>("date");
  const [order, setOrder] = useState<"desc" | "asc">("desc");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [playing, setPlaying] = useState<LibraryItem | null>(null);
  const [confirm, setConfirm] = useState<ConfirmReq | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const [list, st] = await Promise.all([
        getLibrary({ query: query.trim() || undefined, author: author || undefined, sort, order }),
        getLibraryStats().catch(() => null),
      ]);
      setItems(list);
      if (st) setStats(st);
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载本地媒体库失败");
    } finally {
      setLoading(false);
    }
  }, [query, author, sort, order]);

  // 输入防抖后自动查询；排序/作者变化立即查询
  useEffect(() => {
    const t = window.setTimeout(() => void load(), 350);
    return () => window.clearTimeout(t);
  }, [load]);

  const authorOptions = useMemo(() => {
    const set = new Map<string, number>();
    for (const a of stats?.authors || []) set.set(a.author, a.count);
    for (const i of items) if (!set.has(i.author)) set.set(i.author, 0);
    return [...set.entries()].sort((a, b) => b[1] - a[1]);
  }, [stats, items]);

  const dupInList = items.filter((i) => i.is_duplicate).length;
  const dupCount = stats?.duplicate_count || dupInList;

  const locate = async (item: LibraryItem) => {
    try {
      await openFileLocation(item.path);
    } catch (e) {
      toastErr(e, "定位失败，文件可能已经不存在");
    }
  };

  return (
    <div className="mx-auto w-full max-w-[1200px]">
      <PageHeader icon={LibraryBig} title="本地媒体库" desc="已下载到本地的全部作品，封面墙浏览、内置播放">
        <Button variant="outline" size="sm" onClick={() => void load()} disabled={loading}>
          <RefreshCw className={loading ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"} /> 刷新
        </Button>
      </PageHeader>

      <ErrorBanner message={error} onRetry={() => void load()} />

      {/* 存储统计条 */}
      {stats && (
        <section className="mb-4 rounded-[18px] border border-border bg-surface-solid/70 p-4 shadow-[var(--shadow-sm)]">
          <div className="flex flex-wrap items-center gap-x-6 gap-y-2 text-[0.8rem] text-text-secondary">
            <span>共 <b className="text-text">{stats.total_count || items.length}</b> 个文件</span>
            <span>占用 <b className="text-text">{formatBytes(stats.total_size)}</b></span>
            <span className="inline-flex items-center gap-1"><Video className="h-3.5 w-3.5 text-accent" /> 视频 {stats.video_count}</span>
            <span className="inline-flex items-center gap-1"><ImageIcon className="h-3.5 w-3.5 text-info" /> 图片 {stats.image_count}</span>
            <span className="inline-flex items-center gap-1"><Music className="h-3.5 w-3.5 text-success" /> 音频 {stats.audio_count}</span>
            {dupCount > 0 && (
              <span className="inline-flex items-center gap-1 text-warning">
                <Copy className="h-3.5 w-3.5" /> 重复文件 {dupCount} 个
                {stats.duplicate_size > 0 ? `（约 ${formatBytes(stats.duplicate_size)}）` : ""}
              </span>
            )}
            {dupCount > 0 && (
              <Button
                variant="outline" size="sm" className="ml-auto"
                onClick={() => setConfirm({
                  title: "清理重复文件？",
                  description: (
                    <>
                      <p>将删除检测到的重复副本（{dupCount} 个{stats.duplicate_size > 0 ? `，约释放 ${formatBytes(stats.duplicate_size)}` : ""}），每组保留一份。</p>
                      <p className="text-text-muted">删除后无法恢复，请确认这些文件确实是重复下载的副本。</p>
                    </>
                  ),
                  actionLabel: "清理重复文件", danger: true,
                  onConfirm: async () => {
                    const res = await cleanLibraryDuplicates();
                    toastOk(res.message ? String(res.message) : "重复文件已清理");
                    await load();
                  },
                })}
              >
                <Trash2 className="h-3.5 w-3.5" /> 清理重复
              </Button>
            )}
          </div>
          {(stats.video_count + stats.image_count + stats.audio_count) > 0 && (
            <div className="mt-3 flex h-2 overflow-hidden rounded-full bg-white/[0.06]">
              <div className="bg-accent" style={{ width: `${(stats.video_count / Math.max(1, stats.total_count)) * 100}%` }} />
              <div className="bg-info" style={{ width: `${(stats.image_count / Math.max(1, stats.total_count)) * 100}%` }} />
              <div className="bg-success" style={{ width: `${(stats.audio_count / Math.max(1, stats.total_count)) * 100}%` }} />
            </div>
          )}
        </section>
      )}

      {/* 筛选工具栏 */}
      <div className="mb-4 flex flex-wrap items-center gap-2">
        <div className="relative min-w-[220px] flex-1 sm:max-w-[340px]">
          <Search className="pointer-events-none absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-text-muted" />
          <input
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="搜索标题 / 作者 / 文件名"
            className="h-10 w-full rounded-[12px] border border-border bg-surface-solid/70 pl-9 pr-8 text-[0.83rem] text-text outline-none focus:border-accent"
          />
          {query && (
            <button type="button" aria-label="清空搜索" onClick={() => setQuery("")}
              className="absolute right-2 top-1/2 -translate-y-1/2 rounded-full p-1 text-text-muted hover:text-text cursor-pointer">
              <X className="h-3.5 w-3.5" />
            </button>
          )}
        </div>
        <select
          value={author}
          onChange={(e) => setAuthor(e.target.value)}
          className="h-10 rounded-[12px] border border-border bg-surface-solid/70 px-3 text-[0.82rem] text-text outline-none focus:border-accent"
          aria-label="按作者筛选"
        >
          <option value="">全部作者</option>
          {authorOptions.map(([name, count]) => (
            <option key={name} value={name}>{name}{count ? `（${count}）` : ""}</option>
          ))}
        </select>
        <div className="flex items-center gap-1 rounded-[12px] border border-border bg-surface-solid/70 p-1">
          {([["date", "日期"], ["size", "大小"], ["title", "标题"]] as Array<[SortKey, string]>).map(([key, label]) => (
            <button
              key={key} type="button" onClick={() => setSort(key)}
              className={cn("h-8 rounded-[9px] px-3 text-[0.78rem] font-semibold transition-colors cursor-pointer",
                sort === key ? "bg-accent-soft text-accent" : "text-text-muted hover:text-text")}
            >
              {label}
            </button>
          ))}
          <button
            type="button" title={order === "desc" ? "降序" : "升序"}
            onClick={() => setOrder(order === "desc" ? "asc" : "desc")}
            className="flex h-8 w-8 items-center justify-center rounded-[9px] text-text-muted hover:text-accent cursor-pointer"
          >
            {order === "desc" ? <ArrowDownWideNarrow className="h-4 w-4" /> : <ArrowUpNarrowWide className="h-4 w-4" />}
          </button>
        </div>
        <Badge variant="secondary">{items.length} 个</Badge>
        {loading && <Loader2 className="h-4 w-4 animate-spin text-accent" />}
      </div>

      {/* 封面墙 */}
      {loading && items.length === 0 ? (
        <div className="flex items-center justify-center gap-2 py-16 text-[0.85rem] text-text-muted">
          <Loader2 className="h-4 w-4 animate-spin" /> 正在扫描本地媒体库…
        </div>
      ) : items.length === 0 && !error ? (
        <EmptyBox title="媒体库是空的" desc={query || author ? "没有符合筛选条件的文件，换个关键词或作者试试。" : "下载过的作品会出现在这里。去推荐、搜索或订阅监控里下载第一批作品吧。"} />
      ) : (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(190px,1fr))] gap-3">
          {items.map((item) => {
            const kind = mediaKind(item);
            return (
              <div key={item.id} className="group overflow-hidden rounded-[16px] border border-border bg-surface-solid/70 shadow-[var(--shadow-sm)] transition-shadow hover:shadow-[var(--shadow-md)]">
                <button
                  type="button"
                  onClick={() => setPlaying(item)}
                  className="relative block aspect-[3/4] w-full cursor-pointer bg-black/40"
                  title="内置播放"
                >
                  {item.cover ? (
                    <img src={item.cover.startsWith("/") || item.cover.includes(":\\") ? localFileAssetUrl(item.cover) : mediaProxyUrl(item.cover, "image")}
                      alt={item.title} className="h-full w-full object-cover" loading="lazy" />
                  ) : kind === "image" ? (
                    <img src={localFileAssetUrl(item.path)} alt={item.title} className="h-full w-full object-cover" loading="lazy" />
                  ) : (
                    <span className="flex h-full items-center justify-center text-white/40">
                      {kind === "audio" ? <Music className="h-10 w-10" /> : <Video className="h-10 w-10" />}
                    </span>
                  )}
                  <span className="absolute inset-0 flex items-center justify-center bg-black/0 opacity-0 transition-all group-hover:bg-black/35 group-hover:opacity-100">
                    <span className="flex h-12 w-12 items-center justify-center rounded-full bg-accent text-white shadow-lg">
                      <Play className="ml-0.5 h-5 w-5 fill-current" />
                    </span>
                  </span>
                  {item.is_duplicate && (
                    <span className="absolute left-2 top-2 rounded-full bg-warning px-2 py-0.5 text-[0.64rem] font-bold text-black">重复</span>
                  )}
                  {item.duration > 0 && (
                    <span className="absolute bottom-2 right-2 rounded-full bg-black/60 px-2 py-0.5 text-[0.64rem] font-semibold text-white">
                      {formatDuration(item.duration > 10000 ? item.duration / 1000 : item.duration)}
                    </span>
                  )}
                </button>
                <div className="p-3">
                  <p className="line-clamp-2 min-h-[34px] text-[0.76rem] leading-snug text-text" title={item.title}>{item.title}</p>
                  <div className="mt-1 truncate text-[0.68rem] text-text-muted">
                    {item.author} · {formatBytes(item.size)}{item.mtime ? ` · ${fmtDateTime(item.mtime).slice(0, 10)}` : ""}
                  </div>
                  <div className="mt-2.5 flex gap-1.5">
                    <Button variant="outline" size="sm" className="h-8 flex-1 px-2 text-[0.72rem]" onClick={() => void locate(item)}>
                      <FolderOpen className="h-3.5 w-3.5" /> 定位
                    </Button>
                    <Button
                      variant="danger-outline" size="sm" className="h-8 flex-1 px-2 text-[0.72rem]"
                      onClick={() => setConfirm({
                        title: "删除这个本地文件？",
                        description: (
                          <>
                            <p className="break-words">{item.title}</p>
                            <p className="break-all text-text-muted">{item.path}（{formatBytes(item.size)}）</p>
                            <p>文件将从磁盘删除，无法恢复。</p>
                          </>
                        ),
                        actionLabel: "删除文件", danger: true,
                        onConfirm: async () => {
                          await deleteLibraryItem(item);
                          setItems((cur) => cur.filter((i) => i.id !== item.id));
                          toastOk("已删除本地文件");
                          void getLibraryStats().then(setStats).catch(() => undefined);
                        },
                      })}
                    >
                      <Trash2 className="h-3.5 w-3.5" /> 删除
                    </Button>
                  </div>
                </div>
              </div>
            );
          })}
        </div>
      )}

      {/* 内置播放 */}
      <Dialog open={Boolean(playing)} onOpenChange={(open) => { if (!open) setPlaying(null); }}>
        <DialogContent className="max-w-[760px] p-0 overflow-hidden">
          {playing && (
            <>
              <DialogHeader className="px-5 pt-5">
                <DialogTitle className="pr-8 text-[0.92rem] leading-snug">{playing.title}</DialogTitle>
                <div className="text-[0.72rem] text-text-muted">{playing.author} · {formatBytes(playing.size)} · {fmtDateTime(playing.mtime)}</div>
              </DialogHeader>
              <div className="flex max-h-[68vh] items-center justify-center bg-black/60 px-4 py-3">
                {mediaKind(playing) === "image" ? (
                  <img src={localFileAssetUrl(playing.path)} alt={playing.title} className="max-h-[64vh] max-w-full rounded-lg object-contain" />
                ) : mediaKind(playing) === "audio" ? (
                  <audio src={localFileAssetUrl(playing.path)} controls autoPlay className="w-full" />
                ) : (
                  <video
                    key={playing.path}
                    src={localFileAssetUrl(playing.path)}
                    poster={playing.cover ? mediaProxyUrl(playing.cover, "image") : undefined}
                    controls autoPlay playsInline
                    className="max-h-[64vh] max-w-full rounded-lg"
                  />
                )}
              </div>
              <div className="flex items-center justify-end gap-2 px-5 pb-5 pt-3">
                <Button variant="outline" size="sm" onClick={() => void locate(playing)}>
                  <FolderOpen className="h-3.5 w-3.5" /> 在文件夹中定位
                </Button>
                <Button variant="ghost" size="sm" onClick={() => setPlaying(null)}>关闭</Button>
              </div>
            </>
          )}
        </DialogContent>
      </Dialog>

      <ConfirmHost req={confirm} onClose={() => setConfirm(null)} />
    </div>
  );
}
