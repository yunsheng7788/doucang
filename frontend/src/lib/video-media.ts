import type { BitRateInfo, VideoInfo, VideoMediaUrl } from "@/lib/tauri";

export type VideoMediaType = "video" | "image" | "live_photo";

/** 作品形态（v1.4.0）：普通视频 / 图集 / 实况 / 图文，全列表与播放器统一口径。 */
export type MediaKind = "video" | "images" | "live_photo" | "note";

export const MEDIA_KIND_LABELS: Record<MediaKind, string> = {
  video: "视频",
  images: "图集",
  live_photo: "实况",
  note: "图文",
};

export interface VideoMediaItem {
  type: VideoMediaType;
  url: string;
  poster?: string;
}

export interface VideoQualityOption {
  key: string;
  label: string;
  detail: string;
  url: string;
  codec: string;
  isAuto?: boolean;
  width: number;
  height: number;
  bitRate: number;
  dataSize: number;
  qualityType: number;
}

type VideoLikeSource = VideoInfo & {
  cover_url?: string | null;
  bgm_url?: string | null;
  bgm_candidates?: string[] | null;
  images?: string[] | null;
  live_photos?: string[] | null;
  note_images?: unknown;
  image_list?: unknown;
  text_content?: string | null;
  long_text?: string | null;
  bit_rate?: BitRateInfo[] | null;
  media_urls?: Array<VideoMediaUrl | string> | null;
  video?: VideoInfo["video"] & {
    media_urls?: Array<VideoMediaUrl | string> | null;
  };
};

const MAX_REASONABLE_VIDEO_DURATION_SECONDS = 24 * 60 * 60;

export function normalizeVideoMediaType(type: unknown): VideoMediaType {
  if (type === 1 || type === "1") return "image";
  const normalized = String(type || "").trim().toLowerCase().replace(/-/g, "_");
  if (
    normalized === "image" || normalized === "images" || normalized === "photo" ||
    normalized === "note" || normalized === "image_text"
  ) return "image";
  if (normalized === "live_photo" || normalized === "livephoto" || normalized === "live") {
    return "live_photo";
  }
  return "video";
}

/**
 * 判定作品形态：后端 media_kind 优先，旧字段（media_type/is_image/图片/实况地址）兜底推断。
 * 所有列表卡片标识与播放器形态都走这里，保证全域一致。
 */
export function getMediaKind(video: VideoInfo | null | undefined): MediaKind {
  if (!video) return "video";
  const source = video as VideoLikeSource;
  const declared = String(source.media_kind || "").trim().toLowerCase().replace(/-/g, "_");
  if (declared === "video") return "video";
  if (declared === "images" || declared === "image" || declared === "photo" || declared === "gallery") {
    return getNoteText(video) ? "note" : "images";
  }
  if (declared === "live_photo" || declared === "livephoto" || declared === "live") return "live_photo";
  if (declared === "note" || declared === "image_text" || declared === "article") return "note";

  const mediaType = String(source.media_type || source.raw_media_type || "").trim().toLowerCase();
  if (mediaType === "live_photo" || mediaType === "livephoto" || source.has_live_photo) return "live_photo";
  const hasImages = Boolean(
    source.image_urls?.some((url) => url?.trim()) ||
    source.images?.some((url) => url?.trim()) ||
    readUrlList(source.note_images).length > 0 ||
    readUrlList(source.image_list).length > 0
  );
  if (mediaType === "note" || mediaType === "image_text") return "note";
  if (hasImages || source.is_image || mediaType === "image" || mediaType === "images" || mediaType === "mixed") {
    return getNoteText(video) ? "note" : "images";
  }
  if (source.live_photo_urls?.some((url) => url?.trim()) || source.live_photos?.some((url) => url?.trim())) {
    return "live_photo";
  }
  return "video";
}

/** 图文正文（防御式兼容后端字段名）；与 desc 相同则视为无独立正文。 */
export function getNoteText(video: VideoInfo | null | undefined): string {
  if (!video) return "";
  const source = video as VideoLikeSource & Record<string, unknown>;
  const note = source.note && typeof source.note === "object" ? (source.note as Record<string, unknown>) : {};
  const candidates = [
    source.note_text, source.text_content, source.long_text,
    note.text, note.content, note.desc,
  ];
  for (const value of candidates) {
    if (typeof value === "string" && value.trim() && value.trim() !== (video.desc || "").trim()) {
      return value.trim();
    }
  }
  return "";
}

