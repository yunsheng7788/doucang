import { useCallback, useEffect, useRef, useState } from "react";
import {
  BarChart3, CheckSquare, Download, Eye, EyeOff, Heart, Loader2, Lock, MoreVertical,
  Pencil, Pin, PinOff, Square, Star, Trash2, Trophy, UserRound, Users,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Dialog, DialogContent, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { VideoCard, VIDEO_CARD_GRID_CLASS } from "@/components/search/video-card";
import { VideoDetailModal } from "@/components/modals/video-detail";
import { FullscreenPlayer } from "@/components/player/lazy-fullscreen-player";
import { useDownloads } from "@/hooks/use-downloads";
import { useSearchStore } from "@/stores/search-store";
import {
  downloadUserVideos, getCollectedVideos, getLikedVideos, mediaProxyUrl,
  type UserInfo, type VideoInfo,
} from "@/lib/tauri";
import { cn, formatNumber } from "@/lib/utils";
import {
  editProfile, getProfileOverview, getProfileUsers, num, workAction, type Rec, type WorkAction,
} from "@/lib/v12-api";
import { Avatar, ConfirmHost, EmptyBox, ErrorBanner, RiskHint, SubscribeButton, toastErr, toastOk, type ConfirmReq } from "./shared";

// ── 编辑资料弹窗 ──
export function EditProfileDialog({ user, open, onClose }: { user: UserInfo; open: boolean; onClose: () => void }) {
  const [nickname, setNickname] = useState(user.nickname || "");
  const [signature, setSignature] = useState(user.signature || "");
  const [avatarBase64, setAvatarBase64] = useState("");
  const [avatarName, setAvatarName] = useState("");
  const [avatarPreview, setAvatarPreview] = useState("");
  const [saving, setSaving] = useState(false);
  const [confirmSave, setConfirmSave] = useState(false);
  const fileRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    if (open) {
      setNickname(user.nickname || "");
      setSignature(user.signature || "");
      setAvatarBase64("");
      setAvatarName("");
      setAvatarPreview("");
      setConfirmSave(false);
    }
  }, [open, user]);

  const pickAvatar = (file: File | undefined) => {
    if (!file) return;
    if (!file.type.startsWith("image/")) { toastErr(new Error("请选择图片文件作为头像")); return; }
    if (file.size > 5 * 1024 * 1024) { toastErr(new Error("头像图片不能超过 5MB")); return; }
    const reader = new FileReader();
    reader.onload = () => {
      const dataUrl = String(reader.result || "");
      setAvatarPreview(dataUrl);
      setAvatarBase64(dataUrl.includes(",") ? dataUrl.split(",")[1] : dataUrl);
      setAvatarName(file.name);
    };
    reader.readAsDataURL(file);
  };

  const save = async () => {
    setSaving(true);
    try {
      const res = await editProfile({
        nickname: nickname.trim(),
        signature: signature.trim(),
        ...(avatarBase64 ? { avatar_base64: avatarBase64, avatar_filename: avatarName } : {}),
      });
      toastOk(res.message ? String(res.message) : "资料已更新");
      const current = useSearchStore.getState().currentUser;
      if (current && current.sec_uid === user.sec_uid) {
        useSearchStore.setState({
          currentUser: {
            ...current,
            nickname: nickname.trim() || current.nickname,
            signature: signature.trim(),
            ...(avatarPreview ? { avatar_thumb: avatarPreview, avatar_medium: avatarPreview, avatar_larger: avatarPreview } : {}),
          },
        });
      }
      onClose();
    } catch (e) {
      toastErr(e, "保存资料失败");
    } finally {
      setSaving(false);
      setConfirmSave(false);
    }
  };

  return (
    <Dialog open={open} onOpenChange={(o) => { if (!o && !saving) onClose(); }}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2"><Pencil className="h-4.5 w-4.5 text-accent" /> 编辑资料</DialogTitle>
        </DialogHeader>
        <div className="space-y-4">
          <div className="flex items-center gap-4">
            {avatarPreview ? (
              <img src={avatarPreview} alt="新头像" className="h-16 w-16 rounded-full object-cover" />
            ) : (
              <Avatar src={user.avatar_medium || user.avatar_thumb} name={user.nickname} className="h-16 w-16" />
            )}
            <div>
              <Button variant="outline" size="sm" onClick={() => fileRef.current?.click()}>上传新头像</Button>
              <div className="mt-1.5 text-[0.7rem] text-text-muted">{avatarName || "支持 JPG/PNG，5MB 以内；不选则不改头像"}</div>
              <input ref={fileRef} type="file" accept="image/*" className="hidden"
                onChange={(e) => pickAvatar(e.target.files?.[0])} />
            </div>
          </div>
          <label className="block">
            <span className="mb-1.5 block text-[0.78rem] font-semibold text-text">昵称</span>
            <input value={nickname} onChange={(e) => setNickname(e.target.value)} maxLength={30}
              className="h-11 w-full rounded-[12px] border border-border bg-background-soft px-3.5 text-[0.88rem] text-text outline-none focus:border-accent" />
          </label>
          <label className="block">
            <span className="mb-1.5 block text-[0.78rem] font-semibold text-text">签名 / 简介</span>
            <textarea value={signature} onChange={(e) => setSignature(e.target.value)} rows={3} maxLength={200}
              className="w-full resize-none rounded-[12px] border border-border bg-background-soft px-3.5 py-2.5 text-[0.85rem] leading-relaxed text-text outline-none focus:border-accent" />
          </label>
          <RiskHint text="修改资料是写操作，保存后立即同步到抖音账号。昵称/头像审核不通过时后端会返回原因。" />
          {confirmSave && (
            <div className="rounded-[12px] border border-warning/25 bg-warning-soft px-3.5 py-2.5 text-[0.78rem] text-text-secondary">
              确认把昵称改为「{nickname.trim()}」{avatarBase64 ? "并更换头像" : ""}？点击「确认保存」后立即生效。
            </div>
          )}
        </div>
        <DialogFooter>
          <Button variant="ghost" size="sm" disabled={saving} onClick={onClose}>取消</Button>
          {confirmSave ? (
            <Button size="sm" disabled={saving || !nickname.trim()} onClick={() => void save()}>
              {saving && <Loader2 className="h-3.5 w-3.5 animate-spin" />} 确认保存
            </Button>
          ) : (
            <Button size="sm" disabled={!nickname.trim()} onClick={() => setConfirmSave(true)}>保存资料</Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

// ── 作品卡片菜单（自己作品：置顶/私密/删除） ──
export function WorkMenuButton({ video, onRemoved }: { video: VideoInfo; onRemoved?: (awemeId: string) => void }) {
  const raw = video as unknown as Rec;
  const [open, setOpen] = useState(false);
  const [pinned, setPinned] = useState(Boolean(raw.is_top ?? raw.pinned ?? raw.top));
  const [isPrivate, setIsPrivate] = useState(
    Number(video.status?.private_status || 0) > 0 || Boolean(raw.is_private ?? raw.private)
  );
  const [confirm, setConfirm] = useState<ConfirmReq | null>(null);
  const menuRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!open) return;
    const close = (e: MouseEvent) => {
      if (menuRef.current && !menuRef.current.contains(e.target as Node)) setOpen(false);
    };
    document.addEventListener("mousedown", close);
    return () => document.removeEventListener("mousedown", close);
  }, [open]);

  const doAction = (action: WorkAction, label: string, after?: () => void) => {
    setOpen(false);
    setConfirm({
      title: `${label}这个作品？`,
      description: <p className="line-clamp-3">{video.desc || "无文案"}</p>,
      actionLabel: label,
      danger: action === "delete",
      requireText: action === "delete" ? "删除" : undefined,
      showRisk: true,
      onConfirm: async () => {
        const res = await workAction(video.aweme_id, action);
        toastOk(res.message ? String(res.message) : `${label}成功`);
        after?.();
        if (action === "delete") onRemoved?.(video.aweme_id);
      },
    });
  };

  const itemCls = "flex w-full items-center gap-2 rounded-[9px] px-2.5 py-2 text-left text-[0.78rem] font-medium text-text transition-colors hover:bg-surface-raised cursor-pointer";
  return (
    <div ref={menuRef} className="relative" onClick={(e) => e.stopPropagation()}>
      <button
        type="button" aria-label="作品管理菜单" title="作品管理：置顶 / 私密 / 删除"
        onClick={() => setOpen((v) => !v)}
        className="flex h-8 w-8 items-center justify-center rounded-full border border-white/25 bg-black/55 text-white backdrop-blur-md transition-colors hover:bg-accent cursor-pointer"
      >
        <MoreVertical className="h-4 w-4" />
      </button>
      {open && (
        <div className="absolute right-0 top-9 z-40 w-44 rounded-[14px] border border-border bg-surface-solid p-1.5 shadow-[var(--shadow-lg)]">
          <button type="button" className={itemCls}
            onClick={() => doAction(pinned ? "unpin" : "pin", pinned ? "取消置顶" : "置顶", () => setPinned(!pinned))}>
            {pinned ? <PinOff className="h-3.5 w-3.5 text-accent" /> : <Pin className="h-3.5 w-3.5 text-accent" />}
            {pinned ? "取消置顶" : "置顶作品"}
          </button>
          <button type="button" className={itemCls}
            onClick={() => doAction(isPrivate ? "public" : "private", isPrivate ? "设为公开" : "设为私密", () => setIsPrivate(!isPrivate))}>
            {isPrivate ? <Eye className="h-3.5 w-3.5 text-info" /> : <Lock className="h-3.5 w-3.5 text-warning" />}
            {isPrivate ? "设为公开" : "设为私密"}
          </button>
          <button type="button" className={cn(itemCls, "text-danger hover:bg-danger-soft")}
            onClick={() => doAction("delete", "删除作品")}>
            <Trash2 className="h-3.5 w-3.5" /> 删除作品
          </button>
          {(pinned || isPrivate) && (
            <div className="flex gap-1 px-2.5 pb-1.5 pt-1">
              {pinned && <Badge variant="default" size="sm">已置顶</Badge>}
              {isPrivate && <Badge variant="secondary" size="sm"><EyeOff className="mr-0.5 h-3 w-3" />私密</Badge>}
            </div>
          )}
        </div>
      )}
      <ConfirmHost req={confirm} onClose={() => setConfirm(null)} />
    </div>
  );
}

