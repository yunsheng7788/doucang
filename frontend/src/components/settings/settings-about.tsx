import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";
import { openExternalUrl } from "@/lib/tauri";
import { GITHUB_URL } from "@/lib/app-config";
import {
  ExternalLink,
  Info,
  Network,
  RefreshCw,
  Users,
} from "lucide-react";
import { useEffect, useState } from "react";
import type { UpdateInfo, UpdateStatus } from "@/stores/app-store";
import { SettingGroup } from "./settings-components";
import { AutoCheckUpdateRow, CacheSettingsGroup } from "./settings-extra";

function formatBytes(bytes?: number) {
  if (!bytes || bytes <= 0) return "";
  const units = ["B", "KB", "MB", "GB"];
  let value = bytes;
  let unitIndex = 0;
  while (value >= 1024 && unitIndex < units.length - 1) {
    value /= 1024;
    unitIndex++;
  }
  return `${value.toFixed(unitIndex === 0 ? 0 : 1)} ${units[unitIndex]}`;
}

function formatMB(bytes?: number) {
  return `${(Math.max(0, bytes || 0) / 1024 / 1024).toFixed(1)} MB`;
}

function formatSpeedMBps(bytesPerSecond?: number) {
  return `${(Math.max(0, bytesPerSecond || 0) / 1024 / 1024).toFixed(1)} MB/s`;
}

const UPDATE_PHASE_LABELS: Record<string, string> = {
  downloading: "下载中",
  verifying: "校验中",
  applying: "正在静默安装并重启…",
};

interface SettingsAboutTabProps {
  appVersion: string;
  updateStatus: UpdateStatus;
  updateMessage: string;
  updateInfo: UpdateInfo | null;
  updateProgress: number;
  updateDownloadedBytes?: number;
  updateTotalBytes?: number;
  updateSpeedBps?: number;
  updateProgressStatus?: string;
  updateProgressMessage?: string;
  updateCanRestart: boolean;
  /** 当前下载源（后端 source_label，空则不显示） */
  updateSourceLabel?: string;
  handleCheckUpdate: () => void;
  handleDownloadUpdate: () => void;
  handleRestart: () => void;
  updateProxy: string;
  savingProxy: boolean;
  handleSaveUpdateProxy: (proxy: string | null) => Promise<boolean>;
}

