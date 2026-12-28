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

  useEffect(() => {
    bgmManuallyPausedRef.current = false;
    bgmCandidateIndexRef.current = 0;
    bgmRefreshedRef.current = false;
    refreshedCandidatesRef.current = [];
    setBgmError("");
  }, [currentVideo?.aweme_id, musicUrl]);

  const ensureBgmSource = useCallback(() => {
    const audio = bgmRef.current;
    if (!audio || !bgmProxyUrl) return null;
    const candidates = refreshedCandidatesRef.current.length > 0 ? refreshedCandidatesRef.current : (bgmProxyCandidates.length > 0 ? bgmProxyCandidates : [bgmProxyUrl]);
    const target = candidates[Math.min(bgmCandidateIndexRef.current, candidates.length - 1)];
    if (bgmSourceKeyRef.current !== target) {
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
  }, [bgmProxyUrl, bgmProxyCandidates, effectiveVolume, muted, playbackRateRef, volume]);


  const refreshBgmOnce = useCallback(async (): Promise<boolean> => {
    // v1.4.6 候选全过期：刷新详情重取新 BGM 地址再试一轮
    if (bgmRefreshedRef.current || !currentVideo?.aweme_id) return false;
    bgmRefreshedRef.current = true;
    try {
      const resp = await fetch(`/api/app/bgm-refresh?aweme_id=${encodeURIComponent(currentVideo.aweme_id)}&music_id=${encodeURIComponent(currentVideo.music?.id || "")}`);
      const data = await resp.json();
      const urls: string[] = (data?.bgm_candidates?.length ? data.bgm_candidates : [data?.bgm_url]).filter(Boolean);
      if (!urls.length) return false;
      const { mediaProxyUrl } = await import("@/lib/tauri");
      refreshedCandidatesRef.current = urls.map((u) => mediaProxyUrl(u, "audio"));
      bgmCandidateIndexRef.current = 0;
      bgmSourceKeyRef.current = "";
      return true;
    } catch { return false; }
  }, [currentVideo?.aweme_id]);

  const playBgm = useCallback(() => {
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
    bgmPlayPendingRef.current = true;
    void audio.play().then(() => {
      if (requestSeq !== bgmPlayRequestSeqRef.current) return;
      bgmPlayPendingRef.current = false;
      if (!bgmDesiredPlayingRef.current || bgmManuallyPausedRef.current) {
        audio.pause();
        setBgmPlaying(false);
        return;
      }
      setBgmPlaying(true);
    }).catch((err: unknown) => {
      if (requestSeq !== bgmPlayRequestSeqRef.current) return;
      bgmPlayPendingRef.current = false;
      setBgmPlaying(false);
      const name = err instanceof Error ? err.name : "";
      if (name === "NotAllowedError") {
        setBgmError("BGM 被自动播放策略拦下，点一下画面即可出声");
        return;
      }
      // 当前地址播不了（CDN 403/格式）：换候选链下一个
      const candidates = refreshedCandidatesRef.current.length > 0 ? refreshedCandidatesRef.current : (bgmProxyCandidates.length > 0 ? bgmProxyCandidates : [bgmProxyUrl]);
      if (bgmCandidateIndexRef.current + 1 < candidates.length) {
        bgmCandidateIndexRef.current += 1;
        bgmSourceKeyRef.current = "";
        playBgmRef.current();
      } else {
        void refreshBgmOnce().then((ok) => {
          if (ok) playBgmRef.current();
          else setBgmError("BGM 地址全部播不了（CDN 拒绝或已过期），已自动刷新仍失败");
        });
      }
    });
  }, [ensureBgmSource]);

  const playBgmRef = useRef<() => void>(() => {});
  playBgmRef.current = playBgm;

  const pauseBgm = useCallback(() => {
    bgmDesiredPlayingRef.current = false;
    bgmPlayRequestSeqRef.current += 1;
    bgmPlayPendingRef.current = false;
    const audio = bgmRef.current;
    if (!audio) return;
    audio.pause();
    setBgmPlaying(false);
  }, []);

  const releaseBgm = useCallback(() => {
    bgmDesiredPlayingRef.current = false;
    bgmPlayRequestSeqRef.current += 1;
    bgmPlayPendingRef.current = false;
    const audio = bgmRef.current;
    bgmSourceKeyRef.current = "";
    releaseMediaElement(audio);
    setBgmPlaying(false);
  }, []);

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
      const candidates = refreshedCandidatesRef.current.length > 0 ? refreshedCandidatesRef.current : (bgmProxyCandidates.length > 0 ? bgmProxyCandidates : [bgmProxyUrl]);
      if (bgmCandidateIndexRef.current + 1 < candidates.length) {
        bgmCandidateIndexRef.current += 1;
        bgmSourceKeyRef.current = "";
        if (bgmDesiredPlayingRef.current) playBgmRef.current();
      } else if (bgmProxyUrl) {
        void refreshBgmOnce().then((ok) => {
          if (ok && bgmDesiredPlayingRef.current) playBgmRef.current();
          else if (!ok) setBgmError("BGM 地址全部播不了（CDN 拒绝或已过期），刷新详情后重试");
        });
      }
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
  }, [bgmProxyUrl, bgmProxyCandidates]);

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
