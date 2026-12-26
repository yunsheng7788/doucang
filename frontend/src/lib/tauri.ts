// 个人维护版桥接层：核心功能走本地后端（server.py），AI/自动化/MCP/私信已禁用。
// 原界面来自 better-douyin 公开壳（非商用许可，个人使用）。

import { APP_VERSION, GITHUB_URL } from "@/lib/app-config";
import type {
  AccountInfo,
  AiInteractionConfig,
  AiInteractionSuggestPayload,
  AiInteractionSuggestResponse,
  ApiResponse,
  AppConfig,
  AuthorInfo,
  CollectedMixItem,
  CollectedMixesResponse,
  CollectedVideosResponse,
  CommentDiggResponse,
  CommentInfo,
  CommentsResponse,
  CookieStatus,
  CreatorMonitorConfig,
  CreatorMonitorSnapshot,
  CreatorMonitorTarget,
  DownloadFilesResult,
  FollowResponse,
  FollowingListResponse,
  FriendChatStateResponse,
  FriendMessageHistoryResponse,
  FriendOnlineStatusResponse,
  HistoryItem,
  LikedAuthorsResponse,
  LikedVideosResponse,
  LinkParseResponse,
  McpConnectionInfo,
  McpLogEntry,
  McpStatus,
  MixVideosResponse,
  NoticesResponse,
  PublishCommentResponse,
  RecommendedFeedType,
  RecommendedResponse,
  SearchUserResponse,
  SendFriendMessageResponse,
  ShareFriend,
  ShareFriendsResponse,
  UserDetailResponse,
  UserInfo,
  UserVideosResponse,
  VideoDetailResponse,
  VideoInfo,
  VideoRelationResponse,
} from "./contracts";

export type * from "./contracts";

export {
  getErrorMessage,
  normalizeHistoryItem,
  normalizeLikedVideo,
  normalizeUser,
  normalizeVideo,
  normalizeVideos,
} from "./normalizers";

type Listener = (payload: unknown) => void;
type DemoTask = {
  id: string;
  task_id: string;
  desc: string;
  display_name: string;
  progress: number;
  status: string;
  total: number;
  completed: number;
  message?: string;
};

type ImConnectionStatusResponse = {
  success: boolean;
  connected: boolean;
  message?: string;
  updated_at?: number;
  updatedAt?: number;
  listener_epoch?: number;
  listenerEpoch?: number;
};

const demoCover = "/animated_icon.svg";
const demoVideoUrl = "https://interactive-examples.mdn.mozilla.net/media/cc0-videos/flower.mp4";
const now = Math.floor(Date.now() / 1000);
const listeners = new Map<string, Set<Listener>>();


const COOKIE_LOGIN_STATUS_EVENT = "cookie-login-status";

// ---- 本地后端调用 ----
async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...init,
  });
  const data = (await res.json().catch(() => ({}))) as Record<string, unknown>;
  if (!res.ok && data.success === undefined) {
    throw new Error(String(data.message || data.error || `请求失败 HTTP ${res.status}`));
  }
  return data as T;
}
const postJson = <T,>(path: string, body: unknown) =>
  api<T>(path, { method: "POST", body: JSON.stringify(body) });

// 抖音游标超过 JS 安全整数，精确值只在桥接层缓存，界面传回的数字只作翻页信号
const cursorCache: Record<string, string> = { liked: "0", collected: "0" };
function exactCursorKey(key: string, signal: number): string {
  if (!signal) cursorCache[key] = "0";
  return cursorCache[key] || "0";
}
function exactCursor(kind: string, signal: number): string {
  if (!signal) cursorCache[kind] = "0";
  return cursorCache[kind] || "0";
}

let taskPoller: ReturnType<typeof setInterval> | null = null;
const finishedTasks = new Set<string>();
function pollTasks() {
  if (taskPoller) return;
  taskPoller = setInterval(async () => {
    try {
      const data = await api<{ tasks: Array<Record<string, unknown>> }>("/api/app/tasks");
      let active = false;
      for (const t of data.tasks || []) {
        const id = String(t.task_id);
        if (t.status === "downloading" || t.status === "paused" || t.status === "pending") {
          active = true;
          emit("download-progress", { task_id: id, desc: t.desc, display_name: t.display_name,
            progress: t.progress, status: t.status,
            queue_position: t.queue_position, queue_total: t.queue_total,
            file_path: t.file_path });
        } else if (!finishedTasks.has(id)) {
          finishedTasks.add(id);
          if (t.status === "completed") {
            emit("download-completed", { task_id: id, display_name: t.display_name,
              message: `下载完成: ${t.display_name || id}` });
          } else if (t.status === "failed") {
            emit("download-failed", { task_id: id, error: String(t.error || "下载失败") });
          } else if (t.status === "cancelled") {
            emit("download-cancelled", { task_id: id, message: "下载已取消" });
          }
        }
      }
      if (!active && taskPoller) { clearInterval(taskPoller); taskPoller = null; }
    } catch {
      if (taskPoller) { clearInterval(taskPoller); taskPoller = null; }
    }
  }, 900);
}

export const CREATOR_MONITOR_MIN_INTERVAL_MINUTES = 10;
export const CREATOR_MONITOR_MAX_INTERVAL_MINUTES = 24 * 60;
export const CREATOR_MONITOR_DEFAULT_INTERVAL_MINUTES = 60;

function clone<T>(value: T): T {
  return JSON.parse(JSON.stringify(value)) as T;
}

function ok(message = "Demo shell response"): ApiResponse {
  return { success: true, message };
}

const demoAuthor: AuthorInfo = {
  uid: "demo_uid_001",
  sec_uid: "demo_sec_uid_001",
  nickname: "Demo Creator",
  avatar_thumb: demoCover,
  avatar_medium: demoCover,
  signature: "Public shell demo account. Replace the mock bridge with your own authorized provider.",
  follower_count: 12800,
  following_count: 128,
  aweme_count: 36,
  favoriting_count: 12,
  is_follow: false,
  follow_status: 0,
  verify_status: 0,
  unique_id: "demo_creator",
};

const demoUser: UserInfo = {
  uid: demoAuthor.uid,
  sec_uid: demoAuthor.sec_uid,
  nickname: demoAuthor.nickname,
  avatar_thumb: demoCover,
  avatar_medium: demoCover,
  avatar_larger: demoCover,
  signature: demoAuthor.signature,
  follower_count: demoAuthor.follower_count,
  following_count: demoAuthor.following_count,
  total_favorited: 52000,
  aweme_count: demoAuthor.aweme_count,
  favoriting_count: demoAuthor.favoriting_count,
  is_follow: false,
  follow_status: 0,
  verify_status: 0,
  unique_id: demoAuthor.unique_id,
  short_id: "10001",
};

function makeVideo(index: number): VideoInfo {
  return {
    aweme_id: `demo_video_${index}`,
    desc: `开源壳 Demo 视频 ${index}: UI 可以完整运行，真实平台连接由私有适配器实现。`,
    create_time: now - index * 3600,
    author: { ...demoAuthor, nickname: index % 2 ? "Demo Creator" : "Open Shell" },
    video: {
      preview_addr: demoVideoUrl,
      play_addr: demoVideoUrl,
      play_addr_candidates: [demoVideoUrl],
      dash_addr: null,
      audio_addr: null,
      play_addr_h264: demoVideoUrl,
      play_addr_lowbr: demoVideoUrl,
      download_addr: demoVideoUrl,
      cover: demoCover,
      dynamic_cover: demoCover,
      origin_cover: demoCover,
      width: 720,
      height: 1280,
      duration: 12,
      duration_unit: "seconds",
      ratio: "720p",
      bit_rate: [
        {
          gear_name: "demo",
          bit_rate: 900000,
          quality_type: 1,
          is_h265: false,
          data_size: 1024 * 1024,
          width: 720,
          height: 1280,
          play_addr: demoVideoUrl,
          play_addr_h264: demoVideoUrl,
          play_addr_candidates: [demoVideoUrl],
          play_addr_h264_candidates: [demoVideoUrl],
        },
      ],
    },
    statistics: {
      play_count: 10000 + index * 1200,
      digg_count: 900 + index * 37,
      comment_count: 40 + index,
      share_count: 8 + index,
      collect_count: 120 + index * 5,
      forward_count: 0,
    },
    media_urls: [{ type: "video", url: demoVideoUrl }],
    image_urls: null,
    images: null,
    live_photo_urls: null,
    live_photos: null,
    has_live_photo: false,
    is_liked: false,
    is_collected: false,
    is_image: false,
    media_type: "video",
    raw_media_type: "video",
    status: null,
    bgm_url: null,
    cover_url: demoCover,
    music: {
      title: "Demo BGM",
      author: "Open Shell",
      play_url: demoVideoUrl,
      cover: demoCover,
      duration: 12,
    },
  };
}

