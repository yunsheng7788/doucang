import {
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent as ReactMouseEvent,
  type MutableRefObject,
} from "react";
import { AnimatePresence, motion } from "framer-motion";
import { prewarmVideoForPlayback } from "@/lib/media-prewarm";
import { readBoolean, readString, writeBoolean, writeString } from "@/lib/storage";
import {
  getVideoDetail,
  mediaProxyUrl,
  setVideoCollected,
  setVideoLiked,
  type VideoInfo,
} from "@/lib/tauri";
import { usePlayerComments } from "./use-player-comments";
import { usePlayerShare } from "./use-player-share";
import { usePlayerBgm } from "./use-player-bgm";
import { usePlayerActionControls } from "./use-player-action-controls";
import { usePlayerSurfaceEvents } from "./use-player-surface-events";
import { usePlayerProgressLoop } from "./use-player-progress-loop";
import {
  collectVideoMedia,
  collectVideoQualityOptions,
  getMediaKind,
  getMediaProxyType,
  getNoteText,
  getNoteTitle,
  getVideoBgmCandidates,
  getVideoBgmUrl,
  isVideoLikeMedia,
  shouldUseSeparateBgmForVideo,
  type VideoMediaItem,
} from "@/lib/video-media";
import {
  getPlaybackSettings,
  persistVolume,
  pickDefaultQualityKey,
  readInitialVolume,
} from "@/lib/preferences";
import { PlayerDescription } from "./player-description";
import { PlayerPlaybackBar } from "./player-playback-bar";
import { AuthorInfo } from "./player-info";
import { PlayerActionButtons } from "./player-actions";
import { TopCloseOverlay } from "./player-overlays";
import { PlayerMediaStage } from "./player-media-stage";
import {
  IMAGE_DURATION_SECONDS,
  LOAD_MORE_THRESHOLD,
  MAX_PRELOADED_MEDIA_NODES,
  PLAYER_MEDIA_ADVANCE_PRELOAD_TIMEOUT_MS,
  PLAYER_NEXT_VIDEO_PRELOAD_AHEAD_SECONDS,
  PLAYER_VIDEO_INITIAL_STATUS_DELAY_MS,
  PLAYER_VIDEO_LOAD_TIMEOUT_MS,
  PLAYER_VIDEO_MAX_AUTO_RETRIES,
  PLAYER_VIDEO_REBUFFER_STATUS_DELAY_MS,
  PLAYBACK_RATES,
  SESSION_CACHE_BUSTER,
  applyPlaybackRateToNode,
  finiteMediaTime,
  getDocumentVideoNode,
  isKeyboardInputTarget,
  mediaMotionVariants,
  playerMediaProxyUrl,
  releaseMediaElement,
  releaseScopedMediaElements,
  resolveMediaDirection,
  type PlayerPanel,
} from "./player-utils";
import { pauseAllMediaElements } from "@/lib/media-arbiter";

const AUTO_PLAY_NEXT_VIDEO_STORAGE_KEY = "player_auto_play_next_video";
const PLAYER_PLAYBACK_RATE_STORAGE_KEY = "player_playback_rate";
const IMAGE_PROGRESS_INTERVAL_MS = 50;

function normalizeStoredPlaybackRate(value: number): number {
  if (!Number.isFinite(value)) return 1;
  return PLAYBACK_RATES.find((rate) => Math.abs(rate - value) < 0.001) ?? 1;
}

function readStoredPlayerPlaybackRate(): number {
  return normalizeStoredPlaybackRate(Number(readString(PLAYER_PLAYBACK_RATE_STORAGE_KEY, "")));
}

function buildAudioDownloadVideo(video: VideoInfo, audioUrl: string): VideoInfo {
  const title = video.music?.title || video.desc || video.aweme_id;
  return {
    ...video,
    desc: title ? `${title} 音频` : "背景音乐",
    media_type: "audio",
    raw_media_type: "audio",
    media_urls: [{ type: "audio", url: audioUrl }],
    video: {
      ...video.video,
      audio_addr: audioUrl,
      play_addr: "",
      play_addr_h264: null,
      play_addr_lowbr: null,
      download_addr: null,
    },
  };
}

export interface FullscreenPlayerProps {
  videos: VideoInfo[];
  initialIndex?: number;
  initialMediaIndex?: number;
  open: boolean;
  onClose: () => void;
  onDownload?: (video: VideoInfo) => void | Promise<void>;
  onLoadMore?: () => void;
  onShowDetail?: (video: VideoInfo) => void;
  onAuthor?: (video: VideoInfo) => void;
  onVideoUpdate?: (video: VideoInfo) => void;
  openComments?: boolean;
  initialComment?: {
    cid: string;
    root_cid?: string;
    is_sub?: boolean;
    text: string;
    digg_count: number;
    create_time: number;
    user: { uid: string; nickname: string; sec_uid: string; avatar: string };
    reply_to_user?: { uid: string; nickname: string; sec_uid: string; avatar: string } | null;
    reply_to_text?: string;
  } | null;
}