// ── 自己主页管理区 ──
type ManageTab = "overview" | "following" | "followers" | "liked" | "collected";

export function ProfileManageSection({ user }: { user: UserInfo }) {
  const [tab, setTab] = useState<ManageTab>("overview");
  const tabs: Array<{ key: ManageTab; label: string; icon: React.ElementType }> = [
    { key: "overview", label: "数据概览", icon: BarChart3 },
    { key: "following", label: "关注", icon: Users },
    { key: "followers", label: "粉丝", icon: UserRound },
    { key: "liked", label: "喜欢", icon: Heart },
    { key: "collected", label: "收藏", icon: Star },
  ];
  return (
    <section className="mb-5 rounded-[18px] border border-border bg-surface-solid/70 p-4 shadow-[var(--shadow-sm)]">
      <div className="mb-4 flex flex-wrap items-center gap-1.5">
        <span className="mr-1 text-[0.82rem] font-[780] text-text">主页管理</span>
        {tabs.map(({ key, label, icon: Icon }) => (
          <button
            key={key} type="button" onClick={() => setTab(key)}
            className={cn("flex h-9 items-center gap-1.5 rounded-[11px] px-3.5 text-[0.8rem] font-semibold transition-colors cursor-pointer",
              tab === key ? "bg-accent-soft text-accent" : "text-text-muted hover:bg-surface-raised hover:text-text")}
          >
            <Icon className="h-3.5 w-3.5" /> {label}
          </button>
        ))}
      </div>
      {tab === "overview" && <OverviewPanel user={user} />}
      {(tab === "following" || tab === "followers") && <ProfileUsersPanel kind={tab} secUid={user.sec_uid} />}
      {tab === "liked" && <OwnVideosPanel kind="liked" />}
      {tab === "collected" && <OwnVideosPanel kind="collected" />}
    </section>
  );
}