const demoVideos = Array.from({ length: 12 }, (_, index) => makeVideo(index + 1));
const demoAccount: AccountInfo = {
  sec_uid: demoUser.sec_uid,
  uid: demoUser.uid,
  user_id: demoUser.uid,
  nickname: demoUser.nickname,
  avatar_thumb: demoCover,
  is_valid: true,
};

const defaultAi: AiInteractionConfig = {
  enabled: false,
  provider: "disabled",
  api_base: "",
  api_key: "",
  api_key_set: false,
  model: "",
  system_prompt: "用自然、克制、友好的中文生成可编辑草稿。",
  user_prompt: "",
  provider_presets: [
    { id: "openai_compatible", label: "OpenAI Compatible", api_base: "https://api.openai.com/v1", default_model: "gpt-4o-mini", format: "openai_chat" },
    { id: "anthropic", label: "Anthropic", api_base: "https://api.anthropic.com/v1", default_model: "claude-haiku-4-5-20251001", format: "anthropic_messages" },
    { id: "gemini", label: "Google Gemini", api_base: "https://generativelanguage.googleapis.com/v1beta", default_model: "gemini-2.5-flash", format: "gemini_generate_content" },
  ],
  auto_send_comments: false,
  auto_send_private_messages: false,
  auto_follow_back_on_new_follower: false,
  auto_like: false,
  auto_collect: false,
  auto_send_delay_ms: 0,
  auto_send_max_chars: 180,
  auto_require_context: true,
  auto_monitor_notices: false,
  auto_monitor_friends: false,
  auto_monitor_comments: false,
  auto_monitor_feed: false,
  auto_match_keywords: "",
  auto_exclude_keywords: "",
  auto_private_match_keywords: "",
  auto_private_exclude_keywords: "",
  auto_comment_match_keywords: "",
  auto_comment_exclude_keywords: "",
  auto_like_match_keywords: "",
  auto_like_exclude_keywords: "",
  auto_collect_match_keywords: "",
  auto_collect_exclude_keywords: "",
  auto_min_digg_count: 0,
  auto_min_comment_count: 0,
  auto_min_play_count: 0,
  auto_scan_interval_seconds: 30,
  auto_max_actions_per_run: 5,
  auto_return_shared_media: false,
  auto_return_shared_allow_images: true,
  auto_return_shared_allow_videos: true,
  auto_return_shared_max_size_mb: 20,
  auto_return_shared_max_media_count: 9,
};

function demoCreatorTarget(): CreatorMonitorTarget {
  return {
    id: "demo_creator",
    sec_uid: demoUser.sec_uid,
    nickname: demoUser.nickname,
    avatar_thumb: demoCover,
    enabled: true,
    baseline_initialized: true,
    seen_aweme_ids: demoVideos.slice(0, 3).map((video) => video.aweme_id),
    last_checked_at: now - 300,
    last_new_at: now - 3600,
    downloaded_count: 0,
    last_error: "",
  };
}

export function normalizeCreatorMonitorConfig(value: unknown): CreatorMonitorConfig {
  const data = value && typeof value === "object" ? value as Partial<CreatorMonitorConfig> : {};
  const interval = Number(data.interval_minutes ?? CREATOR_MONITOR_DEFAULT_INTERVAL_MINUTES);
  const fetchCount = Number(data.fetch_count ?? 20);
  const maxNewDownloads = Number(data.max_new_downloads_per_check ?? 5);
  const targets = Array.isArray(data.targets)
    ? data.targets.map((target, index) => ({ ...demoCreatorTarget(), ...target, id: String(target.id || `creator_${index}`) }))
    : [];
  return {
    enabled: Boolean(data.enabled ?? false),
    interval_minutes: Math.min(CREATOR_MONITOR_MAX_INTERVAL_MINUTES, Math.max(CREATOR_MONITOR_MIN_INTERVAL_MINUTES, Number.isFinite(interval) ? interval : CREATOR_MONITOR_DEFAULT_INTERVAL_MINUTES)),
    fetch_count: Math.max(1, Math.min(50, Number.isFinite(fetchCount) ? fetchCount : 20)),
    max_new_downloads_per_check: Math.max(1, Math.min(20, Number.isFinite(maxNewDownloads) ? maxNewDownloads : 5)),
    targets,
  };
}

function demoCreatorMonitorSnapshot(message = "Public shell creator monitor is simulated locally."): CreatorMonitorSnapshot {
  const config = normalizeCreatorMonitorConfig(state.config.creator_monitor);
  state.config.creator_monitor = config;
  return {
    success: true,
    config,
    status: {
      running: false,
      message,
      last_run_at: now - 300,
      next_run_at: now + config.interval_minutes * 60,
      last_result: { public_shell: true, checked: config.targets.length, downloaded: 0 },
    },
    message,
  };
}

const state: {
  config: AppConfig;
  tasks: DemoTask[];
  history: HistoryItem[];
  liked: Set<string>;
  collected: Set<string>;
  followed: Set<string>;
} = {
  config: {
    download_path: "Demo Downloads",
    download_dir: "Demo Downloads",
    filename_template: "{author}_{title}",
    max_concurrent: 3,
    download_quality: "auto",
    download_live_photo_video: true,
    download_live_photo_image: true,
    auto_create_folder: true,
    folder_name_template: "{author}",
    save_metadata: true,
    proxy: null,
    ssl_verify: true,
    cookie: "",
    accounts: [demoAccount],
    current_sec_uid: demoAccount.sec_uid,
    im_friend_sec_user_ids: [demoAccount.sec_uid],
    im_friend_include_all_users: false,
    im_friend_refresh_interval_seconds: 30,
    ai_interaction: defaultAi,
    creator_monitor: normalizeCreatorMonitorConfig(undefined),
    mcp: {
      enabled: false,
      preferred_port: 39144,
      allow_write_actions: false,
      require_confirmation: true,
      token: "demo-mcp-token",
      token_set: false,
      log_retention: 300,
    },
    theme: "dark",
    language: "zh-CN",
    cookie_set: true,
  },
  tasks: [],
  history: [],
  liked: new Set<string>(),
  collected: new Set<string>(),
  followed: new Set<string>(),
};

function emit(event: string, payload: unknown) {
  listeners.get(event)?.forEach((listener) => listener(payload));
  window.dispatchEvent(new CustomEvent(event, { detail: payload }));
}

function upsertTask(video: VideoInfo, status = "completed") {
  const id = `demo_task_${video.aweme_id}`;
  const task: DemoTask = {
    id,
    task_id: id,
    desc: video.desc,
    display_name: video.desc,
    progress: 100,
    status,
    total: 1,
    completed: 1,
    message: "Demo shell does not download real media.",
  };
  state.tasks = [task, ...state.tasks.filter((item) => item.task_id !== id)].slice(0, 20);
  const history: HistoryItem = {
    id,
    aweme_id: video.aweme_id,
    filename: `${video.aweme_id}.mp4`,
    title: video.desc,
    path: `/demo/${video.aweme_id}.mp4`,
    file_path: `/demo/${video.aweme_id}.mp4`,
    author: video.author.nickname,
    desc: video.desc,
    size: 1024 * 1024,
    file_size: 1024 * 1024,
    timestamp: Date.now(),
    create_time: video.create_time,
    file_type: "video",
    media_type: video.media_type,
    cover: video.cover_url || demoCover,
    author_id: video.author.sec_uid,
  };
  state.history = [history, ...state.history.filter((item) => item.id !== id)].slice(0, 50);
  emit("download-completed", task);
  return task;
}

