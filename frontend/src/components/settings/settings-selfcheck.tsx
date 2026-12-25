import { useEffect, useRef, useState } from "react";
import {
  CheckCircle2,
  ClipboardCopy,
  Loader2,
  Play,
  ShieldCheck,
  XCircle,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";
import { SettingGroup } from "./settings-components";
import { refreshAccountState } from "@/lib/account-status";
import { emitAccountsChanged } from "@/lib/app-events";

interface CheckItem {
  key: string;
  name: string;
  ok: boolean;
  detail: string;
  error: string;
  advice: string;
  elapsed_ms: number;
}

interface SelfcheckPayload {
  success: boolean;
  job_id: string;
  status: "running" | "done";
  total: number;
  done_count: number;
  passed: number;
  failed: number;
  results: CheckItem[];
  report?: string;
  summary?: string;
  message?: string;
}

const ITEM_NAMES = [
  "登录状态", "推荐视频", "搜索用户", "搜索视频", "用户主页", "主页作品列表", "点赞作品",
  "收藏作品", "收藏夹", "关注列表", "粉丝列表", "关注动态", "通知",
  "私信会话", "订阅检查", "解析示例链接", "评论",
];

export function SettingsSelfcheckTab() {
  const [running, setRunning] = useState(false);
  const [results, setResults] = useState<CheckItem[]>([]);
  const [total, setTotal] = useState(ITEM_NAMES.length);
  const [summary, setSummary] = useState("");
  const [report, setReport] = useState("");
  const [error, setError] = useState("");
  const [copied, setCopied] = useState(false);
  const timer = useRef<number | null>(null);

  useEffect(() => () => {
    if (timer.current) window.clearInterval(timer.current);
  }, []);

  const applyPayload = (data: SelfcheckPayload) => {
    setResults(data.results || []);
    setTotal(data.total || ITEM_NAMES.length);
    if (data.status === "done") {
      // 自检登录项已强制重查并刷新后端缓存，这里同步左下角/账号管理三态
      void refreshAccountState()
        .then((st) => emitAccountsChanged({ action: "status", sec_uid: st.sec_uid }))
        .catch(() => {});
      setRunning(false);
      setSummary(data.summary || "");
      setReport(data.report || "");
      if (timer.current) window.clearInterval(timer.current);
    }
  };

  const start = async () => {
    setError("");
    setSummary("");
    setReport("");
    setCopied(false);
    setResults([]);
    setRunning(true);
    try {
      const res = await fetch("/api/app/selfcheck/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: "{}",
      });
      const data = (await res.json()) as SelfcheckPayload;
      if (!data.success) throw new Error(data.message || "自检启动失败");
      applyPayload(data);
      if (data.status !== "done") {
        timer.current = window.setInterval(async () => {
          try {
            const r = await fetch(
              `/api/app/selfcheck/status?job_id=${encodeURIComponent(data.job_id)}`,
            );
            applyPayload((await r.json()) as SelfcheckPayload);
          } catch {
            /* 单次轮询失败忽略，下次继续 */
          }
        }, 600);
      }
    } catch (e) {
      setRunning(false);
      setError(e instanceof Error ? e.message : "自检启动失败");
    }
  };

  const copyReport = async () => {
    if (!report) return;
    try {
      await navigator.clipboard.writeText(report);
      setCopied(true);
    } catch {
      setError("复制失败，请长按下方报告手动复制");
    }
  };

  const doneCount = results.length;
  const percent = total ? Math.round((doneCount / total) * 100) : 0;
  const byName = new Map(results.map((r) => [r.name, r]));

  return (
    <SettingGroup icon={ShieldCheck} label="一键自检">
      <p className="text-[0.75rem] leading-relaxed text-text-muted">
        在本机用你的登录态一次测完全部只读接口（推荐、搜索、主页、点赞、
        收藏、收藏夹、关注/粉丝、关注动态、通知、私信会话、订阅、解析、评论）。
        不测点赞/收藏/关注/评论等写操作，不会误操作你的账号。
        跑完点「复制自检报告」粘贴发给维护者，失败项一次修全；
        报告已脱敏，不含 Cookie 和账号信息。
      </p>

      <div className="mt-3 flex flex-wrap items-center gap-2">
        <Button onClick={start} disabled={running}>
          {running ? (
            <Loader2 className="w-4 h-4 animate-spin" />
          ) : (
            <Play className="w-4 h-4" />
          )}
          {running ? `自检中 ${doneCount}/${total}` : "开始自检"}
        </Button>
        <Button
          variant="outline"
          onClick={copyReport}
          disabled={!report}
        >
          <ClipboardCopy className="w-4 h-4" />
          {copied ? "已复制" : "复制自检报告"}
        </Button>
        {summary && (
          <span
            className={cn(
              "text-[0.78rem] font-semibold",
              results.every((r) => r.ok) ? "text-success" : "text-danger",
            )}
          >
            {summary}
          </span>
        )}
      </div>

      {(running || doneCount > 0) && (
        <div className="mt-3 h-2 overflow-hidden rounded-full bg-white/[0.06]">
          <div
            className="h-full rounded-full bg-accent transition-all duration-300"
            style={{ width: `${percent}%` }}
          />
        </div>
      )}

      {error && (
        <p className="mt-3 rounded-[8px] border border-danger/20 bg-danger-soft px-3 py-2 text-[0.75rem] text-danger">
          {error}
        </p>
      )}

      <ul className="mt-3 divide-y divide-white/[0.05]">
        {ITEM_NAMES.map((name) => {
          const item = byName.get(name);
          return (
            <li key={name} className="flex items-start gap-2.5 py-2">
              {!item ? (
                <span className="mt-0.5 h-4 w-4 shrink-0 rounded-full border border-white/15" />
              ) : item.ok ? (
                <CheckCircle2 className="mt-0.5 h-4 w-4 shrink-0 text-success" />
              ) : (
                <XCircle className="mt-0.5 h-4 w-4 shrink-0 text-danger" />
              )}
              <div className="min-w-0 flex-1">
                <div className="flex items-baseline gap-2">
                  <span className="text-[0.8rem] font-medium text-text">
                    {name}
                  </span>
                  {item && (
                    <span className="text-[0.68rem] text-text-muted">
                      {item.elapsed_ms}ms
                    </span>
                  )}
                  {!item && running && (
                    <span className="text-[0.68rem] text-text-muted">
                      等待中
                    </span>
                  )}
                </div>
                {item?.ok && item.detail && (
                  <p className="text-[0.72rem] text-text-muted">
                    {item.detail}
                  </p>
                )}
                {item && !item.ok && (
                  <>
                    <p className="break-words text-[0.72rem] text-danger">
                      {item.error}
                    </p>
                    <p className="text-[0.72rem] text-text-muted">
                      建议：{item.advice}
                    </p>
                  </>
                )}
              </div>
              {item && (
                <span
                  className={cn(
                    "shrink-0 text-[0.72rem] font-semibold",
                    item.ok ? "text-success" : "text-danger",
                  )}
                >
                  {item.ok ? "通过" : "失败"}
                </span>
              )}
            </li>
          );
        })}
      </ul>

      {report && (
        <details className="mt-3">
          <summary className="cursor-pointer text-[0.75rem] text-text-muted">
            查看自检报告全文（已脱敏）
          </summary>
          <pre className="mt-2 max-h-72 overflow-auto whitespace-pre-wrap break-words rounded-[8px] bg-black/20 p-3 text-[0.7rem] leading-relaxed text-text-muted">
            {report}
          </pre>
        </details>
      )}
    </SettingGroup>
  );
}