function OverviewPanel({ user }: { user: UserInfo }) {
  const [stats, setStats] = useState<Rec | null>(null);
  const [top, setTop] = useState<VideoInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [detail, setDetail] = useState<VideoInfo | null>(null);
  const { downloadVideo } = useDownloads();
  const videos = useSearchStore((s) => s.videos);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await getProfileOverview(user.sec_uid);
      setStats(data.stats);
      setTop(data.topVideos);
      // 作品子接口失败只降级排行区域：统计照常显示，区域内提示+重试
      setError(data.worksError || "");
    } catch (e) {
      setError(e instanceof Error ? e.message : "获取数据概览失败");
    } finally {
      setLoading(false);
    }
  }, [user.sec_uid]);

  useEffect(() => { void load(); }, [load]);

  const pick = (...keys: string[]) => {
    for (const k of keys) if (stats && stats[k] !== undefined) return num(stats[k]);
    return 0;
  };
  const cards = [
    { label: "获赞", value: pick("total_favorited", "favorited_count", "digg_count") || user.total_favorited || 0 },
    { label: "关注", value: pick("following_count") || user.following_count || 0 },
    { label: "粉丝", value: pick("follower_count") || user.follower_count || 0 },
    { label: "作品", value: user.aweme_count || pick("aweme_count", "work_count") || 0 }, // 与主页顶部同一口径（profile/other公开作品数），不用self的含私密总数
    { label: "喜欢", value: pick("favoriting_count", "liked_count") || user.favoriting_count || 0 },
  ];
  // 后端没给排行时，用已加载作品按点赞排序兜底
  const ranking = top.length > 0 ? top : [...videos]
    .sort((a, b) => (b.statistics?.digg_count || 0) - (a.statistics?.digg_count || 0)).slice(0, 10);

  return (
    <div>
      <ErrorBanner message={error} onRetry={() => void load()} />
      <div className="grid grid-cols-2 gap-2.5 sm:grid-cols-5">
        {cards.map((c) => (
          <div key={c.label} className="rounded-[14px] border border-border/60 bg-background-soft/60 px-3 py-3 text-center">
            <div className="text-[1.15rem] font-[800] tabular-nums text-text">{formatNumber(c.value)}</div>
            <div className="mt-0.5 text-[0.68rem] text-text-muted">{c.label}</div>
          </div>
        ))}
      </div>
      <div className="mb-2.5 mt-5 flex items-center gap-2">
        <Trophy className="h-4 w-4 text-warning" />
        <h4 className="text-[0.86rem] font-semibold text-text">作品排行（按点赞）</h4>
        {loading && <Loader2 className="h-3.5 w-3.5 animate-spin text-accent" />}
      </div>
      {ranking.length === 0 ? (
        <EmptyBox title="暂无排行数据" desc="作品加载完成后这里会按点赞数排行；也可点上方作品列表重新加载。" />
      ) : (
        <div className="overflow-hidden rounded-[14px] border border-border/60">
          {ranking.slice(0, 10).map((v, i) => (
            <button
              key={v.aweme_id} type="button" onClick={() => setDetail(v)}
              className={cn("flex w-full items-center gap-3 px-3.5 py-2.5 text-left transition-colors hover:bg-surface-raised cursor-pointer",
                i > 0 && "border-t border-border/50")}
            >
              <span className={cn("flex h-6 w-6 shrink-0 items-center justify-center rounded-full text-[0.72rem] font-[800]",
                i === 0 ? "bg-accent text-white" : i < 3 ? "bg-accent-soft text-accent" : "bg-surface-raised text-text-muted")}>{i + 1}</span>
              {(v.cover_url || v.video?.cover) && (
                <img src={mediaProxyUrl(v.cover_url || v.video?.cover, "image")} alt="" className="h-12 w-9 shrink-0 rounded-[7px] object-cover" loading="lazy" />
              )}
              <span className="min-w-0 flex-1">
                <span className="line-clamp-1 block text-[0.82rem] text-text">{v.desc || "无文案"}</span>
                <span className="mt-0.5 block text-[0.68rem] text-text-muted">
                  ♥ {formatNumber(v.statistics?.digg_count || 0)} · 评论 {formatNumber(v.statistics?.comment_count || 0)} · 收藏 {formatNumber(v.statistics?.collect_count || 0)} · 分享 {formatNumber(v.statistics?.share_count || 0)}
                </span>
              </span>
            </button>
          ))}
        </div>
      )}
      <VideoDetailModal video={detail} open={Boolean(detail)}
        onOpenChange={(o) => { if (!o) setDetail(null); }}
        onDownload={(v) => downloadVideo(v)} />
    </div>
  );
}