export function mediaProxyUrl(url: string | null | undefined, _mediaType = "image", _extraParams: Record<string, string | undefined> = {}): string {
  if (!url) return demoCover;
  if (url.startsWith("/") || url.startsWith("data:") || url.startsWith("blob:")) return url;
  return `/media-proxy?url=${encodeURIComponent(url)}`;
}

export function localFileAssetUrl(path: string | null | undefined): string {
  if (!path) return demoCover;
  if (/^(https?:|data:|blob:)/i.test(path)) return path;
  if (path.startsWith("/local-file") || path.startsWith("/media-proxy")) return path;
  return `/local-file?path=${encodeURIComponent(path)}`;
}

export function isBrowserBridgeRuntime() {
  return true;
}

export function isTauriRuntime() {
  return false;
}

export function shouldUseBrowserBridge() {
  return true;
}

function unavailableBridgeCall<T>(command: string): Promise<T> {
  return Promise.reject(new Error(`Public shell mock cannot invoke desktop command: ${command}`));
}

export function invoke<T>(command: string, _args?: Record<string, unknown>): Promise<T> {
  return unavailableBridgeCall(command);
}

export function invokeLocal<T>(command: string, _args?: Record<string, unknown>): Promise<T> {
  return unavailableBridgeCall(command);
}

export async function requestJson<T>(_path: string, _init?: RequestInit): Promise<T> {
  throw new Error("Public shell mock does not call provider HTTP APIs.");
}

export function getBrowserSocket() {
  return null;
}

export function toFiniteNumber(value: unknown) {
  const number = Number(value);
  return Number.isFinite(number) ? number : undefined;
}

export async function writeTextWithBrowserClipboard(text: string): Promise<boolean> {
  return copyTextToClipboard(text);
}

export function configureMediaProxyBaseUrl(_baseUrl: string | null | undefined) {}

export async function initClient(): Promise<{ success: boolean }> {
  try {
    const data = await api<{ success: boolean }>("/api/health");
    return { success: Boolean(data.success) };
  } catch {
    return { success: false };
  }
}

export async function getAppVersion(): Promise<string> {
  return APP_VERSION;
}

function cmpVersion(a: string, b: string): number {
  const pa = a.replace(/^v/, "").split(".").map(Number);
  const pb = b.replace(/^v/, "").split(".").map(Number);
  for (let i = 0; i < 3; i++) { if ((pa[i]||0) !== (pb[i]||0)) return (pa[i]||0) - (pb[i]||0); }
  return 0;
}

export interface UpdateProgressInfo {
  percent: number;
  speed_bps: number;
  downloaded: number;
  total: number;
  status: string;
  message: string;
  /** 当前下载源展示名（后端进度字段 source_label，旧后端缺失为空） */
  source_label?: string;
}


type UpdateInfo = { success: boolean; has_update: boolean; version?: string; current_version?: string; notes?: string; message?: string; html_url?: string; download_url?: string; asset_name?: string; asset_size?: number; asset_digest?: string; portable?: boolean; install_mode?: string; manual_only?: boolean; check_source?: string; source_label?: string; desktop?: boolean };

/** 等 pywebview api 注入就绪（注入可能晚于首屏/点击）。
 * 旧版只同步读一次，api 未就绪就静默 fallback 跳浏览器下载——
 * 这是桌面版点更新跳下载的根因之一。现在轮询+ready 事件等最多 6 秒。 */
export async function waitForPyApi(timeoutMs = 6000): Promise<any | null> {
  const get = () => {
    const api = (window as any).pywebview?.api;
    return api && typeof api.download_and_apply_update === "function" ? api : null;
  };
  const ready = get();
  if (ready) return ready;
  return new Promise((resolve) => {
    const started = Date.now();
    const timer = setInterval(() => {
      const api = get();
      if (api || Date.now() - started >= timeoutMs) {
        clearInterval(timer);
        window.removeEventListener("pywebviewready", onReady);
        resolve(api);
      }
    }, 100);
    const onReady = () => {
      const api = get();
      if (api) { clearInterval(timer); window.removeEventListener("pywebviewready", onReady); resolve(api); }
    };
    window.addEventListener("pywebviewready", onReady);
  });
}

async function isDesktopBackend(): Promise<boolean> {
  try {
    const resp = await fetch("/api/health");
    if (!resp.ok) return false;
    const data = await resp.json();
    return data?.desktop === true;
  } catch { return false; }
}

export async function checkUpdate(): Promise<UpdateInfo> {
  const releasesUrl = `${GITHUB_URL}/releases/latest`;
  // 优先后端查（直连失败自动换国内镜像）：前端 WebView 直连
  // api.github.com 在国内常被网络拦，旧版因此拿不到 download_url
  // 而误走手动下载。桌面版必走此通道。
  try {
    const resp = await fetch("/api/app/update/check");
    if (resp.ok) {
      const data = await resp.json();
      if (data?.success) return data as UpdateInfo;
      if (data?.desktop) return data as UpdateInfo; // 桌面版透传失败，不静默降级
    }
  } catch {}
  try {
    const repo = GITHUB_URL.replace("https://github.com/", "");
    const resp = await fetch(`https://api.github.com/repos/${repo}/releases/latest`);
    if (!resp.ok) throw new Error(`HTTP ${resp.status}`);
    const rel = await resp.json();
    const latest = String(rel.tag_name || "").replace(/^v/, "");
    const asset = (rel.assets || []).find((a: any) => a.name === "DouCang.exe")
      || (rel.assets || []).find((a: any) => /\.exe$/i.test(a.name) && !/setup/i.test(a.name));
    const has = cmpVersion(latest, APP_VERSION) > 0;
    return { success: true, has_update: has, version: latest, current_version: APP_VERSION,
      notes: String(rel.body || ""), message: has ? `发现新版本 v${latest}` : "已是最新版本",
      html_url: rel.html_url || releasesUrl, download_url: asset?.browser_download_url || "",
      asset_name: asset?.name || "", asset_size: asset?.size || 0,
      asset_digest: typeof asset?.digest === "string" ? asset.digest : "",
      portable: true, install_mode: "manual", manual_only: !asset, check_source: "github", source_label: "GitHub Release" };
  } catch {
    // 私有仓库未登录时 API 不可读：降级为打开 Release 页面手动下载
    return { success: false, has_update: false, version: APP_VERSION, current_version: APP_VERSION,
      notes: "检查更新失败，请稍后重试。",
      message: "检查更新失败：无法连接 GitHub 及国内镜像，请稍后重试", html_url: releasesUrl,
      download_url: "", asset_name: "", asset_size: 0, asset_digest: "", portable: true,
      install_mode: "manual", manual_only: true, check_source: "github-manual", source_label: "GitHub Release 页面" };
  }
}

function normalizeUpdateProgress(p: any, fallbackTotal: number): UpdateProgressInfo | null {
  if (!p || typeof p !== "object") return null;
  const num = (v: unknown) => {
    const n = Number(v);
    return Number.isFinite(n) && n > 0 ? n : 0;
  };
  const total = num(p.total ?? p.total_bytes ?? p.totalBytes) || fallbackTotal;
  let downloaded = num(p.downloaded ?? p.downloaded_bytes ?? p.downloadedBytes);
  let percent = Number(p.percent ?? p.progress);
  if (!Number.isFinite(percent)) {
    percent = total > 0 ? (downloaded / total) * 100 : 0;
  }
  percent = Math.max(0, Math.min(100, percent));
  // 旧后端只回 percent：用 asset_size 推算已下载量，状态默认下载中
  if (!downloaded && total > 0 && percent > 0) {
    downloaded = Math.round((percent / 100) * total);
  }
  return {
    percent,
    speed_bps: num(p.speed_bps ?? p.speedBps),
    downloaded,
    total,
    status: typeof p.status === "string" && p.status ? p.status : "downloading",
    message: typeof p.message === "string" ? p.message : "",
    source_label:
      typeof p.source_label === "string" && p.source_label
        ? p.source_label
        : typeof p.source === "string" && p.source
          ? p.source
          : typeof p.download_source === "string"
            ? p.download_source
            : "",
  };
}

