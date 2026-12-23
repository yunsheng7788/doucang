import { useCallback, useEffect, useRef, useState } from "react";
import { Mic, Play, Square, ShieldAlert, CheckCircle2, Lock, FolderOpen } from "lucide-react";

interface CaptureAudio {
  url: string; author: string; duration: number; cid: string;
  status: string; file: string; size: number; error: string; time: number;
}
interface CaptureHost { host: string; count: number; mitm_ok: boolean; locked: boolean; last: number; }
interface CaptureStatus {
  success: boolean; running: boolean; port: number; mitm: boolean;
  lan_ip: string; cert_url: string; error: string;
  hosts: CaptureHost[]; locked_hosts: string[];
  audios: CaptureAudio[]; audio_count: number; message?: string;
}

async function api<T>(path: string, body?: unknown): Promise<T> {
  const res = await fetch(path, body === undefined ? undefined : {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return (await res.json().catch(() => ({}))) as T;
}

export function CaptureView() {
  const [status, setStatus] = useState<CaptureStatus | null>(null);
  const [port, setPort] = useState(8899);
  const [mitm, setMitm] = useState(true);
  const [busy, setBusy] = useState(false);
  const [notice, setNotice] = useState("");
  const timer = useRef<ReturnType<typeof setInterval> | null>(null);

  const refresh = useCallback(async () => {
    try {
      const s = await api<CaptureStatus>("/api/app/capture/status");
      setStatus(s);
      if (s.running) setPort(s.port);
    } catch { /* 后端未就绪时忽略 */ }
  }, []);

  useEffect(() => {
    refresh();
    timer.current = setInterval(refresh, 2000);
    return () => { if (timer.current) clearInterval(timer.current); };
  }, [refresh]);

  const toggle = async () => {
    setBusy(true);
    try {
      const s = status?.running
        ? await api<CaptureStatus>("/api/app/capture/stop", {})
        : await api<CaptureStatus>("/api/app/capture/start", { port, mitm });
      setStatus(s);
      setNotice(s.message || (s.success ? "" : "操作失败"));
    } catch (e) {
      setNotice(`操作失败：${e instanceof Error ? e.message : String(e)}`);
    } finally {
      setBusy(false);
      refresh();
    }
  };

  const running = Boolean(status?.running);
  const ip = status?.lan_ip || "—";
  const shownPort = running ? status!.port : port;

  return (
    <div className="mx-auto max-w-3xl space-y-5">
      <div>
        <h1 className="flex items-center gap-2 text-2xl font-bold">
          <Mic className="h-6 w-6 text-pink-500" /> 语音条抓包
        </h1>
        <p className="mt-1 text-sm opacity-70">
          网页接口不下发评论语音条，所以直接抓手机抖音 App 的流量：
          手机连同一 WiFi 并填代理，打开带语音条的视频评论区播放语音条，
          原声会自动下载到下载目录的「语音条抓包」文件夹。
        </p>
      </div>

      <div className="rounded-2xl border border-amber-500/40 bg-amber-500/10 p-4 text-sm">
        <p className="flex items-center gap-2 font-semibold text-amber-600 dark:text-amber-400">
          <ShieldAlert className="h-4 w-4" /> 安全提示
        </p>
        <ul className="mt-1 list-disc space-y-0.5 pl-5 opacity-90">
          <li>只抓自己手机的流量；代理仅局域网可用，默认关闭。</li>
          <li>用完务必点「停止抓包」，并把手机 WiFi 代理改回关闭。</li>
          <li>只解密抖音相关域名提取语音地址，其余流量不解密、不保存。</li>
          <li>证书私钥只存在本机，不要把证书发给别人。</li>
        </ul>
      </div>

      <div className="rounded-2xl border border-border/60 bg-surface-solid/40 p-5">
        <div className="flex flex-wrap items-end gap-4">
          <div>
            <div className="text-xs opacity-60">手机 WiFi 代理填这个（服务器 / 端口）</div>
            <div className="mt-1 font-mono text-4xl font-extrabold tracking-wide">
              {ip}<span className="text-pink-500"> : {shownPort}</span>
            </div>
          </div>
          <label className="text-sm">
            端口
            <input type="number" value={port} disabled={running}
              onChange={(e) => setPort(Number(e.target.value) || 8899)}
              className="ml-2 w-24 rounded-lg border border-border/60 bg-transparent px-2 py-1.5" />
          </label>
          <label className="flex items-center gap-2 text-sm">
            <input type="checkbox" checked={mitm} disabled={running}
              onChange={(e) => setMitm(e.target.checked)} />
            解密 HTTPS（提取语音条必须开）
          </label>
          <button onClick={toggle} disabled={busy}
            className={`ml-auto flex items-center gap-2 rounded-xl px-5 py-2.5 font-semibold text-white disabled:opacity-50 ${running ? "bg-red-500" : "bg-pink-500"}`}>
            {running ? <Square className="h-4 w-4" /> : <Play className="h-4 w-4" />}
            {running ? "停止抓包" : "启动抓包"}
          </button>
        </div>
        <p className="mt-3 text-sm">
          状态：{running
            ? <span className="font-semibold text-emerald-500">抓包运行中，等待手机流量…</span>
            : <span className="opacity-60">未启动</span>}
          {notice && <span className="ml-3 opacity-80">{notice}</span>}
        </p>
      </div>

      <div className="rounded-2xl border border-border/60 bg-surface-solid/40 p-5 text-sm leading-7">
        <h2 className="mb-1 text-base font-bold">手机设置步骤（iPhone）</h2>
        <ol className="list-decimal space-y-1 pl-5">
          <li>手机和电脑连<b>同一个 WiFi</b>。</li>
          <li>设置 → 无线局域网 → 点当前 WiFi 右侧 ⓘ → 配置代理 → 手动：
            服务器填 <b className="font-mono">{ip}</b>，端口填 <b className="font-mono">{shownPort}</b>，保存。</li>
          <li>用 Safari 打开 <b className="font-mono">http://{ip}:{shownPort}/cert</b>，
            下载 CA 证书，按提示到「设置 → 已下载描述文件」安装。</li>
          <li>设置 → 通用 → 关于本机 → 证书信任设置 → 打开
            「DouCang Capture CA」的完全信任。</li>
          <li>打开抖音 App，进带语音条的视频评论区，点开语音条播放；
            原声会自动出现在下方列表。</li>
          <li>用完：本页点「停止抓包」，手机 WiFi 代理改回关闭。</li>
        </ol>
        <p className="mt-2 opacity-70">
          证书只需装一次。Windows 防火墙首次启动抓包时若弹窗，允许专用网络访问。
        </p>
      </div>

      {status && status.locked_hosts.length > 0 && (
        <div className="rounded-2xl border border-red-500/40 bg-red-500/10 p-4 text-sm">
          <p className="flex items-center gap-2 font-semibold text-red-500">
            <Lock className="h-4 w-4" /> 这些域名解密失败（证书未信任或 App 证书锁定）
          </p>
          <p className="mt-1 break-all font-mono text-xs opacity-90">
            {status.locked_hosts.join("、")}
          </p>
          <p className="mt-1 opacity-90">
            先确认证书已安装并开启完全信任；若仍失败，说明抖音 App 对该域名做了证书锁定，
            抓不到明文。下一步可走安卓模拟器 + 开源模块保存语音条的路线。
          </p>
        </div>
      )}

      <div className="rounded-2xl border border-border/60 bg-surface-solid/40 p-5">
        <h2 className="mb-2 flex items-center gap-2 text-base font-bold">
          <FolderOpen className="h-4 w-4" /> 已提取语音条（{status?.audio_count ?? 0}）
        </h2>
        {!status || status.audios.length === 0 ? (
          <p className="text-sm opacity-60">
            还没有。启动抓包后，在手机抖音里打开评论区播放语音条，这里会自动出现。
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
    </div>
  );
}
