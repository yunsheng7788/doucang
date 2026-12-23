import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Mic, Square, ShieldAlert, CheckCircle2, Lock, FolderOpen,
  Circle, Loader2, Zap, QrCode,
} from "lucide-react";
import qrcode from "qrcode-generator";

interface CaptureAudio {
  url: string; author: string; duration: number; cid: string;
  status: string; file: string; size: number; error: string; time: number;
}
interface CaptureHost { host: string; count: number; mitm_ok: boolean; locked: boolean; last: number; }
interface WizardStep { key: string; label: string; done: boolean; }
interface Wizard {
  steps: WizardStep[]; hint: string; phone_ip: string;
  cert_downloaded: boolean; auto_stop: boolean; auto_stopped: boolean;
}
interface CaptureStatus {
  success: boolean; running: boolean; port: number; mitm: boolean;
  lan_ip: string; cert_url: string; error: string;
  hosts: CaptureHost[]; locked_hosts: string[];
  audios: CaptureAudio[]; audio_count: number; message?: string;
  wizard?: Wizard;
}

async function api<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, body === undefined ? undefined : {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return (await res.json().catch(() => ({}))) as T;
}

/** 纯前端生成二维码 SVG（证书下载地址），不依赖网络。 */
function QrSvg({ text, size = 168 }: { text: string; size?: number }) {
  const cells = useMemo(() => {
    try {
      const qr = qrcode(0, "M");
      qr.addData(text);
      qr.make();
      const n = qr.getModuleCount();
      const out: string[] = [];
      for (let r = 0; r < n; r++)
        for (let c = 0; c < n; c++)
          if (qr.isDark(r, c)) out.push(`M${c} ${r}h1v1h-1z`);
      return { n, d: out.join("") };
    } catch {
      return null;
    }
  }, [text]);
  if (!cells) return null;
  return (
    <svg width={size} height={size} viewBox={`-2 -2 ${cells.n + 4} ${cells.n + 4}`}
      className="rounded-xl bg-white p-1" role="img" aria-label="证书下载二维码">
      <rect x={-2} y={-2} width={cells.n + 4} height={cells.n + 4} fill="#fff" />
      <path d={cells.d} fill="#111" />
    </svg>
  );
}