export async function downloadUpdate(onProgress?: (info: UpdateProgressInfo) => void) {
  const info = await checkUpdate();
  if (!info.success) {
    return { success: false, message: info.message || "检查更新失败，请稍后重试", restart_required: false };
  }
  if (!info.has_update) {
    return { success: false, message: "当前已是最新版本", restart_required: false };
  }
  // 桌面版必走内置：等 api 就绪（最多 6 秒），不再同步读一次就放弃
  const desktop = info.desktop === true || (await isDesktopBackend());
  const pyApi = desktop ? await waitForPyApi() : (window as any).pywebview?.api;
  // 桌面版内置更新：页面内显示进度，跑满后静默安装并自动重启（data 配置不动）
  if (pyApi?.download_and_apply_update && info.download_url) {
    const expectedSize = info.asset_size || 0;
    const expectedSha256 = info.asset_digest || "";
    onProgress?.({ percent: 0, speed_bps: 0, downloaded: 0, total: expectedSize, status: "downloading", message: "", source_label: info.source_label || "" });
    let poller: ReturnType<typeof setInterval> | null = null;
    let polling = false;
    if (onProgress && pyApi.get_update_progress) {
      poller = setInterval(async () => {
        if (polling) return;
        polling = true;
        try {
          const progress = normalizeUpdateProgress(await pyApi.get_update_progress(), expectedSize);
          if (progress) onProgress(progress);
        } catch {} finally {
          polling = false;
        }
      }, 400);
    }
    try {
      const res = await pyApi.download_and_apply_update(info.download_url, expectedSize, expectedSha256, info.version || "");
      if (res?.success) {
        onProgress?.({ percent: 100, speed_bps: 0, downloaded: expectedSize, total: expectedSize, status: "applying", message: res.message || "", source_label: res.source_label || info.source_label || "" });
        return { success: true, message: res.message || "更新已下载，软件将自动关闭并重启到新版本", restart_required: false };
      }
      return { success: false, message: res?.message || "内置更新失败，可改用浏览器手动下载", restart_required: false };
    } catch (e) {
      return { success: false, message: e instanceof Error ? e.message : "内置更新失败，可改用浏览器手动下载", restart_required: false };
    } finally {
      if (poller) clearInterval(poller);
    }
  }
  if (desktop) {
    // 桌面版绝不静默跳浏览器：透传具体原因，让用户重试/反馈
    if (!pyApi) return { success: false, message: "内置更新通道未就绪（桌面接口未注入），请重启抖藏后再点更新", restart_required: false };
    return { success: false, message: "未拿到新版下载地址，无法内置更新，请稍后重试", restart_required: false };
  }
  const url = info.download_url || info.html_url;
  if (url) { await openExternalUrl(url); return { success: true, message: "已打开下载，下载新 DouCang.exe 替换旧的即可（data 配置不用动）", restart_required: false }; }
  return { success: false, message: "没有可下载的更新", restart_required: false };
}

export async function restartApp(): Promise<void> {
  window.location.reload();
}

export async function getConfig(): Promise<AppConfig> {
  const data = await api<AppConfig>("/api/app/config");
  state.config = { ...state.config, ...data,
    ai_interaction: { ...defaultAi, enabled: false },
    creator_monitor: normalizeCreatorMonitorConfig(data.creator_monitor) };
  return clone(state.config);
}

export async function saveConfig(config: Partial<AppConfig>): Promise<{ success: boolean; message: string }> {
  const data = await postJson<{ success: boolean; message: string }>("/api/app/config", config);
  state.config = { ...state.config, ...config,
    ai_interaction: { ...defaultAi, enabled: false } };
  return { success: data.success, message: data.message || "已保存" };
}

export async function getCreatorMonitor(): Promise<CreatorMonitorSnapshot> {
  return demoCreatorMonitorSnapshot();
}

export async function saveCreatorMonitor(config: CreatorMonitorConfig): Promise<CreatorMonitorSnapshot> {
  state.config.creator_monitor = normalizeCreatorMonitorConfig(config);
  return demoCreatorMonitorSnapshot("Demo creator monitor settings saved locally.");
}

export async function runCreatorMonitorNow(): Promise<CreatorMonitorSnapshot> {
  return demoCreatorMonitorSnapshot("Demo creator monitor run completed without real downloads.");
}

function demoMcpStatus(): McpStatus {
  const config = state.config.mcp;
  const enabled = Boolean(config?.enabled);
  return {
    enabled,
    running: false,
    port: config?.preferred_port ?? null,
    endpoint: null,
    started_at: null,
    last_error: enabled ? "The public shell does not run an MCP server." : null,
    tool_count: 0,
  };
}

export async function getMcpStatus(): Promise<McpStatus> {
  return demoMcpStatus();
}

export async function getMcpLogs(_limit = 50): Promise<McpLogEntry[]> {
  return [];
}

export async function clearMcpLogs(): Promise<void> {}

export async function getMcpConnectionInfo(): Promise<McpConnectionInfo> {
  const status = demoMcpStatus();
  return {
    endpoint: status.endpoint,
    im_ws_endpoint: null,
    token: "demo-mcp-token",
    running: status.running,
    port: status.port,
  };
}

export async function regenerateMcpToken(): Promise<{ success: boolean; token: string }> {
  return { success: true, token: "demo-mcp-token" };
}

export async function restartMcpServer(): Promise<McpStatus> {
  return demoMcpStatus();
}

export async function suggestAiInteraction(payload: AiInteractionSuggestPayload): Promise<AiInteractionSuggestResponse> {
  return { success: false, message: "AI 功能已禁用（个人维护版无 AI）", target: payload.target,
    suggestions: [], draft: "", auto_send: false, warnings: ["AI 已禁用"] };
}

export async function selectDirectory(): Promise<string | null> {
  const cfg = await getConfig().catch(() => state.config);
  return cfg.download_path || null;
}

export async function searchUser(keyword: string): Promise<SearchUserResponse> {
  // 超时透传：验证后重试若上游挂住，不再无限「正在搜索」
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 35000);
  try {
    return await api<SearchUserResponse>(
      `/api/app/search-user?keyword=${encodeURIComponent(keyword)}`,
      { signal: controller.signal });
  } catch (e) {
    if (e instanceof DOMException && e.name === "AbortError") {
      return { success: false,
        message: "搜索超时（35 秒）：抖音接口无响应，请稍后重试；若刚完成验证仍超时，重新打开验证窗口完成一次再搜" } as SearchUserResponse;
    }
    throw e;
  } finally {
    window.clearTimeout(timer);
  }
}

export async function getUserDetail(secUid?: string, _nickname?: string): Promise<UserDetailResponse> {
  return api<UserDetailResponse>(`/api/app/user-detail?sec_uid=${encodeURIComponent(secUid || "")}`);
}

export async function getUserVideos(secUid: string, count: number, cursor: number): Promise<UserVideosResponse> {
  const key = `user:${secUid}`;
  const exact = exactCursorKey(key, cursor || 0);
  const data = await api<UserVideosResponse & { cursor_str?: string }>(
    `/api/app/user-videos?sec_uid=${encodeURIComponent(secUid)}&cursor=${encodeURIComponent(exact)}&count=${count || 20}`);
  if (data.cursor_str) cursorCache[key] = data.cursor_str;
  return data;
}

export async function getVideoDetail(awemeId: string): Promise<VideoDetailResponse> {
  const data = await postJson<LinkParseResponse>("/api/app/parse",
    { text: `https://www.douyin.com/video/${awemeId}` });
  return { success: data.success, message: data.message, video: data.video };
}

export async function parseUrl(url: string): Promise<VideoInfo> {
  const data = await postJson<LinkParseResponse>("/api/app/parse", { text: url });
  if (!data.success || !data.video) throw new Error(data.message || "解析失败");
  return data.video;
}

export async function parseLink(link: string): Promise<LinkParseResponse> {
  return postJson<LinkParseResponse>("/api/app/parse", { text: link });
}

export interface ParseBatchResponse {
  success: boolean;
  videos: VideoInfo[];
  count: number;
  total_links: number;
  failures: Array<{ link: string; error: string }>;
  message: string;
}

export async function parseBatchLinks(text: string): Promise<ParseBatchResponse> {
  return postJson<ParseBatchResponse>("/api/app/parse-batch", { text });
}

