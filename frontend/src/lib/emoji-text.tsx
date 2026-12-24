// 抖音表情码公共渲染（v1.4.0）：评论 / 通知 / 私信全域共用。
// 映射与后端 dm_v130.py 的 DOUYIN_EMOJI（v1.3.4 私信表情）保持一致并补齐
// [赞] 等常用码。渲染优先级：表情图片（后端下发 emoji 图片映射时）> Unicode
// 兜底 > 未知表情码原样保留（不吞字）。
import { Fragment, type ReactNode } from "react";
import { mediaProxyUrl } from "@/lib/tauri";

export const DOUYIN_EMOJI: Record<string, string> = {
  微笑: "😊", 撇嘴: "😒", 色: "😍", 发呆: "😳", 得意: "😏",
  流泪: "😢", 害羞: "☺️", 闭嘴: "🤐", 睡: "😴", 大哭: "😭",
  尴尬: "😅", 发怒: "😡", 调皮: "😜", 呲牙: "😁", 惊讶: "😲",
  难过: "😞", 酷: "😎", 冷汗: "😓", 抓狂: "😫", 吐: "🤮",
  偷笑: "🤭", 愉快: "🙂", 白眼: "🙄", 傲慢: "😤", 困: "🥱",
  惊恐: "😱", 流汗: "😅", 憨笑: "😄", 悠闲: "😌", 奋斗: "💪",
  咒骂: "🤬", 疑问: "🤔", 嘘: "🤫", 晕: "😵‍💫", 衰: "😩",
  骷髅: "💀", 敲打: "🔨", 再见: "👋", 擦汗: "😓", 抠鼻: "👃",
  鼓掌: "👏", 糗大了: "😬", 坏笑: "😏", 左哼哼: "😤",
  右哼哼: "😤", 哈欠: "🥱", 鄙视: "😒", 委屈: "🥺",
  快哭了: "😢", 阴险: "😈", 亲亲: "😘", 吓: "😨", 可怜: "🥺",
  菜刀: "🔪", 西瓜: "🍉", 啤酒: "🍺", 篮球: "🏀", 乒乓: "🏓",
  咖啡: "☕", 饭: "🍚", 猪头: "🐷", 玫瑰: "🌹", 凋谢: "🥀",
  嘴唇: "👄", 爱心: "❤️", 心碎: "💔", 蛋糕: "🎂", 闪电: "⚡",
  炸弹: "💣", 刀: "🔪", 足球: "⚽", 瓢虫: "🐞", 便便: "💩",
  月亮: "🌙", 太阳: "☀️", 礼物: "🎁", 拥抱: "🤗", 强: "👍",
  弱: "👎", 握手: "🤝", 胜利: "✌️", 抱拳: "🙏", 勾引: "👆",
  拳头: "👊", 差劲: "👎", 爱你: "🤟", NO: "🙅", OK: "👌",
  爱情: "💑", 飞吻: "😘", 跳跳: "💃", 发抖: "🥶", 怄火: "😤",
  转圈: "🌀", 磕头: "🙇", 回头: "↩️", 跳绳: "🤸", 挥手: "👋",
  激动: "🤩", 街舞: "💃", 献吻: "😘", 黑脸: "🌚", 捂脸: "🤦",
  奸笑: "😏", 机智: "🤓", 皱眉: "😟", 耶: "✌️", 吃瓜: "🍉",
  哈士奇: "🐶", 柠檬: "🍋", 狗头: "🐶", 狗: "🐶", 猫: "🐱",
  裂开: "🫠", 融化: "🫠", 翻白眼: "🙄", 无语: "😑", 汗: "💦",
  泪奔: "😭", 笑哭: "😂", 大笑: "😆", 开心: "😄", 生气: "😠",
  思考: "🤔", 点赞: "👍", 比心: "🫰", 打call: "📣", "666": "6️⃣",
  玫瑰花: "🌹", 红包: "🧧", 烟花: "🎆", 福: "🧧", 喜: "🎊",
  // v1.4.0 补齐：评论/通知里高频出现、旧映射缺失的表情码
  赞: "👍", 棒: "👍", 给力: "💪", 抱抱: "🤗", 么么哒: "😘",
  晚安: "🌙", 早安: "☀️", 干杯: "🍻", 庆祝: "🎉", 生日快乐: "🎂",
  恭喜发财: "🧧", 发财: "💰", 钱: "💰", 钻石: "💎", 火: "🔥",
  雪花: "❄️", 雨: "🌧️", 云: "☁️", 星星: "⭐", 彩虹: "🌈",
  哭: "😭", 笑: "😄", 怒: "😡", 怕: "😨", 累: "😩",
  饿: "🤤", 馋: "🤤", 晕倒: "😵", 吐血: "🤮", 喷血: "🤮",
  斜眼笑: "😏", 坏笑脸: "😏", 白眼翻: "🙄", 摊手: "🤷",
  耸肩: "🤷", 扶额: "🤦", 摸头: "🫳", 拍手: "👏", 拜拜: "👋",
  停: "✋", 嘘声: "🤫", 安静: "🤫", 闭嘴巴: "🤐", 思考脸: "🤔",
};

