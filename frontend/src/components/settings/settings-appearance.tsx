import { useEffect, useState } from "react";
import { motion } from "framer-motion";
import { Check, Monitor, Moon, Palette, Pipette, Sun, Type } from "lucide-react";
import { SKINS, currentSkinId, customAccent, selectCustomAccent, selectSkin } from "@/lib/theme-skins";
import { useAppStore } from "@/stores/app-store";
import { cn } from "@/lib/utils";
import type { ThemeMode, FontSizeMode } from "@/types";
import type { SavingFields, SettingsField, SettingStatus } from "./settings-utils";
import { SettingGroup } from "./settings-components";
import { PlaybackSettingsGroup, TrayMinimizeRow } from "./settings-extra";

interface SettingsAppearanceTabProps {
  theme: ThemeMode;
  fontSize: FontSizeMode;
  savingFields: SavingFields;
  fieldStatus: (field: SettingsField) => SettingStatus | undefined;
  handleThemeChange: (value: ThemeMode) => void;
  handleFontSizeChange: (value: FontSizeMode) => void;
}

export function SettingsAppearanceTab({
  theme,
  fontSize = "medium",
  savingFields,
  fieldStatus,
  handleThemeChange,
  handleFontSizeChange,
}: SettingsAppearanceTabProps) {
  return (
    <div className="space-y-4">
      <SettingGroup icon={Palette} label="外观主题" status={fieldStatus("theme")}>
        <div className="flex gap-1 p-1 rounded-[10px] bg-white/[0.02] border border-white/[0.04]">
          {(
            [
              { value: "light", icon: Sun, label: "亮色" },
              { value: "dark", icon: Moon, label: "暗色" },
              { value: "auto", icon: Monitor, label: "系统" },
            ] as const
          ).map(({ value, icon: Icon, label }) => (
            <button
              key={value}
              onClick={() => void handleThemeChange(value as ThemeMode)}
              disabled={savingFields.theme}
              className={cn(
                "relative flex-1 flex items-center justify-center gap-1.5 h-8.5 rounded-[8px] text-[0.78rem] font-semibold transition-all duration-200 cursor-pointer",
                savingFields.theme && "cursor-wait opacity-75",
                theme === value
                  ? "text-text"
                  : "text-text-muted hover:text-text-secondary"
              )}
            >
              {theme === value && (
                <motion.div
                  layoutId="theme-tab-bg"
                  className="absolute inset-0 rounded-[8px] bg-accent/[0.1] shadow-[0_0_12px_rgba(254,44,85,0.04)]"
                  transition={{ type: "spring", stiffness: 400, damping: 30 }}
                />
              )}
              <Icon className="relative w-3.5 h-3.5" />
              <span className="relative">{label}</span>
            </button>
          ))}
        </div>
      </SettingGroup>

      <SkinPicker />

      <PlaybackSettingsGroup />
      <TrayMinimizeRow />

      <SettingGroup icon={Type} label="字体大小" status={fieldStatus("font_size" as SettingsField)}>
        <div className="flex gap-1 p-1 rounded-[10px] bg-white/[0.02] border border-white/[0.04]">
          {(
            [
              { value: "small", label: "较小" },
              { value: "medium", label: "默认" },
              { value: "large", label: "较大" },
              { value: "xlarge", label: "超大" },
            ] as const
          ).map(({ value, label }) => (
            <button
              key={value}
              onClick={() => void handleFontSizeChange(value as FontSizeMode)}
              className={cn(
                "relative flex-1 flex items-center justify-center h-8.5 rounded-[8px] text-[0.78rem] font-semibold transition-all duration-200 cursor-pointer",
                fontSize === value
                  ? "text-text"
                  : "text-text-muted hover:text-text-secondary"
              )}
            >
              {fontSize === value && (
                <motion.div
                  layoutId="font-tab-bg"
                  className="absolute inset-0 rounded-[8px] bg-accent/[0.1] shadow-[0_0_12px_rgba(254,44,85,0.04)]"
                  transition={{ type: "spring", stiffness: 400, damping: 30 }}
                />
              )}
              <span className="relative">{label}</span>
            </button>
          ))}
        </div>
      </SettingGroup>
    </div>
  );
}

/** 主题皮肤：多套配色 + 自定义强调色，CSS 变量即时切换并持久化 */
function SkinPicker() {
  const [skinId, setSkinId] = useState(currentSkinId());
  const [custom, setCustom] = useState(customAccent());
  const setTheme = useAppStore((s) => s.setTheme);

  useEffect(() => {
    const sync = () => { setSkinId(currentSkinId()); setCustom(customAccent()); };
    window.addEventListener("doucang-skin-change", sync);
    return () => window.removeEventListener("doucang-skin-change", sync);
  }, []);

  const pick = (id: string) => {
    selectSkin(id);
    setSkinId(id);
    // 深色皮肤同时切到暗色模式，保证背景一致
    if (id === "dark") setTheme("dark");
  };

  return (
    <SettingGroup icon={Palette} label="主题皮肤">
      <div className="grid grid-cols-3 gap-2 sm:grid-cols-6">
        {SKINS.map((skin) => (
          <button
            key={skin.id}
            type="button"
            onClick={() => pick(skin.id)}
            className={cn(
              "flex flex-col items-center gap-1.5 rounded-[13px] border px-2 py-3 transition-all cursor-pointer",
              skinId === skin.id
                ? "border-accent bg-accent-soft"
                : "border-border bg-white/[0.02] hover:border-border-strong"
            )}
          >
            <span
              className="flex h-8 w-8 items-center justify-center rounded-full text-white shadow-md"
              style={{ background: skin.forceDark ? `linear-gradient(135deg, #050508 55%, ${skin.accent} 55%)` : skin.accent }}
            >
              {skinId === skin.id && <Check className="h-4 w-4 drop-shadow" />}
            </span>
            <span className={cn("text-[0.72rem] font-semibold", skinId === skin.id ? "text-accent" : "text-text-muted")}>
              {skin.label}
            </span>
          </button>
        ))}
      </div>
      <div className="mt-3 flex flex-wrap items-center gap-3 rounded-[13px] border border-border bg-white/[0.02] px-3.5 py-3">
        <Pipette className="h-4 w-4 text-accent" />
        <span className="text-[0.8rem] font-semibold text-text">自定义强调色</span>
        <label className="relative flex h-9 w-14 cursor-pointer items-center justify-center overflow-hidden rounded-[10px] border border-border-strong" style={{ background: custom }}>
          <input
            type="color"
            value={custom}
            aria-label="选择自定义强调色"
            className="absolute inset-0 h-full w-full cursor-pointer opacity-0"
            onChange={(e) => {
              setCustom(e.target.value);
              selectCustomAccent(e.target.value);
              setSkinId("custom");
            }}
          />
          {skinId === "custom" && <Check className="h-4 w-4 text-white drop-shadow" />}
        </label>
        <span className="font-mono text-[0.74rem] uppercase text-text-muted">{custom}</span>
        <span className="text-[0.72rem] text-text-muted">选色即时生效，刷新后保持</span>
      </div>
    </SettingGroup>
  );
}