function ProfileUsersPanel({ kind, secUid }: { kind: "following" | "followers"; secUid: string }) {
  const openUser = useSearchStore((s) => s.openUser);
  const [users, setUsers] = useState<UserInfo[]>([]);
  const [cursor, setCursor] = useState("");
  const [hasMore, setHasMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState("");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [confirm, setConfirm] = useState<ConfirmReq | null>(null);
  const [downloadingId, setDownloadingId] = useState("");

  const load = useCallback(async (reset: boolean) => {
    if (reset) setLoading(true); else setLoadingMore(true);
    try {
      const data = await getProfileUsers(kind, secUid, reset ? undefined : cursor || undefined);
      setUsers((cur) => {
        if (reset) return data.users;
        const seen = new Set(cur.map((u) => u.sec_uid));
        return [...cur, ...data.users.filter((u) => !seen.has(u.sec_uid))];
      });
      setCursor(data.cursor);
      setHasMore(data.hasMore);
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : `获取${kind === "following" ? "关注" : "粉丝"}列表失败`);
    } finally {
      setLoading(false);
      setLoadingMore(false);
    }
  }, [kind, secUid, cursor]);

  useEffect(() => { void load(true); }, [kind]); // eslint-disable-line react-hooks/exhaustive-deps

  const selectedUsers = users.filter((u) => selected.has(u.sec_uid));
  const batchDownload = () => {
    if (selectedUsers.length === 0) return;
    setConfirm({
      title: `批量下载 ${selectedUsers.length} 个作者的作品？`,
      description: <p>将依次提交 {selectedUsers.map((u) => u.nickname).slice(0, 5).join("、")}{selectedUsers.length > 5 ? " 等" : ""} 的全部作品下载，可在「我的下载」查看进度。</p>,
      actionLabel: "开始批量下载",
      showRisk: true,
      onConfirm: async () => {
        let ok = 0;
        for (const u of selectedUsers) {
          try {
            const res = await downloadUserVideos(u.sec_uid, u.nickname, u.aweme_count || 0);
            if (res.success) ok += 1;
          } catch { /* 单个失败继续 */ }
        }
        toastOk(`已提交 ${ok}/${selectedUsers.length} 个作者的作品下载`);
        setSelected(new Set());
      },
    });
  };

  return (
    <div>
      <div className="mb-3 flex flex-wrap items-center gap-2">
        <Badge variant="secondary">{users.length} 人</Badge>
        <Button variant="outline" size="sm" onClick={() => setSelected(new Set(users.map((u) => u.sec_uid)))} disabled={users.length === 0}>
          <CheckSquare className="h-3.5 w-3.5" /> 全选
        </Button>
        <Button variant="ghost" size="sm" onClick={() => setSelected(new Set())} disabled={selected.size === 0}>
          <Square className="h-3.5 w-3.5" /> 清空
        </Button>
        <Button size="sm" onClick={batchDownload} disabled={selectedUsers.length === 0}>
          <Download className="h-3.5 w-3.5" /> 批量下载选中作者作品（{selectedUsers.length}）
        </Button>
      </div>
      <ErrorBanner message={error} onRetry={() => void load(true)} />
      {loading && users.length === 0 ? (
        <div className="flex items-center justify-center gap-2 py-14 text-[0.82rem] text-text-muted">
          <Loader2 className="h-4 w-4 animate-spin" /> 正在加载{kind === "following" ? "关注" : "粉丝"}列表…
        </div>
      ) : users.length === 0 && !error ? (
        <EmptyBox title={kind === "following" ? "还没有关注任何人" : "暂无粉丝数据"} />
      ) : (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(300px,1fr))] gap-2.5">
          {users.map((u) => (
            <div key={u.sec_uid || u.uid} className="flex items-center gap-3 rounded-[15px] border border-border/60 bg-background-soft/50 px-3.5 py-3">
              <button
                type="button" aria-label="选择作者"
                onClick={() => setSelected((cur) => {
                  const next = new Set(cur);
                  if (next.has(u.sec_uid)) next.delete(u.sec_uid); else next.add(u.sec_uid);
                  return next;
                })}
                className={cn("flex h-6 w-6 shrink-0 items-center justify-center rounded-[7px] border cursor-pointer",
                  selected.has(u.sec_uid) ? "border-accent bg-accent text-white" : "border-border text-text-muted")}
              >
                {selected.has(u.sec_uid) ? <CheckSquare className="h-3.5 w-3.5" /> : <Square className="h-3.5 w-3.5" />}
              </button>
              <button type="button" className="flex min-w-0 flex-1 items-center gap-2.5 text-left cursor-pointer" title="进入主页"
                onClick={() => void openUser(u)}>
                <Avatar src={u.avatar_medium || u.avatar_thumb} name={u.nickname} className="h-10 w-10" />
                <span className="min-w-0">
                  <span className="block truncate text-[0.85rem] font-semibold text-text">{u.nickname}</span>
                  <span className="block truncate text-[0.68rem] text-text-muted">
                    {u.unique_id ? `@${u.unique_id} · ` : ""}{formatNumber(u.follower_count || 0)} 粉丝 · {formatNumber(u.aweme_count || 0)} 作品
                  </span>
                </span>
              </button>
              <SubscribeButton user={{ sec_uid: u.sec_uid, uid: u.uid, nickname: u.nickname, avatar: u.avatar_thumb, unique_id: u.unique_id }} />
              <Button
                variant="outline" size="sm" className="shrink-0 px-2.5"
                disabled={downloadingId === u.sec_uid}
                title="下载该作者全部作品"
                onClick={async () => {
                  setDownloadingId(u.sec_uid);
                  try {
                    const res = await downloadUserVideos(u.sec_uid, u.nickname, u.aweme_count || 0);
                    if (res.success) toastOk(res.message || `开始下载 ${u.nickname} 的作品`);
                    else toastErr(new Error(res.message || "下载启动失败"));
                  } catch (e) { toastErr(e); } finally { setDownloadingId(""); }
                }}
              >
                {downloadingId === u.sec_uid ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Download className="h-3.5 w-3.5" />}
              </Button>
            </div>
          ))}
        </div>
      )}
      {hasMore && (
        <div className="mt-4 flex justify-center">
          <Button variant="outline" size="sm" disabled={loadingMore} onClick={() => void load(false)}>
            {loadingMore && <Loader2 className="h-3.5 w-3.5 animate-spin" />} 加载更多
          </Button>
        </div>
      )}
      <ConfirmHost req={confirm} onClose={() => setConfirm(null)} />
    </div>
  );
}

