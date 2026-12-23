import { useEffect, useState, type ReactNode } from "react";
import { AlertTriangle, BellPlus, Check, Heart, Loader2, ShieldAlert, Star, UserCheck, UserPlus } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { useToastStore } from "@/components/ui/toast";
import { useAppStore } from "@/stores/app-store";
import { mediaProxyUrl, type VideoInfo } from "@/lib/tauri";
import { actionCollect, actionFollow, actionLike, addSubscription } from "@/lib/v12-api";
import { cn } from "@/lib/utils";

export function toastOk(message: string) {
  useToastStore.getState().toast(message, "success");
}
export function toastErr(error: unknown, fallback = "操作失败") {
  useToastStore.getState().toast(error instanceof Error ? error.message : fallback, "error");
}

/** 防风控提示：写操作/高频请求场景统一文案 */
export function RiskHint({ className, text }: { className?: string; text?: string }) {
  return (
    <div className={cn("flex items-start gap-2 rounded-[12px] border border-warning/20 bg-warning-soft px-3 py-2 text-[0.72rem] leading-relaxed text-text-secondary", className)}>
      <ShieldAlert className="mt-0.5 h-3.5 w-3.5 shrink-0 text-warning" />
      <span>{text || "写操作由你手动触发、逐条执行。请勿短时间内密集点赞/关注/评论，频繁操作可能触发抖音风控验证甚至账号限制。"}</span>
    </div>
  );
}

export interface ConfirmReq {
  title: string;
  description: ReactNode;
  actionLabel?: string;
  danger?: boolean;
  /** 强确认：需输入指定文字（如作品删除输入「删除」） */
  requireText?: string;
  showRisk?: boolean;
  onConfirm: () => Promise<void> | void;
}