export async function reorderDownloadTask(taskId: string, direction: -1 | 1): Promise<ApiResponse> {
  return postJson<ApiResponse>("/api/app/tasks/reorder", { task_id: taskId, direction });
}

export async function setVideoLiked(awemeId: string, liked: boolean): Promise<VideoRelationResponse> {
  const data = await postJson<VideoRelationResponse & { error?: string }>(
    "/api/app/action/like", { aweme_id: awemeId, liked, action: liked ? "like" : "unlike" });
  if (!data.success) throw new Error(data.error || data.message || "点赞失败");
  if (liked) state.liked.add(awemeId); else state.liked.delete(awemeId);
  return { ...data, aweme_id: awemeId, is_liked: data.is_liked ?? liked };
}

export async function setVideoCollected(awemeId: string, collected: boolean): Promise<VideoRelationResponse> {
  const data = await postJson<VideoRelationResponse & { error?: string }>(
    "/api/app/action/collect", { aweme_id: awemeId, collected, action: collected ? "collect" : "uncollect" });
  if (!data.success) throw new Error(data.error || data.message || "收藏失败");
  if (collected) state.collected.add(awemeId); else state.collected.delete(awemeId);
  return { ...data, aweme_id: awemeId, is_collected: data.is_collected ?? collected };
}

export async function setUserFollowed(userId: string, follow: boolean, secUid?: string): Promise<FollowResponse> {
  const data = await postJson<FollowResponse & { error?: string }>(
    "/api/app/action/follow",
    { user_id: userId, uid: userId, sec_uid: secUid || "", follow, action: follow ? "follow" : "unfollow" });
  if (!data.success) throw new Error(data.error || data.message || "关注失败");
  if (follow) state.followed.add(userId); else state.followed.delete(userId);
  return { ...data, user_id: userId, is_follow: data.is_follow ?? follow,
           follow_status: data.follow_status ?? (follow ? 1 : 0) };
}

export async function downloadVideo(video: VideoInfo): Promise<ApiResponse & { task_id?: string }> {
  finishedTasks.delete(video.aweme_id);
  const data = await postJson<ApiResponse & { task_id?: string }>("/api/app/download", { video });
  if (data.success) pollTasks();
  return data;
}

export async function downloadUserVideos(secUid?: string, nickname?: string, count?: number): Promise<{ success: boolean; message: string; task_id?: string; total_videos?: number; nickname?: string }> {
  const data = await postJson<{ success: boolean; message: string; task_id?: string; total_videos?: number; nickname?: string }>(
    "/api/app/download-user", { sec_uid: secUid || "", nickname: nickname || "", count: count || 0 });
  if (data.success) pollTasks();
  return data;
}

export async function downloadVideos(videos: VideoInfo[], _name?: string): Promise<{ success: boolean; message: string; task_id?: string; total_videos?: number; nickname?: string }> {
  videos.forEach((v) => finishedTasks.delete(v.aweme_id));
  const data = await postJson<{ success: boolean; message: string; task_id?: string; total_videos?: number }>(
    "/api/app/download", { videos });
  if (data.success) pollTasks();
  return { ...data, nickname: videos[0]?.author?.nickname || "" };
}

export async function downloadLikedVideos(count = 20, _cursor = 0, _name?: string): Promise<{ success: boolean; message: string; task_id?: string; total_videos?: number; nickname?: string }> {
  const liked = await getLikedVideos(count, "", 0);
  if (!liked.success || !liked.data?.length) {
    return { success: false, message: liked.message || "没有可下载的点赞视频", total_videos: 0 };
  }
  return downloadVideos(liked.data, "点赞视频");
}

export async function downloadLikedAuthors(_count?: number, _cursor?: number, _name?: string): Promise<{ success: boolean; message: string; task_id?: string; total_videos?: number; nickname?: string }> {
  const res = await getLikedAuthors();
  const authors = res.data || [];
  if (!res.success || authors.length === 0) {
    return { success: false, message: res.message || "没有可下载的点赞作者", total_videos: 0 };
  }
  let started = 0;
  for (const author of authors) {
    const r = await downloadUserVideos(author.sec_uid, author.nickname, author.aweme_count || 0)
      .catch(() => null);
    if (r?.success) started += 1;
  }
  return { success: started > 0, message: `已提交 ${started}/${authors.length} 个点赞作者的作品下载`,
           total_videos: authors.reduce((n, a) => n + (a.aweme_count || 0), 0) };
}

export async function addDownloadTask(video: VideoInfo): Promise<string> {
  const data = await downloadVideo(video);
  return data.task_id || video.aweme_id;
}

export async function startDownload(_taskId: string): Promise<void> {
  pollTasks();
}

export async function getDownloadTasks(): Promise<unknown[]> {
  const data = await api<{ tasks: unknown[] }>("/api/app/tasks");
  return data.tasks || [];
}

export async function cancelDownloadTask(taskId: string): Promise<ApiResponse> {
  return postJson<ApiResponse>("/api/app/tasks/cancel", { task_id: taskId });
}

export async function removeDownloadTask(taskId: string): Promise<void> {
  await postJson("/api/app/tasks/remove", { task_id: taskId });
}

export async function pauseDownload(taskId: string): Promise<ApiResponse> {
  return postJson<ApiResponse>("/api/app/tasks/pause", { task_id: taskId });
}

export async function resumeDownload(taskId: string): Promise<ApiResponse> {
  finishedTasks.delete(taskId);
  const data = await postJson<ApiResponse>("/api/app/tasks/resume", { task_id: taskId });
  if (data.success) pollTasks();
  return data;
}

// ---- 失败下载三件套（原版 list/retry/remove_failed_downloads） ----
export type FailedDownload = {
  aweme_id: string; title: string; author: string; cover?: string | null;
  error: string; failed_at: number;
};
export async function listFailedDownloads(): Promise<{ success: boolean; items: FailedDownload[]; count: number }> {
  return api("/api/app/failed-downloads");
}
export async function retryFailedDownloads(ids?: string[]): Promise<ApiResponse & { count?: number }> {
  (ids || []).forEach((id) => finishedTasks.delete(id));
  const data = await postJson<ApiResponse & { count?: number }>(
    "/api/app/failed-downloads/retry", ids ? { ids } : {});
  if (data.success) pollTasks();
  return data;
}
export async function removeFailedDownloads(ids?: string[]): Promise<ApiResponse> {
  return postJson<ApiResponse>("/api/app/failed-downloads/remove", ids ? { ids } : {});
}

export async function getRecommended(cursor: number, count: number, feedType: RecommendedFeedType = "recommended"): Promise<RecommendedResponse> {
  const data = await api<RecommendedResponse & { cursor_str?: string }>(
    `/api/app/recommended?cursor=${cursor || 0}&count=${count || 20}`);
  return { ...data, feed_type: feedType };
}

export async function getLikedVideos(...args: any[]): Promise<LikedVideosResponse> {
  const count = Number(args[0]) || 20;
  const signal = Number(args[2] ?? 0) || 0;
  const cursor = exactCursor("liked", signal);
  const data = await api<LikedVideosResponse & { cursor_str?: string }>(
    `/api/app/liked?cursor=${encodeURIComponent(cursor)}&count=${count}`);
  if (data.cursor_str) cursorCache.liked = data.cursor_str;
  return data;
}

export async function getLikedAuthors(..._args: any[]): Promise<LikedAuthorsResponse> {
  return api<LikedAuthorsResponse>("/api/app/liked-authors");
}

export async function getCollectedVideos(cursor: number, count: number): Promise<CollectedVideosResponse> {
  const exact = exactCursor("collected", cursor || 0);
  const data = await api<CollectedVideosResponse & { cursor_str?: string }>(
    `/api/app/collected?cursor=${encodeURIComponent(exact)}&count=${count || 20}`);
  if (data.cursor_str) cursorCache.collected = data.cursor_str;
  return data;
}

export async function getCollectedMixes(cursor = 0, count = 20): Promise<CollectedMixesResponse> {
  const exact = exactCursorKey("mixes", cursor || 0);
  const data = await api<CollectedMixesResponse & { cursor_str?: string }>(
    `/api/app/collected-mixes?cursor=${encodeURIComponent(exact)}&count=${count || 20}`);
  if (data.cursor_str) cursorCache.mixes = data.cursor_str;
  return data;
}

