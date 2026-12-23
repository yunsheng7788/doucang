// 全局媒体仲裁：同一时间只允许一个未静音的媒体元素出声。
// 修复双重声音（视频原声 + 独立 BGM / 详情弹窗音频 / 残留播放器叠加）。
let installed = false;

export function installMediaArbiter() {
  if (installed || typeof document === "undefined") return;
  installed = true;
  document.addEventListener(
    "play",
    (event) => {
      const target = event.target;
      if (!(target instanceof HTMLMediaElement)) return;
      if (target.muted || target.volume === 0) return;
      for (const node of Array.from(document.querySelectorAll("video, audio"))) {
        const media = node as HTMLMediaElement;
        if (media !== target && !media.paused && !media.muted && media.volume > 0) {
          media.pause();
        }
      }
    },
    true
  );
}

export function pauseAllMediaElements() {
  if (typeof document === "undefined") return;
  for (const node of Array.from(document.querySelectorAll("video, audio"))) {
    const media = node as HTMLMediaElement;
    if (!media.paused) media.pause();
  }
}
