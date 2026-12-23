import iconUrl from "@/assets/icon.png";

interface ThemeLogoProps {
  label?: string;
  className?: string;
  style?: React.CSSProperties;
}

/** 抖藏品牌图标（深色圆角底 + 白色「藏」字，粉/青错位点缀 + 播放徽标）。 */
export function ThemeLogo({ label, className, style }: ThemeLogoProps) {
  return (
    <img
      src={iconUrl}
      alt={label || ""}
      aria-hidden={label ? undefined : true}
      draggable={false}
      className={className}
      style={{ borderRadius: "24%", boxShadow: "0 6px 18px rgba(254,44,85,0.22)", ...style }}
    />
  );
}