function OwnVideosPanel({ kind }: { kind: "liked" | "collected" }) {
  const { downloadVideo } = useDownloads();
  const openUser = useSearchStore((s) => s.openUser);
  const [videos, setVideos] = useState<VideoInfo[]>([]);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [detail, setDetail] = useState<VideoInfo | null>(null);
  const [playerIndex, setPlayerIndex] = useState<number | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const res = kind === "liked" ? await getLikedVideos(30, "", 0) : await getCollectedVideos(0, 30);
      if (!res.success) throw new Error(res.message || "加载失败");
      setVideos(res.data || []);
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载失败");
    } finally {
      setLoading(false);
    }
  }, [kind]);

  useEffect(() => { void load(); }, [load]);

  return (
    <div>
      <ErrorBanner message={error} onRetry={() => void load()} />
      {loading && videos.length === 0 ? (
        <div className="flex items-center justify-center gap-2 py-14 text-[0.82rem] text-text-muted">
          <Loader2 className="h-4 w-4 animate-spin" /> 正在加载{kind === "liked" ? "喜欢" : "收藏"}…
        </div>
      ) : videos.length === 0 && !error ? (
        <EmptyBox title={kind === "liked" ? "暂无喜欢的作品" : "暂无收藏的作品"} />
      ) : (
        <div className={VIDEO_CARD_GRID_CLASS}>
          {videos.map((v, i) => (
            <VideoCard key={v.aweme_id} video={v} index={i}
              onSelect={() => setPlayerIndex(i)}
              onDetail={setDetail}
              onDownload={(item) => void downloadVideo(item)}
              onAuthor={(item) => item.author?.sec_uid && void openUser({ sec_uid: item.author.sec_uid, nickname: item.author.nickname } as never)}
            />
          ))}
        </div>
      )}
      <FullscreenPlayer key={playerIndex ?? "closed"} videos={videos}
        initialIndex={playerIndex ?? 0} open={playerIndex !== null}
        onClose={() => setPlayerIndex(null)}
        onDownload={(v) => downloadVideo(v)}
        onShowDetail={(v) => { setPlayerIndex(null); setDetail(v); }} />
      <VideoDetailModal video={detail} open={Boolean(detail)}
        onOpenChange={(o) => { if (!o) setDetail(null); }}
        onDownload={(v) => downloadVideo(v)} />
    </div>
  );
}