export function FullscreenPlayer({
  videos,
  initialIndex = 0,
  initialMediaIndex = 0,
  open,
  onClose,
  onDownload,
  onLoadMore,
  onShowDetail,
  onAuthor,
  onVideoUpdate,
  openComments = false,
  initialComment = null,
}: FullscreenPlayerProps) {
  const [currentIndex, setCurrentIndex] = useState(initialIndex);
  const [mediaTransition, setMediaTransition] = useState({ index: 0, direction: 0 });
  const [playing, setPlaying] = useState(false);
  const [liked, setLiked] = useState(false);
  const [favorited, setFavorited] = useState(false);
  const [relationHydrating, setRelationHydrating] = useState(false);
  const [relationSubmitting, setRelationSubmitting] = useState<"like" | "collect" | null>(null);
  const [volume, setVolume] = useState(() => readInitialVolume().volume);
  const [muted, setMuted] = useState(() => readInitialVolume().muted);
  const [playbackRate, setPlaybackRate] = useState(readStoredPlayerPlaybackRate);
  const [selectedQualityKey, setSelectedQualityKey] = useState("auto");
  const [fallbackUrl, setFallbackUrl] = useState("");
  const [mediaErrorDetail, setMediaErrorDetail] = useState("");
  const triedUrlsRef = useRef<Set<string>>(new Set());
  const [openPanel, setOpenPanel] = useState<PlayerPanel | null>(null);
  const [currentTime, setCurrentTime] = useState(0);
  const [duration, setDuration] = useState(0);
  const [loadState, setLoadState] = useState<"loading" | "ready" | "error">("loading");
  const [showLoadStatus, setShowLoadStatus] = useState(false);
  const [reloadKey, setReloadKey] = useState(0);
  const [downloadSubmitting, setDownloadSubmitting] = useState(false);
  const [bgmDownloadSubmitting, setBgmDownloadSubmitting] = useState(false);
  const [autoPlayNextVideo, setAutoPlayNextVideo] = useState(
    () => getPlaybackSettings().autoPlayNext
  );

  const [videoOverrides, setVideoOverrides] = useState<Record<string, VideoInfo>>({});
  const [navigationNotice, setNavigationNotice] = useState("");
  const playerRootRef = useRef<HTMLDivElement>(null);
  const videoRef = useRef<HTMLVideoElement>(null);
  const surfaceHitRef = useRef<HTMLDivElement>(null);
  const bgmRef = useRef<HTMLAudioElement>(null);
  const loadMoreRequestedForLength = useRef(0);
  const imageAdvanceQueued = useRef(false);
  const desiredPlayingRef = useRef(getPlaybackSettings().autoPlay);
  // 用户手动选过清晰度的作品标识，默认清晰度不再覆盖
  const manualQualityRef = useRef("");
  const playingRef = useRef(false);
  const playbackRateRef = useRef(playbackRate);
  const mediaSwitchingRef = useRef(false);
  const mediaAdvanceSeqRef = useRef(0);
  const qualitySwitchingRef = useRef(false);
  const mediaSwitchReleaseRef = useRef<ReturnType<typeof window.setTimeout> | null>(null);
  const qualitySwitchReleaseRef = useRef<ReturnType<typeof window.setTimeout> | null>(null);
  const panelCloseTimerRef = useRef<ReturnType<typeof window.setTimeout> | null>(null);

  const loadStatusTimerRef = useRef<ReturnType<typeof window.setTimeout> | null>(null);
  const loadTimeoutTimerRef = useRef<ReturnType<typeof window.setTimeout> | null>(null);
  const bufferingTimerRef = useRef<ReturnType<typeof window.setTimeout> | null>(null);
  const navigationNoticeTimerRef = useRef<ReturnType<typeof window.setTimeout> | null>(null);
  const autoRetryCountRef = useRef(0);
  const refreshingDetailRef = useRef(false);
  const relationRefreshSeqRef = useRef(0);
  const relationRefreshedIdsRef = useRef(new Set<string>());
  const refreshedDetailIdsRef = useRef(new Set<string>());
  const pendingQualitySeekRef = useRef<number | null>(null);
  const preloadedMediaRef = useRef(new Map<string, boolean>());
  const preloadedReadyRef = useRef(new Set<string>());
  const preloadedNodesRef = useRef<Array<HTMLImageElement | HTMLVideoElement>>([]);
  const wasOpenRef = useRef(open);

  const safeInitialIndexForOpen = Math.min(Math.max(initialIndex, 0), Math.max(videos.length - 1, 0));
  const isOpeningRender = open && !wasOpenRef.current;
  const activeCurrentIndex = isOpeningRender ? safeInitialIndexForOpen : currentIndex;
  const rawCurrentVideo = videos[activeCurrentIndex] || null;
  const currentVideo = rawCurrentVideo?.aweme_id
    ? videoOverrides[rawCurrentVideo.aweme_id] || rawCurrentVideo
    : rawCurrentVideo;
  const mediaItems = useMemo(
    () => (currentVideo ? collectVideoMedia(currentVideo) : []),
    [currentVideo]
  );
  const safeInitialMediaIndexForOpen = Math.min(
    Math.max(initialMediaIndex, 0),
    Math.max(mediaItems.length - 1, 0)
  );
  const mediaIndex = mediaTransition.index;
  const mediaTransitionDirection = mediaTransition.direction;
  const activeMediaIndex = isOpeningRender ? safeInitialMediaIndexForOpen : mediaIndex;
  const currentMedia = mediaItems[activeMediaIndex] || mediaItems[0] || null;
  const isLocalMedia = !currentVideo?.aweme_id || /^(?:blob|data):/i.test(currentMedia?.url || "");
  const showWorkActions = !isLocalMedia;
  const qualityOptions = useMemo(
    () => currentMedia?.type === "video" ? collectVideoQualityOptions(currentVideo, currentMedia.url) : [],
    [currentMedia?.type, currentMedia?.url, currentVideo]
  );
  const selectedQualityOption = qualityOptions.find((option) => option.key === selectedQualityKey);
  const activeQualityOption =
    selectedQualityKey === "auto" || selectedQualityOption?.isAuto
      ? null
      : selectedQualityOption || null;
  const displayQualityOption = selectedQualityOption || qualityOptions[0] || null;
  const currentPlaybackUrl =
    currentMedia && currentMedia.type === "video" && activeQualityOption
      ? activeQualityOption.url
      : fallbackUrl || currentMedia?.url || "";
  const currentMediaSrc = currentMedia
    ? playerMediaProxyUrl(currentPlaybackUrl, getMediaProxyType(currentMedia), reloadKey)
    : "";
  const mediaKey = currentMedia
    ? `${currentVideo?.aweme_id || "video"}-${activeMediaIndex}-${currentMedia.type}-${currentMedia.url}-${reloadKey}`
    : "empty";
  const progressPct = duration > 0 ? Math.min(100, Math.max(0, (currentTime / duration) * 100)) : 0;
  const hasMultipleMedia = mediaItems.length > 1;
  const initialVideoKey = videos[initialIndex]?.aweme_id || "";
  const authorAvatar =
    currentVideo?.author?.avatar_thumb || currentVideo?.author?.avatar_medium || "";
  const authorName =
    currentVideo?.author?.nickname || currentVideo?.author?.unique_id || "用户";
  const canOpenAuthor = Boolean(onAuthor && currentVideo?.author?.sec_uid);
  const likeBaseCount = currentVideo?.statistics?.digg_count || 0;
  const favoriteBaseCount = currentVideo?.statistics?.collect_count || 0;
  const likeCount = Math.max(
    0,
    likeBaseCount + (liked && !currentVideo?.is_liked ? 1 : !liked && currentVideo?.is_liked ? -1 : 0)
  );
  const favoriteCount =
    Math.max(
      0,
      favoriteBaseCount +
        (favorited && !currentVideo?.is_collected ? 1 : !favorited && currentVideo?.is_collected ? -1 : 0)
    );
  const workMusicUrl = getVideoBgmUrl(currentVideo);
  const mediaMusicUrl = getVideoBgmUrl(currentVideo, currentMedia);
  const musicUrl = hasMultipleMedia ? workMusicUrl || mediaMusicUrl : mediaMusicUrl;
  const bgmProxyUrl = musicUrl ? mediaProxyUrl(musicUrl, "audio") : "";
  // 候选数组必须 memo：每渲染新建数组会让 usePlayerBgm 的
  // ensure/play/判定 effect 每渲染重跑（进度条每帧渲染），
  // 与 audio 元素释放叠加把候选逐个烧掉、BGM 恒无声。
  const bgmProxyCandidates = useMemo(
    () => getVideoBgmCandidates(currentVideo).map(
      (u) => mediaProxyUrl(u, "audio")),
    [currentVideo]
  );
  const effectiveVolume = muted ? 0 : volume;
  // 独立 BGM 只用于图片/实况（无原声）与 DASH 纯视频流；
  // 普通视频自带原声，再叠 BGM 就是双重声音（hasMultipleMedia 不能作为触发条件）。
  const shouldUseBgmForCurrentMedia = Boolean(
    currentMedia &&
      musicUrl &&
      shouldUseSeparateBgmForVideo(currentMedia, currentVideo)
  );
  const mediaKind = getMediaKind(currentVideo);
  const noteText = mediaKind === "note" ? getNoteText(currentVideo) : "";
  const noteTitle = mediaKind === "note" ? getNoteTitle(currentVideo) : "";
  const shouldAutoPlayCurrentMedia =
    open && (desiredPlayingRef.current || (isOpeningRender && getPlaybackSettings().autoPlay));
  const showQualityControl = currentMedia?.type === "video";

  useEffect(() => {
    persistVolume(volume, muted);
  }, [volume, muted]);

  useEffect(() => {
    writeString(PLAYER_PLAYBACK_RATE_STORAGE_KEY, String(normalizeStoredPlaybackRate(playbackRate)));
  }, [playbackRate]);

  useEffect(() => {
    setLiked(Boolean(currentVideo?.is_liked));
    setFavorited(Boolean(currentVideo?.is_collected));
    setRelationSubmitting(null);
  }, [currentVideo?.aweme_id, currentVideo?.is_liked, currentVideo?.is_collected]);

  const {
    stopVideoProgressLoop,
    syncVideoProgress,
    startVideoProgressLoop,
    progressSampleRef,
  } = usePlayerProgressLoop({
    videoRef,
    setCurrentTime,
    setDuration,
  });

  useEffect(() => {
    playingRef.current = playing;
  }, [playing]);

  const clearLoadTimers = useCallback(() => {
    if (loadStatusTimerRef.current) {
      window.clearTimeout(loadStatusTimerRef.current);
      loadStatusTimerRef.current = null;
    }
    if (loadTimeoutTimerRef.current) {
      window.clearTimeout(loadTimeoutTimerRef.current);
      loadTimeoutTimerRef.current = null;
    }
    if (bufferingTimerRef.current) {
      window.clearTimeout(bufferingTimerRef.current);
      bufferingTimerRef.current = null;
    }
  }, []);

  const setVideoElementRef = useCallback((node: HTMLVideoElement | null) => {
    // 退出动画/切换媒体时旧 video 卸载必须立即释放，
    // 否则旧元素脱离 DOM 后仍继续出声（双声/关闭残留）。
    if (!node) {
      // 新元素已挂载时旧元素的 null 回调不能误杀新元素
      if (videoRef.current && !videoRef.current.isConnected) {
        releaseMediaElement(videoRef.current);
        videoRef.current = null;
      }
      return;
    }
    if (videoRef.current && videoRef.current !== node) {
      releaseMediaElement(videoRef.current);
    }
    videoRef.current = node;
  }, []);

  // audio 的 ref 回调必须稳定：内联箭头每渲染换身份，React 19
  // 会先以 null 调用旧 ref 再 attach 新 ref，旧回调里的释放
  // 逻辑于是每渲染把 BGM 的 src 剥掉一次——地址全被判播不了、
  // 刷新也救不回来（BGM 无声根因）。稳定后 null 只在卸载时来。
  const setBgmElementRef = useCallback((node: HTMLAudioElement | null) => {
    if (!node) {
      releaseMediaElement(bgmRef.current);
      (bgmRef as MutableRefObject<HTMLAudioElement | null>).current = null;
      return;
    }
    (bgmRef as MutableRefObject<HTMLAudioElement | null>).current = node;
  }, []);

  const goToVideo = useCallback((index: number) => {
    if (index < 0 || index >= videos.length) return;
    mediaAdvanceSeqRef.current += 1;
    desiredPlayingRef.current = true;
    mediaSwitchingRef.current = false;
    clearLoadTimers();
    stopVideoProgressLoop();
    releaseMediaElement(videoRef.current);
    // 滚轮切作品同步停旧 BGM，不等新作品判定 effect，
    // 否则旧配乐会串到新画面上（新作品无 BGM 时尤其明显）
    releaseMediaElement(bgmRef.current);
    setCurrentIndex(index);
    setMediaTransition({ index: 0, direction: 0 });
    setCurrentTime(0);
    setDuration(0);
    progressSampleRef.current = 0;
    setPlaying(false);
    setReloadKey((value) => value + 1);
  }, [clearLoadTimers, stopVideoProgressLoop, videos.length]);

  const showNavigationNotice = useCallback((message: string) => {
    setNavigationNotice(message);
    if (navigationNoticeTimerRef.current) {
      window.clearTimeout(navigationNoticeTimerRef.current);
    }
    navigationNoticeTimerRef.current = window.setTimeout(() => {
      setNavigationNotice("");
      navigationNoticeTimerRef.current = null;
    }, 1400);
  }, []);

  const patchCurrentVideoRelation = useCallback((awemeId: string, patch: Partial<VideoInfo>) => {
    setVideoOverrides((current) => {
      const base = current[awemeId] || videos.find((video) => video.aweme_id === awemeId);
      if (!base) return current;
      const nextVideo = {
        ...base,
        ...patch,
        statistics: patch.statistics
          ? {
              ...base.statistics,
              ...patch.statistics,
            }
          : base.statistics,
      };
      onVideoUpdate?.(nextVideo);
      return {
        ...current,
        [awemeId]: nextVideo,
      };
    });
  }, [onVideoUpdate, videos]);

  const refreshCurrentRelationState = useCallback(async (awemeId: string) => {
    if (!awemeId) return;
    const requestSeq = relationRefreshSeqRef.current + 1;
    relationRefreshSeqRef.current = requestSeq;
    setRelationHydrating(true);

    try {
      const result = await getVideoDetail(awemeId);
      if (relationRefreshSeqRef.current !== requestSeq || !result.success || !result.video) {
        return;
      }

      const detail = result.video;
      const nextLiked = Boolean(detail.is_liked);
      const nextCollected = Boolean(detail.is_collected);
      setLiked(nextLiked);
      setFavorited(nextCollected);
      patchCurrentVideoRelation(awemeId, {
        is_liked: nextLiked,
        is_collected: nextCollected,
        statistics: detail.statistics,
      });
    } catch {
      // Keep the list-provided relation state if the detail refresh is blocked.
    } finally {
      if (relationRefreshSeqRef.current === requestSeq) {
        setRelationHydrating(false);
      }
    }
  }, [patchCurrentVideoRelation]);

  useEffect(() => {
    if (!open || loadState !== "ready" || !currentVideo?.aweme_id) return;
    if (relationRefreshedIdsRef.current.has(currentVideo.aweme_id)) return;
    relationRefreshedIdsRef.current.add(currentVideo.aweme_id);
    const timer = window.setTimeout(() => {
      void refreshCurrentRelationState(currentVideo.aweme_id);
    }, 800);
    return () => window.clearTimeout(timer);
  }, [currentVideo?.aweme_id, loadState, open, refreshCurrentRelationState]);

  const toggleLike = useCallback(async () => {
    const awemeId = currentVideo?.aweme_id;
    if (!awemeId || relationSubmitting) return false;

    const previousLiked = liked;
    const nextLiked = !previousLiked;
    const nextCount = Math.max(0, likeBaseCount + (nextLiked ? 1 : -1));
    relationRefreshSeqRef.current += 1;
    setRelationSubmitting("like");
    setLiked(nextLiked);
    patchCurrentVideoRelation(awemeId, {
      is_liked: nextLiked,
      statistics: { ...currentVideo.statistics, digg_count: nextCount },
    });

    try {
      const result = await setVideoLiked(awemeId, nextLiked);
      if (!result.success) throw new Error(result.message || "点赞失败");
      const actualLiked = result.is_liked ?? nextLiked;
      const actualCount = Math.max(0, likeBaseCount + (actualLiked && !previousLiked ? 1 : !actualLiked && previousLiked ? -1 : 0));
      setLiked(actualLiked);
      patchCurrentVideoRelation(awemeId, {
        is_liked: actualLiked,
        statistics: { ...currentVideo.statistics, digg_count: actualCount },
      });
      if (actualLiked !== nextLiked) {
        throw new Error(result.message || "点赞状态未生效");
      }
      showNavigationNotice(actualLiked ? "已点赞" : "已取消点赞");
      return true;
    } catch (error) {
      setLiked(previousLiked);
      patchCurrentVideoRelation(awemeId, {
        is_liked: previousLiked,
        statistics: currentVideo.statistics,
      });
      showNavigationNotice(error instanceof Error ? error.message : "点赞失败");
      return false;
    } finally {
      setRelationSubmitting(null);
    }
  }, [currentVideo, likeBaseCount, liked, patchCurrentVideoRelation, relationSubmitting, showNavigationNotice]);

  const toggleCollect = useCallback(async () => {
    const awemeId = currentVideo?.aweme_id;
    if (!awemeId || relationSubmitting) return false;

    const previousCollected = favorited;
    const nextCollected = !previousCollected;
    const nextCount = Math.max(0, favoriteBaseCount + (nextCollected ? 1 : -1));
    relationRefreshSeqRef.current += 1;
    setRelationSubmitting("collect");
    setFavorited(nextCollected);
    patchCurrentVideoRelation(awemeId, {
      is_collected: nextCollected,
      statistics: { ...currentVideo.statistics, collect_count: nextCount },
    });

    try {
      const result = await setVideoCollected(awemeId, nextCollected);
      if (!result.success) throw new Error(result.message || "收藏失败");
      showNavigationNotice(nextCollected ? "已收藏" : "已取消收藏");
      return true;
    } catch (error) {
      setFavorited(previousCollected);
      patchCurrentVideoRelation(awemeId, {
        is_collected: previousCollected,
        statistics: currentVideo.statistics,
      });
      showNavigationNotice(error instanceof Error ? error.message : "收藏失败");
      return false;
    } finally {
      setRelationSubmitting(null);
    }
  }, [currentVideo, favoriteBaseCount, favorited, patchCurrentVideoRelation, relationSubmitting, showNavigationNotice]);

  const playNextVideo = useCallback(() => {
    if (currentIndex < videos.length - 1) {
      goToVideo(currentIndex + 1);
      return;
    }
    if (onLoadMore) {
      showNavigationNotice("正在加载更多视频...");
      onLoadMore();
      return;
    }
    showNavigationNotice("已经是最后一个视频");
  }, [currentIndex, goToVideo, onLoadMore, showNavigationNotice, videos.length]);

  const playPrevVideo = useCallback(() => {
    if (currentIndex > 0) {
      goToVideo(currentIndex - 1);
      return;
    }
    showNavigationNotice("已经是第一个视频");
  }, [currentIndex, goToVideo, showNavigationNotice]);

  const rememberPreloadedNode = useCallback((node: HTMLImageElement | HTMLVideoElement) => {
    preloadedNodesRef.current.push(node);
    while (preloadedNodesRef.current.length > MAX_PRELOADED_MEDIA_NODES) {
      const removed = preloadedNodesRef.current.shift();
      if (removed instanceof HTMLVideoElement) {
        releaseMediaElement(removed);
      } else if (removed) {
        removed.removeAttribute("src");
      }
    }
  }, []);

  const resolvePreloadTarget = useCallback((media: VideoMediaItem | null | undefined) => {
    if (!media) return null;
    const mediaType = getMediaProxyType(media);
    const proxiedUrl = playerMediaProxyUrl(media.url, mediaType, reloadKey);
    if (!proxiedUrl) return null;
    return {
      key: `${media.type}::${proxiedUrl}`,
      url: proxiedUrl,
    };
  }, [reloadKey]);

  const waitForMediaReady = useCallback((media: VideoMediaItem | null | undefined) => {
    const target = resolvePreloadTarget(media);
    if (!target || !media) return Promise.resolve();
    if (preloadedReadyRef.current.has(target.key)) return Promise.resolve();

    return new Promise<void>((resolve) => {
      let settled = false;
      let timer: ReturnType<typeof window.setTimeout>;

      if (media.type === "image") {
        const image = new Image();
        image.decoding = "async";
        image.loading = "eager";

        const finish = () => {
          if (settled) return;
          settled = true;
          window.clearTimeout(timer);
          image.onload = null;
          image.onerror = null;
          if (image.naturalWidth > 0) {
            preloadedReadyRef.current.add(target.key);
          }
          rememberPreloadedNode(image);
          resolve();
        };

        image.onload = () => {
          if (typeof image.decode === "function") {
            void image.decode().catch(() => undefined).finally(finish);
            return;
          }
          finish();
        };
        image.onerror = finish;
        timer = window.setTimeout(finish, PLAYER_MEDIA_ADVANCE_PRELOAD_TIMEOUT_MS);
        image.src = target.url;
        if (image.complete && image.naturalWidth > 0) finish();
        return;
      }

      const video = document.createElement("video");
      video.preload = "auto";
      video.muted = true;
      video.playsInline = true;

      const finish = () => {
        if (settled) return;
        settled = true;
        window.clearTimeout(timer);
        video.removeEventListener("loadeddata", finish);
        video.removeEventListener("canplay", finish);
        video.removeEventListener("error", finish);
        if (video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
          preloadedReadyRef.current.add(target.key);
        }
        rememberPreloadedNode(video);
        resolve();
      };

      video.addEventListener("loadeddata", finish);
      video.addEventListener("canplay", finish);
      video.addEventListener("error", finish);
      timer = window.setTimeout(finish, PLAYER_MEDIA_ADVANCE_PRELOAD_TIMEOUT_MS);
      video.src = target.url;
      video.load();
      if (video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) finish();
    });
  }, [rememberPreloadedNode, resolvePreloadTarget]);

  const releaseMediaSwitchSoon = useCallback(() => {
    if (mediaSwitchReleaseRef.current) {
      window.clearTimeout(mediaSwitchReleaseRef.current);
    }
    mediaSwitchReleaseRef.current = window.setTimeout(() => {
      mediaSwitchingRef.current = false;
      mediaSwitchReleaseRef.current = null;
    }, 650);
  }, []);

  const switchToMedia = useCallback((index: number, explicitDirection?: number) => {
    if (mediaItems.length === 0) return;
    mediaAdvanceSeqRef.current += 1;
    const safeIndex = ((index % mediaItems.length) + mediaItems.length) % mediaItems.length;
    const direction = explicitDirection ?? resolveMediaDirection(mediaIndex, index, mediaItems.length);
    const shouldKeepPlaying = desiredPlayingRef.current || playing;
    desiredPlayingRef.current = shouldKeepPlaying;
    mediaSwitchingRef.current = true;
    if (mediaSwitchReleaseRef.current) {
      window.clearTimeout(mediaSwitchReleaseRef.current);
    }
    setMediaTransition({ index: safeIndex, direction });
    setCurrentTime(0);
    setDuration(0);
    progressSampleRef.current = 0;
    setPlaying(shouldKeepPlaying);
  }, [mediaIndex, mediaItems.length, playing]);

  const playNextMedia = useCallback(() => {
    if (mediaItems.length > 1) {
      switchToMedia(mediaIndex + 1, 1);
      return;
    }
    playNextVideo();
  }, [mediaIndex, mediaItems.length, playNextVideo, switchToMedia]);

  const playPrevMedia = useCallback(() => {
    if (mediaItems.length > 1) {
      switchToMedia(mediaIndex - 1, -1);
      return;
    }
    playPrevVideo();
  }, [mediaIndex, mediaItems.length, playPrevVideo, switchToMedia]);

  const advanceMediaSequence = useCallback(() => {
    if (mediaItems.length === 0) return;
    desiredPlayingRef.current = true;
    if (mediaItems.length > 1) {
      const hasNextMedia = mediaIndex < mediaItems.length - 1;
      if (!hasNextMedia && autoPlayNextVideo && videos.length > 1) {
        playNextVideo();
        return;
      }
      const nextIndex = hasNextMedia ? mediaIndex + 1 : 0;
      const nextMedia = mediaItems[nextIndex];
      const nextTarget = resolvePreloadTarget(nextMedia);
      if (nextTarget && preloadedReadyRef.current.has(nextTarget.key)) {
        switchToMedia(nextIndex, 1);
        return;
      }
      const requestSeq = ++mediaAdvanceSeqRef.current;
      mediaSwitchingRef.current = true;
      setPlaying(true);
      void waitForMediaReady(nextMedia).then(() => {
        if (requestSeq !== mediaAdvanceSeqRef.current) return;
        switchToMedia(nextIndex, 1);
      });
      return;
    }
    if (autoPlayNextVideo && videos.length > 1) {
      playNextVideo();
      return;
    }
    imageAdvanceQueued.current = false;
    setCurrentTime(0);
    setDuration(IMAGE_DURATION_SECONDS);
    setPlaying(true);
    setReloadKey((value) => value + 1);
  }, [autoPlayNextVideo, mediaIndex, mediaItems, playNextVideo, resolvePreloadTarget, switchToMedia, videos.length, waitForMediaReady]);

  const toggleAutoPlayNextVideo = useCallback(() => {
    setAutoPlayNextVideo((current) => {
      const next = !current;
      writeBoolean(AUTO_PLAY_NEXT_VIDEO_STORAGE_KEY, next);
      return next;
    });
  }, []);

  const requestAdvanceMediaSequence = useCallback(() => {
    window.requestAnimationFrame(() => {
      advanceMediaSequence();
    });
  }, [advanceMediaSequence]);

  const togglePlay = useCallback(() => {
    if (!currentMedia) return;
    if (!isVideoLikeMedia(currentMedia)) {
      setPlaying((value) => {
        const nextPlaying = !value;
        if (!nextPlaying) {
          mediaAdvanceSeqRef.current += 1;
        }
        desiredPlayingRef.current = nextPlaying;
        return nextPlaying;
      });
      return;
    }

    const node = videoRef.current || getDocumentVideoNode(surfaceHitRef.current);
    if (!node) return;
    if (node.paused) {
      desiredPlayingRef.current = true;
      void node.play().then(() => {
        setPlaying(true);
        startVideoProgressLoop();
      }).catch(() => setPlaying(false));
    } else {
      mediaAdvanceSeqRef.current += 1;
      desiredPlayingRef.current = false;
      node.pause();
      setPlaying(false);
    }
  }, [currentMedia, startVideoProgressLoop]);

  const {
    handleSurfacePointerDown,
    handleSurfacePointerUp,
    handleSurfacePointerCancel,
    handleSurfaceMouseDown,
    handleSurfaceMouseUp,
    handleSurfaceTouchStart,
    handleSurfaceTouchEnd,
    handleSurfaceClick,
    handleWheel,
    handleTouchStart,
    handleTouchEnd,
  } = usePlayerSurfaceEvents({
    open,
    surfaceHitRef,
    playerRootRef,
    videoRef,
    playingRef,
    setPlaying,
    startVideoProgressLoop,
    togglePlay,
    desiredPlayingRef,
    mediaAdvanceSeqRef,
    playNextMedia,
    playPrevMedia,
    playNextVideo,
    playPrevVideo,
  });

  const {
    clearPanelCloseTimer,
    openToolPanel,
    schedulePanelClose,
    openPanelOnPointerEnter,
    closePanelOnPointerLeave,
    togglePanel,
    openPanelOnPointerDown,
    copyCurrentMediaUrl,
    handleDownloadCurrent,
    toggleMute,
    handleVolumeChange,
    syncPlaybackRate,
    handlePlaybackRateChange,
    handleQualityChange,
    restorePendingQualitySeek,
    resumeVideoIfDesired,
  } = usePlayerActionControls({
    openPanel,
    setOpenPanel,
    volume,
    setVolume,
    muted,
    setMuted,
    playbackRate,
    setPlaybackRate,
    currentPlaybackUrl,
    currentMedia,
    currentVideo,
    onDownload,
    downloadSubmitting,
    setDownloadSubmitting,
    reloadKey,
    currentTime,
    setCurrentTime,
    setPlaying,
    setLoadState,
    setShowLoadStatus,
    setDuration,
    effectiveVolume,
    shouldUseBgmForCurrentMedia,
    selectedQualityKey,
    setSelectedQualityKey: (value: React.SetStateAction<string>) => {
      manualQualityRef.current = `${currentVideo?.aweme_id || ""}::${currentMedia?.url || ""}`;
      setSelectedQualityKey(value);
    },
    qualityOptions,
    videoRef,
    bgmRef,
    playerRootRef,
    playbackRateRef,
    playingRef,
    desiredPlayingRef,
    mediaSwitchingRef,
    qualitySwitchingRef,
    qualitySwitchReleaseRef,
    pendingQualitySeekRef,
    panelCloseTimerRef,
    startVideoProgressLoop,
  });

  const handleDownloadBgm = useCallback(async (event: ReactMouseEvent) => {
    event.stopPropagation();
    clearPanelCloseTimer();
    setOpenPanel(null);
    if (!musicUrl || !currentVideo || !onDownload || bgmDownloadSubmitting) return;

    setBgmDownloadSubmitting(true);
    try {
      await Promise.resolve(onDownload(buildAudioDownloadVideo(currentVideo, musicUrl)));
    } catch {
      console.warn("BGM download failed");
    } finally {
      setBgmDownloadSubmitting(false);
    }
  }, [bgmDownloadSubmitting, clearPanelCloseTimer, currentVideo, musicUrl, onDownload, setOpenPanel]);

  const {
    bgmPlaying,
    bgmError,
    bgmDesiredPlayingRef,
    bgmManuallyPausedRef,
    playBgm,
    pauseBgm,
    releaseBgm,
    toggleBgm,
  } = usePlayerBgm({
    open,
    currentVideo,
    currentMedia,
    musicUrl,
    bgmProxyUrl,
    bgmProxyCandidates,
    shouldUseBgmForCurrentMedia,
    effectiveVolume,
    muted,
    volume,
    playbackRateRef,
    loadState,
    mediaSwitchingRef,
    desiredPlayingRef,
    playing,
    bgmRef,
  });

  const {
    shareFriends,
    shareFriendsLoading,
    shareFriendsError,
    shareSendingFriendKey,
    shareSentFriendKeys,
    handleShareFriendClick,
  } = usePlayerShare({
    currentVideo,
    openPanel,
    showNavigationNotice,
  });

  const {
    commentsOpen,
    comments,
    commentsLoading,
    commentsError,
    commentsHasMore,
    commentsTotal,
    commentReplies,
    expandedCommentReplyIds,
    commentDiggingIds,
    commentDraft,
    commentSubmitting,
    commentAiSuggesting,
    commentAiSuggestions,
    commentAiHint,
    commentReplyTarget,
    highlightCid,
    locatePrompt,
    registerCommentRef,
    registerReplyRef,
    setLocatePrompt,
    setCommentDraft,
    setCommentReplyTarget,
    loadCommentReplies,
    toggleCommentReplies,
    toggleCommentLike,
    submitComment,
    suggestCommentDraft,
    applyCommentAiSuggestion,
    handleCommentsScroll,
    openCommentsPanel,
    markCommentsPanelSticky,
    scheduleTransientCommentsClose,
    closeCommentsPanel,
    loadComments,
  } = usePlayerComments({
    open,
    openPanel,
    currentVideo,
    showNavigationNotice,
    clearPanelCloseTimer,
    setOpenPanel,
    onAutoLikeVideo: toggleLike,
    onAutoCollectVideo: toggleCollect,
    isVideoLiked: liked,
    isVideoCollected: favorited,
    openComments,
    initialComment,
  });





  const handleSeek = useCallback((nextTime: number) => {
    if (!duration) return;
    const safeTime = Math.max(0, Math.min(duration, nextTime));
    setCurrentTime(safeTime);
    progressSampleRef.current = performance.now();

    const node = videoRef.current || getDocumentVideoNode(playerRootRef.current);
    if (currentMedia && isVideoLikeMedia(currentMedia) && node) {
      try {
        if (typeof node.fastSeek === "function") {
          node.fastSeek(safeTime);
        } else {
          node.currentTime = safeTime;
        }
      } catch {
        try {
          node.currentTime = safeTime;
        } catch {
          return;
        }
      }

      window.requestAnimationFrame(() => {
        if (videoRef.current !== node) return;
        const actualTime = finiteMediaTime(node.currentTime);
        setCurrentTime(actualTime || safeTime);
      });
    }
  }, [currentMedia, duration]);

  const refreshCurrentVideoDetail = useCallback(async () => {
    const awemeId = currentVideo?.aweme_id;
    if (!awemeId || refreshingDetailRef.current || refreshedDetailIdsRef.current.has(awemeId)) {
      return false;
    }

    refreshingDetailRef.current = true;
    refreshedDetailIdsRef.current.add(awemeId);
    setLoadState("loading");
    setShowLoadStatus(true);

    try {
      const result = await getVideoDetail(awemeId);
      if (!result.success || !result.video) {
        return false;
      }

      setVideoOverrides((current) => ({
        ...current,
        [awemeId]: result.video as VideoInfo,
      }));
      setMediaTransition({ index: 0, direction: 0 });
      setCurrentTime(0);
      setDuration(0);
      setReloadKey((value) => value + 1);
      return true;
    } catch {
      return false;
    } finally {
      refreshingDetailRef.current = false;
    }
  }, [currentVideo?.aweme_id]);

  const retryCurrentMedia = useCallback((event?: ReactMouseEvent, auto = false) => {
    event?.stopPropagation();
    if (!auto && currentVideo?.aweme_id) {
      refreshedDetailIdsRef.current.delete(currentVideo.aweme_id);
      triedUrlsRef.current = new Set();
      setFallbackUrl("");
      setMediaErrorDetail("");
    }
    clearLoadTimers();
    autoRetryCountRef.current = auto ? autoRetryCountRef.current : 0;
    setLoadState("loading");
    setShowLoadStatus(true);
    setCurrentTime(0);
    setDuration(0);
    setReloadKey((value) => value + 1);
  }, [clearLoadTimers, currentVideo?.aweme_id]);

  const markMediaReady = useCallback(() => {
    clearLoadTimers();
    setLoadState("ready");
    setShowLoadStatus(false);
    mediaSwitchingRef.current = false;
  }, [clearLoadTimers]);

  const handleMediaFailure = useCallback(async (blackScreen = false) => {
    clearLoadTimers();
    stopVideoProgressLoop();
    mediaSwitchingRef.current = false;

    const mediaErrorCode = blackScreen ? 3 : (videoRef.current?.error?.code || 0);
    const errorNames: Record<number, string> = {
      1: "播放被中断", 2: "网络错误（代理/CDN 拉取失败）",
      3: "解码失败（编码不兼容，已自动降档）", 4: "地址不可用或格式不支持",
    };
    // 降级链：候选地址（H264 高→低、备用线路）逐个换，换完再刷新详情
    if (currentMedia?.type === "video" && currentVideo?.aweme_id) {
      triedUrlsRef.current.add(currentPlaybackUrl);
      // H264 档排最前：黑屏有声多为 H265 视频轨解不了，
      // 降级先换编码再换线路，别在 H265 候选里打转
      const candidates = Array.from(new Set([
        ...qualityOptions.filter((o) => !o.isAuto && o.codec === "H.264").map((o) => o.url),
        currentVideo.video?.play_addr_h264 || "",
        ...(currentVideo.video?.play_addr_candidates || []),
        ...qualityOptions.filter((o) => !o.isAuto).map((o) => o.url),
        currentVideo.video?.play_addr_lowbr || "",
      ].filter(Boolean)));
      const next = candidates.find((u) => !triedUrlsRef.current.has(u));
      if (next) {
        setMediaErrorDetail(`正在自动换备用地址重试（${errorNames[mediaErrorCode] || "加载失败"}）…`);
        setSelectedQualityKey("auto");
        setFallbackUrl(next);
        setLoadState("loading");
        setShowLoadStatus(true);
        setReloadKey((value) => value + 1);
        return;
      }
    }
    const canAutoRetry = !blackScreen &&
      (typeof navigator === "undefined" || navigator.onLine !== false) &&
      (mediaErrorCode === 0 || mediaErrorCode === 2 || mediaErrorCode === 4) &&
      autoRetryCountRef.current < PLAYER_VIDEO_MAX_AUTO_RETRIES;

    if (canAutoRetry) {
      autoRetryCountRef.current += 1;
      retryCurrentMedia(undefined, true);
      return;
    }
    const refreshed = await refreshCurrentVideoDetail();
    if (refreshed) return;
    setMediaErrorDetail(
      `已尝试全部备用地址仍失败：${errorNames[mediaErrorCode] || "未知错误"}` +
      (mediaErrorCode ? `（错误码 ${mediaErrorCode}）` : "") +
      "。可点重试刷新播放地址，或先下载后在「我的下载」里内置播放。");
    setLoadState("error");
    setPlaying(false);
    setShowLoadStatus(true);
  }, [clearLoadTimers, currentMedia?.type, currentPlaybackUrl, currentVideo,
      qualityOptions, refreshCurrentVideoDetail, retryCurrentMedia, stopVideoProgressLoop]);
  // 黑屏有声检测：H265/bytevc 视频轨在 WebView2 解不了时
  // 音频照播、readyState 照常推进、不触发 error，旧代码把
  // loadeddata/canplay 直接当就绪，永不降级。判据是元数据
  // 已到但 videoWidth=0（无可显示画面）；同一地址只判一次，
  // 判中走降级链换 H264。返回 true 表示已按黑屏处理。
  const blackScreenCheckedRef = useRef("");
  const checkBlackScreen = useCallback((node: HTMLVideoElement): boolean => {
    if (!currentMedia || !isVideoLikeMedia(currentMedia)) return false;
    if (node.readyState < HTMLMediaElement.HAVE_METADATA) return false;
    if (node.videoWidth > 0 && node.videoHeight > 0) return false;
    const key = `${currentVideo?.aweme_id || ""}::${currentPlaybackUrl}`;
    if (blackScreenCheckedRef.current === key) return true;
    blackScreenCheckedRef.current = key;
    void handleMediaFailure(true);
    return true;
  }, [currentMedia, currentPlaybackUrl, currentVideo?.aweme_id, handleMediaFailure]);
  const handleImageLoad = useCallback(() => {
    markMediaReady();
    releaseMediaSwitchSoon();
    if (desiredPlayingRef.current) {
      setPlaying(true);
    }
  }, [markMediaReady, releaseMediaSwitchSoon]);
  const handleImageError = useCallback(() => {
    void handleMediaFailure();
  }, [handleMediaFailure]);
  const scheduleLoadTimeout = useCallback(() => {
    if (loadTimeoutTimerRef.current) {
      window.clearTimeout(loadTimeoutTimerRef.current);
    }

    loadTimeoutTimerRef.current = window.setTimeout(() => {
      const node = videoRef.current;
      if (!currentMedia || !isVideoLikeMedia(currentMedia)) return;
      if (!desiredPlayingRef.current || node?.paused) return;
      if (node && node.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) return;
      void handleMediaFailure();
    }, PLAYER_VIDEO_LOAD_TIMEOUT_MS);
  }, [currentMedia?.type, currentMedia?.url, handleMediaFailure]);

  const showBufferingSoon = useCallback(() => {
    if (bufferingTimerRef.current) {
      window.clearTimeout(bufferingTimerRef.current);
    }
    bufferingTimerRef.current = window.setTimeout(() => {
      const node = videoRef.current;
      if (!desiredPlayingRef.current || node?.paused) return;
      if (node && node.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) return;
      setLoadState("loading");
      setShowLoadStatus(true);
    }, PLAYER_VIDEO_REBUFFER_STATUS_DELAY_MS);
  }, []);

  const preloadMediaItem = useCallback((media: VideoMediaItem | null | undefined, full = false) => {
    const target = resolvePreloadTarget(media);
    if (!target || !media) return;

    const existingFullPreload = preloadedMediaRef.current.get(target.key);
    if (existingFullPreload || (!full && preloadedMediaRef.current.has(target.key))) return;
    preloadedMediaRef.current.set(target.key, full);

    if (media.type === "image") {
      const image = new Image();
      image.decoding = "async";
      image.loading = "eager";
      image.onload = () => {
        if (image.naturalWidth > 0) {
          preloadedReadyRef.current.add(target.key);
        }
      };
      image.src = target.url;
      if (image.complete && image.naturalWidth > 0) {
        preloadedReadyRef.current.add(target.key);
      }
      rememberPreloadedNode(image);
    } else {
      const video = document.createElement("video");
      video.preload = full ? "auto" : "metadata";
      video.muted = true;
      video.playsInline = true;
      const markReady = () => {
        if (video.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
          preloadedReadyRef.current.add(target.key);
        }
      };
      video.addEventListener("loadeddata", markReady, { once: true });
      video.addEventListener("canplay", markReady, { once: true });
      video.src = target.url;
      video.load();
      markReady();
      rememberPreloadedNode(video);
    }
  }, [rememberPreloadedNode, resolvePreloadTarget]);

  const releasePreloadedMedia = useCallback(() => {
    preloadedMediaRef.current.clear();
    preloadedReadyRef.current.clear();
    for (const node of preloadedNodesRef.current) {
      if (node instanceof HTMLVideoElement) {
        releaseMediaElement(node);
      } else {
        node.removeAttribute("src");
      }
    }
    preloadedNodesRef.current = [];
  }, []);

  const preloadVideoAtIndex = useCallback((index: number, full = false) => {
    const video = videos[index];
    if (!video) return;
    const firstMedia = collectVideoMedia(video)[0];
    preloadMediaItem(firstMedia, full);
  }, [preloadMediaItem, videos]);

  const releasePlayerMediaResources = useCallback(() => {
    mediaAdvanceSeqRef.current += 1;
    desiredPlayingRef.current = false;
    playingRef.current = false;
    mediaSwitchingRef.current = false;
    qualitySwitchingRef.current = false;
    clearLoadTimers();
    stopVideoProgressLoop();
    releaseMediaElement(videoRef.current);
    releaseScopedMediaElements(playerRootRef.current);
    releaseBgm();
    releasePreloadedMedia();
  }, [clearLoadTimers, releaseBgm, releasePreloadedMedia, stopVideoProgressLoop]);

  const closePlayer = useCallback(() => {
    wasOpenRef.current = false;
    releasePlayerMediaResources();
    pauseAllMediaElements();
    setPlaying(false);
    setShowLoadStatus(false);
    onClose();
  }, [onClose, releasePlayerMediaResources]);

  useEffect(() => {
    wasOpenRef.current = open;
  }, [open]);

  useEffect(() => {
    if (!open) return;
    const focusTimer = window.setTimeout(() => {
      playerRootRef.current?.focus({ preventScroll: true });
    }, 0);

    const safeIndex = Math.min(Math.max(initialIndex, 0), Math.max(videos.length - 1, 0));
    const initialMediaCount = collectVideoMedia(videos[safeIndex]).length;
    const safeMediaIndex = Math.min(
      Math.max(initialMediaIndex, 0),
      Math.max(initialMediaCount - 1, 0)
    );
    const playbackSettings = getPlaybackSettings();
    desiredPlayingRef.current = playbackSettings.autoPlay;
    const initialVolume = readInitialVolume();
    setVolume(initialVolume.volume);
    setMuted(initialVolume.muted);
    setAutoPlayNextVideo(playbackSettings.autoPlayNext);
    mediaSwitchingRef.current = false;
    setCurrentIndex(safeIndex);
    setMediaTransition({ index: safeMediaIndex, direction: 0 });
    setCurrentTime(0);
    setDuration(0);
    progressSampleRef.current = 0;
    setPlaying(false);
    return () => window.clearTimeout(focusTimer);
  }, [initialIndex, initialMediaIndex, initialVideoKey, open]);

  useEffect(() => {
    return () => {
      if (mediaSwitchReleaseRef.current) {
        window.clearTimeout(mediaSwitchReleaseRef.current);
      }
      if (qualitySwitchReleaseRef.current) {
        window.clearTimeout(qualitySwitchReleaseRef.current);
      }
      if (panelCloseTimerRef.current) {
        window.clearTimeout(panelCloseTimerRef.current);
      }
      if (navigationNoticeTimerRef.current) {
        window.clearTimeout(navigationNoticeTimerRef.current);
      }
      clearLoadTimers();
      stopVideoProgressLoop();
      releaseBgm();
      releasePreloadedMedia();
      releaseMediaElement(videoRef.current);
      releaseScopedMediaElements(playerRootRef.current);
    };
  }, [clearLoadTimers, releaseBgm, releasePreloadedMedia, stopVideoProgressLoop]);

  useEffect(() => {
    if (open) return;
    setPlaying(false);
    setShowLoadStatus(false);
    releasePlayerMediaResources();
    pauseAllMediaElements();
  }, [open, releasePlayerMediaResources]);

  useEffect(() => {
    if (!open) return;
    const previousOverflow = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = previousOverflow;
    };
  }, [open]);

  useEffect(() => {
    if (!open || videos.length === 0) return;
    if (currentIndex >= videos.length) {
      goToVideo(videos.length - 1);
    }
  }, [currentIndex, goToVideo, open, videos.length]);

  useEffect(() => {
    if (mediaIndex < mediaItems.length) return;
    setMediaTransition({ index: 0, direction: 0 });
  }, [mediaIndex, mediaItems.length]);

  useEffect(() => {
    pendingQualitySeekRef.current = null;
    setFallbackUrl("");
    setMediaErrorDetail("");
    triedUrlsRef.current = new Set();
  }, [currentMedia?.url, currentVideo?.aweme_id, mediaIndex]);

  // 默认清晰度（设置-播放设置）：切作品时按偏好挑档；用户手动选过则不覆盖。
  // 详情刷新后 qualityOptions 变多时也会重新挑（手动选择除外）。
  useEffect(() => {
    const identity = `${currentVideo?.aweme_id || ""}::${currentMedia?.url || ""}`;
    if (manualQualityRef.current === identity) return;
    if (qualityOptions.length === 0) {
      if (selectedQualityKey !== "auto") setSelectedQualityKey("auto");
      return;
    }
    const preferred = pickDefaultQualityKey(
      qualityOptions,
      getPlaybackSettings().defaultQuality
    );
    if (preferred !== selectedQualityKey) setSelectedQualityKey(preferred);
  }, [qualityOptions, selectedQualityKey, currentMedia?.url, currentVideo?.aweme_id]);

  useEffect(() => {
    autoRetryCountRef.current = 0;
  }, [currentMedia?.url, currentVideo?.aweme_id, mediaIndex, selectedQualityKey]);



  useEffect(() => {
    imageAdvanceQueued.current = false;
    setShowLoadStatus(false);
    clearLoadTimers();

    if (!currentMedia || currentMedia.type === "image") {
      setCurrentTime(0);
      setDuration(currentMedia?.type === "image" ? IMAGE_DURATION_SECONDS : 0);
    }
    progressSampleRef.current = 0;
    setLoadState(currentMedia ? "loading" : "error");
    setPlaying(Boolean(currentMedia && desiredPlayingRef.current));

    if (currentMedia && isVideoLikeMedia(currentMedia)) {
      loadStatusTimerRef.current = window.setTimeout(() => {
        const node = videoRef.current;
        if (node && node.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) return;
        setShowLoadStatus(true);
      }, PLAYER_VIDEO_INITIAL_STATUS_DELAY_MS);
      scheduleLoadTimeout();
      if (mediaItems.length > 1) {
        const nextIndex = (mediaIndex + 1) % mediaItems.length;
        preloadMediaItem(mediaItems[nextIndex], true);
      }
    }
  }, [clearLoadTimers, currentMedia?.type, currentMedia?.url, mediaIndex, mediaKey, preloadMediaItem, scheduleLoadTimeout]);

  useEffect(() => {
    if (!open || !currentVideo) return;
    // 列表条目可能只有首图/缺 BGM：实况/图文/图集打开时若
    // 媒体不全或没配乐，自动刷新详情补全全部图片与 BGM，
    // 此前只在媒体为空时刷新，只显示第一张且没声音。
    const incompleteGallery = mediaKind !== "video"
      && (mediaItems.length <= 1 || !musicUrl);
    if (mediaItems.length > 0 && !incompleteGallery) return;
    void refreshCurrentVideoDetail().then((refreshed) => {
      if (refreshed || mediaItems.length > 0) return;
      setLoadState("error");
      setShowLoadStatus(true);
    });
  }, [currentVideo, mediaItems.length, mediaKind, musicUrl, open, refreshCurrentVideoDetail]);

  useEffect(() => {
    if (!open || !onLoadMore || videos.length === 0) return;
    const remaining = videos.length - currentIndex - 1;
    if (remaining > LOAD_MORE_THRESHOLD) return;
    if (loadMoreRequestedForLength.current === videos.length) return;
    loadMoreRequestedForLength.current = videos.length;
    onLoadMore();
  }, [currentIndex, onLoadMore, open, videos.length]);

  useEffect(() => {
    if (!open || !currentMedia || !isVideoLikeMedia(currentMedia)) return;
    if (duration <= 0 || currentTime <= 0) return;
    if (duration - currentTime > PLAYER_NEXT_VIDEO_PRELOAD_AHEAD_SECONDS) return;
    preloadVideoAtIndex(currentIndex + 1, false);
  }, [currentIndex, currentMedia, currentTime, duration, open, preloadVideoAtIndex]);

  useEffect(() => {
    if (!open) return;
    const timer = window.setTimeout(() => {
      prewarmVideoForPlayback(videos[currentIndex + 1]);
      prewarmVideoForPlayback(videos[currentIndex - 1]);
    }, loadState === "ready" ? 160 : 700);
    return () => window.clearTimeout(timer);
  }, [currentIndex, loadState, open, videos]);

  useEffect(() => {
    releasePreloadedMedia();
  }, [currentVideo?.aweme_id, releasePreloadedMedia]);

  useEffect(() => {
    if (!open || mediaItems.length <= 1 || loadState !== "ready") return;

    const orderedIndexes = Array.from(
      new Set([
        (mediaIndex + 1) % mediaItems.length,
        (mediaIndex - 1 + mediaItems.length) % mediaItems.length,
      ])
    ).filter((index) => index !== mediaIndex);
    let cancelled = false;
    const timers: number[] = [];

    orderedIndexes.forEach((index, order) => {
      const timer = window.setTimeout(() => {
        if (cancelled) return;
        preloadMediaItem(mediaItems[index], true);
      }, order * 140);
      timers.push(timer);
    });

    return () => {
      cancelled = true;
      timers.forEach((timer) => window.clearTimeout(timer));
    };
  }, [loadState, mediaIndex, mediaItems, open, preloadMediaItem]);

  useEffect(() => {
    if (!open || !currentMedia || !isVideoLikeMedia(currentMedia)) return;
    const frame = window.requestAnimationFrame(() => {
      const node = videoRef.current;
      if (!node || !desiredPlayingRef.current) return;
      resumeVideoIfDesired(node);
    });
    return () => window.cancelAnimationFrame(frame);
  }, [currentMedia, mediaKey, open, resumeVideoIfDesired]);



  useEffect(() => {
    const nextVolume = effectiveVolume / 100;
    const video = videoRef.current;
    if (video) {
      video.volume = nextVolume;
      video.muted = shouldUseBgmForCurrentMedia || muted || volume === 0;
      applyPlaybackRateToNode(video, playbackRateRef.current);
    }

    const audio = bgmRef.current;
    if (audio) {
      audio.volume = nextVolume;
      audio.muted = muted || volume === 0;
      applyPlaybackRateToNode(audio, playbackRateRef.current);
    }
  }, [effectiveVolume, mediaKey, muted, shouldUseBgmForCurrentMedia, volume]);

  useEffect(() => {
    syncPlaybackRate(playbackRate);
    const frame = window.requestAnimationFrame(() => syncPlaybackRate(playbackRate));
    const timer = window.setTimeout(() => syncPlaybackRate(playbackRate), 160);
    return () => {
      window.cancelAnimationFrame(frame);
      window.clearTimeout(timer);
    };
  }, [mediaKey, playbackRate, syncPlaybackRate]);

  useEffect(() => {
    stopVideoProgressLoop();
    return stopVideoProgressLoop;
  }, [mediaKey, stopVideoProgressLoop]);

  useEffect(() => {
    // 单图作品且不自动播放下一个视频时，静止显示——不推进进度循环，
    // 否则到 IMAGE_DURATION_SECONDS 会触发 reloadKey 自增导致图片重新加载
    // 闪烁、进度条在 1/3↔2/3 间来回跳。
    const isSingleStaticImage =
      currentMedia?.type === "image" && mediaItems.length <= 1 && !(autoPlayNextVideo && videos.length > 1);
    if (!open || currentMedia?.type !== "image" || !playing || isSingleStaticImage) return;

    let timer = 0;
    let last = performance.now();
    const tick = () => {
      const now = performance.now();
      const delta = Math.max(0, now - last) / 1000;
      last = now;

      setCurrentTime((value) => {
        const next = Math.min(IMAGE_DURATION_SECONDS, value + delta * playbackRateRef.current);
        if (next >= IMAGE_DURATION_SECONDS && !imageAdvanceQueued.current) {
          imageAdvanceQueued.current = true;
          requestAdvanceMediaSequence();
        }
        return next;
      });

      if (!imageAdvanceQueued.current) {
        timer = window.setTimeout(tick, IMAGE_PROGRESS_INTERVAL_MS);
      }
    };

    timer = window.setTimeout(tick, IMAGE_PROGRESS_INTERVAL_MS);
    return () => window.clearTimeout(timer);
  }, [currentMedia?.type, mediaKey, open, playing, requestAdvanceMediaSequence, mediaItems.length, autoPlayNextVideo, videos.length]);

  useEffect(() => {
    if (!open) return;
    const handleKey = (event: KeyboardEvent) => {
      const key = event.key;
      const lowerKey = key.toLowerCase();
      const isEditableTarget = isKeyboardInputTarget(event.target);
      let handled = true;

      if (key === "Escape") {
        closePlayer();
      } else if (isEditableTarget) {
        handled = false;
      } else if (key === "ArrowUp" || lowerKey === "k") {
        playPrevVideo();
      } else if (key === "ArrowDown" || lowerKey === "j") {
        playNextVideo();
      } else if (key === "ArrowLeft") {
        playPrevMedia();
      } else if (key === "ArrowRight") {
        playNextMedia();
      } else if (key === " ") {
        togglePlay();
      } else {
        handled = false;
      }

      if (!handled) return;
      event.preventDefault();
      event.stopPropagation();
      event.stopImmediatePropagation();
    };
    window.addEventListener("keydown", handleKey, true);
    return () => window.removeEventListener("keydown", handleKey, true);
  }, [closePlayer, open, playNextMedia, playNextVideo, playPrevMedia, playPrevVideo, togglePlay]);




  return (
    <AnimatePresence>
      {open && currentVideo && (
        <motion.div
          ref={playerRootRef}
          tabIndex={-1}
          role="dialog"
          aria-modal="true"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          className="fixed inset-0 z-[9999] flex flex-col overflow-hidden bg-black text-white"
          onWheel={handleWheel}
          onTouchStart={handleTouchStart}
          onTouchEnd={handleTouchEnd}
        >
          <TopCloseOverlay onClose={closePlayer} />

          <PlayerMediaStage
            mediaKey={mediaKey}
            mediaTransitionDirection={mediaTransitionDirection}
            currentMedia={currentMedia}
            currentMediaSrc={currentMediaSrc}
            currentVideo={currentVideo}
            shouldAutoPlayCurrentMedia={shouldAutoPlayCurrentMedia}
            autoPlayNextVideo={autoPlayNextVideo}
            hasMultipleMedia={hasMultipleMedia}
            shouldUseBgmForCurrentMedia={shouldUseBgmForCurrentMedia}
            muted={muted}
            volume={volume}
            playing={playing}
            loadState={loadState}
            showLoadStatus={showLoadStatus}
            navigationNotice={navigationNotice}
            errorDetail={mediaErrorDetail}
            mediaKind={mediaKind}
            mediaIndex={activeMediaIndex}
            mediaCount={mediaItems.length}
            noteTitle={noteTitle}
            noteText={noteText}
            hasBgm={Boolean(musicUrl)}
            bgmError={bgmError}
            mediaItems={mediaItems}
            onSelectMedia={(index) => switchToMedia(index)}
            onPrevMedia={playPrevMedia}
            onNextMedia={playNextMedia}
            setVideoElementRef={setVideoElementRef}
            surfaceHitRef={surfaceHitRef}
            handleSurfacePointerDown={handleSurfacePointerDown}
            handleSurfacePointerUp={handleSurfacePointerUp}
            handleSurfacePointerCancel={handleSurfacePointerCancel}
            handleSurfaceMouseDown={handleSurfaceMouseDown}
            handleSurfaceMouseUp={handleSurfaceMouseUp}
            handleSurfaceTouchStart={handleSurfaceTouchStart}
            handleSurfaceTouchEnd={handleSurfaceTouchEnd}
            handleSurfaceClick={handleSurfaceClick}
            scheduleLoadTimeout={scheduleLoadTimeout}
            showBufferingSoon={showBufferingSoon}
            onLoadedMetadata={(event) => {
              applyPlaybackRateToNode(event.currentTarget, playbackRateRef.current);
              restorePendingQualitySeek(event.currentTarget);
              syncVideoProgress(event.currentTarget);
              event.currentTarget.volume = effectiveVolume / 100;
              event.currentTarget.muted = shouldUseBgmForCurrentMedia || muted || volume === 0;
              if (event.currentTarget.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
                markMediaReady();
              }
              resumeVideoIfDesired(event.currentTarget);
            }}
            onLoadedData={(event) => {
              applyPlaybackRateToNode(event.currentTarget, playbackRateRef.current);
              syncVideoProgress(event.currentTarget);
              if (checkBlackScreen(event.currentTarget)) return;
              markMediaReady();
              resumeVideoIfDesired(event.currentTarget);
            }}
            onDurationChange={(event) => {
              syncVideoProgress(event.currentTarget);
            }}
            onCanPlay={(event) => {
              applyPlaybackRateToNode(event.currentTarget, playbackRateRef.current);
              restorePendingQualitySeek(event.currentTarget);
              syncVideoProgress(event.currentTarget);
              if (checkBlackScreen(event.currentTarget)) return;
              markMediaReady();
              releaseMediaSwitchSoon();
              resumeVideoIfDesired(event.currentTarget);
            }}
            onTimeUpdate={(event) => {
              syncVideoProgress(event.currentTarget);
              if (event.currentTarget.currentTime > 0
                && checkBlackScreen(event.currentTarget)) return;
              if (loadState !== "ready" && event.currentTarget.readyState >= HTMLMediaElement.HAVE_CURRENT_DATA) {
                markMediaReady();
              }
            }}
            onSeeking={(event) => syncVideoProgress(event.currentTarget)}
            onSeeked={(event) => syncVideoProgress(event.currentTarget)}
            onPlay={(event) => {
              applyPlaybackRateToNode(event.currentTarget, playbackRateRef.current);
              desiredPlayingRef.current = true;
              playingRef.current = true;
              syncVideoProgress(event.currentTarget);
              setPlaying(true);
              startVideoProgressLoop();
            }}
            onPlaying={(event) => {
              applyPlaybackRateToNode(event.currentTarget, playbackRateRef.current);
              qualitySwitchingRef.current = false;
              if (qualitySwitchReleaseRef.current) {
                window.clearTimeout(qualitySwitchReleaseRef.current);
                qualitySwitchReleaseRef.current = null;
              }
              playingRef.current = true;
              syncVideoProgress(event.currentTarget);
              if (checkBlackScreen(event.currentTarget)) return;
              if (loadState !== "ready") {
                markMediaReady();
              }
              setPlaying(true);
              startVideoProgressLoop();
            }}
            onPause={(event) => {
              stopVideoProgressLoop();
              if (qualitySwitchingRef.current && desiredPlayingRef.current) {
                window.setTimeout(() => resumeVideoIfDesired(event.currentTarget), 80);
                return;
              }
              if ((mediaSwitchingRef.current || event.currentTarget.ended) && desiredPlayingRef.current) {
                return;
              }
              if (!mediaSwitchingRef.current) {
                clearLoadTimers();
                playingRef.current = false;
                setPlaying(false);
                desiredPlayingRef.current = false;
                setShowLoadStatus(false);
                setLoadState("ready");
              }
            }}
            onRateChange={(event) => {
              applyPlaybackRateToNode(event.currentTarget, playbackRateRef.current);
            }}
            onEnded={() => {
              desiredPlayingRef.current = true;
              mediaSwitchingRef.current = true;
              setPlaying(true);
              stopVideoProgressLoop();
              advanceMediaSequence();
            }}
            onError={() => {
              void handleMediaFailure();
            }}
            onImageLoad={handleImageLoad}
            onImageError={handleImageError}
            retryCurrentMedia={retryCurrentMedia}
          />

          <div
            className="absolute inset-x-0 bottom-0 z-30 bg-gradient-to-t from-black/85 via-black/45 to-transparent px-3 pb-2 pt-20 text-white"
            onClick={(event) => event.stopPropagation()}
          >
            <div className="flex min-w-0 items-center justify-between gap-3">
              <AuthorInfo
                authorAvatar={authorAvatar}
                authorName={authorName}
                canOpenAuthor={canOpenAuthor}
                onAuthorClick={() => {
                  if (!currentVideo || !canOpenAuthor) return;
                  releasePlayerMediaResources();
                  onAuthor?.(currentVideo);
                }}
              />

              <PlayerActionButtons
                showWorkActions={showWorkActions}
                liked={liked}
                favorited={favorited}
                likeCount={likeCount}
                favoriteCount={favoriteCount}
                relationSubmitting={relationSubmitting}
                autoPlayNextVideo={autoPlayNextVideo}
                openPanel={openPanel}
                muted={muted}
                volume={volume}
                effectiveVolume={effectiveVolume}
                playbackRate={playbackRate}
                qualityOptions={qualityOptions}
                activeQualityOption={displayQualityOption}
                showQualityControl={showQualityControl}
                shareFriends={shareFriends}
                shareFriendsLoading={shareFriendsLoading}
                shareFriendsError={shareFriendsError}
                shareSendingFriendKey={shareSendingFriendKey}
                shareSentFriendKeys={shareSentFriendKeys}
                downloadSubmitting={downloadSubmitting}
                musicUrl={musicUrl}
                bgmPlaying={bgmPlaying}
                bgmProxyUrl={bgmProxyUrl}
                bgmDownloadSubmitting={bgmDownloadSubmitting}
                canDownloadBgm={Boolean(onDownload)}
                hasDownloadHandler={Boolean(onDownload)}
                commentsOpen={commentsOpen}
                awemeId={currentVideo?.aweme_id || ""}
                comments={comments}
                commentsLoading={commentsLoading}
                commentsError={commentsError}
                commentsHasMore={commentsHasMore}
                commentsTotal={commentsTotal}
                commentReplies={commentReplies}
                expandedCommentReplyIds={expandedCommentReplyIds}
                commentDiggingIds={commentDiggingIds}
                commentDraft={commentDraft}
                commentSubmitting={commentSubmitting}
                commentAiSuggesting={commentAiSuggesting}
                commentAiSuggestions={commentAiSuggestions}
                commentAiHint={commentAiHint}
                commentReplyTarget={commentReplyTarget}
                currentVideoCommentCount={currentVideo?.statistics?.comment_count || 0}
                onToggleLike={(event) => {
                  event.stopPropagation();
                  void toggleLike();
                }}
                onToggleAutoPlayNextVideo={(event) => {
                  event.stopPropagation();
                  toggleAutoPlayNextVideo();
                }}
                onToggleCollect={(event) => {
                  event.stopPropagation();
                  void toggleCollect();
                }}
                onToggleMute={toggleMute}
                onVolumeChange={handleVolumeChange}
                onPlaybackRateChange={handlePlaybackRateChange}
                onQualityChange={handleQualityChange}
                onShareFriendClick={handleShareFriendClick}
                onDownloadCurrent={handleDownloadCurrent}
                onCopyCurrentMediaUrl={copyCurrentMediaUrl}
                onToggleBgm={toggleBgm}
                onDownloadBgm={handleDownloadBgm}
                onShowDetail={() => {
                  releasePlayerMediaResources();
                  onShowDetail?.(currentVideo);
                }}
                onTogglePanel={togglePanel}
                onOpenPanelOnPointerEnter={openPanelOnPointerEnter}
                onClosePanelOnPointerLeave={closePanelOnPointerLeave}
                onOpenToolPanel={openToolPanel}
                onSchedulePanelClose={schedulePanelClose}
                onOpenPanelOnPointerDown={openPanelOnPointerDown}
                onCommentsScroll={handleCommentsScroll}
                onToggleCommentReplies={toggleCommentReplies}
                onToggleCommentLike={toggleCommentLike}
                onSetCommentReplyTarget={setCommentReplyTarget}
                onCommentDraftChange={setCommentDraft}
                onSubmitComment={submitComment}
                onSuggestCommentDraft={suggestCommentDraft}
                onApplyCommentAiSuggestion={applyCommentAiSuggestion}
                onLoadCommentReplies={loadCommentReplies}
                onLoadMoreComments={() => void loadComments("more")}
                onCloseCommentsPanel={closeCommentsPanel}
                onOpenCommentsPanel={openCommentsPanel}
                onMarkCommentsPanelSticky={markCommentsPanelSticky}
                onScheduleTransientCommentsClose={scheduleTransientCommentsClose}
                onClearPanelCloseTimer={clearPanelCloseTimer}
                registerCommentRef={registerCommentRef}
                registerReplyRef={registerReplyRef}
                highlightCid={highlightCid}
                locatePrompt={locatePrompt}
                onDismissLocatePrompt={() => setLocatePrompt("")}
              />
            </div>
            <div className="mt-0.5">
              <PlayerPlaybackBar
                duration={duration}
                currentTime={currentTime}
                progressPct={progressPct}
                mediaItems={mediaItems}
                activeMediaIndex={activeMediaIndex}
                previewSrc={currentMedia && isVideoLikeMedia(currentMedia) ? currentMediaSrc : ""}
                onSeek={handleSeek}
                onSelectMedia={switchToMedia}
              />
              <PlayerDescription currentVideo={currentVideo} />
            </div>
          </div>
          <audio
            ref={setBgmElementRef}
            className="hidden"
            onLoadedMetadata={(event) => applyPlaybackRateToNode(event.currentTarget, playbackRateRef.current)}
            onCanPlay={(event) => applyPlaybackRateToNode(event.currentTarget, playbackRateRef.current)}
            onPlay={(event) => applyPlaybackRateToNode(event.currentTarget, playbackRateRef.current)}
            onRateChange={(event) => applyPlaybackRateToNode(event.currentTarget, playbackRateRef.current)}
          />
        </motion.div>
      )}
    </AnimatePresence>
  );
}
