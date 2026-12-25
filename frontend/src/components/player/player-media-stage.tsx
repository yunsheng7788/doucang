import { AnimatePresence, motion } from "framer-motion";
import { ChevronLeft, ChevronRight, Images, Music2, NotebookText, Sparkles } from "lucide-react";
import {
  MEDIA_KIND_LABELS,
  isVideoLikeMedia,
  type MediaKind,
  type VideoMediaItem,
} from "@/lib/video-media";
import { EmojiText } from "@/lib/emoji-text";
import { PlayerStatus } from "./player-components";
import { MediaOverlays } from "./player-overlays";
import { mediaMotionVariants } from "./player-utils";
import type { VideoInfo } from "@/lib/tauri";
import { type RefObject, type SyntheticEvent } from "react";

interface PlayerMediaStageProps {
  mediaKey: string;
  mediaTransitionDirection: number;
  currentMedia: VideoMediaItem | null;
  currentMediaSrc: string;
  currentVideo: VideoInfo;
  shouldAutoPlayCurrentMedia: boolean;
  autoPlayNextVideo: boolean;
  hasMultipleMedia: boolean;
  shouldUseBgmForCurrentMedia: boolean;
  muted: boolean;
  volume: number;
  playing: boolean;
  loadState: "loading" | "ready" | "error";
  showLoadStatus: boolean;
  navigationNotice: string;
  errorDetail?: string;
  /** 作品形态（v1.4.0）：决定标识/计数/图文正文展示 */
  mediaKind?: MediaKind;
  mediaIndex?: number;
  mediaCount?: number;
  noteTitle?: string;
  noteText?: string;
  hasBgm?: boolean;
  bgmError?: string;
  mediaItems?: VideoMediaItem[];
  onSelectMedia?: (index: number) => void;
  onPrevMedia?: () => void;
  onNextMedia?: () => void;

  // Refs
  setVideoElementRef: (node: HTMLVideoElement | null) => void;
  surfaceHitRef: RefObject<HTMLDivElement | null>;

  // Handlers
  handleSurfacePointerDown: (e: any) => void;
  handleSurfacePointerUp: (e: any) => void;
  handleSurfacePointerCancel: (e: any) => void;
  handleSurfaceMouseDown: (e: any) => void;
  handleSurfaceMouseUp: (e: any) => void;
  handleSurfaceTouchStart: (e: any) => void;
  handleSurfaceTouchEnd: (e: any) => void;
  handleSurfaceClick: (e: any) => void;

  // Media callbacks
  scheduleLoadTimeout: () => void;
  showBufferingSoon: () => void;
  onLoadedMetadata: (event: SyntheticEvent<HTMLVideoElement>) => void;
  onLoadedData: (event: SyntheticEvent<HTMLVideoElement>) => void;
  onDurationChange: (event: SyntheticEvent<HTMLVideoElement>) => void;
  onCanPlay: (event: SyntheticEvent<HTMLVideoElement>) => void;
  onTimeUpdate: (event: SyntheticEvent<HTMLVideoElement>) => void;
  onSeeking: (event: SyntheticEvent<HTMLVideoElement>) => void;
  onSeeked: (event: SyntheticEvent<HTMLVideoElement>) => void;
  onPlay: (event: SyntheticEvent<HTMLVideoElement>) => void;
  onPlaying: (event: SyntheticEvent<HTMLVideoElement>) => void;
  onPause: (event: SyntheticEvent<HTMLVideoElement>) => void;
  onRateChange: (event: SyntheticEvent<HTMLVideoElement>) => void;
  onEnded: () => void;
  onError: () => void;
  onImageLoad: () => void;
  onImageError: () => void;
  retryCurrentMedia: () => void;
}

