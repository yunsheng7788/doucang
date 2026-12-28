// Shared payload normalization for the Python and Rust frontends.
// Keep this file byte-for-byte aligned in both apps until it moves into a real shared package.

import type {
  BitRateInfo,
  HistoryItem,
  Statistics,
  UserInfo,
  VideoData,
  VideoInfo,
  VideoMediaUrl,
  VideoStatus,
} from "./contracts";

type LikedVideoMediaUrl = VideoMediaUrl;

interface LikedVideoAuthorRaw {
  nickname?: string;
  sec_uid?: string;
  avatar_thumb?: string;
}

interface LikedVideoItemRaw {
  aweme_id?: string;
  desc?: string;
  create_time?: number;
  digg_count?: number;
  comment_count?: number;
  share_count?: number;
  cover_url?: string;
  duration?: number;
  duration_unit?: string | null;
  media_type?: string;
  media_kind?: string | null;
  note_text?: string | null;
  note_title?: string | null;
  raw_media_type?: string | number | null;
  status?: VideoStatus | null;
  media_urls?: LikedVideoMediaUrl[];
  return_media_urls?: LikedVideoMediaUrl[];
  bgm_url?: string | null;
  is_liked?: boolean;
  is_collected?: boolean;
  collect_stat?: unknown;
  collect_status?: unknown;
  statistics?: Partial<Statistics>;
  video?: Partial<VideoData>;
  author?: LikedVideoAuthorRaw;
}

function buildEmptyVideoData(): VideoData {
  return {
    preview_addr: null,
    play_addr: "",
    play_addr_h264: null,
    play_addr_lowbr: null,
    download_addr: null,
    cover: "",
    dynamic_cover: "",
    origin_cover: "",
    width: 0,
    height: 0,
    duration: 0,
    duration_unit: null,
    ratio: "",
    bit_rate: null,
  };
}

function buildEmptyStatistics(): Statistics {
  return {
    play_count: 0,
    digg_count: 0,
    comment_count: 0,
    share_count: 0,
    collect_count: 0,
    forward_count: 0,
  };
}

function normalizeStatus(value: unknown): VideoStatus | null {
  if (!value || typeof value !== "object") return null;
  const source = value as Record<string, unknown>;
  return {
    is_delete: Boolean(source.is_delete),
    private_status: Number(source.private_status || 0),
    review_status: Number(source.review_status || 0),
    with_goods: Boolean(source.with_goods),
    is_prohibited: Boolean(source.is_prohibited),
  };
}

function isUnavailableStatus(status: VideoStatus | null | undefined): boolean {
  if (!status) return false;
  return Boolean(status.is_delete || status.is_prohibited || Number(status.private_status || 0) !== 0);
}

function boolish(value: unknown): boolean {
  if (typeof value === "boolean") return value;
  if (typeof value === "number") return value > 0;
  if (typeof value === "string") {
    const normalized = value.trim().toLowerCase();
    return normalized === "1" || normalized === "true" || normalized === "yes";
  }
  return false;
}

function hasPlayableMedia(video: VideoInfo): boolean {
  if (!video.aweme_id.trim()) return false;
  if (isUnavailableStatus(video.status)) return false;
  if (video.video.play_addr || video.video.preview_addr || video.video.download_addr) return true;
  if (video.media_urls?.some((item) => item.url?.trim())) return true;
  if (video.return_media_urls?.some((item) => item.url?.trim())) return true;
  if (video.image_urls?.some((url) => url.trim()) || video.images?.some((url) => url.trim())) return true;
  if (video.live_photo_urls?.some((url) => url.trim()) || video.live_photos?.some((url) => url.trim())) return true;
  // 图文作品可能只有正文+封面，没有独立媒体地址
  if (video.media_kind === "note" && (video.note_text?.trim() || video.cover_url?.trim())) return true;
  return false;
}

