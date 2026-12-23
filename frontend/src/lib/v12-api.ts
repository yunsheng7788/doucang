// 抖藏 v1.2.0 新功能接口层：按 /api/app/* 契约调用后端，字段容错解析。
// 后端返回 { success:false, error/message } 时抛 Error，界面 toast/横幅透传原文。
import { normalizeUser, normalizeVideos } from "./normalizers";
import type { UserInfo, VideoInfo } from "./contracts";

export type Rec = Record<string, any>;

export function asRec(v: unknown): Rec {
  return v && typeof v === "object" && !Array.isArray(v) ? (v as Rec) : {};
}
export function str(v: unknown, fallback = ""): string {
  if (v === null || v === undefined) return fallback;
  const s = String(v).trim();
  return s || fallback;
}
export function num(v: unknown, fallback = 0): number {
  const n = Number(v);
  return Number.isFinite(n) ? n : fallback;
}
export function bool(v: unknown, fallback = false): boolean {
  if (typeof v === "boolean") return v;
  if (typeof v === "number") return v !== 0;
  if (typeof v === "string") return ["true", "1", "yes", "on"].includes(v.toLowerCase());
  return fallback;
}
/** 从各种形状里取数组：items/data/list/results/videos/users/... 或本身是数组 */
export function pickItems(data: unknown, extraKeys: string[] = []): Rec[] {
  if (Array.isArray(data)) return data as Rec[];
  const d = asRec(data);
  const keys = [...extraKeys, "items", "data", "list", "results", "videos", "users", "notices",
    "conversations", "messages", "collections", "subscriptions", "topics", "music", "songs",
    "authors", "files", "works", "comments", "new_items", "new_works", "feed", "records"];
  for (const k of keys) {
    if (Array.isArray(d[k])) return d[k] as Rec[];
  }
  // 一层嵌套：{ data: { items: [...] } }
  for (const k of ["data", "result", "payload"]) {
    if (d[k] && typeof d[k] === "object") {
      const inner = pickItems(d[k], extraKeys);
      if (inner.length) return inner;
    }
  }
  return [];
}
export function backendError(data: unknown, fallback = "请求失败"): string {
  const d = asRec(data);
  return str(d.error) || str(d.message) || str(d.msg) || fallback;
}

async function request(path: string, init?: RequestInit): Promise<Rec> {
  let res: Response;
  try {
    res = await fetch(path, { headers: { "Content-Type": "application/json" }, ...init });
  } catch (e) {
    throw new Error(e instanceof Error ? `无法连接本地后端：${e.message}` : "无法连接本地后端");
  }
  const data = (await res.json().catch(() => ({}))) as Rec;
  if (!res.ok || data.success === false) {
    throw new Error(backendError(data, `请求失败 HTTP ${res.status}`));
  }
  return data;
}
export const apiGet = (path: string) => request(path);
export const apiPost = (path: string, body: Rec = {}) =>
  request(path, { method: "POST", body: JSON.stringify(body) });

function qs(params: Record<string, string | number | undefined | null>): string {
  const p = new URLSearchParams();
  for (const [k, v] of Object.entries(params)) {
    if (v !== undefined && v !== null && v !== "") p.set(k, String(v));
  }
  const s = p.toString();
  return s ? `?${s}` : "";
}

