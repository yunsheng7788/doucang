// v1.4.0 本地偏好：播放设置 + 启动自动检查更新。
// 全部 localStorage 持久化（播放器/启动流程直接读），不依赖后端配置接口；
// 音量与自动连播沿用播放器既有 key，避免老用户设置丢失。
import { readBoolean, readString, writeBoolean, writeString } from "@/lib/storage";
import type { VideoQualityOption } from "@/lib/video-media";

export type DefaultQuality = "auto" | "highest" | "1080p" | "720p" | "480p" | "lowest";

export const DEFAULT_QUALITY_OPTIONS: Array<{ value: DefaultQuality; label: string }> = [
  { value: "auto", label: "自动（当前线路）" },
  { value: "highest", label: "最高清晰度" },
  { value: "1080p", label: "1080p 优先" },
  { value: "720p", label: "720p 优先" },
  { value: "480p", label: "480p 优先" },
  { value: "lowest", label: "最低（省流量）" },
];

const KEYS = {
  defaultQuality: "doucang.playback.defaultQuality.v1",
  autoPlay: "doucang.playback.autoPlay.v1",
  // 沿用播放器既有 key（player_auto_play_next_video）
  autoPlayNext: "player_auto_play_next_video",
  rememberVolume: "doucang.playback.rememberVolume.v1",
  defaultVolume: "doucang.playback.defaultVolume.v1",
  // 沿用播放器既有 key（player_volume / player_muted）
  volume: "player_volume",
  muted: "player_muted",
  autoCheckUpdate: "doucang.update.autoCheck.v1",
} as const;

export interface PlaybackSettings {
  defaultQuality: DefaultQuality;
  /** 打开播放器时自动播放 */
  autoPlay: boolean;
  /** 当前作品播完自动播下一个 */
  autoPlayNext: boolean;
  /** 记住上次音量/静音；关掉则每次打开用 defaultVolume */
  rememberVolume: boolean;
  defaultVolume: number;
}

function clampVolume(value: number): number {
  if (!Number.isFinite(value)) return 100;
  return Math.max(0, Math.min(100, Math.round(value)));
}

function readDefaultQuality(): DefaultQuality {
  const raw = readString(KEYS.defaultQuality, "auto");
  return DEFAULT_QUALITY_OPTIONS.some((item) => item.value === raw)
    ? (raw as DefaultQuality)
    : "auto";
}

export function getPlaybackSettings(): PlaybackSettings {
  return {
    defaultQuality: readDefaultQuality(),
    autoPlay: readBoolean(KEYS.autoPlay, true),
    autoPlayNext: readBoolean(KEYS.autoPlayNext, false),
    rememberVolume: readBoolean(KEYS.rememberVolume, true),
    defaultVolume: clampVolume(Number(readString(KEYS.defaultVolume, "100")) || 100),
  };
}

export function savePlaybackSettings(patch: Partial<PlaybackSettings>): PlaybackSettings {
  if (patch.defaultQuality !== undefined) writeString(KEYS.defaultQuality, patch.defaultQuality);
  if (patch.autoPlay !== undefined) writeBoolean(KEYS.autoPlay, patch.autoPlay);
  if (patch.autoPlayNext !== undefined) writeBoolean(KEYS.autoPlayNext, patch.autoPlayNext);
  if (patch.rememberVolume !== undefined) writeBoolean(KEYS.rememberVolume, patch.rememberVolume);
  if (patch.defaultVolume !== undefined) {
    writeString(KEYS.defaultVolume, String(clampVolume(patch.defaultVolume)));
  }
  return getPlaybackSettings();
}

/** 打开播放器时的初始音量/静音：记住音量则用上次值，否则用默认音量且不静音。 */
export function readInitialVolume(): { volume: number; muted: boolean } {
  const settings = getPlaybackSettings();
  if (!settings.rememberVolume) return { volume: settings.defaultVolume, muted: false };
  const raw = readString(KEYS.volume, "");
  const volume = raw.trim() === "" ? settings.defaultVolume : clampVolume(Number(raw));
  return { volume, muted: readBoolean(KEYS.muted, false) };
}

/** 音量变化时持久化（仅在开启「记住音量」时写入）。 */
export function persistVolume(volume: number, muted: boolean): void {
  if (!getPlaybackSettings().rememberVolume) return;
  writeString(KEYS.volume, String(clampVolume(volume)));
  writeBoolean(KEYS.muted, muted);
}

const QUALITY_TARGET_HEIGHT: Record<Exclude<DefaultQuality, "auto" | "highest" | "lowest">, number> = {
  "1080p": 1080,
  "720p": 720,
  "480p": 480,
};

/**
 * 按默认清晰度偏好从候选里挑一档，返回 option.key（"auto" 表示不干预）。
 * 目标档不存在时取不超过目标的最高档，没有则取最低档，绝不超档乱跳。
 */
export function pickDefaultQualityKey(
  options: VideoQualityOption[],
  preference: DefaultQuality
): string {
  if (preference === "auto" || options.length === 0) return "auto";
  const real = options.filter((option) => !option.isAuto);
  if (real.length === 0) return "auto";
  // 默认档避开 H265：WebView2 对 H265 支持依赖系统解码器，
  // 选中常黑屏有声。有 H264 时只在 H264 里挑；用户在画质
  // 菜单手动选 H265 不受影响。
  const h264 = real.filter((option) => option.codec !== "H.265");
  const pool = h264.length > 0 ? h264 : real;
  const byHeightDesc = [...pool].sort(
    (a, b) => (b.height || 0) - (a.height || 0) || b.bitRate - a.bitRate
  );
  if (preference === "highest") return byHeightDesc[0].key;
  if (preference === "lowest") return byHeightDesc[byHeightDesc.length - 1].key;
  const target = QUALITY_TARGET_HEIGHT[preference];
  const within = byHeightDesc.find((option) => (option.height || 0) > 0 && option.height <= target);
  if (within) return within.key;
  // 所有档都高于目标（或高度未知）：取最低档
  return byHeightDesc[byHeightDesc.length - 1].key;
}

// ── 启动自动检查更新 ──
export function getAutoCheckUpdate(): boolean {
  return readBoolean(KEYS.autoCheckUpdate, true);
}

export function setAutoCheckUpdate(enabled: boolean): void {
  writeBoolean(KEYS.autoCheckUpdate, enabled);
}