export function CaptureView() {
  const [status, setStatus] = useState<CaptureStatus | null>(null);
  const [busy, setBusy] = useState(false);
  const [autoStop, setAutoStop] = useState(true);
  const [notice, setNotice] = useState("");
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);

  const refresh = useCallback(async () => {
    try {
      setStatus(await api<CaptureStatus>("/api/app/capture/status"));
    } catch { /* 后端未就绪时忽略 */ }
  }, []);

  useEffect(() => {
    refresh();
    timer.current = setInterval(refresh, 1500);
    return () => { if (timer.current) clearInterval(timer.current); };
  }, [refresh]);

  const running = Boolean(status?.running);
  const wizard = status?.wizard;
  const ip = status?.lan_ip || "—";
  const port = status?.port ?? 8899;
  const certUrl = status?.cert_url || `http://${ip}:${port}/cert`;
  const certDone = wizard?.steps.find((s) => s.key === "cert")?.done;
  const phoneDone = wizard?.steps.find((s) => s.key === "phone")?.done;

  const oneClick = async () => {
    setBusy(true);
    try {
      const s = await api<CaptureStatus>("/api/app/capture/oneclick",
        { auto_stop: autoStop });
      setStatus(s);
      setNotice(s.message || (s.success ? "" : "启动失败"));
    } catch (e) {
      setNotice(`启动失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(false);
      refresh();
    }
  };

  const stop = async () => {
    setBusy(true);
    try {
      const s = await api<CaptureStatus>("/api/app/capture/stop", {});
      setStatus(s);
      setNotice(s.message || "");
    } finally {
      setBusy(false);
      refresh();
    }
  };

  return (
    <div className="mx-auto max-w-3xl space-y-5">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold">
          <Mic className="h-6 w-6 text-pink-500" /> 语音条一键获取
        </h1>
        <p className="mt-1 text-sm opacity-70">
          点下面大按钮，其余都在后台自动执行：启动抓包、选端口、生成证书、
          识别手机、提取并下载语音条原声。
          手机端只需首次做两件事（填 WiFi 代理 + 装证书信任），之后每次点一键，
          手机打开抖音评论区播放语音条即可。
        </p>
      </div>

      <div className="rounded-2xl border border-border/60 bg-surface-solid/40 p-5">
        <div className="flex flex-wrap items-center gap-4">
          {!running ? (
            <button onClick={oneClick} disabled={busy}
              className="flex items-center gap-2 rounded-2xl bg-pink-500 px-8 py-4 text-lg font-bold text-white shadow-lg shadow-pink-500/30 transition hover:bg-pink-600 disabled:opacity-50">
              {busy ? <Loader2 className="h-6 w-6 animate-spin" /> : <Zap className="h-6 w-6" />}
              一键获取语音条
            </button>
          ) : (
            <button onClick={stop} disabled={busy}
              className="flex items-center gap-2 rounded-2xl bg-red-500 px-8 py-4 text-lg font-bold text-white disabled:opacity-50">
              <Square className="h-6 w-6" /> 停止抓包
            </button>
          )}
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={autoStop} disabled={running}
              onChange={(e) => setAutoStop(e.target.checked)} />
            提取后自动停止（60 秒无新流量）
          </label>
          <span className="text-sm">
            {running
              ? <span className="font-semibold text-emerald-500">运行中，等待手机…</span>
              : wizard?.auto_stopped
                ? <span className="font-semibold text-emerald-500">已自动停止</span>
                : <span className="opacity-60">未启动</span>}
          </span>
        </div>
        {notice && <p className="mt-3 text-sm opacity-80">{notice}</p>}

        {/* 向导状态机：自动推进打勾 */}
        <ol className="mt-5 space-y-2.5">
          {(wizard?.steps ?? []).map((step, i) => {
            const active = running && !step.done &&
              (wizard!.steps.slice(0, i).every((s) => s.done));
            return (
              <li key={step.key} className="flex items-center gap-3 text-[15px]">
                {step.done
                  ? <CheckCircle2 className="h-6 w-6 shrink-0 text-emerald-500" />
                  : active
                    ? <Loader2 className="h-6 w-6 shrink-0 animate-spin text-pink-500" />
                    : <Circle className="h-6 w-6 shrink-0 opacity-30" />}
                <span className={step.done ? "font-semibold" : active ? "font-semibold text-pink-500" : "opacity-50"}>
                  {i + 1}. {step.label}
                </span>
                {step.key === "phone" && wizard?.phone_ip && (
                  <span className="font-mono text-xs opacity-50">{wizard.phone_ip}</span>
                )}
              </li>
            );
          })}
        </ol>
        {wizard?.hint && (
          <p className="mt-4 rounded-xl bg-amber-500/10 px-4 py-3 text-sm text-amber-700 dark:text-amber-300">
            {wizard.hint}
          </p>
        )}
      </div>

      {/* 手机端仅剩的两件手动事：大字 + 二维码 */}
      <div className="rounded-2xl border border-border/60 bg-surface-solid/40 p-5">
        <h2 className="text-base font-bold">手机上只需做这两件（只做一次）</h2>
        <div className="mt-4 grid gap-5 sm:grid-cols-[1fr_auto]">
          <div className="space-y-4 text-sm leading-7">
            <div className={phoneDone ? "opacity-50" : ""}>
              <p className="font-semibold">① 填 WiFi 代理 {phoneDone && "（已连接 ✓）"}</p>
              <p>手机和电脑连同一 WiFi → 设置 → 无线局域网 → 当前 WiFi ⓘ →
                配置代理 → 手动，填：</p>
              <p className="font-mono text-3xl font-extrabold tracking-wide">
                {ip}<span className="text-pink-500"> : {port}</span>
              </p>
            </div>
            <div className={certDone ? "opacity-50" : ""}>
              <p className="font-semibold">② 装证书并信任 {certDone && "（已信任 ✓）"}</p>
              <p>手机扫右侧二维码下载证书 → 设置里安装描述文件 →
                通用 → 关于本机 → 证书信任设置 → 开启完全信任。
                {wizard?.cert_downloaded && !certDone && "（证书已下载，还差安装+信任）"}</p>
            </div>
            <p className="opacity-70">
              两件做完后，每次只需点「一键获取语音条」，
              手机打开抖音进带语音条的评论区播放，原声自动落盘。
              用完把手机 WiFi 代理改回关闭。
            </p>
          </div>
          <div className="flex flex-col items-center gap-2">
            <QrSvg text={certUrl} />
            <span className="flex items-center gap-1 text-xs opacity-60">
              <QrCode className="h-3.5 w-3.5" /> 扫码下载证书
            </span>
            <span className="max-w-[180px] break-all text-center font-mono text-[11px] opacity-50">
              {certUrl}
            </span>
          </div>
        </div>
      </div>

      {status && status.locked_hosts.length > 0 && !certDone && (
        <div className="rounded-2xl border border-red-500/40 bg-red-500/10 p-4 text-sm">
          <p className="flex items-center gap-2 font-semibold text-red-500">
            <Lock className="h-4 w-4" /> 这些域名解密失败（证书未信任或 App 证书锁定）
          </p>
          <p className="mt-1 break-all font-mono text-xs opacity-90">
            {status.locked_hosts.join("、")}
          </p>
          <p className="mt-1 opacity-90">
            先扫码装证书并开启完全信任；若已信任仍失败，说明抖音 App 对该域名做了证书锁定，
            抓不到明文，下一步走安卓模拟器 + 开源模块保存语音条的路线。
          </p>
        </div>
      )}

      <div className="rounded-2xl border border-border/60 bg-surface-solid/40 p-5">
        <h2 className="mb-2 flex items-center gap-2 text-base font-bold">
          <FolderOpen className="h-4 w-4" /> 已提取语音条（{status?.audio_count ?? 0}）
        </h2>
        {!status || status.audios.length === 0 ? (
          <p className="text-sm opacity-60">
            还没有。点一键后，在手机抖音里打开评论区播放语音条，这里会自动出现并下载。
          </p>
        ) : (
          <ul className="space-y-2 text-sm">
            {status.audios.map((a, i) => (
              <li key={`${a.cid}-${i}`} className="flex flex-wrap items-center gap-2">
                {a.status === "done"
                  ? <CheckCircle2 className="h-4 w-4 text-emerald-500" />
                  : <Mic className="h-4 w-4 opacity-50" />}
                <span className="font-semibold">{a.author || "语音条"}</span>
                {a.duration ? <span className="opacity-60">{Math.round(a.duration > 1000 ? a.duration / 1000 : a.duration)} 秒</span> : null}
                <span className="opacity-70">
                  {a.status === "done" ? `已保存 ${(a.size / 1024).toFixed(0)} KB`
                    : a.status === "failed" ? `失败：${a.error}` : "下载中…"}
                </span>
                {a.file && <span className="w-full break-all font-mono text-xs opacity-50">{a.file}</span>}
              </li>
            ))}
          </ul>
        )}
        {status && status.hosts.length > 0 && (
          <p className="mt-4 break-all text-xs opacity-50">
            已见域名：{status.hosts.map((h) => `${h.host}${h.mitm_ok ? "✓" : h.locked ? "✗" : ""}`).join("、")}
          </p>
        )}
      </div>

      <div className="rounded-2xl border border-amber-500/40 bg-amber-500/10 p-4 text-sm">
        <p className="flex items-center gap-2 font-semibold text-amber-600 dark:text-amber-400">
          <ShieldAlert className="h-4 w-4" /> 安全提示
        </p>
        <ul className="mt-1 list-disc space-y-0.5 pl-5 opacity-90">
          <li>只抓自己手机的流量；代理仅局域网可用，默认关闭，提取后自动停止。</li>
          <li>用完把手机 WiFi 代理改回关闭。</li>
          <li>只解密抖音相关域名提取语音地址，其余流量不解密、不保存。</li>
          <li>证书私钥只存在本机，不要把证书发给别人。</li>
        </ul>
      </div>
    </div>
  );
}