export function PlayerMediaStage({
  mediaKey,
  mediaTransitionDirection,
  currentMedia,
  currentMediaSrc,
  currentVideo,
  shouldAutoPlayCurrentMedia,
  autoPlayNextVideo,
  hasMultipleMedia,
  shouldUseBgmForCurrentMedia,
  muted,
  volume,
  playing,
  loadState,
  showLoadStatus,
  navigationNotice,
  errorDetail,
  mediaKind = "video",
  mediaIndex = 0,
  mediaCount = 1,
  noteTitle = "",
  noteText = "",
  hasBgm = false,
  bgmError = "",
  mediaItems = [],
  onSelectMedia,
  onPrevMedia,
  onNextMedia,

  setVideoElementRef,
  surfaceHitRef,

  handleSurfacePointerDown,
  handleSurfacePointerUp,
  handleSurfacePointerCancel,
  handleSurfaceMouseDown,
  handleSurfaceMouseUp,
  handleSurfaceTouchStart,
  handleSurfaceTouchEnd,
  handleSurfaceClick,

  scheduleLoadTimeout,
  showBufferingSoon,
  onLoadedMetadata,
  onLoadedData,
  onDurationChange,
  onCanPlay,
  onTimeUpdate,
  onSeeking,
  onSeeked,
  onPlay,
  onPlaying,
  onPause,
  onRateChange,
  onEnded,
  onError,
  onImageLoad,
  onImageError,
  retryCurrentMedia,
}: PlayerMediaStageProps) {
  return (
    <div
      className="relative flex min-h-0 flex-1 items-center justify-center overflow-hidden"
      onClick={(event) => event.stopPropagation()}
    >
      <AnimatePresence initial={false} custom={mediaTransitionDirection}>
        <motion.div
          key={mediaKey}
          custom={mediaTransitionDirection}
          variants={mediaMotionVariants}
          initial="enter"
          animate="center"
          exit="exit"
          transition={{ duration: 0.2, ease: "easeOut" }}
          className="absolute inset-0 flex items-center justify-center"
          style={{ backfaceVisibility: "hidden", contain: "layout paint", willChange: "transform" }}
        >
          {currentMedia && isVideoLikeMedia(currentMedia) && (
            <video
              ref={setVideoElementRef}
              src={currentMediaSrc}
              className="pointer-events-none h-full max-h-full w-full max-w-full object-contain"
              autoPlay={shouldAutoPlayCurrentMedia}
              loop={!hasMultipleMedia && !autoPlayNextVideo}
              playsInline
              muted={shouldUseBgmForCurrentMedia || muted || volume === 0}
              preload={hasMultipleMedia ? "auto" : "metadata"}
              onPointerDown={handleSurfacePointerDown}
              onPointerUp={handleSurfacePointerUp}
              onPointerCancel={handleSurfacePointerCancel}
              onMouseDown={handleSurfaceMouseDown}
              onMouseUp={handleSurfaceMouseUp}
              onTouchStart={handleSurfaceTouchStart}
              onTouchEnd={handleSurfaceTouchEnd}
              onTouchCancel={handleSurfaceTouchEnd}
              onClick={handleSurfaceClick}
              onLoadStart={scheduleLoadTimeout}
              onWaiting={showBufferingSoon}
              onStalled={showBufferingSoon}
              onLoadedMetadata={onLoadedMetadata}
              onLoadedData={onLoadedData}
              onDurationChange={onDurationChange}
              onCanPlay={onCanPlay}
              onTimeUpdate={onTimeUpdate}
              onSeeking={onSeeking}
              onSeeked={onSeeked}
              onPlay={onPlay}
              onPlaying={onPlaying}
              onPause={onPause}
              onRateChange={onRateChange}
              onEnded={onEnded}
              onError={onError}
            />
          )}

          {currentMedia?.type === "image" && (
            <img
              src={currentMediaSrc}
              alt={currentVideo.desc || "图片"}
              className="pointer-events-none max-h-full max-w-full object-contain"
              onPointerDown={handleSurfacePointerDown}
              onPointerUp={handleSurfacePointerUp}
              onPointerCancel={handleSurfacePointerCancel}
              onMouseDown={handleSurfaceMouseDown}
              onMouseUp={handleSurfaceMouseUp}
              onTouchStart={handleSurfaceTouchStart}
              onTouchEnd={handleSurfaceTouchEnd}
              onTouchCancel={handleSurfaceTouchEnd}
              onClick={handleSurfaceClick}
              onLoad={onImageLoad}
              onError={onImageError}
            />
          )}

          {!currentMedia && (
            <PlayerStatus
              title="没有可播放的媒体"
              message="当前作品没有返回视频或图片地址。"
              onRetry={retryCurrentMedia}
              state="error"
            />
          )}
        </motion.div>
      </AnimatePresence>

      <div
        ref={surfaceHitRef}
        role="button"
        tabIndex={0}
        className="absolute inset-0 z-10 cursor-default bg-black/[0.001]"
        aria-label={playing ? "暂停" : "播放"}
        onClick={handleSurfaceClick}
      />

      {/* 形态标识：图集/实况/图文与卡片标识一致；多图显示计数点 */}
      {mediaKind !== "video" && currentMedia && (
        <div className="pointer-events-none absolute left-3 top-14 z-20 flex items-center gap-1.5 rounded-full border border-white/15 bg-black/50 px-2.5 py-1 text-[0.68rem] font-semibold text-white backdrop-blur-md">
          {mediaKind === "images" ? <Images className="h-3.5 w-3.5" />
            : mediaKind === "note" ? <NotebookText className="h-3.5 w-3.5" />
            : <Sparkles className="h-3.5 w-3.5" />}
          <span>{MEDIA_KIND_LABELS[mediaKind]}</span>
          {mediaCount > 1 && (
            <span className="tabular-nums text-white/70">{mediaIndex + 1}/{mediaCount}</span>
          )}
          {(mediaKind === "images" || mediaKind === "note" || mediaKind === "live_photo") && (
            hasBgm ? (
              <span className="flex items-center gap-0.5 text-white/70">
                <Music2 className="h-3 w-3" /> BGM
              </span>
            ) : (
              <span className="text-white/50">无配乐地址</span>
            )
          )}
          {bgmError && <span className="text-amber-300">{bgmError}</span>}
        </div>
      )}
      {mediaCount > 1 && currentMedia && (
        <div className="pointer-events-none absolute left-1/2 top-14 z-20 flex -translate-x-1/2 items-center gap-1">
          {Array.from({ length: Math.min(mediaCount, 12) }).map((_, index) => (
            <span
              key={index}
              className={
                index === mediaIndex
                  ? "h-1.5 w-4 rounded-full bg-white transition-all"
                  : "h-1.5 w-1.5 rounded-full bg-white/40 transition-all"
              }
            />
          ))}
        </div>
      )}

      {/* 多图/实况：左右切换 + 缩略图条，全部可翻看 */}
      {mediaCount > 1 && currentMedia && (
        <>
          <button type="button" aria-label="上一张" title="上一张"
            className="absolute left-3 top-1/2 z-30 flex h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full border border-white/15 bg-black/50 text-white backdrop-blur-md transition hover:bg-black/70"
            onClick={(e) => { e.stopPropagation(); onPrevMedia?.(); }}>
            <ChevronLeft className="h-5 w-5" />
          </button>
          <button type="button" aria-label="下一张" title="下一张"
            className="absolute right-3 top-1/2 z-30 flex h-10 w-10 -translate-y-1/2 items-center justify-center rounded-full border border-white/15 bg-black/50 text-white backdrop-blur-md transition hover:bg-black/70"
            onClick={(e) => { e.stopPropagation(); onNextMedia?.(); }}>
            <ChevronRight className="h-5 w-5" />
          </button>
          <div className="absolute bottom-24 left-1/2 z-30 flex max-w-[92%] -translate-x-1/2 gap-1.5 overflow-x-auto rounded-2xl border border-white/12 bg-black/45 p-1.5 backdrop-blur-md"
            onClick={(e) => e.stopPropagation()}>
            {mediaItems.map((item, index) => (
              <button key={`${item.type}-${item.url}-${index}`} type="button"
                aria-label={`第 ${index + 1} 张`} title={`第 ${index + 1}/${mediaCount} 张`}
                className={index === mediaIndex
                  ? "relative h-12 w-10 shrink-0 overflow-hidden rounded-lg ring-2 ring-white"
                  : "relative h-12 w-10 shrink-0 overflow-hidden rounded-lg opacity-60 transition hover:opacity-100"}
                onClick={() => onSelectMedia?.(index)}>
                {item.type === "image" || item.poster ? (
                  <img src={item.type === "image" ? item.url : item.poster}
                    alt="" className="h-full w-full object-cover" loading="lazy" />
                ) : (
                  <span className="flex h-full w-full items-center justify-center bg-white/10 text-[0.6rem] text-white">
                    {item.type === "live_photo" ? "实况" : index + 1}
                  </span>
                )}
                {item.type === "live_photo" && (
                  <span className="absolute bottom-0.5 right-0.5 rounded bg-black/60 px-1 text-[0.55rem] text-white">实况</span>
                )}
              </button>
            ))}
          </div>
        </>
      )}

      {/* 图文正文：按原形态在图片上叠加可滚动正文卡 */}
      {mediaKind === "note" && (noteTitle || noteText) && (
        <div
          className="absolute bottom-32 left-3 z-20 max-h-[42%] w-[min(420px,calc(100%-1.5rem))] overflow-y-auto rounded-2xl border border-white/12 bg-black/55 px-4 py-3 text-white shadow-[0_14px_42px_rgba(0,0,0,0.35)] backdrop-blur-xl"
          onClick={(event) => event.stopPropagation()}
          onWheel={(event) => event.stopPropagation()}
        >
          {noteTitle && (
            <div className="mb-1.5 text-[0.92rem] font-bold leading-snug">
              <EmojiText text={noteTitle} />
            </div>
          )}
          {noteText && (
            <p className="whitespace-pre-wrap break-words text-[0.8rem] leading-relaxed text-white/88">
              <EmojiText text={noteText} />
            </p>
          )}
        </div>
      )}

      <MediaOverlays
        loadState={loadState}
        showLoadStatus={showLoadStatus}
        playing={playing}
        hasCurrentMedia={Boolean(currentMedia)}
        isVideoLikeMedia={currentMedia ? isVideoLikeMedia(currentMedia) : false}
        navigationNotice={navigationNotice}
        errorDetail={errorDetail}
        onRetry={retryCurrentMedia}
      />
    </div>
  );
}
