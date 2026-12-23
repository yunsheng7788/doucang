import { useCallback, useEffect, useState } from "react";
import { BellPlus, Download, Loader2, Play, Radar, RefreshCw, Search, Trash2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { useAppStore } from "@/stores/app-store";
import { useSearchStore } from "@/stores/search-store";
import { useDownloads } from "@/hooks/use-downloads";
import { mediaProxyUrl } from "@/lib/tauri";
import {
  checkSubscriptionsNow, fmtAgo, fmtDateTime, getSubscriptions, removeSubscription,
  saveSubscriptionSettings, type NewWork, type SubSettings, type Subscription,
} from "@/lib/v12-api";
import { Avatar, ConfirmHost, EmptyBox, ErrorBanner, PageHeader, RiskHint, Toggle, toastErr, toastOk, type ConfirmReq } from "./shared";

const INTERVALS = [15, 30, 60, 120, 360, 720, 1440];

export function SubscriptionsView() {
  const setView = useAppStore((s) => s.setView);
  const openUser = useSearchStore((s) => s.openUser);
  const { downloadVideo } = useDownloads();
  const [items, setItems] = useState<Subscription[]>([]);
  const [settings, setSettings] = useState<SubSettings>({ enabled: true, interval_minutes: 60, auto_download: true });
  const [newWorks, setNewWorks] = useState<NewWork[]>([]);
  const [loading, setLoading] = useState(false);
  const [checking, setChecking] = useState(false);
  const [savingSettings, setSavingSettings] = useState(false);
  const [error, setError] = useState("");
  const [confirm, setConfirm] = useState<ConfirmReq | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const data = await getSubscriptions();
      setItems(data.items);
      setSettings(data.settings);
      if (data.newWorks.length) setNewWorks(data.newWorks);
      setError("");
    } catch (e) {
      setError(e instanceof Error ? e.message : "加载订阅失败");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => { void load(); }, [load]);

  const saveSettings = async (patch: Partial<SubSettings>) => {
    const next = { ...settings, ...patch };
    setSettings(next);
    setSavingSettings(true);
    try {
      await saveSubscriptionSettings(next);
      toastOk("订阅设置已保存");
    } catch (e) {
      toastErr(e, "保存设置失败");
      void load();
    } finally {
      setSavingSettings(false);
    }
  };

  const toggleAutoDownload = async (sub: Subscription, value: boolean) => {
    setItems((cur) => cur.map((i) => (i.id === sub.id ? { ...i, auto_download: value } : i)));
    try {
      await saveSubscriptionSettings({ ...settings, sec_uid: sub.sec_uid, auto_download: value });
    } catch (e) {
      toastErr(e, "保存失败");
      setItems((cur) => cur.map((i) => (i.id === sub.id ? { ...i, auto_download: !value } : i)));
    }
  };

  const checkNow = async () => {
    if (checking) return;
    setChecking(true);
    try {
      const res = await checkSubscriptionsNow();
      if (res.newWorks.length) setNewWorks(res.newWorks);
      toastOk(res.message || (res.newWorks.length ? `发现 ${res.newWorks.length} 个新作` : "检查完成，暂无新作"));
      await load();
    } catch (e) {
      toastErr(e, "检查失败");
    } finally {
      setChecking(false);
    }
  };

  const totalNew = items.reduce((n, i) => n + i.new_count, 0);

  return (
    <div className="mx-auto w-full max-w-[1120px]">
      <PageHeader icon={Radar} title="订阅监控" desc="订阅作者后定时检查新作，可自动下载到本地">
        {totalNew > 0 && <Badge variant="default">{totalNew} 个新作</Badge>}
        <Button variant="outline" size="sm" onClick={() => void load()} disabled={loading}>
          <RefreshCw className={loading ? "h-3.5 w-3.5 animate-spin" : "h-3.5 w-3.5"} /> 刷新
        </Button>
        <Button size="sm" onClick={() => void checkNow()} disabled={checking || items.length === 0}>
          {checking ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Play className="h-3.5 w-3.5" />}
          立即检查
        </Button>
      </PageHeader>

      <ErrorBanner message={error} onRetry={() => void load()} />

      {/* 设置卡 */}
      <section className="mb-4 rounded-[18px] border border-border bg-surface-solid/70 p-4 shadow-[var(--shadow-sm)]">
        <div className="flex flex-wrap items-center gap-x-8 gap-y-3">
          <label className="flex items-center gap-2.5 text-[0.82rem] font-semibold text-text">
            <Toggle checked={settings.enabled} disabled={savingSettings} label="订阅监控总开关"
              onChange={(v) => void saveSettings({ enabled: v })} />
            总开关{settings.enabled ? "（已开启）" : "（已关闭）"}
          </label>
          <label className="flex items-center gap-2.5 text-[0.82rem] font-semibold text-text">
            检查间隔
            <select
              value={INTERVALS.includes(settings.interval_minutes) ? settings.interval_minutes : 60}
              disabled={savingSettings}
              onChange={(e) => void saveSettings({ interval_minutes: Number(e.target.value) })}
              className="h-9 rounded-[10px] border border-border bg-background-soft px-2.5 text-[0.8rem] text-text outline-none focus:border-accent"
            >
              {INTERVALS.map((m) => (
                <option key={m} value={m}>{m < 60 ? `${m} 分钟` : m === 60 ? "1 小时" : `${m / 60} 小时`}</option>
              ))}
            </select>
          </label>
          <label className="flex items-center gap-2.5 text-[0.82rem] font-semibold text-text">
            <Toggle checked={settings.auto_download} disabled={savingSettings} label="新作自动下载（默认）"
              onChange={(v) => void saveSettings({ auto_download: v })} />
            新作自动下载（默认）
          </label>
        </div>
        <RiskHint className="mt-3" text="检查间隔过短、订阅作者过多会增加请求频率，可能触发抖音风控。建议间隔 ≥ 30 分钟；自动下载只下载检查到的新作。" />
      </section>

      {/* 订阅列表 */}
      {loading && items.length === 0 ? (
        <div className="flex items-center justify-center gap-2 py-16 text-[0.85rem] text-text-muted">
          <Loader2 className="h-4 w-4 animate-spin" /> 正在加载订阅…
        </div>
      ) : items.length === 0 && !error ? (
        <EmptyBox
          title="还没有订阅任何作者"
          desc="在搜索结果、用户主页、点赞作者或视频详情里点「订阅」按钮，即可把作者加入这里监控新作。"
          action={<Button size="sm" onClick={() => setView("search")}><Search className="h-3.5 w-3.5" /> 去搜索作者</Button>}
        />
      ) : (
        <div className="grid grid-cols-[repeat(auto-fill,minmax(320px,1fr))] gap-3">
          {items.map((sub) => (
            <div key={sub.id} className="rounded-[18px] border border-border bg-surface-solid/70 p-4 shadow-[var(--shadow-sm)]">
              <div className="flex items-center gap-3">
                <button type="button" className="shrink-0 cursor-pointer" title="进入作者主页"
                  onClick={() => sub.sec_uid && void openUser({ sec_uid: sub.sec_uid, nickname: sub.nickname } as never)}>
                  <Avatar src={sub.avatar} name={sub.nickname} className="h-12 w-12" />
                </button>
                <div className="min-w-0 flex-1">
                  <div className="flex items-center gap-2">
                    <span className="truncate text-[0.9rem] font-semibold text-text">{sub.nickname}</span>
                    {sub.new_count > 0 && <Badge variant="default" size="sm">新作 {sub.new_count}</Badge>}
                  </div>
                  <div className="truncate text-[0.72rem] text-text-muted">
                    {sub.unique_id ? `@${sub.unique_id} · ` : ""}上次检查：{sub.last_checked_at ? `${fmtAgo(sub.last_checked_at)}（${fmtDateTime(sub.last_checked_at)}）` : "从未"}
                  </div>
                  {sub.last_error && <div className="truncate text-[0.7rem] text-danger" title={sub.last_error}>{sub.last_error}</div>}
                </div>
                <button
                  type="button" title="取消订阅" aria-label="取消订阅"
                  className="flex h-8 w-8 shrink-0 items-center justify-center rounded-[9px] text-text-muted transition-colors hover:bg-danger-soft hover:text-danger cursor-pointer"
                  onClick={() => setConfirm({
                    title: `取消订阅 ${sub.nickname}？`,
                    description: <p>之后不再检查该作者的新作，已下载的文件不受影响。</p>,
                    actionLabel: "取消订阅", danger: true,
                    onConfirm: async () => {
                      await removeSubscription(sub);
                      setItems((cur) => cur.filter((i) => i.id !== sub.id));
                      toastOk("已取消订阅");
                    },
                  })}
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </div>
              <div className="mt-3 flex items-center justify-between border-t border-border/60 pt-3">
                <span className="text-[0.78rem] text-text-secondary">自动下载新作</span>
                <Toggle checked={sub.auto_download} label={`${sub.nickname} 自动下载`}
                  onChange={(v) => void toggleAutoDownload(sub, v)} />
              </div>
            </div>
          ))}
        </div>
      )}

      {/* 新作列表 */}
      {newWorks.length > 0 && (
        <section className="mt-6">
          <div className="mb-3 flex items-center gap-2">
            <BellPlus className="h-4 w-4 text-accent" />
            <h3 className="text-[0.92rem] font-semibold text-text">最近发现的新作</h3>
            <Badge variant="secondary">{newWorks.length} 个</Badge>
          </div>
          <div className="grid grid-cols-[repeat(auto-fill,minmax(210px,1fr))] gap-3">
            {newWorks.map((w, i) => (
              <div key={w.aweme_id || i} className="overflow-hidden rounded-[16px] border border-border bg-surface-solid/70 shadow-[var(--shadow-sm)]">
                <div className="relative aspect-[3/4] bg-black/30">
                  {w.cover ? (
                    <img src={mediaProxyUrl(w.cover, "image")} alt={w.title} className="h-full w-full object-cover" loading="lazy" />
                  ) : (
                    <div className="flex h-full items-center justify-center text-text-muted"><Radar className="h-8 w-8" /></div>
                  )}
                  {w.downloaded && (
                    <span className="absolute left-2 top-2 rounded-full bg-success px-2 py-0.5 text-[0.64rem] font-bold text-white">已下载</span>
                  )}
                </div>
                <div className="p-3">
                  <p className="line-clamp-2 min-h-[36px] text-[0.78rem] leading-snug text-text">{w.title}</p>
                  <div className="mt-1 truncate text-[0.7rem] text-text-muted">
                    {w.author ? `@${w.author}` : ""}{w.create_time ? ` · ${fmtAgo(w.create_time)}` : ""}
                  </div>
                  {w.video && !w.downloaded && (
                    <Button size="sm" variant="outline" className="mt-2.5 w-full" onClick={() => void downloadVideo(w.video!)}>
                      <Download className="h-3.5 w-3.5" /> 下载这个新作
                    </Button>
                  )}
                </div>
              </div>
            ))}
          </div>
        </section>
      )}

      <ConfirmHost req={confirm} onClose={() => setConfirm(null)} />
    </div>
  );
}