export function getNoteTitle(video: VideoInfo | null | undefined): string {
  if (!video) return "";
  const source = video as VideoLikeSource & Record<string, unknown>;
  const note = source.note && typeof source.note === "object" ? (source.note as Record<string, unknown>) : {};
  for (const value of [source.note_title, note.title]) {
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return "";
}

export function isVideoLikeMedia(media: VideoMediaItem | null | undefined): boolean {
  return media?.type === "video" || media?.type === "live_photo";
}

export function shouldUseSeparateBgm(media: VideoMediaItem | null | undefined): boolean {
  return media?.type === "image" || media?.type === "live_photo";
}

export function shouldUseSeparateBgmForVideo(
  media: VideoMediaItem | null | undefined,
  video: VideoInfo | null | undefined
): boolean {
  if (shouldUseSeparateBgm(media)) return true;
  if (!media || media.type !== "video") return false;
  const videoData = ((video as VideoLikeSource | null | undefined)?.video || {}) as NonNullable<VideoLikeSource["video"]>;
  const audioUrl = readUrl(videoData.audio_addr);
  if (!audioUrl) return false;
  const mediaUrl = readUrl(media.url);
  const dashUrl = readUrl(videoData.dash_addr);
  return Boolean(mediaUrl && (mediaUrl === dashUrl || isDashVideoOnlyUrl(mediaUrl)));
}

export function getMediaProxyType(media: VideoMediaItem | null | undefined): "video" | "image" {
  return media?.type === "image" ? "image" : "video";
}

export function collectVideoMedia(video: VideoInfo | null | undefined): VideoMediaItem[] {
  if (!video) return [];

  const source = video as VideoLikeSource;
  const videoData = source.video || {};
  const poster = getVideoCover(video);
  const kind = getMediaKind(video);
  const rawMediaItems = collectRawMediaItems(source.media_urls || videoData.media_urls, poster);
  if (rawMediaItems.length > 0) {
    const progressiveItems = rawMediaItems.filter(
      (item) => item.type !== "video" || !isDashVideoOnlyUrl(item.url)
    );
    const livePhotoItems = progressiveItems.filter((item) => item.type === "live_photo");
    const imageItems = progressiveItems.filter((item) => item.type === "image");
    const videoItems = progressiveItems.filter((item) => item.type === "video");
    // 按原形态播放：图集/图文只轮播图片（+BGM），不播抖音生成的幻灯片视频；
    // 实况只播动效；普通视频只播视频。对应形态无媒体时才跨形态兜底。
    if (kind === "images" || kind === "note" || kind === "live_photo") {
      // 按槽位全量轮播：实况动效与静态图混排时全部显示，
      // 此前实况只留动效、图集只留静态图，混排作品只剩第一张。
      const slots = progressiveItems.filter(
        (item) => item.type === "image" || item.type === "live_photo");
      if (slots.length > 0) return slots;
      if (kind === "live_photo" && videoItems.length > 0) {
        return uniqueMediaItems(videoItems.map((item) => ({ ...item, type: "live_photo" as const })));
      }
    } else if (kind === "video" && videoItems.length > 0) {
      return uniqueMediaItems(videoItems);
    }
    if (livePhotoItems.length > 0) return uniqueMediaItems(livePhotoItems);
    if (progressiveItems.length > 0) return progressiveItems;
  }

  const previewUrl = readUrl(videoData.preview_addr);
  // 图集/图文的 preview 往往是幻灯片视频，不能抢在图片轮播前面
  if (previewUrl && kind !== "images" && kind !== "note") {
    return [{ type: kind === "live_photo" ? "live_photo" : "video", url: previewUrl, poster }];
  }

  const items: VideoMediaItem[] = [];
  const livePhotoUrls = readAlignedUrlList(source.live_photos || source.live_photo_urls);
  const imageUrls = readUrlList(
    source.image_urls || source.images || source.note_images || source.image_list
  );

  // 槽位对齐：live_photos 与 images 等长（无实况位为空串）时
  // 逐槽取动效或静态图；旧数据只有动效列表时动效在前、静态补齐。
  const slotCount = Math.max(livePhotoUrls.length, imageUrls.length);
  for (let i = 0; i < slotCount; i += 1) {
    if (livePhotoUrls[i]) {
      items.push({ type: "live_photo", url: livePhotoUrls[i], poster: imageUrls[i] || poster });
    } else if (imageUrls[i]) {
      items.push({ type: "image", url: imageUrls[i] });
    }
  }

  const playUrl = readUrl(videoData.play_addr);
  const downloadUrl = readUrl(videoData.download_addr);
  const h264Url = readUrl(videoData.play_addr_h264);
  const lowbrUrl = readUrl(videoData.play_addr_lowbr);
  const mediaType = String(source.media_type || source.raw_media_type || "").toLowerCase();

  if (items.length === 0) {
    // 同一视频的多个候选地址只是不同线路/画质，不是多条媒体；
    // 全部塞进 items 会误判 hasMultipleMedia，进而触发独立 BGM 与视频原声叠加双声。
    const candidateUrls = [downloadUrl, h264Url, playUrl, lowbrUrl, previewUrl].filter(
      (url) => Boolean(url) && !isDashVideoOnlyUrl(url)
    );
    if (candidateUrls.length > 0) {
      items.push({
        type: source.has_live_photo || mediaType === "live_photo" ? "live_photo" : "video",
        url: candidateUrls[0],
        poster,
      });
    }
  }

  if (items.length === 0 && poster && mediaType !== "video") {
    items.push({ type: "image", url: poster });
  }

  return uniqueMediaItems(items);
}

export function collectVideoQualityOptions(
  video: VideoInfo | null | undefined,
  fallbackUrl?: string
): VideoQualityOption[] {
  if (!video) return [];

  const videoData = video.video || {};
  const fallback = readUrl(fallbackUrl || videoData.preview_addr || videoData.play_addr);
  const autoOption: VideoQualityOption | null = fallback && !isDashVideoOnlyUrl(fallback)
    ? {
        key: "auto",
        label: "自动",
        detail: "当前播放线路",
        url: fallback,
        codec: "",
        isAuto: true,
        width: Number(videoData.width || 0),
        height: Number(videoData.height || 0),
        bitRate: 0,
        dataSize: 0,
        qualityType: 0,
      }
    : null;
  const seenUrls = new Set<string>();
  const qualityMap = new Map<string, VideoQualityOption>();

  const pushQualityOption = (option: VideoQualityOption) => {
    const url = option.url.trim();
    if (!url || seenUrls.has(url)) return;
    seenUrls.add(url);

    const normalized = { ...option, url };
    const key = qualityGroupKey(normalized);
    const existing = qualityMap.get(key);
    if (!existing || qualityRank(normalized) > qualityRank(existing)) {
      qualityMap.set(key, normalized);
    }
  };

  const bitRates = Array.isArray(videoData.bit_rate) ? videoData.bit_rate : [];
  bitRates
    .flatMap((bitRate, index) => buildQualityCandidates(bitRate, index))
    .forEach(pushQualityOption);

  const qualityOptions = Array.from(qualityMap.values()).sort((a, b) => qualityRank(b) - qualityRank(a));
  return autoOption ? [autoOption, ...qualityOptions] : qualityOptions;
}

export function getVideoCover(video: VideoInfo | null | undefined): string {
  if (!video) return "";

  const source = video as VideoLikeSource;
  const videoData = source.video || {};
  const directCover = firstUrl([
    videoData.origin_cover,
    videoData.cover,
    videoData.dynamic_cover,
    source.cover_url,
  ]);
  if (directCover) return directCover;

  const imageCover = firstUrl([
    ...(source.image_urls || []),
    ...(source.images || []),
    ...collectRawMediaItems(source.media_urls || videoData.media_urls)
      .filter((item) => item.type === "image")
      .map((item) => item.url),
  ]);

  return imageCover;
}

export function getVideoBgmUrl(
  video: VideoInfo | null | undefined,
  media?: VideoMediaItem | null
): string {
  if (!video) return "";
  const source = video as VideoLikeSource;
  // DASH 纯视频流没有声音，独立音轨应优先用原声音频 audio_addr，
  // 而不是 BGM 音乐，否则人声丢失且与视频声叠加成双声。
  if (media?.type === "video" && shouldUseSeparateBgmForVideo(media, video)) {
    const audioUrl = readUrl(source.video?.audio_addr);
    if (audioUrl) return audioUrl;
  }
  const musicUrl = readUrl(video.music?.play_url || source.bgm_url);
  if (musicUrl) return musicUrl;
  if (media && shouldUseSeparateBgmForVideo(media, video)) {
    const audioUrl = readUrl(source.video?.audio_addr);
    if (audioUrl) return audioUrl;
  }
  return "";
}

export function getVideoBgmCandidates(
  video: VideoInfo | null | undefined
): string[] {
  if (!video) return [];
  const source = video as VideoLikeSource;
  const out: string[] = [];
  for (const u of [...(source.bgm_candidates || []),
                   video.music?.play_url || "", source.bgm_url || ""]) {
    const url = readUrl(u);
    if (url && !out.includes(url)) out.push(url);
  }
  return out;
}

export function getVideoDurationSeconds(video: VideoInfo | null | undefined): number {
  const duration = Number(video?.video?.duration || 0);
  if (!Number.isFinite(duration) || duration <= 0) return 0;
  const unit = String(video?.video?.duration_unit || "").toLowerCase();
  const bitRateDuration = estimateDurationSecondsFromBitRates(video);

  if (unit === "seconds" || unit === "second" || unit === "s") {
    return pickReliableDuration(duration, bitRateDuration);
  }
  if (unit === "milliseconds" || unit === "millisecond" || unit === "ms") {
    return pickReliableDuration(duration / 1000, bitRateDuration);
  }

  return pickReliableDuration(duration > 1000 ? duration / 1000 : duration, bitRateDuration);
}

export function getVideoMediaLabel(video: VideoInfo | null | undefined): string {
  if (!video) return "未知";
  const kind = getMediaKind(video);
  const items = collectVideoMedia(video);
  const label = MEDIA_KIND_LABELS[kind];
  if (kind === "video") return label;
  const count = items.filter((item) =>
    kind === "live_photo" ? item.type === "live_photo" : item.type === "image"
  ).length;
  return count > 1 ? `${label} ${count}` : label;
}

function collectRawMediaItems(value: unknown, poster?: string): VideoMediaItem[] {
  if (!Array.isArray(value)) return [];

  const items = value
    .map((item) => {
      if (!item) return null;
      if (typeof item === "string") {
        const url = readUrl(item);
        return url ? { type: inferMediaTypeFromUrl(url), url, poster } : null;
      }
      if (typeof item !== "object") return null;

      const record = item as Record<string, unknown>;
      const url = readUrl(
        record.url ||
          record.play_url ||
          record.play_addr ||
          record.download_addr ||
          record.url_list ||
          record.video ||
          record.image ||
          record.display_url
      );
      if (!url) return null;
      const explicitType = record.type ?? record.media_type ?? record.raw_media_type;

      return {
        type: explicitType ? normalizeVideoMediaType(explicitType) : inferMediaTypeFromUrl(url),
        url,
        poster,
      };
    })
    .filter(Boolean) as VideoMediaItem[];

  return uniqueMediaItems(items);
}

function uniqueMediaItems(items: VideoMediaItem[]): VideoMediaItem[] {
  const seen = new Set<string>();
  const result: VideoMediaItem[] = [];

  for (const item of items) {
    const url = item.url.trim();
    if (!url || seen.has(`${item.type}::${url}`)) continue;
    seen.add(`${item.type}::${url}`);
    result.push({ ...item, url });
  }

  return result;
}

function buildQualityCandidates(bitRate: BitRateInfo, index: number): VideoQualityOption[] {
  const inferredHeight = inferQualityHeight(bitRate);
  const rawWidth = Number(bitRate.width || 0);
  const options: VideoQualityOption[] = [];
  const base = {
    width: rawWidth > 0 ? rawWidth : inferredHeight > 0 ? Math.round(inferredHeight * 16 / 9) : 0,
    height: inferredHeight,
    bitRate: Number(bitRate.bit_rate || 0),
    dataSize: Number(bitRate.data_size || 0),
    qualityType: Number(bitRate.quality_type || 0),
  };

  for (const [candidateIndex, playUrl] of readCandidateUrls(bitRate.play_addr, bitRate.play_addr_candidates).entries()) {
    if (!playUrl || isDashVideoOnlyUrl(playUrl)) continue;
    const codec = bitRate.is_h265 ? "H.265" : "H.264";
    options.push({
      ...base,
      key: `quality-${index}-${codec}-main-${candidateIndex}`,
      label: formatQualityLabel(bitRate),
      detail: formatQualityDetail(bitRate, codec),
      url: playUrl,
      codec,
    });
  }

  const mainUrls = new Set(options.map((option) => option.url));
  for (const [candidateIndex, h264Url] of readCandidateUrls(bitRate.play_addr_h264, bitRate.play_addr_h264_candidates).entries()) {
    if (!h264Url || mainUrls.has(h264Url) || isDashVideoOnlyUrl(h264Url)) continue;
    const codec = "H.264";
    options.push({
      ...base,
      key: `quality-${index}-${codec}-h264-${candidateIndex}`,
      label: formatQualityLabel(bitRate),
      detail: formatQualityDetail(bitRate, codec),
      url: h264Url,
      codec,
    });
  }

  return options;
}

function isDashVideoOnlyUrl(url: string | null | undefined): boolean {
  const text = String(url || "").toLowerCase();
  return text.includes("media-video") || text.includes("media_video");
}

function formatQualityLabel(bitRate: BitRateInfo): string {
  const height = inferQualityHeight(bitRate);
  if (height >= 2160) return "4K";
  if (height >= 1440) return "2K";
  if (height > 0) return `${height}p`;

  const qualityType = Number(bitRate.quality_type || 0);
  if (qualityType > 0) return `Q${qualityType}`;

  return "画质";
}

function inferQualityHeight(bitRate: BitRateInfo): number {
  const explicitHeight = Number(bitRate.height || 0);
  if (explicitHeight > 0) return explicitHeight;

  const gearName = String(bitRate.gear_name || "").trim().toLowerCase();
  if (/(^|[_-])(4k|uhd|2160p?)([_-]|$)/i.test(gearName)) return 2160;
  if (/(^|[_-])(2k|qhd|1440p?)([_-]|$)/i.test(gearName)) return 1440;

  const matchedHeight = gearName.match(/(?:^|[_-])(\d{3,4})(?:p|[_-]|$)/i)?.[1];
  if (matchedHeight) return Number(matchedHeight);

  const qualityType = Number(bitRate.quality_type || 0);
  if (qualityType === 72 || qualityType === 73) return 2160;

  return 0;
}

function formatQualityDetail(bitRate: BitRateInfo, codec: string): string {
  const parts = [codec];
  const bitRateValue = Number(bitRate.bit_rate || 0);
  const dataSize = Number(bitRate.data_size || 0);
  const gearName = String(bitRate.gear_name || "").trim();

  if (bitRateValue > 0) {
    parts.push(formatBitRate(bitRateValue));
  }
  if (dataSize > 0) {
    parts.push(formatDataSize(dataSize));
  }
  if (gearName) {
    parts.push(gearName);
  }

  return parts.filter(Boolean).join(" · ");
}

function formatBitRate(value: number): string {
  if (value >= 1_000_000) return `${(value / 1_000_000).toFixed(1)} Mbps`;
  if (value >= 1_000) return `${Math.round(value / 1_000)} Kbps`;
  return `${value} bps`;
}

function formatDataSize(value: number): string {
  if (value >= 1024 * 1024) return `${(value / (1024 * 1024)).toFixed(1)} MB`;
  if (value >= 1024) return `${Math.round(value / 1024)} KB`;
  return `${value} B`;
}

function estimateDurationSecondsFromBitRates(video: VideoInfo | null | undefined): number {
  const source = video as VideoLikeSource | null | undefined;
  const bitRates = source?.video?.bit_rate || source?.bit_rate || [];
  if (!Array.isArray(bitRates)) return 0;

  const estimates = bitRates
    .map((bitRate) => {
      const bitsPerSecond = Number(bitRate?.bit_rate || 0);
      const bytes = Number(bitRate?.data_size || 0);
      if (!Number.isFinite(bitsPerSecond) || !Number.isFinite(bytes) || bitsPerSecond <= 0 || bytes <= 0) {
        return 0;
      }
      return (bytes * 8) / bitsPerSecond;
    })
    .filter((seconds) => seconds > 0 && seconds <= MAX_REASONABLE_VIDEO_DURATION_SECONDS)
    .sort((a, b) => a - b);

  if (estimates.length === 0) return 0;
  return estimates[Math.floor(estimates.length / 2)];
}

function pickReliableDuration(primarySeconds: number, bitRateSeconds: number): number {
  if (!Number.isFinite(primarySeconds) || primarySeconds <= 0) return bitRateSeconds || 0;
  if (!Number.isFinite(bitRateSeconds) || bitRateSeconds <= 0) return primarySeconds;

  const diff = Math.abs(primarySeconds - bitRateSeconds);
  const closeEnough = diff <= Math.max(2, bitRateSeconds * 0.2);
  if (closeEnough) return primarySeconds;

  if (primarySeconds < 10 && bitRateSeconds >= 30) {
    return bitRateSeconds;
  }

  return primarySeconds;
}

function qualityRank(option: VideoQualityOption): number {
  const height = option.height || parseQualityLabelHeight(option.label);
  const width = option.width || (height > 0 ? Math.round(height * 16 / 9) : 0);
  const codecRank = option.codec === "H.264" ? 1_000 : 0;
  const resolution = height > 0 ? height * 1_000_000_000 + width * 100_000 : 0;
  return resolution + option.dataSize + option.bitRate + option.qualityType + codecRank;
}

function qualityGroupKey(option: VideoQualityOption): string {
  const height = option.height || parseQualityLabelHeight(option.label);
  if (height > 0) return `height:${height}:${option.codec || ""}`;

  const label = option.label.trim().toLowerCase();
  if (label) return `label:${label}`;

  return `quality:${option.qualityType || option.key}`;
}

function parseQualityLabelHeight(label: string): number {
  const normalized = label.trim().toLowerCase();
  if (normalized === "4k") return 2160;
  if (normalized === "2k") return 1440;
  const matchedHeight = normalized.match(/^(\d{3,4})p$/)?.[1];
  return matchedHeight ? Number(matchedHeight) : 0;
}

function readUrl(value: unknown): string {
  if (!value) return "";
  if (typeof value === "string") return value.trim();
  if (Array.isArray(value)) {
    for (const item of value) {
      const url = readUrl(item);
      if (url) return url;
    }
    return "";
  }
  if (typeof value === "object") {
    const record = value as Record<string, unknown>;
    return readUrl(
      record.url ||
        record.play_url ||
        record.play_addr ||
        record.download_addr ||
        record.url_list ||
        record.uri ||
        record.video ||
        record.image ||
        record.display_url
    );
  }
  return "";
}

function readAlignedUrlList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  const urls = value.map((item) => readUrl(item));
  while (urls.length > 0 && !urls[urls.length - 1]) urls.pop();
  return urls;
}

function readUrlList(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  return Array.from(new Set(value.map((item) => readUrl(item)).filter(Boolean)));
}

function readCandidateUrls(primary: unknown, candidates: unknown): string[] {
  return Array.from(new Set([readUrl(primary), ...readUrlList(candidates)].filter(Boolean)));
}

function firstUrl(values: unknown[]): string {
  for (const value of values) {
    const url = readUrl(value);
    if (url) return url;
  }
  return "";
}

function inferMediaTypeFromUrl(url: string): VideoMediaType {
  const lower = url.toLowerCase();
  if (
    lower.includes(".jpg") ||
    lower.includes(".jpeg") ||
    lower.includes(".png") ||
    lower.includes(".webp") ||
    lower.includes("douyinpic") ||
    lower.includes("byteimg")
  ) {
    return "image";
  }
  return "video";
}