export function ConfirmHost({ req, onClose }: { req: ConfirmReq | null; onClose: () => void }) {
  const [busy, setBusy] = useState(false);
  const [typed, setTyped] = useState("");
  useEffect(() => { setTyped(""); setBusy(false); }, [req]);
  if (!req) return null;
  const blocked = Boolean(req.requireText) && typed.trim() !== req.requireText;
  return (
    <Dialog open onOpenChange={(open) => { if (!open && !busy) onClose(); }}>
      <DialogContent className="max-w-md">
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2">
            {req.danger && <AlertTriangle className="h-4.5 w-4.5 text-danger" />}
            {req.title}
          </DialogTitle>
          <DialogDescription asChild>
            <div className="space-y-2 text-[0.82rem] leading-relaxed">{req.description}</div>
          </DialogDescription>
        </DialogHeader>
        {req.showRisk && <RiskHint className="mt-3" />}
        {req.requireText && (
          <div className="mt-3">
            <div className="mb-1.5 text-[0.74rem] text-text-muted">请输入「{req.requireText}」以确认</div>
            <input
              value={typed}
              onChange={(e) => setTyped(e.target.value)}
              className="h-10 w-full rounded-[10px] border border-border bg-background-soft px-3 text-[0.85rem] text-text outline-none focus:border-accent"
              placeholder={req.requireText}
            />
          </div>
        )}
        <DialogFooter>
          <Button variant="ghost" size="sm" disabled={busy} onClick={onClose}>取消</Button>
          <Button
            variant={req.danger ? "danger" : "default"}
            size="sm"
            disabled={busy || blocked}
            onClick={async () => {
              setBusy(true);
              try {
                await req.onConfirm();
                onClose();
              } catch (e) {
                toastErr(e);
              } finally {
                setBusy(false);
              }
            }}
          >
            {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
            {req.actionLabel || "确认"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

export function PageHeader({ icon: Icon, title, desc, children }: {
  icon: React.ElementType; title: string; desc?: string; children?: ReactNode;
}) {
  return (
    <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
      <div className="flex items-center gap-3">
        <div className="flex h-10 w-10 items-center justify-center rounded-[13px] bg-accent-soft text-accent">
          <Icon className="h-5 w-5" />
        </div>
        <div>
          <h2 className="text-[1.02rem] font-[780] tracking-tight text-text">{title}</h2>
          {desc && <p className="text-[0.74rem] text-text-muted">{desc}</p>}
        </div>
      </div>
      {children && <div className="flex flex-wrap items-center gap-2">{children}</div>}
    </div>
  );
}

export function ErrorBanner({ message, onRetry }: { message: string; onRetry?: () => void }) {
  if (!message) return null;
  return (
    <div className="mb-3 flex flex-wrap items-center gap-3 rounded-[14px] border border-danger/25 bg-danger-soft px-4 py-3 text-[0.8rem] text-danger">
      <AlertTriangle className="h-4 w-4 shrink-0" />
      <span className="min-w-0 flex-1 break-words">{message}</span>
      {onRetry && (
        <Button variant="danger-outline" size="sm" onClick={onRetry}>重试</Button>
      )}
    </div>
  );
}

export function EmptyBox({ title, desc, action }: { title: string; desc?: string; action?: ReactNode }) {
  return (
    <div className="rounded-[18px] border border-dashed border-border bg-surface-solid/45 px-6 py-10 text-center">
      <div className="text-[0.9rem] font-semibold text-text">{title}</div>
      {desc && <p className="mx-auto mt-1.5 max-w-[420px] text-[0.78rem] leading-relaxed text-text-muted">{desc}</p>}
      {action && <div className="mt-4 flex justify-center">{action}</div>}
    </div>
  );
}

export function Toggle({ checked, onChange, disabled, label }: {
  checked: boolean; onChange: (v: boolean) => void; disabled?: boolean; label?: string;
}) {
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-label={label}
      title={label}
      disabled={disabled}
      onClick={(e) => { e.stopPropagation(); onChange(!checked); }}
      className={cn(
        "relative h-6 w-11 shrink-0 rounded-full transition-colors disabled:opacity-50 cursor-pointer",
        checked ? "bg-accent" : "bg-white/[0.14]"
      )}
    >
      <span className={cn(
        "absolute top-0.5 h-5 w-5 rounded-full bg-white shadow transition-all",
        checked ? "left-[22px]" : "left-0.5"
      )} />
    </button>
  );
}

export function Avatar({ src, name, className }: { src?: string; name?: string; className?: string }) {
  const [failed, setFailed] = useState(false);
  useEffect(() => setFailed(false), [src]);
  return (
    <div className={cn("flex shrink-0 items-center justify-center overflow-hidden rounded-full bg-accent-soft text-accent", className || "h-10 w-10")}>
      {src && !failed ? (
        <img src={mediaProxyUrl(src, "image")} alt={name || ""} className="h-full w-full object-cover" onError={() => setFailed(true)} />
      ) : (
        <span className="text-[0.8rem] font-bold">{(name || "?").slice(0, 1).toUpperCase()}</span>
      )}
    </div>
  );
}

export interface SubscribableUser {
  sec_uid?: string; uid?: string; nickname?: string; avatar?: string; unique_id?: string;
}

/** 「订阅」按钮：加入订阅监控（搜索结果/主页/点赞作者等处复用） */
export function SubscribeButton({ user, size = "sm", className }: {
  user: SubscribableUser; size?: "sm" | "default"; className?: string;
}) {
  const [done, setDone] = useState(false);
  const [busy, setBusy] = useState(false);
  const currentSecUid = useAppStore((s) => s.currentSecUid);
  if (!user.sec_uid && !user.uid) return null;
  if (user.sec_uid && currentSecUid && user.sec_uid === currentSecUid) return null;
  return (
    <Button
      variant={done ? "success-outline" : "outline"}
      size={size}
      disabled={busy || done}
      className={className}
      title="加入订阅监控，有新作时提醒/自动下载"
      onClick={async (e) => {
        e.stopPropagation();
        setBusy(true);
        try {
          const res = await addSubscription(user);
          setDone(true);
          toastOk(res.message ? String(res.message) : `已订阅 ${user.nickname || "该作者"}，可在「订阅监控」查看`);
        } catch (err) {
          toastErr(err, "订阅失败");
        } finally {
          setBusy(false);
        }
      }}
    >
      {busy ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : done ? <Check className="h-3.5 w-3.5" /> : <BellPlus className="h-3.5 w-3.5" />}
      {done ? "已订阅" : "订阅"}
    </Button>
  );
}

/** 视频互动写操作条：点赞 / 收藏 / 关注作者 / 订阅作者（明确点击触发，失败透传） */
export function VideoWriteButtons({ video, onChanged }: {
  video: VideoInfo;
  onChanged?: (patch: Partial<VideoInfo>) => void;
}) {
  const currentSecUid = useAppStore((s) => s.currentSecUid);
  const [liked, setLiked] = useState(Boolean(video.is_liked));
  const [collected, setCollected] = useState(Boolean(video.is_collected));
  const [following, setFollowing] = useState(Boolean(video.author?.is_follow) || (video.author?.follow_status || 0) > 0);
  const [busy, setBusy] = useState<string>("");
  useEffect(() => {
    setLiked(Boolean(video.is_liked));
    setCollected(Boolean(video.is_collected));
    setFollowing(Boolean(video.author?.is_follow) || (video.author?.follow_status || 0) > 0);
  }, [video.aweme_id, video.is_liked, video.is_collected, video.author?.is_follow, video.author?.follow_status]);

  const isSelf = Boolean(video.author?.sec_uid && currentSecUid && video.author.sec_uid === currentSecUid);

  const run = async (key: string, fn: () => Promise<unknown>, apply: () => void, revert: () => void, okMsg: string) => {
    if (busy) return;
    setBusy(key);
    apply();
    try {
      const res = (await fn()) as { message?: string };
      toastOk(res?.message ? String(res.message) : okMsg);
    } catch (e) {
      revert();
      toastErr(e);
    } finally {
      setBusy("");
    }
  };

  return (
    <div className="flex flex-wrap items-center gap-2">
      <Button
        variant={liked ? "default" : "outline"} size="sm" disabled={Boolean(busy)}
        onClick={() => void run("like", () => actionLike(video.aweme_id, !liked),
          () => { setLiked(!liked); onChanged?.({ is_liked: !liked }); },
          () => { setLiked(liked); onChanged?.({ is_liked: liked }); },
          liked ? "已取消点赞" : "已点赞")}
      >
        {busy === "like" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Heart className={cn("h-3.5 w-3.5", liked && "fill-current")} />}
        {liked ? "已点赞" : "点赞"}
      </Button>
      <Button
        variant={collected ? "default" : "outline"} size="sm" disabled={Boolean(busy)}
        onClick={() => void run("collect", () => actionCollect(video.aweme_id, !collected),
          () => { setCollected(!collected); onChanged?.({ is_collected: !collected }); },
          () => { setCollected(collected); onChanged?.({ is_collected: collected }); },
          collected ? "已取消收藏" : "已收藏")}
      >
        {busy === "collect" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Star className={cn("h-3.5 w-3.5", collected && "fill-current")} />}
        {collected ? "已收藏" : "收藏"}
      </Button>
      {!isSelf && video.author && (
        <Button
          variant={following ? "outline" : "default"} size="sm" disabled={Boolean(busy)}
          onClick={() => void run("follow",
            () => actionFollow({ uid: video.author.uid, sec_uid: video.author.sec_uid }, !following),
            () => setFollowing(!following), () => setFollowing(following),
            following ? "已取消关注" : "已关注作者")}
        >
          {busy === "follow" ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : following ? <UserCheck className="h-3.5 w-3.5" /> : <UserPlus className="h-3.5 w-3.5" />}
          {following ? "已关注" : "关注作者"}
        </Button>
      )}
      {!isSelf && video.author && (
        <SubscribeButton user={{
          sec_uid: video.author.sec_uid, uid: video.author.uid,
          nickname: video.author.nickname,
          avatar: video.author.avatar_thumb || video.author.avatar_medium,
          unique_id: video.author.unique_id,
        }} />
      )}
    </div>
  );
}
