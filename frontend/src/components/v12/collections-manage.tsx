import { useCallback, useEffect, useState } from "react";
import { Download, FolderHeart, FolderPlus, Loader2, MoveRight, Pencil, RefreshCw, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { VideoCard, VIDEO_CARD_GRID_CLASS } from "@/components/search/video-card";
import { VideoDetailModal } from "@/components/modals/video-detail";
import { useDownloads } from "@/hooks/use-downloads";
import { mediaProxyUrl, type VideoInfo } from "@/lib/tauri";
import { cn } from "@/lib/utils";
import {
  createCollection, downloadCollection, getCollections, moveToCollection, renameCollection,
  type CollectionFolder,
} from "@/lib/v12-api";
import { ConfirmHost, EmptyBox, ErrorBanner, RiskHint, toastErr, toastOk, type ConfirmReq } from "./shared";

export function CollectionsManagePanel() {
  const { downloadVideo } = useDownloads();
  const [folders, setFolders] = useState<CollectionFolder[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [selectedId, setSelectedId] = useState("");
  const [nameDialog, setNameDialog] = useState<{ mode: "create" | "rename"; folder?: CollectionFolder } | null>(null);
  const [nameInput, setNameInput] = useState("");
  const [savingName, setSavingName] = useState(false);
  const [moveInput, setMoveInput] = useState("");
  const [moveTarget, setMoveTarget] = useState("");
  const [moving, setMoving] = useState(false);
  const [detail, setDetail] = useState<VideoInfo | null>(null);
  const [confirm, setConfirm] = useState<ConfirmReq | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const list = await getCollections();
      setFolders(list);
      setSelectedId((cur) => cur || list[0]?.id || "");
      setMoveTarget((cur) => cur || list[0]?.id || "");
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "获取收藏夹失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const selected = folders.find((f) => f.id === selectedId) || null;

  const saveName = async () => {
    const name = nameInput.trim();
    if (!name || !nameDialog) return;
    setSavingName(true);
    try {
      if (nameDialog.mode === "create") {
        const res = await createCollection(name);
        toastOk(res.message ? String(res.message) : `收藏夹「${name}」已创建`);
      } else if (nameDialog.folder) {
        const res = await renameCollection(nameDialog.folder.id, name);
        toastOk(res.message ? String(res.message) : "已重命名");
      }
      setNameDialog(null);
      await load();
    } catch (e) {
      toastErr(e, "保存失败");
    } finally {
      setSavingName(false);
    }
  };

  const extractAwemeId = (text: string) => {
    const m = text.match(/video\/(\d{6,})/) || text.match(/\b(\d{15,})\b/) || text.match(/^(\d{6,})$/);
    return m ? m[1] : text.trim();
  };

  const doMoveIn = async () => {
    const awemeId = extractAwemeId(moveInput);
    if (!awemeId || !moveTarget) return;
    setMoving(true);
    try {
      const res = await moveToCollection({ collection_id: moveTarget, aweme_id: awemeId, action: "add" });
      toastOk(res.message ? String(res.message) : "已移入收藏夹");
      setMoveInput("");
      await load();
    } catch (e) {
      toastErr(e, "移入失败");
    } finally {
      setMoving(false);
    }
  };

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Badge variant="secondary">{folders.length} 个收藏夹</Badge>
        <Button size="sm" onClick={() => { setNameInput(""); setNameDialog({ mode: "create" }); }}>
          <FolderPlus className="h-3.5 w-3.5" /> 新建收藏夹
        </Button>
        <Button variant="outline" size="sm" onClick={() => void load()} disabled={loading}>
          <RefreshCw className={loading ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"} /> 刷新
        </Button>
      </div>

      <ErrorBanner message={error} onRetry={() => void load()} />

      {loading && folders.length === 0 ? (
        <div className="flex items-center justify-center gap-2 py-14 text-[0.82rem] text-text-muted">
          <Loader2 className="h-4 w-4 animate-spin" /> 正在加载收藏夹…
        </div>
      ) : folders.length === 0 && !error ? (
        <EmptyBox
          title="暂无收藏夹"
          desc="点「新建收藏夹」创建第一个收藏夹，之后可把收藏的作品分类移入。"
          action={<Button size="sm" onClick={() => { setNameInput(""); setNameDialog({ mode: "create" }); }}><FolderPlus className="h-3.5 w-3.5" /> 新建收藏夹</Button>}
        />
      ) : (
        <>
          <div className="grid grid-cols-[repeat(auto-fill,minmax(260px,1fr))] gap-3">
            {folders.map((f) => (
              <div
                key={f.id}
                className={cn("rounded-[18px] border bg-surface-solid/70 p-4 shadow-[var(--shadow-sm)] transition-colors",
                  selectedId === f.id ? "border-accent/50" : "border-border")}
              >
                <button type="button" className="flex w-full items-center gap-3 text-left cursor-pointer" onClick={() => setSelectedId(f.id)}>
                  {f.cover ? (
                    <img src={mediaProxyUrl(f.cover, "image")} alt={f.name} className="h-12 w-12 shrink-0 rounded-[13px] object-cover" loading="lazy" />
                  ) : (
                    <span className="flex h-12 w-12 shrink-0 items-center justify-center rounded-[13px] bg-accent-soft text-accent"><FolderHeart className="h-5 w-5" /></span>
                  )}
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5">
                      <span className="truncate text-[0.9rem] font-semibold text-text">{f.name}</span>
                      {f.is_default && <Badge variant="secondary" size="sm">默认</Badge>}
                    </span>
                    <span className="mt-0.5 block truncate text-[0.72rem] text-text-muted">
                      {f.count} 个作品{f.desc ? ` · ${f.desc}` : ""}
                    </span>
                  </span>
                </button>
                <div className="mt-3 flex gap-1.5 border-t border-border/60 pt-3">
                  <Button variant="outline" size="sm" className="h-8 flex-1 px-2 text-[0.72rem]"
                    onClick={() => { setNameInput(f.name); setNameDialog({ mode: "rename", folder: f }); }}>
                    <Pencil className="h-3.5 w-3.5" /> 重命名
                  </Button>
                  <Button
                    size="sm" className="h-8 flex-1 px-2 text-[0.72rem]"
                    onClick={() => setConfirm({
                      title: `批量下载收藏夹「${f.name}」？`,
                      description: <p>将提交该收藏夹内 {f.count || ""} 个作品的下载，可在「我的下载」查看进度。</p>,
                      actionLabel: "开始下载",
                      showRisk: true,
                      onConfirm: async () => {
                        const res = await downloadCollection(f.id);
                        toastOk(res.message ? String(res.message) : "已提交收藏夹批量下载");
                      },
                    })}
                  >
                    <Download className="h-3.5 w-3.5" /> 批量下载
                  </Button>
                </div>
              </div>
            ))}
          </div>

          {/* 移入 */}
          <section className="mt-4 rounded-[18px] border border-border bg-surface-solid/70 p-4 shadow-[var(--shadow-sm)]">
            <div className="mb-2.5 flex items-center gap-2 text-[0.86rem] font-semibold text-text">
              <MoveRight className="h-4 w-4 text-accent" /> 移入作品到收藏夹
            </div>
            <div className="flex flex-wrap items-center gap-2">
              <input
                value={moveInput}
                onChange={(e) => setMoveInput(e.target.value)}
                placeholder="粘贴作品链接或 aweme_id"
                className="h-10 min-w-[240px] flex-1 rounded-[11px] border border-border bg-background-soft px-3.5 text-[0.82rem] text-text outline-none focus:border-accent"
              />
              <select
                value={moveTarget}
                onChange={(e) => setMoveTarget(e.target.value)}
                className="h-10 rounded-[11px] border border-border bg-background-soft px-3 text-[0.82rem] text-text outline-none focus:border-accent"
                aria-label="目标收藏夹"
              >
                {folders.map((f) => <option key={f.id} value={f.id}>{f.name}</option>)}
              </select>
              <Button size="sm" className="h-10" disabled={!moveInput.trim() || !moveTarget || moving} onClick={() => void doMoveIn()}>
                {moving && <Loader2 className="h-3.5 w-3.5 animate-spin" />} 移入
              </Button>
            </div>
            <RiskHint className="mt-3" text="移入/移出收藏夹是写操作，逐条手动执行即可，请勿短时间内密集操作以免触发风控。" />
          </section>

          {/* 选中收藏夹内容 */}
          {selected && (
            <section className="mt-5">
              <div className="mb-3 flex items-center gap-2">
                <FolderHeart className="h-4 w-4 text-accent" />
                <h4 className="text-[0.9rem] font-semibold text-text">「{selected.name}」里的作品</h4>
                <Badge variant="secondary">{selected.videos.length || selected.count} 个</Badge>
              </div>
              {selected.videos.length === 0 ? (
                <EmptyBox title="这个收藏夹暂无可显示的作品" desc="后端未随收藏夹返回作品列表时，可用上方「移入」添加，或点收藏夹卡片上的批量下载。" />
              ) : (
                <div className={VIDEO_CARD_GRID_CLASS}>
                  {selected.videos.map((v, i) => (
                    <div key={v.aweme_id} className="relative">
                      <VideoCard video={v} index={i}
                        onSelect={setDetail}
                        onDetail={setDetail}
                        onDownload={(item) => void downloadVideo(item)} />
                      <button
                        type="button" title="移出这个收藏夹" aria-label="移出这个收藏夹"
                        className="absolute left-2.5 top-2.5 z-30 flex h-8 items-center gap-1 rounded-full border border-white/25 bg-black/55 px-2.5 text-[0.68rem] font-semibold text-white backdrop-blur-md transition-colors hover:bg-danger cursor-pointer"
                        onClick={(e) => {
                          e.stopPropagation();
                          setConfirm({
                            title: "移出这个收藏夹？",
                            description: <p className="line-clamp-3">{v.desc || "无文案"}</p>,
                            actionLabel: "移出", danger: true, showRisk: true,
                            onConfirm: async () => {
                              const res = await moveToCollection({
                                collection_id: selected.id, from_collection_id: selected.id,
                                aweme_id: v.aweme_id, action: "remove",
                              });
                              toastOk(res.message ? String(res.message) : "已移出收藏夹");
                              await load();
                            },
                          });
                        }}
                      >
                        <Trash2 className="h-3.5 w-3.5" /> 移出
                      </button>
                    </div>
                  ))}
                </div>
              )}
            </section>
          )}
        </>
      )}

      {/* 新建/重命名弹窗 */}
      <Dialog open={Boolean(nameDialog)} onOpenChange={(o) => { if (!o && !savingName) setNameDialog(null); }}>
        <DialogContent className="max-w-sm">
          <DialogHeader>
            <DialogTitle>{nameDialog?.mode === "create" ? "新建收藏夹" : `重命名「${nameDialog?.folder?.name || ""}」`}</DialogTitle>
          </DialogHeader>
          <input
            value={nameInput}
            onChange={(e) => setNameInput(e.target.value)}
            onKeyDown={(e) => { if (e.key === "Enter") void saveName(); }}
            placeholder="收藏夹名称"
            maxLength={30}
            autoFocus
            className="h-11 w-full rounded-[12px] border border-border bg-background-soft px-3.5 text-[0.88rem] text-text outline-none focus:border-accent"
          />
          <DialogFooter>
            <Button variant="ghost" size="sm" disabled={savingName} onClick={() => setNameDialog(null)}>取消</Button>
            <Button size="sm" disabled={!nameInput.trim() || savingName} onClick={() => void saveName()}>
              {savingName && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
              {nameDialog?.mode === "create" ? "创建" : "保存"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <VideoDetailModal video={detail} open={Boolean(detail)}
        onOpenChange={(o) => { if (!o) setDetail(null); }}
        onDownload={(v) => downloadVideo(v)} />
      <ConfirmHost req={confirm} onClose={() => setConfirm(null)} />
    </div>
  );
}
