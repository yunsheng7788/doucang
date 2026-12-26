// 主题皮肤：CSS 变量即时切换 + localStorage 持久化（刷新保持）。
// 强调色写入 :root 内联变量，覆盖 index.css @theme 的默认值，
// 所有 bg-accent / text-accent / border-accent 等工具类随之变化。
import { readString, writeString } from "./storage";

export interface SkinDef {
  id: string;
  label: string;
  accent: string;
  /** 深色皮肤：强制暗色背景 */
  forceDark?: boolean;
}

export const SKINS: SkinDef[] = [
  { id: "pink", label: "默认粉", accent: "#FE2C55" },
  { id: "cyan", label: "抖音青", accent: "#00C2CB" },
  { id: "purple", label: "紫罗兰", accent: "#7C5CFC" },
  { id: "green", label: "薄荷绿", accent: "#00B578" },
  { id: "orange", label: "活力橙", accent: "#FF7A1A" },
  { id: "dark", label: "深邃黑", accent: "#FE2C55", forceDark: true },
  { id: "glass", label: "幻彩玻璃", accent: "#FF3D7F", forceDark: true }, // v1.4.6 深色玻璃拟态
];

const SKIN_KEY = "doucang_skin";
const CUSTOM_KEY = "doucang_skin_custom_accent";

function hexToRgba(hex: string, alpha: number): string {
  const m = hex.replace("#", "");
  const full = m.length === 3 ? m.split("").map((c) => c + c).join("") : m;
  const n = parseInt(full, 16);
  if (!Number.isFinite(n) || full.length !== 6) return hex;
  return `rgba(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255}, ${alpha})`;
}
function lighten(hex: string, amt = 0.18): string {
  const m = hex.replace("#", "");
  const full = m.length === 3 ? m.split("").map((c) => c + c).join("") : m;
  const n = parseInt(full, 16);
  if (!Number.isFinite(n) || full.length !== 6) return hex;
  const mix = (c: number) => Math.round(c + (255 - c) * amt);
  const r = mix((n >> 16) & 255), g = mix((n >> 8) & 255), b = mix(n & 255);
  return `#${[r, g, b].map((c) => c.toString(16).padStart(2, "0")).join("")}`;
}

export function currentSkinId(): string {
  return readString(SKIN_KEY, "pink") || "pink";
}
export function customAccent(): string {
  return readString(CUSTOM_KEY, "#FE2C55") || "#FE2C55";
}

/** 桌面版标题栏跟随主题：通知 pywebview 调 DWM 染色（原生按钮保留）。
 *  caption=背景色，文字按亮暗，边框=强调色；网页版无 api 静默跳过。 */
function notifyTitlebar(accent: string, forceDark: boolean) {
  try {
    const api = (window as unknown as {
      pywebview?: { api?: { set_titlebar_theme?: (
        c: string, t: string, b: string, d: boolean) => void } };
    }).pywebview?.api;
    if (!api?.set_titlebar_theme) return;
    const light = !forceDark &&
      document.documentElement.dataset.theme === "light";
    api.set_titlebar_theme(
      light ? "#f5f5f7" : forceDark ? "#050508" : "#0e0e14",
      light ? "#1a1a22" : "#f2f2f5",
      accent,
      !light,
    );
  } catch { /* 降级不报错 */ }
}

export function applySkin(skinId: string, accentOverride?: string) {
  const root = document.documentElement;
  const skin = SKINS.find((s) => s.id === skinId);
  const accent = accentOverride || (skinId === "custom" ? customAccent() : skin?.accent || "#FE2C55");
  root.dataset.skin = skinId;
  root.style.setProperty("--color-accent", accent);
  root.style.setProperty("--color-accent-hover", lighten(accent));
  root.style.setProperty("--color-accent-soft", hexToRgba(accent, 0.1));
  root.style.setProperty("--color-accent-ring", hexToRgba(accent, 0.22));
  root.style.setProperty("--shadow-glow", `0 0 0 1px ${hexToRgba(accent, 0.22)}, 0 10px 30px ${hexToRgba(accent, 0.15)}`);
  if (skin?.forceDark) {
    delete root.dataset.theme;
    root.style.setProperty("--color-background", "#050508");
    root.style.setProperty("--color-background-soft", "#030305");
    root.style.setProperty("--color-surface-solid", "#0d0d13");
  } else {
    root.style.removeProperty("--color-background");
    root.style.removeProperty("--color-background-soft");
    root.style.removeProperty("--color-surface-solid");
  }
  notifyTitlebar(accent, !!skin?.forceDark);
}

export function selectSkin(skinId: string) {
  writeString(SKIN_KEY, skinId);
  applySkin(skinId);
  window.dispatchEvent(new CustomEvent("doucang-skin-change", { detail: skinId }));
}

export function selectCustomAccent(hex: string) {
  writeString(CUSTOM_KEY, hex);
  writeString(SKIN_KEY, "custom");
  applySkin("custom", hex);
  window.dispatchEvent(new CustomEvent("doucang-skin-change", { detail: "custom" }));
}

/** 启动时恢复皮肤（在 initTheme 之后调用，深色皮肤可覆盖亮色） */
export function initSkin() {
  applySkin(currentSkinId());
  // pywebview api 注入可能晚于首屏，ready 后补发一次标题栏染色
  window.addEventListener("pywebviewready", () => applySkin(currentSkinId()));
}