const EMOJI_CODE_RE = /\[([^\[\]]{1,8})\]/g;

/** 纯文本版：把 [表情名] 替换为 Unicode；未知码原样保留。用于预览/标题等非 JSX 场景。 */
export function renderEmojiText(text: unknown): string {
  const raw = text === null || text === undefined ? "" : String(text);
  if (!raw.includes("[")) return raw;
  return raw.replace(EMOJI_CODE_RE, (whole, name: string) => DOUYIN_EMOJI[name] || whole);
}

/** 后端可能下发的表情图片映射：{ 表情名: url } 或 [{name, url}] 等形状，防御式归一。 */
export type EmojiImageMap = Record<string, string>;

export function normalizeEmojiImages(value: unknown): EmojiImageMap {
  const map: EmojiImageMap = {};
  if (!value) return map;
  const put = (name: unknown, url: unknown) => {
    const key = String(name || "").trim().replace(/^\[|\]$/g, "");
    const href = typeof url === "string" ? url.trim() : "";
    if (key && href && !map[key]) map[key] = href;
  };
  if (Array.isArray(value)) {
    for (const item of value) {
      if (!item || typeof item !== "object") continue;
      const record = item as Record<string, unknown>;
      put(
        record.name ?? record.emoji_name ?? record.text ?? record.desc,
        record.url ?? record.image_url ?? record.emoji_url ?? record.sticker_url ??
          record.animate_url ?? record.static_url
      );
    }
    return map;
  }
  if (typeof value === "object") {
    for (const [name, url] of Object.entries(value as Record<string, unknown>)) {
      if (typeof url === "string") put(name, url);
      else if (url && typeof url === "object") {
        const record = url as Record<string, unknown>;
        put(name, record.url ?? record.image_url ?? record.emoji_url);
      }
    }
  }
  return map;
}

interface EmojiTextProps {
  text?: unknown;
  /** 表情图片映射（图片优先于 Unicode）；传后端原始字段即可，内部归一。 */
  emojiImages?: unknown;
  className?: string;
  /** 表情图片尺寸 class，默认与文字同高。 */
  imageClassName?: string;
}

/**
 * 把文本里的 [玫瑰][赞][黑脸] 等表情码渲染为表情图片（优先）或 Unicode。
 * 普通文本原样输出，未知表情码保留原文。
 */
export function EmojiText({ text, emojiImages, className, imageClassName }: EmojiTextProps) {
  const raw = text === null || text === undefined ? "" : String(text);
  if (!raw) return null;
  if (!raw.includes("[")) return <span className={className}>{raw}</span>;

  const images = normalizeEmojiImages(emojiImages);
  const parts: ReactNode[] = [];
  let lastIndex = 0;
  let key = 0;
  for (const match of raw.matchAll(EMOJI_CODE_RE)) {
    const name = match[1];
    const imageUrl = images[name];
    const unicode = DOUYIN_EMOJI[name];
    if (!imageUrl && !unicode) continue; // 未知码：留在普通文本里原样显示
    const start = match.index ?? 0;
    if (start > lastIndex) parts.push(raw.slice(lastIndex, start));
    if (imageUrl) {
      parts.push(
        <img
          key={key++}
          src={mediaProxyUrl(imageUrl, "image")}
          alt={`[${name}]`}
          title={`[${name}]`}
          loading="lazy"
          className={
            imageClassName ||
            "mx-0.5 inline-block h-[1.35em] w-[1.35em] align-[-0.3em] object-contain"
          }
          onError={(event) => {
            // 图片加载失败时退回 Unicode，不留破图
            const node = event.currentTarget;
            node.replaceWith(document.createTextNode(unicode || `[${name}]`));
          }}
        />
      );
    } else {
      parts.push(
        <span key={key++} title={`[${name}]`} role="img" aria-label={name}>
          {unicode}
        </span>
      );
    }
    lastIndex = start + match[0].length;
  }
  if (parts.length === 0) return <span className={className}>{raw}</span>;
  if (lastIndex < raw.length) parts.push(raw.slice(lastIndex));
  return (
    <span className={className}>
      {parts.map((part, index) => (
        <Fragment key={index}>{part}</Fragment>
      ))}
    </span>
  );
}