export function SettingsAboutTab({
  appVersion,
  updateStatus,
  updateMessage,
  updateInfo,
  updateProgress,
  updateDownloadedBytes = 0,
  updateTotalBytes = 0,
  updateSpeedBps = 0,
  updateProgressStatus = "",
  updateProgressMessage = "",
  updateCanRestart,
  updateSourceLabel = "",
  handleCheckUpdate,
  handleDownloadUpdate,
  handleRestart,
  updateProxy,
  savingProxy,
  handleSaveUpdateProxy,
}: SettingsAboutTabProps) {
  const [proxyOpen, setProxyOpen] = useState(false);
  const [proxyDraft, setProxyDraft] = useState(updateProxy);
  const [proxyError, setProxyError] = useState("");

  useEffect(() => {
    if (proxyOpen) {
      setProxyDraft(updateProxy);
      setProxyError("");
    }
  }, [proxyOpen, updateProxy]);

  const saveProxy = async (value: string | null) => {
    const nextProxy = (value || "").trim();
    if (
      nextProxy &&
      !nextProxy.startsWith("http://") &&
      !nextProxy.startsWith("https://")
    ) {
      setProxyError("代理地址需要以 http:// 或 https:// 开头");
      return;
    }
    const saved = await handleSaveUpdateProxy(nextProxy || null);
    if (saved) setProxyOpen(false);
  };

  const updatePhase = updateProgressStatus || "downloading";
  const updatePhaseLabel = UPDATE_PHASE_LABELS[updatePhase] || updateProgressMessage || "下载中";
  const updateTotal = updateTotalBytes || updateInfo?.asset_size || 0;
  const updateDownloaded = updateTotal > 0
    ? Math.min(updateDownloadedBytes, updateTotal)
    : updateDownloadedBytes;
  const clampedProgress = Math.max(0, Math.min(100, updateProgress));
  const sourceLabel = (updateSourceLabel || updateInfo?.source_label || "").trim();

  return (
    <div className="space-y-4">
      <SettingGroup icon={Info} label="关于">
        <div className="space-y-3">
          <div className="flex items-center justify-between py-2 px-3 rounded-[8px] bg-white/[0.02] border border-white/[0.04]">
            <span className="text-[0.78rem] text-text-muted">当前版本</span>
            <span className="text-[0.78rem] text-text font-mono font-semibold">
              {appVersion ? `v${appVersion}` : "读取中"}
            </span>
          </div>

          {updateMessage && (
            <div
              className={cn(
                "rounded-[8px] border px-3 py-1.5 text-[0.72rem]",
                updateStatus === "error"
                  ? "border-white/[0.06] bg-danger-soft text-danger"
                  : updateStatus === "available" || updateStatus === "manual_only"
                    ? "border-info/20 bg-info/10 text-info"
                    : updateStatus === "ready"
                      ? "border-success/20 bg-success-soft text-success"
                      : "border-border bg-white/[0.02] text-text-muted"
              )}
            >
              {updateMessage}
            </div>
          )}

          {updateInfo?.notes && (
            <div className="max-h-[140px] overflow-y-auto rounded-[8px] border border-border bg-white/[0.01] p-2.5 text-[0.7rem] leading-relaxed text-text-secondary whitespace-pre-wrap font-mono">
              {updateInfo.notes}
            </div>
          )}

          {updateInfo?.asset_name && updateStatus === "available" && (
            <div className="flex items-center justify-between gap-3 rounded-[8px] border border-border bg-white/[0.02] px-3 py-1.5 text-[0.7rem] text-text-muted">
              <span className="min-w-0 truncate">
                {updateInfo.asset_name}
                {sourceLabel && <span className="text-text-muted"> · 下载源 {sourceLabel}</span>}
              </span>
              {formatBytes(updateInfo.asset_size) && (
                <span className="shrink-0 font-mono">{formatBytes(updateInfo.asset_size)}</span>
              )}
            </div>
          )}

          {updateStatus === "downloading" && (
            <div className="rounded-[8px] bg-white/[0.02] border border-white/[0.04] p-3">
              <div className="mb-1 flex items-center justify-between text-[0.68rem] text-text-muted">
                <span>{updatePhaseLabel}</span>
                <span className="font-mono">{Math.round(clampedProgress)}%</span>
              </div>
              <div className="h-1.5 overflow-hidden rounded-full bg-white/[0.08]">
                <div className="h-full rounded-full bg-accent transition-[width]" style={{ width: `${clampedProgress}%` }} />
              </div>
              <div className="mt-1.5 flex items-center justify-between gap-3 text-[0.68rem] text-text-muted">
                <span className="font-mono">
                  {formatMB(updateDownloaded)}
                  {updateTotal > 0 ? ` / ${formatMB(updateTotal)}` : ""}
                </span>
                {updatePhase === "downloading" && (
                  <span className="shrink-0 font-mono">{formatSpeedMBps(updateSpeedBps)}</span>
                )}
              </div>
              {sourceLabel && (
                <div className="mt-1 text-[0.68rem] text-text-muted">
                  当前下载源：<span className="font-semibold text-text-secondary">{sourceLabel}</span>
                </div>
              )}
              {updateProgressMessage && updateProgressMessage !== updatePhaseLabel && (
                <div className="mt-1 text-[0.68rem] text-text-muted">{updateProgressMessage}</div>
              )}
            </div>
          )}

          <AutoCheckUpdateRow />

          <div className="flex gap-2">
            <Button
              variant="outline"
              onClick={() => setProxyOpen(true)}
              className="h-9 rounded-[8px] px-3 text-[0.76rem] gap-1 cursor-pointer"
            >
              <Network className="w-3.5 h-3.5" />
              代理设置
            </Button>

            <Button
              variant="outline"
              onClick={handleCheckUpdate}
              disabled={updateStatus === "checking" || updateStatus === "downloading"}
              className="flex-1 h-9 rounded-[8px] text-[0.76rem] gap-1 cursor-pointer"
            >
              <RefreshCw className={cn("w-3.5 h-3.5", updateStatus === "checking" && "animate-spin")} />
              {updateStatus === "checking" ? "检查中" : "检查新版本"}
            </Button>

            {updateStatus === "available" && (
              <Button
                variant="default"
                onClick={handleDownloadUpdate}
                className="flex-1 h-9 rounded-[8px] text-[0.76rem] gap-1 cursor-pointer"
              >
                <RefreshCw className="w-3.5 h-3.5" />
                下载安装更新
              </Button>
            )}

            {updateStatus === "manual_only" && (
              <Button
                variant="default"
                onClick={() => void openExternalUrl(updateInfo?.html_url || GITHUB_URL)}
                className="flex-1 h-9 rounded-[8px] text-[0.76rem] gap-1 cursor-pointer"
              >
                <RefreshCw className="w-3.5 h-3.5" />
                打开 Release 页面
              </Button>
            )}

            {updateStatus === "ready" && updateCanRestart && (
              <Button
                variant="default"
                onClick={handleRestart}
                className="flex-1 h-9 rounded-[8px] text-[0.76rem] gap-1 cursor-pointer"
              >
                <RefreshCw className="w-3.5 h-3.5" />
                立即重启升级
              </Button>
            )}
          </div>
        </div>
      </SettingGroup>

      <CacheSettingsGroup />

      <Dialog open={proxyOpen} onOpenChange={setProxyOpen}>
        <DialogContent className="max-w-[460px]">
          <DialogHeader>
            <DialogTitle>更新代理设置</DialogTitle>
            <DialogDescription>
              留空时使用系统或环境变量代理；填写后检查更新和下载更新会优先使用该代理。
            </DialogDescription>
          </DialogHeader>

          <div className="space-y-2 pt-2">
            <Input
              value={proxyDraft}
              onChange={(event) => {
                setProxyDraft(event.target.value);
                setProxyError("");
              }}
              placeholder="http://127.0.0.1:7890"
              spellCheck={false}
              className="font-mono"
            />
            {proxyError ? (
              <div className="text-[0.72rem] text-danger">{proxyError}</div>
            ) : (
              <div className="text-[0.72rem] text-text-muted">
                支持 http:// 和 https:// 代理，例如 http://127.0.0.1:7890
              </div>
            )}
          </div>

          <DialogFooter>
            <Button
              type="button"
              variant="outline"
              onClick={() => void saveProxy(null)}
              disabled={savingProxy}
            >
              清空
            </Button>
            <Button
              type="button"
              onClick={() => void saveProxy(proxyDraft)}
              disabled={savingProxy}
            >
              {savingProxy ? "保存中" : "保存"}
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>

      <SettingGroup icon={Users} label="交流与支持">
        <div className="space-y-3.5">
          {/* Free notice / GitHub support card */}
          <div className="flex items-center justify-between gap-3 p-3 rounded-xl bg-white/[0.02] border border-white/[0.04] backdrop-blur-xl">
            <div className="flex items-center gap-2.5 min-w-0">
              <svg className="w-5 h-5 text-accent shrink-0" viewBox="0 0 24 24" fill="currentColor">
                <path fillRule="evenodd" clipRule="evenodd" d="M12 2C6.477 2 2 6.484 2 12.017c0 4.425 2.865 8.18 6.839 9.504.5.092.682-.217.682-.483 0-.237-.008-.868-.013-1.703-2.782.605-3.369-1.343-3.369-1.343-.454-1.158-1.11-1.466-1.11-1.466-.908-.62.069-.608.069-.608 1.003.07 1.531 1.032 1.531 1.032.892 1.53 2.341 1.088 2.91.832.092-.647.35-1.088.636-1.338-2.22-.253-4.555-1.113-4.555-4.951 0-1.093.39-1.988 1.029-2.688-.103-.253-.446-1.272.098-2.65 0 0 .84-.27 2.75 1.026A9.564 9.564 0 0112 6.844c.85.004 1.705.115 2.504.337 1.909-1.296 2.747-1.027 2.747-1.027.546 1.379.202 2.398.1 2.651.64.7 1.028 1.595 1.028 2.688 0 3.848-2.339 4.695-4.566 4.943.359.309.678.92.678 1.855 0 1.338-.012 2.419-.012 2.747 0 .268.18.58.688.482C19.138 20.193 22 16.44 22 12.017 22 6.484 17.522 2 12 2z" />
              </svg>
              <div className="min-w-0">
                <div className="text-[0.78rem] font-bold text-text">抖藏完全免费</div>
                <div className="text-[0.68rem] text-text-muted mt-0.5 truncate">
                  谨防收费倒卖；合法合规使用，账号风险需自行承担
                </div>
              </div>
            </div>
            <button
              type="button"
              onClick={() => void openExternalUrl(GITHUB_URL)}
              className="shrink-0 h-7 px-3 text-[0.68rem] font-bold rounded-lg bg-accent text-white hover:bg-accent-hover transition-colors active:scale-95 cursor-pointer"
            >
              前往 GitHub
            </button>
          </div>

          {/* 作者抖音主页 */}
          <div className="flex items-center justify-between gap-3 p-3 rounded-xl bg-white/[0.02] border border-white/[0.04] backdrop-blur-xl">
            <div className="flex items-center gap-2.5 min-w-0">
              <span className="flex h-5 w-5 shrink-0 items-center justify-center rounded-md bg-accent text-[0.62rem] font-black text-white">
                抖
              </span>
              <div className="min-w-0">
                <div className="text-[0.78rem] font-bold text-text">作者抖音主页</div>
                <div className="text-[0.68rem] text-text-muted mt-0.5 truncate">
                  抖音号 ys1412 · 关注作者看更新动态
                </div>
              </div>
            </div>
            <button
              type="button"
              onClick={() => void openExternalUrl("https://www.douyin.com/user/MS4wLjABAAAAeJ9hryRbUInHbd5lKKjgsAVlhVxyKKUAYfuq8SufwRI")}
              className="flex shrink-0 items-center gap-1 h-7 px-3 text-[0.68rem] font-bold rounded-lg bg-accent text-white hover:bg-accent-hover transition-colors active:scale-95 cursor-pointer"
            >
              抖音主页
              <ExternalLink className="h-3 w-3" />
            </button>
          </div>

          <div className="p-3.5 rounded-xl bg-white/[0.02] border border-white/[0.04] backdrop-blur-xl">
            <div className="text-[0.78rem] font-bold text-text">非商用许可 · 仅供个人下载交流学习</div>
            <div className="text-[0.68rem] text-text-muted mt-1.5 leading-relaxed">
              抖藏 DouCang 完全免费，不存在付费版、激活码或会员解锁。界面部分源自
              better-douyin 公开壳，遵循其非商用许可（见仓库 LICENSE）：仅限个人学习、
              研究与交流使用，禁止商业分发、收费代下、托管服务、数据销售与账号营销获客。
              任何以出售安装包、激活码、会员权限等名义收费的行为均非授权，可能存在倒卖或诈骗风险。
              请自行遵守相关平台规则，因使用方式、账号环境、请求频率、平台策略变化等导致的
              账号异常、风控验证、限流、封禁等风险由使用者自行承担。问题与建议请到 GitHub 仓库反馈。
            </div>
          </div>
        </div>
      </SettingGroup>
    </div>
  );
}