function extractUrl(value: unknown): string {
  if (!value) return "";
  if (typeof value === "string") return value.trim();
  if (Array.isArray(value)) {
    for (const item of value) {
      const url = extractUrl(item);
      if (url) return url;
    }
    return "";
  }
  if (typeof value === "object") {
    const record = value as Record<string, unknown>;
    for (const key of [
      "url_list",
      "url",
      "main_url",
      "backup_url",
      "fallback_url",
      "play_addr",
      "play_url",
      "download_addr",
      "download_url",
      "display_url",
      "uri",
    ]) {
      const nested = record[key];
      if (nested === undefined || nested === value) continue;
      const url = extractUrl(nested);
      if (key === "uri" && !/^https?:\/\//i.test(url)) continue;
      if (url) return url;
    }
  }
  return "";
}

function extractUrls(value: unknown): string[] {
  const urls: string[] = [];
  const seen = new Set<string>();
  const push = (url: unknown) => {
    const text = typeof url === "string" ? url.trim() : "";
    if (text && !seen.has(text)) {
      seen.add(text);
      urls.push(text);
    }
  };

  if (!value) return urls;
  if (typeof value === "string") {
    push(value);
    return urls;
  }
  if (Array.isArray(value)) {
    for (const item of value) {
      for (const url of extractUrls(item)) push(url);
    }
    return urls;
  }
  if (typeof value === "object") {
    const record = value as Record<string, unknown>;
    for (const key of ["url_list", "url", "main_url", "backup_url", "fallback_url", "play_addr", "play_url", "download_addr", "download_url", "display_url", "uri"]) {
      const nested = record[key];
      if (nested === undefined || nested === value) continue;
      for (const url of extractUrls(nested)) {
        if (key === "uri" && !/^https?:\/\//i.test(url)) continue;
        push(url);
      }
    }
  }
  return urls;
}

function uniqueStrings(values: string[]): string[] {
  return Array.from(new Set(values.map((item) => item.trim()).filter(Boolean)));
}

function numericField(record: Record<string, unknown>, key: string): number {
  return Number(record[key] || 0) || 0;
}

function normalizeBitRates(value: unknown): BitRateInfo[] | null {
  if (!Array.isArray(value)) return null;

  const bitRates = value
    .map((item) => {
      if (!item || typeof item !== "object") return null;
      const record = item as Record<string, unknown>;
      const playAddrRecord = record.play_addr && typeof record.play_addr === "object" ? record.play_addr as Record<string, unknown> : {};
      const h264AddrRecord = record.play_addr_h264 && typeof record.play_addr_h264 === "object" ? record.play_addr_h264 as Record<string, unknown> : {};
      const playAddrCandidates = uniqueStrings([
        ...extractUrls(record.play_addr),
        ...extractUrls(record.play_addr_candidates),
        ...extractUrls(record.playAddrCandidates),
      ]);
      const playAddrH264Candidates = uniqueStrings([
        ...extractUrls(record.play_addr_h264),
        ...extractUrls(record.play_addr_h264_candidates),
        ...extractUrls(record.playAddrH264Candidates),
      ]);
      const playAddr = extractUrl(record.play_addr) || playAddrCandidates[0] || "";
      const playAddrH264 = extractUrl(record.play_addr_h264) || playAddrH264Candidates[0] || "";
      if (!playAddr && !playAddrH264) return null;
      return {
        gear_name: String(record.gear_name || ""),
        bit_rate: Number(record.bit_rate || 0),
        quality_type: Number(record.quality_type || 0),
        is_h265: Boolean(record.is_h265),
        data_size: numericField(record, "data_size") || numericField(playAddrRecord, "data_size") || numericField(h264AddrRecord, "data_size"),
        width: numericField(record, "width") || numericField(playAddrRecord, "width") || numericField(h264AddrRecord, "width"),
        height: numericField(record, "height") || numericField(playAddrRecord, "height") || numericField(h264AddrRecord, "height"),
        play_addr: playAddr || null,
        play_addr_h264: playAddrH264 || null,
        play_addr_candidates: playAddrCandidates,
        play_addr_h264_candidates: playAddrH264Candidates,
      };
    })
    .filter(Boolean) as BitRateInfo[];

  return bitRates.length > 0 ? bitRates : null;
}

function normalizeMediaType(type: unknown, fallback = "video"): string {
  const normalized = String(type || fallback).trim().toLowerCase().replace(/-/g, "_");
  if (normalized === "livephoto") return "live_photo";
  if (normalized === "images" || normalized === "photo" || normalized === "note" || normalized === "image_text") {
    return "image";
  }
  if (normalized === "image" || normalized === "live_photo" || normalized === "video" || normalized === "audio") {
    return normalized;
  }
  return fallback;
}

export type MediaKind = "video" | "images" | "live_photo" | "note";

/** 归一作品形态：优先后端 media_kind，兼容 media_type/旧别名；无法识别返回 null 交给调用方按媒体推断。 */
export function normalizeMediaKind(value: unknown): MediaKind | null {
  const normalized = String(value || "").trim().toLowerCase().replace(/-/g, "_");
  if (normalized === "video") return "video";
  if (normalized === "images" || normalized === "image" || normalized === "photo" || normalized === "gallery") return "images";
  if (normalized === "live_photo" || normalized === "livephoto" || normalized === "live") return "live_photo";
  if (normalized === "note" || normalized === "image_text" || normalized === "text_image" || normalized === "article") return "note";
  return null;
}

function readNoteFields(source: Record<string, unknown>): { noteText: string; noteTitle: string } {
  const note = source.note && typeof source.note === "object" ? (source.note as Record<string, unknown>) : {};
  const pick = (...values: unknown[]) => {
    for (const value of values) {
      if (typeof value === "string" && value.trim()) return value.trim();
    }
    return "";
  };
  return {
    noteText: pick(source.note_text, source.text_content, source.long_text, note.text, note.content, note.desc),
    noteTitle: pick(source.note_title, source.title, note.title),
  };
}

function normalizeMediaUrls(value: unknown): VideoMediaUrl[] {
  if (!Array.isArray(value)) return [];

  const readFallbackUrls = (record: Record<string, unknown>, primaryUrl: string): string[] => {
    const rawCandidates = [
      record.fallback_urls,
      record.fallbackUrls,
      record.fallback_url,
      record.backup_url,
    ];
    const seen = new Set<string>([primaryUrl]);
    const urls: string[] = [];
    for (const candidate of rawCandidates) {
      for (const url of extractUrls(candidate)) {
        const cleanUrl = url.trim();
        if (!cleanUrl || seen.has(cleanUrl)) continue;
        seen.add(cleanUrl);
        urls.push(cleanUrl);
      }
    }
    return urls;
  };

  return value
    .map((item) => {
      if (!item) return null;
      if (typeof item === "string") {
        const url = extractUrl(item);
        return url ? { type: "video", url } : null;
      }
      if (typeof item !== "object") return null;
      const record = item as Record<string, unknown>;
      const url = extractUrl(record.url || record.play_url || record.play_addr || record.url_list);
      if (!url) return null;
      const fallbackUrls = readFallbackUrls(record, url);
      return {
        type: normalizeMediaType(record.type),
        url,
        ...(fallbackUrls.length > 0 ? { fallback_urls: fallbackUrls } : {}),
      };
    })
    .filter(Boolean) as VideoMediaUrl[];
}

function uniqueMediaUrls(urls: VideoMediaUrl[]): VideoMediaUrl[] {
  const seen = new Set<string>();
  const items: VideoMediaUrl[] = [];

  for (const item of urls) {
    const url = (item.url || "").trim();
    if (!url || seen.has(`${item.type || "video"}::${url}`)) continue;
    seen.add(`${item.type || "video"}::${url}`);
    const fallbackUrls = Array.from(new Set(
      (item.fallback_urls || [])
        .map((fallbackUrl) => fallbackUrl.trim())
        .filter((fallbackUrl) => fallbackUrl && fallbackUrl !== url)
    ));
    items.push({
      type: normalizeMediaType(item.type),
      url,
      ...(fallbackUrls.length > 0 ? { fallback_urls: fallbackUrls } : {}),
    });
  }

  return items;
}

/**
 * `return_media_urls` represents source gallery slots, not a set of assets.
 * Keep its order and repeated URLs intact: two distinct slots can legally
 * point at the same CDN URL and still must be sent back twice.
 */
function normalizeReturnMediaUrls(value: unknown): VideoMediaUrl[] {
  return normalizeMediaUrls(value).map((item) => ({
    type: normalizeMediaType(item.type),
    url: item.url.trim(),
    ...(item.fallback_urls?.length ? { fallback_urls: item.fallback_urls } : {}),
  }));
}

function normalizeMediaUrlsFromVideo(
  explicitMediaUrls: VideoMediaUrl[],
  livePhotoUrls: string[],
  imageUrls: string[],
  fallbackVideoUrl: string,
  mediaType: string
): VideoMediaUrl[] {
  if (explicitMediaUrls.length > 0) {
    return uniqueMediaUrls(explicitMediaUrls);
  }

  const items: VideoMediaUrl[] = [];

  for (const url of livePhotoUrls) {
    if (!url.trim()) continue;
    items.push({ type: "live_photo", url });
  }

  for (const url of imageUrls) {
    if (!url.trim()) continue;
    items.push({ type: "image", url });
  }

  if (items.length === 0 && fallbackVideoUrl.trim()) {
    items.push({
      type: normalizeMediaType(mediaType, "video"),
      url: fallbackVideoUrl.trim(),
    });
  }

  return uniqueMediaUrls(items);
}

export function normalizeLikedVideo(item: unknown): VideoInfo | null {
  if (!item || typeof item !== "object") return null;

  const candidate = item as Partial<VideoInfo> & LikedVideoItemRaw;
  if (candidate.aweme_id && candidate.video) {
    return normalizeVideo(candidate);
  }

  const mediaUrls = uniqueMediaUrls(normalizeMediaUrls(candidate.media_urls));
  const hasReturnMediaUrls = Array.isArray(candidate.return_media_urls);
  const returnMediaUrls = hasReturnMediaUrls ? normalizeReturnMediaUrls(candidate.return_media_urls) : null;
  const imageUrls = mediaUrls.filter((media) => media.type === "image").map((media) => media.url);
  const livePhotoUrls = mediaUrls.filter((media) => media.type === "live_photo").map((media) => media.url);
  const primaryVideoUrl = mediaUrls.find((media) => media.type === "video")?.url || "";
  const cover = candidate.cover_url || imageUrls[0] || "";
  const mediaKind = normalizeMediaKind(candidate.media_kind)
    || normalizeMediaKind(candidate.media_type)
    || (livePhotoUrls.length > 0 ? "live_photo" : imageUrls.length > 0 ? "images" : "video");
  const mediaType = mediaKind === "video" ? "video" : mediaKind === "live_photo" ? "live_photo" : "image";
  const isImage = mediaKind !== "video";
  const status = normalizeStatus(candidate.status);

  const normalized: VideoInfo = {
    aweme_id: candidate.aweme_id || "",
    desc: candidate.desc || "",
    create_time: candidate.create_time || 0,
    author: {
      uid: "",
      sec_uid: candidate.author?.sec_uid || "",
      nickname: (candidate as any).display_name || (candidate as any).remark_name || candidate.author?.nickname || "", // v1.4.6 备注优先
      avatar_thumb: candidate.author?.avatar_thumb || "",
      avatar_medium: candidate.author?.avatar_thumb || "",
      signature: "",
      follower_count: 0,
      following_count: 0,
      aweme_count: 0,
      favoriting_count: 0,
      is_follow: false,
      follow_status: 0,
      verify_status: 0,
      unique_id: "",
    },
    video: {
      ...buildEmptyVideoData(),
      play_addr: primaryVideoUrl || livePhotoUrls[0] || "",
      dash_addr: candidate.video?.dash_addr || null,
      audio_addr: candidate.video?.audio_addr || null,
      download_addr: primaryVideoUrl || livePhotoUrls[0] || null,
      cover,
      dynamic_cover: cover,
      origin_cover: cover,
      duration: Number(candidate.duration || 0),
      duration_unit: candidate.duration_unit || candidate.video?.duration_unit || null,
    },
    statistics: {
      ...buildEmptyStatistics(),
      play_count: Number(candidate.statistics?.play_count || 0),
      digg_count: Number(candidate.digg_count || candidate.statistics?.digg_count || 0),
      comment_count: Number(candidate.comment_count || candidate.statistics?.comment_count || 0),
      share_count: Number(candidate.share_count || candidate.statistics?.share_count || 0),
      collect_count: Number(candidate.statistics?.collect_count || 0),
      forward_count: Number(candidate.statistics?.forward_count || 0),
    },
    image_urls: imageUrls.length > 0 ? imageUrls : null,
    images: imageUrls.length > 0 ? imageUrls : null,
    live_photo_urls: livePhotoUrls.length > 0 ? livePhotoUrls : null,
    live_photos: livePhotoUrls.length > 0 ? livePhotoUrls : null,
    has_live_photo: livePhotoUrls.length > 0,
    is_liked: Boolean(candidate.is_liked),
    is_collected: boolish(candidate.is_collected ?? candidate.collect_stat ?? candidate.collect_status),
    is_image: isImage,
    media_type: mediaType,
    media_kind: mediaKind,
    note_text: candidate.note_text || null,
    note_title: candidate.note_title || null,
    status,
    media_urls: mediaUrls.length > 0 ? mediaUrls : null,
    return_media_urls: returnMediaUrls,
    bgm_url: candidate.bgm_url || null,
    cover_url: cover || null,
    music: candidate.bgm_url
      ? {
          title: "抖音原声",
          author: (candidate as any).display_name || candidate.author?.nickname || "",
          play_url: candidate.bgm_url,
          cover,
          duration: 0,
        }
      : null,
  };

  return hasPlayableMedia(normalized) ? normalized : null;
}

function normalizeCount(value: unknown): number {
  if (typeof value === "string") {
    const text = value.trim().replace(/,/g, "");
    const match = text.match(/^(\d+(?:\.\d+)?)([wW万kK千])?$/);
    if (match) {
      const unit = match[2]?.toLowerCase();
      const multiplier = unit === "w" || unit === "万" ? 10000 : unit === "k" || unit === "千" ? 1000 : 1;
      return Math.round(Number(match[1]) * multiplier);
    }
  }

  const numberValue = Number(value);
  return Number.isFinite(numberValue) ? numberValue : 0;
}

export function normalizeUser(user: unknown): UserInfo {
  const source = user && typeof user === "object" ? (user as Partial<UserInfo> & Record<string, unknown>) : {};
  return {
    uid: source.uid || "",
    sec_uid: source.sec_uid || "",
    nickname: (source.display_name as string) || (source.remark_name as string) || source.nickname || "", // 备注优先
    avatar_thumb: source.avatar_thumb || source.avatar_medium || source.avatar_larger || "",
    avatar_medium: source.avatar_medium || source.avatar_thumb || source.avatar_larger || "",
    avatar_larger: source.avatar_larger || source.avatar_medium || source.avatar_thumb || "",
    signature: source.signature || "",
    follower_count: normalizeCount(source.follower_count),
    following_count: normalizeCount(source.following_count),
    total_favorited: normalizeCount(source.total_favorited),
    aweme_count: normalizeCount(source.aweme_count ?? source.aweme_count_str ?? source.aweme_count_text ?? source.work_count),
    favoriting_count: normalizeCount(source.favoriting_count),
    is_follow: source.is_follow || false,
    follow_status: source.follow_status || 0,
    unique_id: source.unique_id || "",
    verify_status: source.verify_status || 0,
  };
}

export function normalizeVideo(video: unknown): VideoInfo | null {
  if (!video || typeof video !== "object") return null;

  const source = video as Record<string, unknown>;
  const author = normalizeUser(source.author || source.user || {});
  const stats = (source.statistics && typeof source.statistics === "object")
    ? (source.statistics as Partial<Statistics>)
    : {};
  const videoRecord = source.video && typeof source.video === "object" ? (source.video as Record<string, unknown>) : {};
  const topLevelMediaUrls = normalizeMediaUrls(source.media_urls);
  const nestedMediaUrls = normalizeMediaUrls(videoRecord.media_urls);
  const mediaUrls = uniqueMediaUrls(topLevelMediaUrls.length > 0 ? topLevelMediaUrls : nestedMediaUrls);
  const hasReturnMediaUrls = Array.isArray(source.return_media_urls);
  const returnMediaUrls = hasReturnMediaUrls ? normalizeReturnMediaUrls(source.return_media_urls) : null;
  const imageUrls = uniqueMediaUrls([
    ...(
      Array.isArray(source.image_urls)
        ? (source.image_urls as unknown[]).map((item) => extractUrl(item)).filter(Boolean)
        : Array.isArray(source.images)
          ? (source.images as unknown[]).map((item) => extractUrl(item)).filter(Boolean)
          : Array.isArray(source.note_images)
            ? (source.note_images as unknown[]).map((item) => extractUrl(item)).filter(Boolean)
            : Array.isArray(source.image_list)
              ? (source.image_list as unknown[]).map((item) => extractUrl(item)).filter(Boolean)
              : []
    ).map((url) => ({ type: "image", url })),
    ...mediaUrls.filter((item) => item.type === "image"),
  ]).map((item) => item.url);
  const livePhotoUrls = uniqueMediaUrls([
    ...(
      Array.isArray(source.live_photo_urls)
        ? (source.live_photo_urls as unknown[]).map((item) => extractUrl(item)).filter(Boolean)
        : Array.isArray(source.live_photos)
          ? (source.live_photos as unknown[]).map((item) => extractUrl(item)).filter(Boolean)
          : []
    ).map((url) => ({ type: "live_photo", url })),
    ...mediaUrls.filter((item) => item.type === "live_photo"),
  ]).map((item) => item.url);
  const primaryMediaUrl =
    mediaUrls.find((item) => item.type === "video")?.url ||
    mediaUrls.find((item) => item.type === "live_photo")?.url ||
    "";
  const cover = String(
    source.cover_url ||
      videoRecord.origin_cover ||
      videoRecord.cover ||
      videoRecord.dynamic_cover ||
      imageUrls[0] ||
      livePhotoUrls[0] ||
      ""
  );
  const playAddr = extractUrl(
    videoRecord.play_addr ||
    source.play_addr ||
    source.video_url ||
    source.url
  ) || primaryMediaUrl;
  const playAddrH264 = extractUrl(videoRecord.play_addr_h264 || source.play_addr_h264);
  const playAddrLowbr = extractUrl(videoRecord.play_addr_lowbr || source.play_addr_lowbr);
  const downloadAddr = extractUrl(videoRecord.download_addr || source.download_addr);
  const bitRates = normalizeBitRates(videoRecord.bit_rate || source.bit_rate);
  // 预览/播放默认最高档：优先 play_addr（后端已选最高无水印流），不要先拿低码率
  const previewAddr = extractUrl(
    videoRecord.play_addr ||
      videoRecord.preview_addr ||
      source.play_addr ||
      source.preview_addr ||
      videoRecord.play_addr_h264 ||
      source.play_addr_h264 ||
      videoRecord.play_addr_lowbr ||
      source.play_addr_lowbr
  );
  const duration = Number(source.duration || videoRecord.duration || 0);
  const durationUnit = String(videoRecord.duration_unit || source.duration_unit || "").trim() || null;
  const musicSource = source.music && typeof source.music === "object" ? (source.music as Record<string, unknown>) : null;
  const musicPlayUrl = extractUrl(
    musicSource?.play_url ||
      source.music_url ||
      source.music_play_url ||
      source.music_play_addr ||
      source.bgm_url
  );
  const { noteText, noteTitle } = readNoteFields(source);
  // 形态判定：后端 media_kind 优先；旧后端按 media_type / 实况 / 图片 / is_image 推断。
  // 图文与图集都走图片轮播，区别只在标识与正文展示。
  const declaredKind = normalizeMediaKind(source.media_kind) || normalizeMediaKind(source.media_type);
  const mediaKind: MediaKind = (declaredKind === "images" && noteText ? "note" : declaredKind)
    || (livePhotoUrls.length > 0 || boolish(source.has_live_photo)
      ? "live_photo"
      : imageUrls.length > 0 || boolish(source.is_image)
        ? noteText ? "note" : "images"
        : "video");
  const mediaType = mediaKind === "video" ? "video" : mediaKind === "live_photo" ? "live_photo" : "image";
  const isImage = mediaKind !== "video";
  const rawMediaType =
    typeof source.raw_media_type === "string" || typeof source.raw_media_type === "number"
      ? source.raw_media_type
      : null;
  const normalizedMediaUrls = normalizeMediaUrlsFromVideo(
    mediaUrls,
    livePhotoUrls,
    imageUrls,
    playAddr || previewAddr || livePhotoUrls[0] || "",
    mediaType
  );
  const status = normalizeStatus(source.status);

  const normalized: VideoInfo = {
    aweme_id: String(source.aweme_id || ""),
    desc: String(source.desc || ""),
    create_time: Number(source.create_time || 0),
    author,
    video: {
      preview_addr: previewAddr || null,
      play_addr: playAddr || previewAddr || livePhotoUrls[0] || "",
      play_addr_candidates: uniqueStrings([
        ...extractUrls(videoRecord.play_addr),
        ...extractUrls(videoRecord.play_addr_candidates),
        ...extractUrls(videoRecord.playAddrCandidates),
      ]),
      dash_addr: extractUrl(videoRecord.dash_addr) || null,
      audio_addr: extractUrl(videoRecord.audio_addr) || null,
      play_addr_h264: playAddrH264 || null,
      play_addr_lowbr: playAddrLowbr || null,
      download_addr: downloadAddr || playAddr || previewAddr || livePhotoUrls[0] || null,
      cover,
      dynamic_cover: String(source.dynamic_cover || cover),
      origin_cover: String(source.origin_cover || cover),
      width: Number(videoRecord.width || source.width || 0),
      height: Number(videoRecord.height || source.height || 0),
      duration,
      duration_unit: durationUnit,
      ratio: String(videoRecord.ratio || source.ratio || ""),
      bit_rate: bitRates,
    },
    statistics: {
      play_count: Number(stats.play_count || 0),
      digg_count: Number(source.digg_count || stats.digg_count || 0),
      comment_count: Number(source.comment_count || stats.comment_count || 0),
      share_count: Number(source.share_count || stats.share_count || 0),
      collect_count: Number(source.collect_count || stats.collect_count || 0),
      forward_count: Number(stats.forward_count || 0),
    },
    image_urls: imageUrls.length > 0 ? imageUrls : null,
    images: imageUrls.length > 0 ? imageUrls : null,
    live_photo_urls: livePhotoUrls.length > 0 ? livePhotoUrls : null,
    live_photos: Array.isArray(source.live_photos)
      ? (source.live_photos as unknown[]).map((item) => extractUrl(item))
      : livePhotoUrls.length > 0 ? livePhotoUrls : null,
    has_live_photo: Boolean(source.has_live_photo || livePhotoUrls.length > 0),
    is_liked: Boolean(source.is_liked),
    is_collected: boolish(source.is_collected ?? source.collect_stat ?? source.collect_status),
    is_image: isImage,
    media_type: mediaType,
    media_kind: mediaKind,
    note_text: noteText || null,
    note_title: noteTitle || null,
    raw_media_type: rawMediaType,
    status,
    media_urls: normalizedMediaUrls.length > 0 ? normalizedMediaUrls : null,
    return_media_urls: returnMediaUrls,
    bgm_url: musicPlayUrl || null,
    bgm_candidates: uniqueStrings([
      ...extractUrls(source.bgm_candidates),
      ...(musicPlayUrl ? [musicPlayUrl] : []),
    ]),
    cover_url: cover || null,
    music: musicPlayUrl
      ? {
          id: String(musicSource?.id || musicSource?.mid || musicSource?.music_id || ""),
          title: String(musicSource?.title || source.music_title || ""),
          author: String(musicSource?.author || source.music_author || ""),
          play_url: musicPlayUrl,
          cover: String(musicSource?.cover || musicSource?.cover_thumb || ""),
          duration: Number(musicSource?.duration || source.music_duration || 0),
        }
      : null,
  };

  return hasPlayableMedia(normalized) ? normalized : null;
}

export function normalizeVideos(videos: unknown): VideoInfo[] {
  if (!Array.isArray(videos)) return [];
  return videos.map(normalizeVideo).filter(Boolean) as VideoInfo[];
}

export function getErrorMessage(error: unknown, fallback: string): string {
  if (error instanceof Error && error.message) return error.message;
  if (typeof error === "string" && error.trim()) return error;
  return fallback;
}

function normalizeLocalPath(path: string): string {
  const trimmed = path.trim();
  if (!trimmed) return "";
  return trimmed
    .replace(/^\\\\\?\\UNC\\/i, "\\\\")
    .replace(/^\\\\\?\\/i, "")
    .replace(/^\\\?\\UNC\\/i, "\\\\")
    .replace(/^\\\?\\/i, "");
}

export function normalizeHistoryItem(value: unknown): HistoryItem | null {
  if (!value || typeof value !== "object") return null;
  const item = value as Record<string, unknown>;
  const path = normalizeLocalPath(String(item.path || item.file_path || ""));
  const awemeId = String(item.aweme_id || item.id || "").trim();
  
  // Extract filename stem from path to use as a fallback title
  const filenameFromPath = path.split(/[\\/]/).pop() || "";
  const dotIndex = filenameFromPath.lastIndexOf(".");
  const fileStem = dotIndex <= 0 ? filenameFromPath : filenameFromPath.slice(0, dotIndex);
  
  const title = String(item.title || item.filename || item.desc || item.name || fileStem || awemeId || "未命名作品").trim();
  const fileSize = Number(item.file_size ?? item.size ?? 0) || 0;
  const timestamp = Number(item.timestamp ?? item.modified_at ?? item.create_time ?? 0) || 0;
  const mediaType = String(item.media_type || item.file_type || item.extension || "").trim();

  return {
    id: awemeId || path || title,
    aweme_id: awemeId,
    filename: title,
    title,
    path,
    file_path: path,
    author: String(item.author || "").trim(),
    author_id: String(item.author_id || "").trim(),
    desc: title,
    size: fileSize,
    file_size: fileSize,
    timestamp,
    create_time: timestamp,
    file_type: mediaType,
    media_type: mediaType,
    cover: String(item.cover || "").trim(),
  };
}
