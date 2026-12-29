import { useCallback, useEffect, useRef, useState, type MouseEvent as ReactMouseEvent } from "react";
import { type VideoInfo } from "@/lib/tauri";
import { applyPlaybackRateToNode, releaseMediaElement } from "./player-utils";
import type { VideoMediaItem } from "@/lib/video-media";

interface UsePlayerBgmProps {
  open: boolean;
  currentVideo: VideoInfo | null;
  currentMedia: VideoMediaItem | null;
  musicUrl: string;
  bgmProxyUrl: string;
  bgmProxyCandidates?: string[];
  shouldUseBgmForCurrentMedia: boolean;
  effectiveVolume: number;
  muted: boolean;
  volume: number;
  playbackRateRef: React.MutableRefObject<number>;
  loadState: string;
  mediaSwitchingRef: React.MutableRefObject<boolean>;
  desiredPlayingRef: React.MutableRefObject<boolean>;
  playing: boolean;
  bgmRef: React.RefObject<HTMLAudioElement | null>;
}

export function usePlayerBgm({
  open,
  currentVideo,
  currentMedia,
  musicUrl,
  bgmProxyUrl,
  bgmProxyCandidates = [],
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
}: UsePlayerBgmProps) {
  const [bgmPlaying, setBgmPlaying] = useState(false);
  const [bgmError, setBgmError] = useState("");
  const bgmCandidateIndexRef = useRef(0);
  const bgmSourceKeyRef = useRef("");
  const bgmDesiredPlayingRef = useRef(false);
  const bgmPlayPendingRef = useRef(false);
  const bgmPlayRequestSeqRef = useRef(0);
  const bgmManuallyPausedRef = useRef(false);
  const bgmRefreshedRef = useRef(false);
  const refreshedCandidatesRef = useRef<string[]>([]);
  const refreshDiagRef = useRef("");
  // 代次守卫：切作品/关窗/释放时递增，异步刷新与 play() 回调
  // 凭代次判断自己是否已过期。旧实现刷新请求在滚轮切走或
  // 关窗后才返回，会把旧作品的 BGM 地址写进新作品并播出
  // （串音），关窗后返回还会把音乐重新拉起来（关窗不停）。
  const bgmGenerationRef = useRef(0);
  const openRef = useRef(open);
  openRef.current = open;
  const awemeIdRef = useRef(currentVideo?.aweme_id || "");
  awemeIdRef.current = currentVideo?.aweme_id || "";
  // 同一地址失败时 play() rejection 与 error 事件会先后触发，
  // 两边都推进候选会一次跳过两个地址；按失败地址去重。
  const lastFailedSourceRef = useRef("");
  const candidatesRef = useRef<string[]>([]);
  candidatesRef.current = bgmProxyCandidates;
  const proxyUrlRef = useRef(bgmProxyUrl);
  proxyUrlRef.current = bgmProxyUrl;

  const currentCandidates = useCallback((): string[] => {
    if (refreshedCandidatesRef.current.length > 0) return refreshedCandidatesRef.current;
    if (candidatesRef.current.length > 0) return candidatesRef.current;
    return proxyUrlRef.current ? [proxyUrlRef.current] : [];
  }, []);

  useEffect(() => {
    // 切作品/换配乐：旧 BGM 立即停并作废在途刷新，不等新
    // 作品的播放判定 effect（滚轮切换时旧音乐串到新画面）。
    bgmGenerationRef.current += 1;
    bgmPlayRequestSeqRef.current += 1;
    bgmPlayPendingRef.current = false;
    bgmManuallyPausedRef.current = false;
    bgmCandidateIndexRef.current = 0;
    bgmRefreshedRef.current = false;
    refreshedCandidatesRef.current = [];
    refreshDiagRef.current = "";
    lastFailedSourceRef.current = "";
    bgmSourceKeyRef.current = "";
    const audio = bgmRef.current;
    if (audio && !audio.paused) audio.pause();
    setBgmPlaying(false);
    setBgmError("");
  }, [currentVideo?.aweme_id, musicUrl, bgmRef]);

  const ensureBgmSource = useCallback(() => {
    const audio = bgmRef.current;
    if (!audio || !bgmProxyUrl) return null;
    const candidates = currentCandidates();
    if (candidates.length === 0) return null;
    const target = candidates[Math.min(bgmCandidateIndexRef.current, candidates.length - 1)];
    // src 被外部释放过（ref 卸载/释放逻辑）时 sourceKey 还记着
    // 旧目标，只比 key 会误以为已设好、对空元素 play() 必失败
    // 并把全部候选逐个烧掉。元素实际 src 为空也要重设。
    if (bgmSourceKeyRef.current !== target || !audio.getAttribute("src")) {
      bgmPlayRequestSeqRef.current += 1;
      bgmPlayPendingRef.current = false;
      bgmSourceKeyRef.current = target;
      audio.src = target;
      audio.loop = true;
      audio.preload = "auto";
      audio.load();
    }
    audio.volume = effectiveVolume / 100;
    audio.muted = muted || volume === 0;
    applyPlaybackRateToNode(audio, playbackRateRef.current);
    return audio;
  }, [bgmProxyUrl, bgmRef, currentCandidates, effectiveVolume, muted, playbackRateRef, volume]);

  const refreshBgmOnce = useCallback(async (): Promise<boolean> => {
    // 候选全过期：刷新详情重取新 BGM 地址再试一轮
    const awemeId = awemeIdRef.current;
    if (bgmRefreshedRef.current || !awemeId) return false;
    bgmRefreshedRef.current = true;
    const generation = bgmGenerationRef.current;
    try {
      const resp = await fetch(`/api/app/bgm-refresh?aweme_id=${encodeURIComponent(awemeId)}&music_id=${encodeURIComponent(currentVideo?.music?.id || "")}`);
      const data = await resp.json();
      // 返回时已切作品/关窗/释放：结果作废，绝不写进当前作品
      if (generation !== bgmGenerationRef.current || awemeIdRef.current !== awemeId || !openRef.current) {
        return false;
      }
      const urls: string[] = (data?.bgm_candidates?.length ? data.bgm_candidates : [data?.bgm_url]).filter(Boolean);
      if (!data?.success || !urls.length) {
        refreshDiagRef.current = String(data?.message || (data?.bgm_diag || []).join("；") || "");
        return false;
      }
      const { mediaProxyUrl } = await import("@/lib/tauri");
      if (generation !== bgmGenerationRef.current || awemeIdRef.current !== awemeId || !openRef.current) {
        return false;
      }
      refreshedCandidatesRef.current = urls.map((u) => mediaProxyUrl(u, "audio"));
      bgmCandidateIndexRef.current = 0;
      bgmSourceKeyRef.current = "";
      lastFailedSourceRef.current = "";
      return true;
    } catch { return false; }
  }, [currentVideo?.music?.id]);

  const playBgmRef = useRef<() => void>(() => {});

  const handleBgmFailure = useCallback((failedSource: string) => {
    // play() rejection 与 error 事件对同一地址只处理一次
    if (failedSource && lastFailedSourceRef.current === failedSource) return;
    if (failedSource) lastFailedSourceRef.current = failedSource;
    const candidates = currentCandidates();
    if (bgmCandidateIndexRef.current + 1 < candidates.length) {
      bgmCandidateIndexRef.current += 1;
      bgmSourceKeyRef.current = "";
      if (bgmDesiredPlayingRef.current && openRef.current) playBgmRef.current();
      return;
    }
    void refreshBgmOnce().then((ok) => {
      if (ok) {
        if (bgmDesiredPlayingRef.current && openRef.current) playBgmRef.current();
      } else if (openRef.current) {
        const diag = refreshDiagRef.current;
        setBgmError(diag || "BGM 地址全部播不了（CDN 拒绝或已过期），已自动刷新仍失败");
      }
    });
  }, [currentCandidates, refreshBgmOnce]);

  const playBgm = useCallback(() => {
    if (!openRef.current) return;
    if (bgmManuallyPausedRef.current) {
      bgmDesiredPlayingRef.current = false;
      return;
    }
    bgmDesiredPlayingRef.current = true;
    const audio = ensureBgmSource();
    if (!audio) return;
    if (!audio.paused && !audio.ended) {
      bgmPlayPendingRef.current = false;
      setBgmPlaying(true);
      return;
    }
    if (bgmPlayPendingRef.current) return;

    const requestSeq = ++bgmPlayRequestSeqRef.current;
    const generation = bgmGenerationRef.current;
    const sourceAtPlay = bgmSourceKeyRef.current;
    bgmPlayPendingRef.current = true;
    void audio.play().then(() => {
      if (requestSeq !== bgmPlayRequestSeqRef.current) return;
      bgmPlayPendingRef.current = false;
      if (generation !== bgmGenerationRef.current || !openRef.current
        || !bgmDesiredPlayingRef.current || bgmManuallyPausedRef.current) {
        audio.pause();
        setBgmPlaying(false);
        return;
      }
      setBgmPlaying(true);
    }).catch((err: unknown) => {
      if (requestSeq !== bgmPlayRequestSeqRef.current) return;
      bgmPlayPendingRef.current = false;
      setBgmPlaying(false);
      if (generation !== bgmGenerationRef.current || !openRef.current) return;
      const name = err instanceof Error ? err.name : "";
      if (name === "NotAllowedError") {
        setBgmError("BGM 被自动播放策略拦下，点一下画面即可出声");
        return;
      }
      if (name === "AbortError") return; // 被 pause/load 打断，不是地址问题
      // 当前地址播不了（CDN 403/格式）：换候选链下一个
      handleBgmFailure(sourceAtPlay);
    });
  }, [ensureBgmSource, handleBgmFailure]);
  playBgmRef.current = playBgm;

  const pauseBgm = useCallback(() => {
    bgmDesiredPlayingRef.current = false;
    bgmPlayRequestSeqRef.current += 1;
    bgmPlayPendingRef.current = false;
    const audio = bgmRef.current;
    if (!audio) return;
    audio.pause();
    setBgmPlaying(false);
  }, [bgmRef]);

  const releaseBgm = useCallback(() => {
    // 作废在途刷新/play 回调，关窗后不许再把音乐拉起来
    bgmGenerationRef.current += 1;
    bgmDesiredPlayingRef.current = false;
    bgmPlayRequestSeqRef.current += 1;
    bgmPlayPendingRef.current = false;
    refreshedCandidatesRef.current = [];
    bgmSourceKeyRef.current = "";
    releaseMediaElement(bgmRef.current);
    setBgmPlaying(false);
  }, [bgmRef]);

  const toggleBgm = useCallback((event: ReactMouseEvent) => {
    event.stopPropagation();
    const audio = ensureBgmSource();
    if (!audio) return;
    if (audio.paused) {
      bgmManuallyPausedRef.current = false;
      playBgm();
    } else {
      bgmManuallyPausedRef.current = true;
      pauseBgm();
    }
  }, [ensureBgmSource, pauseBgm, playBgm]);

  useEffect(() => {
    const shouldKeepBgmPlaying = Boolean(
      open &&
        currentMedia &&
        shouldUseBgmForCurrentMedia &&
        (playing || desiredPlayingRef.current ||
          currentMedia.type === "image") &&
        loadState !== "error"
    );

    if (shouldKeepBgmPlaying) {
      playBgm();
      return;
    }

    if (
      mediaSwitchingRef.current &&
      bgmDesiredPlayingRef.current &&
      open &&
      currentMedia &&
      musicUrl &&
      loadState !== "error"
    ) {
      return;
    }

    pauseBgm();
  }, [currentMedia, loadState, musicUrl, open, pauseBgm, playBgm, playing, shouldUseBgmForCurrentMedia, desiredPlayingRef, mediaSwitchingRef]);

  useEffect(() => {
    const audio = bgmRef.current;
    if (!audio) return;

    const handlePlay = () => { setBgmPlaying(true); setBgmError(""); };
    const handleError = () => {
      if (!proxyUrlRef.current || !openRef.current) return;
      // src 已被释放（关窗/切换）触发的 error 不是地址失败
      if (!audio.getAttribute("src")) return;
      handleBgmFailure(bgmSourceKeyRef.current);
    };
    const handlePause = () => setBgmPlaying(false);
    audio.addEventListener("play", handlePlay);
    audio.addEventListener("error", handleError);
    audio.addEventListener("pause", handlePause);
    audio.addEventListener("ended", handlePause);
    audio.addEventListener("emptied", handlePause);
    return () => {
      audio.removeEventListener("play", handlePlay);
      audio.removeEventListener("error", handleError);
      audio.removeEventListener("pause", handlePause);
      audio.removeEventListener("ended", handlePause);
      audio.removeEventListener("emptied", handlePause);
    };
  }, [bgmRef, handleBgmFailure]);

  return {
    bgmPlaying,
    bgmError,
    setBgmPlaying,
    bgmRef,
    bgmDesiredPlayingRef,
    bgmManuallyPausedRef,
    playBgm,
    pauseBgm,
    releaseBgm,
    toggleBgm,
    ensureBgmSource,
  };
}