export async function getMixVideos(seriesId = "", cursor = 0, count = 20): Promise<MixVideosResponse> {
  const key = `mix:${seriesId}`;
  const exact = exactCursorKey(key, cursor || 0);
  const data = await api<MixVideosResponse & { cursor_str?: string }>(
    `/api/app/mix-videos?mix_id=${encodeURIComponent(seriesId)}&cursor=${encodeURIComponent(exact)}&count=${count || 20}`);
  if (data.cursor_str) cursorCache[key] = data.cursor_str;
  return data;
}

function demoComment(index: number): CommentInfo {
  return {
    cid: `demo_comment_${index}`,
    text: `这是第 ${index} 条 Demo 评论。`,
    create_time: now - index * 300,
    user: { uid: `comment_user_${index}`, nickname: `评论用户 ${index}`, avatar_thumb: demoCover, sec_uid: `comment_sec_${index}` },
    digg_count: index * 2,
    user_digged: 0,
    reply_comment_total: 0,
    sub_comments: [],
    status: 1,
    ip_label: "Demo",
  };
}

export async function getComments(awemeId?: string, count = 20, cursor = 0, insertIds = ""): Promise<CommentsResponse> {
  const key = `comments:${awemeId || ""}`;
  const exact = insertIds ? "0" : exactCursorKey(key, cursor || 0);
  const data = await api<CommentsResponse & { cursor_str?: string }>(
    `/api/app/comments?aweme_id=${encodeURIComponent(awemeId || "")}&cursor=${encodeURIComponent(exact)}&count=${count || 20}&insert_ids=${encodeURIComponent(insertIds || "")}`);
  if (data.cursor_str && !insertIds) cursorCache[key] = data.cursor_str;
  return data;
}

export async function getCommentReplies(awemeId?: string, cid?: string, count = 20, cursor = 0): Promise<CommentsResponse> {
  const key = `replies:${cid || ""}`;
  const exact = exactCursorKey(key, cursor || 0);
  const data = await api<CommentsResponse & { cursor_str?: string }>(
    `/api/app/comment-replies?aweme_id=${encodeURIComponent(awemeId || "")}&cid=${encodeURIComponent(cid || "")}&cursor=${encodeURIComponent(exact)}&count=${count || 20}`);
  if (data.cursor_str) cursorCache[key] = data.cursor_str;
  return data;
}

export async function downloadCommentAudio(comment: CommentInfo): Promise<{ success: boolean; message: string; path?: string }> {
  return postJson("/api/app/comment-audio/download", {
    audio_url: comment.audio_url || "",
    audio_backup_url: comment.audio_backup_url || "",
    author: comment.user?.nickname || "",
    cid: comment.cid,
  });
}

export async function extractAllCommentAudio(awemeId: string): Promise<{ success: boolean; job_id: string; message: string }> {
  return postJson("/api/app/comment-audio/extract-all", { aweme_id: awemeId });
}

export async function getCommentAudioExtractStatus(jobId: string): Promise<{
  success: boolean; status: string; found: number; downloaded: number; failed: number; dir: string; message: string;
}> {
  return api(`/api/app/comment-audio/extract-status?job_id=${encodeURIComponent(jobId)}`);
}

export async function exportCommentRaw(awemeId: string): Promise<{
  success: boolean; message: string; path: string; has_comment_audio_field: boolean; audio_url_count: number;
}> {
  return postJson("/api/app/comments/raw-export", { aweme_id: awemeId });
}

export async function setCommentLiked(_awemeId: string, cid: string, liked: boolean, ..._args: any[]): Promise<CommentDiggResponse> {
  return { ...ok(), cid, user_digged: liked ? 1 : 0, digg_count: liked ? 1 : 0 };
}

export async function publishComment(awemeId: string, text: string, replyId?: string, replyToReplyId?: string): Promise<PublishCommentResponse> {
  const data = await postJson<Record<string, any>>("/api/app/action/comment", {
    aweme_id: awemeId, text,
    reply_id: replyId || "", reply_cid: replyId || "",
    reply_to_reply_id: replyToReplyId || "",
  });
  if (!data.success) {
    return { success: false, message: String(data.error || data.message || "发表评论失败"), aweme_id: awemeId };
  }
  const raw = (data.comment && typeof data.comment === "object") ? data.comment : null;
  const comment = raw ? {
    cid: String(raw.cid || raw.id || ""),
    text: String(raw.text || raw.content || text),
    create_time: Number(raw.create_time) > 1e12 ? Math.floor(Number(raw.create_time) / 1000)
      : Number(raw.create_time) || Math.floor(Date.now() / 1000),
    user: {
      uid: String(raw.user?.uid || ""),
      nickname: String(raw.user?.nickname || "我"),
      avatar_thumb: String(raw.user?.avatar_thumb || raw.user?.avatar || ""),
      sec_uid: String(raw.user?.sec_uid || ""),
    },
    digg_count: Number(raw.digg_count) || 0,
    user_digged: 0,
    reply_comment_total: Number(raw.reply_comment_total) || 0,
    sub_comments: [],
    status: 1,
    ip_label: String(raw.ip_label || ""),
  } : undefined;
  return { success: true, message: String(data.message || "评论已发表"), aweme_id: awemeId, comment };
}

export async function getFriendOnlineStatus(..._args: any[]): Promise<FriendOnlineStatusResponse> {
  return { ...ok(), sec_user_ids: [demoUser.sec_uid], all_sec_user_ids: [demoUser.sec_uid], offset: 0, limit: 20, next_offset: 1, total_count: 1, has_more: false };
}

export async function getShareFriends(..._args: any[]): Promise<ShareFriendsResponse> {
  const friend: ShareFriend = {
    uid: "demo_friend",
    sec_uid: "demo_friend_sec",
    nickname: "Demo Friend",
    avatar_thumb: demoCover,
    avatar_medium: demoCover,
    unique_id: "demo_friend",
    follow_status: 1,
    follower_status: 1,
    conv_id: "demo_conversation",
    conv_type: 1,
    is_recent_share: true,
    share_day_count: 1,
    last_share_timestamp: now,
  };
  return { ...ok(), friends: [friend], count: 1, has_more: false };
}

export async function getFollowingList(options: { offset?: number; count?: number } = {}): Promise<FollowingListResponse> {
  const offset = Number(options.offset || 0);
  const count = Math.max(1, Number(options.count || 20));
  const users = Array.from({ length: 6 }, (_, index) => ({
    ...demoUser,
    uid: `demo_following_${index + 1}`,
    sec_uid: `demo_following_sec_${index + 1}`,
    nickname: `Demo 关注 ${index + 1}`,
    unique_id: `demo_following_${index + 1}`,
    follower_status: index % 2,
    live_status: 0,
    secondary_text: "Public shell demo user",
  }));
  const page = users.slice(offset, offset + count);
  return { ...ok(), users: page, count: page.length, offset, next_offset: offset + page.length, total: users.length, has_more: offset + page.length < users.length, myself_user_id: demoUser.uid };
}

export async function getImConnectionStatus(): Promise<ImConnectionStatusResponse> {
  return { success: true, connected: false, message: "Public shell does not connect to real IM.", updated_at: Date.now(), listener_epoch: 0 };
}

export async function sendFriendMessage(_payload?: Record<string, unknown>): Promise<SendFriendMessageResponse> {
  return { ...ok("Demo private message accepted locally."), client_message_id: `demo_msg_${Date.now()}`, conversation_id: "demo_conversation", pending_ack: false };
}

export async function sendFriendVideoShare(_payload?: Record<string, unknown>): Promise<SendFriendMessageResponse> {
  return sendFriendMessage();
}

export async function sendFriendVideoMessage(_payload?: Record<string, unknown>): Promise<SendFriendMessageResponse> {
  return sendFriendMessage();
}

export async function sendFriendImageMessage(_payload?: Record<string, unknown>): Promise<SendFriendMessageResponse> {
  return sendFriendMessage();
}