/** 秒/毫秒时间戳统一成毫秒；字符串日期也能解析 */
export function toMs(v: unknown): number {
  if (typeof v === "string" && /[-/T:]/.test(v)) {
    const t = Date.parse(v);
    return Number.isFinite(t) ? t : 0;
  }
  const n = num(v);
  if (!n) return 0;
  return n < 1e12 ? n * 1000 : n;
}
export function fmtDateTime(v: unknown): string {
  const ms = toMs(v);
  if (!ms) return "—";
  const d = new Date(ms);
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())} ${pad(d.getHours())}:${pad(d.getMinutes())}`;
}
export function fmtAgo(v: unknown): string {
  const ms = toMs(v);
  if (!ms) return "从未";
  const diff = Date.now() - ms;
  if (diff < 60_000) return "刚刚";
  if (diff < 3600_000) return `${Math.floor(diff / 60_000)}分钟前`;
  if (diff < 86400_000) return `${Math.floor(diff / 3600_000)}小时前`;
  if (diff < 7 * 86400_000) return `${Math.floor(diff / 86400_000)}天前`;
  return fmtDateTime(v).slice(0, 10);
}

// ── 订阅监控 ──
export interface Subscription {
  id: string; sec_uid: string; uid: string; nickname: string; avatar: string;
  unique_id: string; last_checked_at: number; new_count: number;
  auto_download: boolean; enabled: boolean; last_error: string; raw: Rec;
}
export interface SubSettings { enabled: boolean; interval_minutes: number; auto_download: boolean }
export interface NewWork {
  aweme_id: string; title: string; cover: string; author: string; sec_uid: string;
  create_time: number; downloaded: boolean; video: VideoInfo | null; raw: Rec;
}

function normSub(r: Rec): Subscription {
  const u = asRec(r.user || r.author);
  return {
    id: str(r.id) || str(r.sec_uid) || str(u.sec_uid),
    sec_uid: str(r.sec_uid) || str(u.sec_uid),
    uid: str(r.uid) || str(u.uid),
    nickname: str(r.nickname) || str(u.nickname) || "未知作者",
    avatar: str(r.avatar) || str(r.avatar_thumb) || str(r.avatar_medium) || str(u.avatar_thumb) || str(u.avatar_medium),
    unique_id: str(r.unique_id) || str(u.unique_id),
    last_checked_at: toMs(r.last_checked_at ?? r.last_check_at ?? r.last_check ?? r.checked_at),
    new_count: num(r.new_count ?? r.unread_count ?? r.new_works_count),
    auto_download: bool(r.auto_download, true),
    enabled: bool(r.enabled, true),
    last_error: str(r.last_error) || str(r.error),
    raw: r,
  };
}
function normNewWork(r: Rec): NewWork {
  const v = r.video && typeof r.video === "object" ? normalizeVideos([r.video])[0] || null : null;
  const a = asRec(r.author);
  return {
    aweme_id: str(r.aweme_id) || str(v?.aweme_id),
    title: str(r.title) || str(r.desc) || str(v?.desc) || "无文案",
    cover: str(r.cover) || str(r.cover_url) || str(v?.cover_url) || str(asRec(v?.video).cover),
    author: str(r.author_nickname) || str(r.nickname) || str(a.nickname) || str(v?.author?.nickname),
    sec_uid: str(r.sec_uid) || str(a.sec_uid) || str(v?.author?.sec_uid),
    create_time: toMs(r.create_time ?? r.found_at ?? r.discovered_at),
    downloaded: bool(r.downloaded) || str(r.status) === "downloaded",
    video: v,
    raw: r,
  };
}

export async function getSubscriptions(): Promise<{ items: Subscription[]; settings: SubSettings; newWorks: NewWork[] }> {
  const data = await apiGet("/api/app/subscriptions");
  const s = asRec(data.settings || data.config);
  return {
    items: pickItems(data, ["subscriptions", "targets"]).map(normSub),
    settings: {
      enabled: bool(s.enabled ?? data.enabled, true),
      interval_minutes: num(s.interval_minutes ?? s.interval ?? data.interval_minutes, 60) || 60,
      auto_download: bool(s.auto_download, true),
    },
    newWorks: pickItems(asRec(data.new_items ? data : {}), ["new_items"]).length
      ? (data.new_items as Rec[]).map(normNewWork)
      : Array.isArray(data.new_works) ? (data.new_works as Rec[]).map(normNewWork) : [],
  };
}
export const addSubscription = (u: { sec_uid?: string; uid?: string; nickname?: string; avatar?: string; unique_id?: string }) =>
  apiPost("/api/app/subscriptions/add", {
    sec_uid: u.sec_uid || "", uid: u.uid || "", nickname: u.nickname || "",
    avatar: u.avatar || "", avatar_thumb: u.avatar || "", unique_id: u.unique_id || "",
  });
export const removeSubscription = (sub: Subscription) =>
  apiPost("/api/app/subscriptions/remove", { id: sub.id, sec_uid: sub.sec_uid, uid: sub.uid });
export const saveSubscriptionSettings = (s: Partial<SubSettings> & { sec_uid?: string; auto_download?: boolean }) =>
  apiPost("/api/app/subscriptions/settings", { ...s });
export async function checkSubscriptionsNow(): Promise<{ message: string; newWorks: NewWork[]; raw: Rec }> {
  const data = await apiPost("/api/app/subscriptions/check-now", {});
  const works = [...(Array.isArray(data.new_items) ? data.new_items : []),
    ...(Array.isArray(data.new_works) ? data.new_works : [])] as Rec[];
  return { message: str(data.message) || "检查完成", newWorks: works.map(normNewWork), raw: data };
}

// ── 本地媒体库 ──
export interface LibraryItem {
  id: string; path: string; title: string; author: string; author_id: string;
  cover: string; size: number; mtime: number; aweme_id: string;
  media_type: string; duration: number; is_duplicate: boolean; raw: Rec;
}
export interface LibraryStats {
  total_count: number; total_size: number; video_count: number; image_count: number;
  audio_count: number; duplicate_count: number; duplicate_size: number;
  authors: Array<{ author: string; count: number; size: number }>; raw: Rec;
}
function normLibraryItem(r: Rec): LibraryItem {
  const path = str(r.path) || str(r.file_path) || str(r.full_path);
  return {
    id: str(r.id) || path || str(r.aweme_id),
    path,
    title: str(r.title) || str(r.desc) || str(r.filename) || str(r.name) || "未命名",
    author: str(r.author) || str(r.author_nickname) || str(asRec(r.author).nickname) || "未知作者",
    author_id: str(r.author_id) || str(r.sec_uid),
    cover: str(r.cover) || str(r.cover_url) || str(r.poster) || str(r.thumbnail),
    size: num(r.size ?? r.file_size ?? r.bytes),
    mtime: toMs(r.mtime ?? r.modified_at ?? r.timestamp ?? r.create_time ?? r.downloaded_at),
    aweme_id: str(r.aweme_id),
    media_type: str(r.media_type) || str(r.file_type) || str(r.type) || "video",
    duration: num(r.duration),
    is_duplicate: bool(r.is_duplicate ?? r.duplicate),
    raw: r,
  };
}
export async function getLibrary(params: { query?: string; author?: string; sort?: string; order?: string }): Promise<LibraryItem[]> {
  const data = await apiGet(`/api/app/library${qs(params)}`);
  return pickItems(data, ["files", "items"]).map(normLibraryItem);
}
export async function getLibraryStats(): Promise<LibraryStats> {
  const data = await apiGet("/api/app/library/stats");
  const s = asRec(data.stats || data);
  let authors: LibraryStats["authors"] = [];
  if (Array.isArray(s.authors)) {
    authors = (s.authors as Rec[]).map((a) => ({
      author: str(a.author) || str(a.nickname) || str(a.name),
      count: num(a.count), size: num(a.size ?? a.total_size),
    })).filter((a) => a.author);
  } else if (s.author_counts && typeof s.author_counts === "object") {
    authors = Object.entries(s.author_counts as Rec).map(([author, count]) => ({ author, count: num(count), size: 0 }));
  }
  const byType = asRec(s.by_type);
  return {
    total_count: num(s.total_count ?? s.count ?? s.file_count),
    total_size: num(s.total_size ?? s.size ?? s.total_bytes),
    video_count: num(s.video_count ?? byType.video),
    image_count: num(s.image_count ?? byType.image),
    audio_count: num(s.audio_count ?? byType.audio),
    duplicate_count: num(s.duplicate_count ?? s.duplicates ?? s.duplicate_files),
    duplicate_size: num(s.duplicate_size ?? s.duplicate_bytes),
    authors, raw: data,
  };
}
export const deleteLibraryItem = (item: LibraryItem) =>
  apiPost("/api/app/library/delete", { id: item.id, path: item.path, aweme_id: item.aweme_id });
export const cleanLibraryDuplicates = () => apiPost("/api/app/library/duplicates/clean", {});

// ── 互动写操作 ──
export const actionLike = (awemeId: string, liked: boolean) =>
  apiPost("/api/app/action/like", { aweme_id: awemeId, liked, action: liked ? "like" : "unlike" });
export const actionCollect = (awemeId: string, collected: boolean) =>
  apiPost("/api/app/action/collect", { aweme_id: awemeId, collected, action: collected ? "collect" : "uncollect" });
export const actionFollow = (user: { uid?: string; sec_uid?: string }, follow: boolean) =>
  apiPost("/api/app/action/follow", {
    user_id: user.uid || "", uid: user.uid || "", sec_uid: user.sec_uid || "",
    follow, action: follow ? "follow" : "unfollow",
  });
export const actionComment = (p: { aweme_id: string; text: string; reply_id?: string; reply_to_reply_id?: string }) =>
  apiPost("/api/app/action/comment", {
    aweme_id: p.aweme_id, text: p.text,
    reply_id: p.reply_id || "", reply_cid: p.reply_id || "",
    reply_to_reply_id: p.reply_to_reply_id || "",
  });

// ── 主页管理 ──
export const editProfile = (p: { nickname?: string; signature?: string; avatar_base64?: string; avatar_filename?: string }) =>
  apiPost("/api/app/profile/edit", { ...p });
export type WorkAction = "pin" | "unpin" | "private" | "public" | "delete";
export const workAction = (awemeId: string, action: WorkAction) =>
  apiPost("/api/app/profile/work-action", { aweme_id: awemeId, action });
export async function getProfileUsers(kind: "following" | "followers", secUid?: string, cursor?: string): Promise<{ users: UserInfo[]; cursor: string; hasMore: boolean }> {
  const data = await apiGet(`/api/app/profile/${kind}${qs({ sec_uid: secUid, cursor, count: 30 })}`);
  return {
    users: pickItems(data, ["users"]).map((u) => normalizeUser(u)),
    cursor: str(data.cursor_str) || str(data.cursor) || str(data.next_cursor),
    hasMore: bool(data.has_more),
  };
}
export async function getProfileOverview(secUid?: string): Promise<{ stats: Rec; topVideos: VideoInfo[]; raw: Rec }> {
  const data = await apiGet(`/api/app/profile/overview${qs({ sec_uid: secUid })}`);
  const stats = asRec(data.stats || data.overview || data.user || data);
  const topRaw = (Array.isArray(data.top_videos) ? data.top_videos
    : Array.isArray(data.ranking) ? data.ranking
    : Array.isArray(data.videos) ? data.videos : []) as Rec[];
  return { stats, topVideos: normalizeVideos(topRaw), raw: data };
}

// ── 通知与私信 ──
export interface NoticeRow {
  id: string; type: string; type_label: string; actor_name: string; actor_avatar: string;
  actor_sec_uid: string; content: string; create_time: number; has_read: boolean;
  aweme_id: string; cover: string; raw: Rec;
}
export function normNotice(r: Rec): NoticeRow {
  const users = Array.isArray(r.users) ? (r.users as Rec[]) : [];
  const actor = asRec(r.actor || r.user || r.from_user || users[0]);
  const aweme = asRec(r.aweme || r.video);
  const comment = asRec(r.comment);
  return {
    id: str(r.id) || str(r.notice_id) || `${str(r.type)}-${str(r.create_time)}-${str(actor.uid)}`,
    type: str(r.type) || str(r.notice_type),
    type_label: str(r.type_label) || str(r.label_text) || str(r.label),
    actor_name: str(actor.nickname) || str(r.actor_name) || "抖音用户",
    actor_avatar: str(actor.avatar) || str(actor.avatar_thumb) || str(actor.avatar_medium),
    actor_sec_uid: str(actor.sec_uid),
    content: str(r.content) || str(r.text) || str(comment.text) || str(r.label_text),
    create_time: toMs(r.create_time ?? r.time ?? r.timestamp),
    has_read: bool(r.has_read ?? r.read),
    aweme_id: str(aweme.aweme_id) || str(r.aweme_id),
    cover: str(aweme.cover) || str(aweme.cover_url) || str(r.cover),
    raw: r,
  };
}
export async function getNoticesV12(cursor?: string): Promise<{ items: NoticeRow[]; cursor: string; hasMore: boolean; unread: number }> {
  const data = await apiGet(`/api/app/notices${qs({ cursor, max_time: cursor, count: 30 })}`);
  return {
    items: pickItems(data, ["notices"]).map(normNotice),
    cursor: str(data.cursor_str) || str(data.cursor) || str(data.next_cursor) || str(data.max_time),
    hasMore: bool(data.has_more),
    unread: num(data.unread_count),
  };
}
export interface Conversation {
  id: string; uid: string; sec_uid: string; nickname: string; avatar: string;
  last_message: string; last_time: number; unread_count: number; raw: Rec;
}
export interface ChatMessage {
  id: string; text: string; sender_uid: string; is_self: boolean; create_time: number; type: string; raw: Rec;
}
export async function getConversations(): Promise<Conversation[]> {
  const data = await apiGet("/api/app/messages/conversations");
  return pickItems(data, ["conversations"]).map((r) => {
    const u = asRec(r.user || r.peer || r.friend);
    const last = asRec(r.last_message);
    return {
      id: str(r.id) || str(r.conversation_id) || str(r.conv_id) || str(u.sec_uid) || str(u.uid),
      uid: str(r.uid) || str(u.uid),
      sec_uid: str(r.sec_uid) || str(u.sec_uid),
      nickname: str(r.nickname) || str(u.nickname) || "抖音用户",
      avatar: str(r.avatar) || str(r.avatar_thumb) || str(u.avatar_thumb) || str(u.avatar),
      last_message: str(r.last_message_text) || str(last.text) || str(last.content) ||
        (typeof r.last_message === "string" ? r.last_message : ""),
      last_time: toMs(r.last_time ?? r.update_time ?? last.create_time),
      unread_count: num(r.unread_count ?? r.unread),
      raw: r,
    };
  });
}
export async function getMessageHistory(conv: Conversation): Promise<ChatMessage[]> {
  const data = await apiGet(`/api/app/messages/history${qs({
    conversation_id: conv.id, conv_id: conv.id, sec_uid: conv.sec_uid, uid: conv.uid, count: 50,
  })}`);
  const selfUid = str(data.self_uid) || str(data.my_uid);
  return pickItems(data, ["messages"]).map((r, i) => {
    const sender = str(r.sender_uid) || str(r.from_uid) || str(asRec(r.sender).uid);
    return {
      id: str(r.id) || str(r.message_id) || `m-${i}`,
      text: str(r.text) || str(r.content) || str(r.message) || "[非文本消息]",
      sender_uid: sender,
      is_self: bool(r.is_self ?? r.from_me ?? r.is_me) || (Boolean(selfUid) && sender === selfUid),
      create_time: toMs(r.create_time ?? r.time ?? r.timestamp),
      type: str(r.type) || str(r.message_type),
      raw: r,
    };
  }).sort((a, b) => a.create_time - b.create_time);
}

// ── 搜索增强 / 关注动态 ──
export async function searchVideos(keyword: string, cursor?: string): Promise<{ videos: VideoInfo[]; cursor: string; hasMore: boolean }> {
  const data = await apiGet(`/api/app/search-videos${qs({ keyword, cursor, count: 30 })}`);
  return {
    videos: normalizeVideos(pickItems(data, ["videos"])),
    cursor: str(data.cursor_str) || str(data.cursor) || str(data.next_cursor),
    hasMore: bool(data.has_more),
  };
}
export interface TopicItem { id: string; name: string; desc: string; view_count: number; video_count: number; cover: string; raw: Rec }
export async function searchTopics(keyword: string): Promise<TopicItem[]> {
  const data = await apiGet(`/api/app/search-topics${qs({ keyword, count: 30 })}`);
  return pickItems(data, ["topics", "challenges"]).map((r) => {
    const c = asRec(r.challenge || r.topic || r);
    return {
      id: str(c.id) || str(c.challenge_id) || str(c.cid) || str(c.name),
      name: str(c.name) || str(c.title) || str(c.cha_name) || "话题",
      desc: str(c.desc) || str(c.description),
      view_count: num(c.view_count ?? c.play_count ?? c.view_times),
      video_count: num(c.video_count ?? c.aweme_count ?? c.user_count),
      cover: str(c.cover) || str(c.cover_url) || str(c.icon),
      raw: r,
    };
  });
}
export interface MusicItem { id: string; title: string; author: string; cover: string; play_url: string; duration: number; use_count: number; raw: Rec }
export async function searchMusic(keyword: string): Promise<MusicItem[]> {
  const data = await apiGet(`/api/app/search-music${qs({ keyword, count: 30 })}`);
  return pickItems(data, ["music", "songs"]).map((r) => {
    const m = asRec(r.music || r);
    return {
      id: str(m.id) || str(m.music_id) || str(m.mid) || str(m.title),
      title: str(m.title) || str(m.name) || "未知音乐",
      author: str(m.author) || str(m.artist) || str(m.owner_nickname),
      cover: str(m.cover) || str(m.cover_url) || str(m.album_cover),
      play_url: str(m.play_url) || str(m.play_addr) || str(asRec(m.play_url).url),
      duration: num(m.duration),
      use_count: num(m.use_count ?? m.user_count ?? m.video_count),
      raw: r,
    };
  });
}
export async function getFollowingFeed(cursor?: string): Promise<{ videos: VideoInfo[]; cursor: string; hasMore: boolean }> {
  const data = await apiGet(`/api/app/following-feed${qs({ cursor, count: 30 })}`);
  return {
    videos: normalizeVideos(pickItems(data, ["videos", "feed"])),
    cursor: str(data.cursor_str) || str(data.cursor) || str(data.next_cursor),
    hasMore: bool(data.has_more),
  };
}

// ── 收藏夹管理 ──
export interface CollectionFolder {
  id: string; name: string; desc: string; count: number; cover: string;
  is_default: boolean; videos: VideoInfo[]; raw: Rec;
}
export async function getCollections(): Promise<CollectionFolder[]> {
  const data = await apiGet("/api/app/collections");
  return pickItems(data, ["collections", "folders"]).map((r) => ({
    id: str(r.id) || str(r.collection_id) || str(r.folder_id) || str(r.name),
    name: str(r.name) || str(r.title) || str(r.folder_name) || "收藏夹",
    desc: str(r.desc) || str(r.description),
    count: num(r.count ?? r.video_count ?? r.aweme_count ?? r.total),
    cover: str(r.cover) || str(r.cover_url),
    is_default: bool(r.is_default ?? r.default),
    videos: Array.isArray(r.videos) ? normalizeVideos(r.videos) : [],
    raw: r,
  }));
}
export const createCollection = (name: string) => apiPost("/api/app/collections/create", { name, title: name });
export const renameCollection = (id: string, name: string) =>
  apiPost("/api/app/collections/rename", { id, collection_id: id, name, title: name });
export const moveToCollection = (p: { collection_id: string; aweme_id: string; action: "add" | "remove"; from_collection_id?: string }) =>
  apiPost("/api/app/collections/move", { ...p, id: p.collection_id });
export const downloadCollection = (id: string) =>
  apiPost("/api/app/collections/download", { id, collection_id: id });

// ── 评论工具 ──
export interface HotComment { cid: string; text: string; nickname: string; avatar: string; digg_count: number; create_time: number; raw: Rec }
export async function getHotComments(awemeId: string): Promise<HotComment[]> {
  const data = await apiGet(`/api/app/comments/hot${qs({ aweme_id: awemeId, count: 20 })}`);
  return pickItems(data, ["comments", "hot"]).map((r) => {
    const u = asRec(r.user);
    return {
      cid: str(r.cid) || str(r.id),
      text: str(r.text) || str(r.content),
      nickname: str(u.nickname) || str(r.nickname) || "抖音用户",
      avatar: str(u.avatar_thumb) || str(u.avatar) || str(r.avatar),
      digg_count: num(r.digg_count ?? r.like_count),
      create_time: toMs(r.create_time),
      raw: r,
    };
  }).sort((a, b) => b.digg_count - a.digg_count);
}
export const downloadCommentImages = (awemeId: string) =>
  apiPost("/api/app/comments/images-download", { aweme_id: awemeId });

/** 导出评论 CSV：后端可能直接回 CSV 文件、或 JSON {path/download_url/csv}，都兼容 */
export async function exportCommentsCsv(awemeId: string): Promise<string> {
  const res = await fetch("/api/app/comments/export", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ aweme_id: awemeId, format: "csv" }),
  });
  const ctype = res.headers.get("content-type") || "";
  if (ctype.includes("csv") || ctype.includes("octet-stream")) {
    const blob = await res.blob();
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `comments-${awemeId}.csv`;
    a.click();
    URL.revokeObjectURL(url);
    return "CSV 已开始下载";
  }
  const data = (await res.json().catch(() => ({}))) as Rec;
  if (!res.ok || data.success === false) throw new Error(backendError(data, `导出失败 HTTP ${res.status}`));
  if (typeof data.csv === "string" && data.csv) {
    const blob = new Blob(["\ufeff" + data.csv], { type: "text/csv;charset=utf-8" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = str(data.filename) || `comments-${awemeId}.csv`;
    a.click();
    URL.revokeObjectURL(url);
    return "CSV 已开始下载";
  }
  return str(data.message) || (data.path ? `已导出到 ${str(data.path)}` : "导出完成");
}