export async function getFriendMessageHistory(..._args: any[]): Promise<FriendMessageHistoryResponse> {
  return {
    ...ok(),
    messages: [
      { conversation_id: "demo_conversation", sender_uid: "demo_friend", text: "这是 Demo 私信记录。", create_time: now - 600, message_type: 7 },
      { conversation_id: "demo_conversation", sender_uid: demoUser.uid, text: "公有壳不会发送真实消息。", create_time: now - 300, message_type: 7 },
    ],
    next_cursor: 0,
    has_more: false,
  };
}

export async function getNotices(payload?: Record<string, unknown>): Promise<NoticesResponse> {
  const count = Number(payload?.count) || 20;
  const maxTime = payload?.maxTime ?? payload?.cursor ?? "";
  const data = await api<Record<string, any>>(
    `/api/app/notices?count=${count}${maxTime ? `&cursor=${encodeURIComponent(String(maxTime))}&max_time=${encodeURIComponent(String(maxTime))}` : ""}`);
  if (data.success === false) {
    return { success: false, message: String(data.error || data.message || "获取通知失败"),
             notices: [], count: 0, unread_count: 0, cursor: 0, has_more: false };
  }
  const rawItems: any[] = Array.isArray(data.notices) ? data.notices
    : Array.isArray(data.items) ? data.items
    : Array.isArray(data.data) ? data.data : [];
  const typeMap: Record<string, number> = {
    like: 1, digg: 1, comment_like: 41, comment: 31, reply: 31,
    follow: 33, mention: 45, at: 45, collect: 2,
  };
  const notices = rawItems.map((r: any, i: number) => {
    const usersRaw: any[] = Array.isArray(r.users) && r.users.length ? r.users
      : [r.actor || r.user || r.from_user
         || (r.actor_name ? { nickname: r.actor_name, avatar: r.actor_avatar, sec_uid: r.actor_sec_uid, uid: r.actor_uid } : null)].filter(Boolean);
    const typeNum = Number(r.type) || typeMap[String(r.type || r.notice_type || "").toLowerCase()] || 0;
    const ct = Number(r.create_time ?? r.time ?? r.timestamp) || 0;
    return {
      id: String(r.id || r.notice_id || `${typeNum}-${ct}-${i}`),
      type: typeNum,
      type_label: String(r.type_label || r.label_text || r.label || ""),
      create_time: ct > 1e12 ? Math.floor(ct / 1000) : ct,
      has_read: r.unread !== undefined ? !r.unread : Boolean(r.has_read ?? r.read),
      content: String(r.content || r.text || r.content_text || r.comment?.text || ""),
      comment_text: String(r.comment_text || r.content_text || r.comment?.text || ""),
      merge_count: Number(r.merge_count) || 1,
      label_text: String(r.label_text || r.type_label || ""),
      users: usersRaw.map((u: any) => ({
        uid: String(u.uid || ""),
        nickname: String(u.nickname || "抖音用户"),
        sec_uid: String(u.sec_uid || ""),
        avatar: String(u.avatar || u.avatar_thumb || u.avatar_medium || ""),
        unique_id: String(u.unique_id || ""),
        follow_status: Number(u.follow_status) || 0,
        follower_status: Number(u.follower_status) || 0,
      })),
      aweme: (r.aweme || r.video || r.aweme_id) ? {
        aweme_id: String(r.aweme?.aweme_id || r.video?.aweme_id || r.aweme_id || ""),
        desc: String(r.aweme_title || r.aweme?.desc || r.video?.desc || ""),
        cover: String(r.aweme_cover || r.aweme?.cover || r.aweme?.cover_url || r.video?.cover_url || r.cover || ""),
      } : null,
      comment: r.comment ? {
        cid: String(r.comment.cid || r.comment.id || ""),
        root_cid: String(r.comment.root_cid || ""),
        is_sub: Boolean(r.comment.is_sub),
        text: String(r.comment.text || r.comment.content || ""),
        digg_count: Number(r.comment.digg_count) || 0,
        create_time: Number(r.comment.create_time) || 0,
        user: {
          uid: String(r.comment.user?.uid || ""),
          nickname: String(r.comment.user?.nickname || "抖音用户"),
          sec_uid: String(r.comment.user?.sec_uid || ""),
          avatar: String(r.comment.user?.avatar || r.comment.user?.avatar_thumb || ""),
        },
        reply_to_user: r.comment.reply_to_user ? {
          uid: String(r.comment.reply_to_user.uid || ""),
          nickname: String(r.comment.reply_to_user.nickname || ""),
          sec_uid: String(r.comment.reply_to_user.sec_uid || ""),
          avatar: String(r.comment.reply_to_user.avatar || r.comment.reply_to_user.avatar_thumb || ""),
        } : null,
        reply_to_text: String(r.comment.reply_to_text || ""),
      } : null,
    };
  });
  return {
    success: true,
    message: String(data.message || ""),
    notices,
    count: notices.length,
    // 后端未读总数优先；缺失时按本页未读计数兜底，角标不能恒 0
    unread_count: Math.max(Number(data.unread_count) || 0,
      notices.filter((n: any) => !n.has_read).length),
    cursor: Number(data.cursor ?? data.next_cursor ?? data.max_time) || 0,
    has_more: Boolean(data.has_more),
  };
}

export async function getFriendChatState(..._args: any[]): Promise<FriendChatStateResponse> {
  return { ...ok(), summaries: {}, unreadCounts: { demo_friend_sec: 1 } };
}

export async function saveFriendChatState(..._args: any[]): Promise<ApiResponse> {
  return ok("Demo chat state saved.");
}

export async function verifyCookie(): Promise<CookieStatus> {
  const data = await api<Record<string, unknown>>("/api/app/account");
  return {
    valid: Boolean(data.valid), user_name: (data.user_name as string) || null,
    user_id: (data.user_id as string) || null, sec_uid: (data.sec_uid as string) || null,
    avatar_thumb: null, avatar_medium: null, avatar_larger: null, expires_at: null,
    need_login: Boolean(data.need_login), need_verify: false,
    message: String(data.message || ""),
  };
}

export function clearVerifyCookieCache() {}

let qrPoller: ReturnType<typeof setInterval> | null = null;
let qrSessionId = "";
function stopQrPoller() {
  if (qrPoller) { clearInterval(qrPoller); qrPoller = null; }
}

export async function cookieBrowserLogin(_timeout?: number, _browser?: string, cookie?: string): Promise<{ success: boolean; message: string }> {
  if (cookie) {
    const added = await addAccount(cookie);
    return { success: added.success, message: added.message };
  }
  // 桌面版：弹出抖音网页登录窗口扫码（原版同款路线），passport 接口直连已被加签名门槛
  const pyApi = (window as any).pywebview?.api;
  if (pyApi?.open_douyin_login) {
    emit(COOKIE_LOGIN_STATUS_EVENT, { event: "pending",
      message: "已弹出抖音登录窗口，请扫码登录，成功后自动保存" });
    try {
      const res = await pyApi.open_douyin_login();
      emit(COOKIE_LOGIN_STATUS_EVENT, res?.success
        ? { event: "success", message: res.message, cookie_set: true,
            nickname: res.nickname, sec_uid: res.sec_uid }
        : { event: "error", message: res?.message || "登录失败" });
      return { success: Boolean(res?.success), message: res?.message || "" };
    } catch (e) {
      const message = e instanceof Error ? e.message : "登录窗口打开失败";
      emit(COOKIE_LOGIN_STATUS_EVENT, { event: "error", message });
      return { success: false, message };
    }
  }
  stopQrPoller();
  const data = await postJson<{ success: boolean; session_id?: string; qrcode?: string; message: string }>(
    "/api/app/login/qr/start", {});
  if (!data.success || !data.session_id) {
    emit(COOKIE_LOGIN_STATUS_EVENT, { event: "error", message: data.message || "获取二维码失败" });
    return { success: false, message: data.message || "获取二维码失败" };
  }
  qrSessionId = data.session_id;
  emit(COOKIE_LOGIN_STATUS_EVENT, { event: "pending", message: "请用抖音 App 扫码登录",
    qrcode: data.qrcode || "" });
  qrPoller = setInterval(async () => {
    try {
      const st = await api<{ status: string; message: string; cookie_set?: boolean; nickname?: string; sec_uid?: string }>(
        `/api/app/login/qr/status?session_id=${encodeURIComponent(qrSessionId)}`);
      if (st.status === "success") {
        stopQrPoller();
        emit(COOKIE_LOGIN_STATUS_EVENT, { event: "success", message: st.message,
          cookie_set: true, nickname: st.nickname, sec_uid: st.sec_uid });
      } else if (st.status === "error" || st.status === "cancelled") {
        stopQrPoller();
        emit(COOKIE_LOGIN_STATUS_EVENT, { event: st.status, message: st.message });
      } else {
        emit(COOKIE_LOGIN_STATUS_EVENT, { event: "pending", message: st.message,
          qrcode: data.qrcode || "" });
      }
    } catch (e) {
      stopQrPoller();
      emit(COOKIE_LOGIN_STATUS_EVENT, { event: "error",
        message: e instanceof Error ? e.message : "扫码登录轮询失败" });
    }
  }, 1000);
  return { success: true, message: "请用抖音 App 扫码登录" };
}

export async function cancelCookieBrowserLogin(): Promise<{ success: boolean; message: string }> {
  const pyApi = (window as any).pywebview?.api;
  if (pyApi?.cancel_douyin_login) {
    await pyApi.cancel_douyin_login().catch(() => {});
  }
  stopQrPoller();
  if (qrSessionId) {
    await postJson("/api/app/login/qr/cancel", { session_id: qrSessionId }).catch(() => {});
    qrSessionId = "";
  }
  return { success: true, message: "已取消登录" };
}

export async function logoutCookie(): Promise<{ success: boolean; message: string }> {
  return postJson("/api/app/logout", {});
}

export async function getAccounts(..._args: any[]): Promise<{ success: boolean; accounts: AccountInfo[]; current_sec_uid: string }> {
  return api("/api/app/accounts");
}

export interface AccountStatusResponse {
  success: boolean;
  state: "valid" | "expired" | "logged_out" | "unknown";
  valid: boolean;
  expired?: boolean;
  need_login?: boolean;
  need_verify?: boolean;
  message: string;
  nickname?: string;
  sec_uid?: string;
  avatar_thumb?: string;
  accounts: AccountInfo[];
  current_sec_uid: string;
  checked_at?: number;
  cached?: boolean;
}

/** CK 过期检测（后端带缓存；force=true 仅手动刷新/自检时用，避免频繁打接口）。 */
export async function getAccountStatus(force = false): Promise<AccountStatusResponse> {
  return api(`/api/app/accounts/status${force ? "?force=1" : ""}`);
}

export async function refreshAccountProfile(secUid: string): Promise<{
  success: boolean;
  message?: string;
  account?: AccountInfo;
  current_sec_uid?: string;
}> {
  return postJson("/api/app/accounts/refresh", { sec_uid: secUid });
}

export async function switchAccount(secUid: string, _cookie?: string): Promise<{ success: boolean; message: string; nickname?: string; sec_uid?: string }> {
  cursorCache.liked = "0";
  cursorCache.collected = "0";
  cursorCache.mixes = "0";
  return postJson("/api/app/accounts/switch", { sec_uid: secUid });
}

export async function deleteAccount(secUid?: string): Promise<{ success: boolean; message: string }> {
  return postJson("/api/app/accounts/delete", { sec_uid: secUid || "" });
}

export async function addAccount(cookie?: string): Promise<{ success: boolean; message: string; nickname?: string; sec_uid?: string; avatar_thumb?: string; blocked?: boolean }> {
  return postJson("/api/app/accounts/add", { cookie: cookie || "" });
}

export type VerifyBrowserResponse = { success: boolean; message: string; verify_url?: string };

/** 通知后端解除搜索验证冷却（浏览器里完成验证后调用，v1.3.4）。 */
export async function markSearchVerifyDone(): Promise<void> {
  await postJson("/api/app/search-verify-done", {}).catch(() => {});
}

/**
 * 打开抖音搜索人机验证窗口（v1.3.4）：桌面版 pywebview 弹抖音搜索页，
 * 用户完成滑块/验证后关窗，本函数才返回 success，前端自动重试搜索；
 * 网页版降级为新标签页打开抖音搜索页，提示在浏览器完成验证后点重试。
 */
export async function openVerifyBrowser(
  targetUrl?: string,
  keyword?: string,
): Promise<VerifyBrowserResponse> {
  const verifyUrl = targetUrl
    || `https://www.douyin.com/search/${encodeURIComponent(keyword || "抖音")}?type=general`;
  const pyApi = (window as any).pywebview?.api;
  if (pyApi?.open_search_verify) {
    try {
      const res = await pyApi.open_search_verify(verifyUrl, keyword || "");
      return {
        success: Boolean(res?.success),
        message: res?.message || (res?.success ? "验证完成，正在重试" : "验证未完成"),
        verify_url: verifyUrl,
      };
    } catch (e) {
      return {
        success: false,
        message: e instanceof Error ? e.message : "验证窗口打开失败",
        verify_url: verifyUrl,
      };
    }
  }
  window.open(verifyUrl, "_blank", "noopener");
  return {
    success: false,
    message: "已在浏览器打开抖音搜索页，请完成验证后回来点「已完成验证」",
    verify_url: verifyUrl,
  };
}

export async function getHistory(_options?: Record<string, unknown>): Promise<HistoryItem[]> {
  const data = await api<{ items: HistoryItem[] }>("/api/app/history");
  return data.items || [];
}

export async function listDownloadFiles(_options?: Record<string, unknown>): Promise<DownloadFilesResult> {
  const items = await getHistory();
  return { items, total: items.length, totalSize: items.reduce((sum, item) => sum + item.size, 0), latest: items[0] || null };
}

export async function listDownloadFilesPage(_options?: Record<string, unknown>): Promise<DownloadFilesResult & { page?: number; page_size?: number }> {
  return { ...(await listDownloadFiles()), page: 1, page_size: 50 };
}

export async function clearHistory(): Promise<void> {
  await postJson("/api/app/history/clear", {});
}

export async function deleteHistory(id: string): Promise<void> {
  await postJson("/api/app/history/delete", { id, delete_files: false });
}

export async function addHistory(entry: Omit<HistoryItem, "id">): Promise<void> {
  state.history = [{ ...entry, id: `demo_history_${Date.now()}` }, ...state.history];
}

export async function openFile(path?: string): Promise<void> {
  await postJson("/api/app/open-path", { path: path || "" });
}

export async function openDownloadDirectory(path?: string): Promise<void> {
  await postJson("/api/app/open-path", { path: path || "" });
}

export async function openFileLocation(path?: string): Promise<void> {
  const data = await postJson<ApiResponse>("/api/app/open-path", { path: path || "", reveal: true });
  if (!data.success) throw new Error(data.message || "定位失败，文件可能已经不存在");
}

export async function openExternalUrl(url: string): Promise<void> {
  if (!url) return; // GitHub 地址留空待填，点击不跳转
  window.open(url, "_blank", "noopener,noreferrer");
}

export async function deleteFile(path: string): Promise<void> {
  const items = await getHistory();
  const hit = items.find((item) => item.path === path || item.file_path === path);
  if (hit) await postJson("/api/app/history/delete", { id: hit.id, delete_files: true });
}

export async function checkFilesExist(paths: string[]): Promise<boolean[]> {
  return paths.map(() => true);
}

export async function copyTextToClipboard(text: string): Promise<boolean> {
  try {
    await navigator.clipboard?.writeText(text);
    return true;
  } catch {
    return false;
  }
}

export async function loadRecentSearchUsersFromBackend<T>(): Promise<T[]> {
  return [];
}

export async function saveRecentSearchUsersToBackend<T>(users: T[]): Promise<T[]> {
  return users;
}

export function normalizeBrowserTask(value: unknown) {
  return value;
}

export function getDownloadPayload(video: VideoInfo) {
  return { video };
}

export type TauriUnlisten = () => void;
export type EventHandler<T> = (payload: T) => void;

export async function listenEvent<T>(event: string, handler: EventHandler<T>): Promise<TauriUnlisten> {
  const wrapped = (payload: unknown) => handler(payload as T);
  const set = listeners.get(event) || new Set<Listener>();
  set.add(wrapped);
  listeners.set(event, set);
  return () => {
    set.delete(wrapped);
  };
}
