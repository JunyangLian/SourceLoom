import { useState } from "react";
import type { TraceSummary, TurnTraceDetail } from "./types";

interface TurnTraceCardProps {
  summary?: TraceSummary | null;
  detail?: TurnTraceDetail | null;
  onLoadDetail?: () => Promise<TurnTraceDetail | null>;
}

const STATE_LABELS: Record<string, string> = {
  current: "现行有效",
  draft: "讨论稿",
  draft_or_unconfirmed: "讨论稿/未确认",
  revoked: "已撤销",
  other_batch: "其他批次",
  unavailable: "不可用",
  changed: "版本已变",
};

function memoryStateLabel(state?: string): string {
  if (state === "used") return "已采用";
  if (state === "skipped") return "已跳过";
  return "已召回";
}

export function formatTraceSummary(summary: TraceSummary): string {
  const draftNote = summary.excluded_draft_count > 0 ? "草稿" : "";
  const total = summary.verified_total || 0;
  return [
    `检索 ${summary.doc_count} 份文档`,
    `排除 ${summary.excluded_count} 份${draftNote}`,
    `采纳 ${summary.memory_used_count} 条记忆`,
    `核验 ${summary.verified_passed}/${total} 通过`,
  ].join(" · ");
}

export default function TurnTraceCard({ summary, detail: initialDetail, onLoadDetail }: TurnTraceCardProps) {
  const [detail, setDetail] = useState<TurnTraceDetail | null>(initialDetail ?? null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (!summary) return null;

  const effective = detail ?? initialDetail ?? null;

  async function handleToggle(open: boolean) {
    if (!open || effective || !onLoadDetail) return;
    setLoading(true);
    setError(null);
    try {
      const loaded = await onLoadDetail();
      setDetail(loaded);
    } catch {
      setError("过程轨迹加载失败，请稍后重试");
    } finally {
      setLoading(false);
    }
  }

  const steps = effective?.steps ?? [];
  const excluded = effective?.excluded_sources ?? [];
  const memories = steps.filter((s) => s.kind === "memory" || s.memory_code);
  const verification = effective?.verification ?? null;
  const issues = verification?.issues ?? [];

  return (
    <details
      className="pa-trace-card"
      aria-label="过程与核验工作单"
      onToggle={(event) => void handleToggle((event.currentTarget as HTMLDetailsElement).open)}
    >
      <summary className="pa-trace-summary">{formatTraceSummary(summary)} ▾</summary>
      <div className="pa-trace-body">
        {loading && <p className="muted small-text">正在加载过程轨迹…</p>}
        {error && <p className="pa-ref-reason">{error}</p>}
        {!loading && !effective && !error && (
          <p className="muted small-text">展开后加载详细过程轨迹</p>
        )}
        {effective && (
          <>
            <section className="pa-trace-section">
              <h4>检索与工具步骤（{steps.length}）</h4>
              {steps.length === 0 ? (
                <p className="muted small-text">暂无过程轨迹</p>
              ) : (
                <ul className="pa-trace-steps">
                  {steps.map((step, idx) => (
                    <li
                      key={`${step.kind}-${step.tool}-${idx}`}
                      className={step.status === "blocked" ? "pa-trace-step pa-trace-blocked" : "pa-trace-step"}
                    >
                      <span className="pa-badge">{step.tool || step.kind}</span>
                      <span>{step.summary || step.kind}</span>
                      <small className="muted">
                        {step.hits > 0 ? `命中 ${step.hits} · ` : ""}
                        {step.elapsed_ms} ms
                      </small>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section className="pa-trace-section">
              <h4>已排除资料与原因（{excluded.length}）</h4>
              {excluded.length === 0 ? (
                <p className="muted small-text">无排除资料</p>
              ) : (
                <ul className="pa-trace-excluded">
                  {excluded.map((item, idx) => (
                    <li key={`${item.name}-${idx}`} className="pa-trace-excluded-row">
                      <strong>《{item.name}》</strong>
                      <span className="pa-badge">{STATE_LABELS[item.state] || item.state || "不可用"}</span>
                      <span>{item.notice || item.reason || "不作为现行依据"}</span>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section className="pa-trace-section">
              <h4>记忆采纳明细（{memories.length}）</h4>
              {memories.length === 0 ? (
                <p className="muted small-text">未召回个人记忆</p>
              ) : (
                <ul className="pa-trace-memories">
                  {memories.map((mem, idx) => (
                    <li key={`${mem.memory_code || "M"}-${idx}`} className="pa-trace-memory-row">
                      <span className="pa-badge">{mem.memory_code || "M?"}</span>
                      <span className="pa-badge">{memoryStateLabel(mem.memory_state)}</span>
                      <span>{mem.summary || mem.title || ""}</span>
                    </li>
                  ))}
                </ul>
              )}
            </section>

            <section className="pa-trace-section">
              <h4>证据核验状态</h4>
              <p className="small-text">
                通过 {verification?.passed ?? summary.verified_passed} 条 · 拦截{" "}
                {verification?.blocked ?? summary.verified_blocked} 条
                {verification?.repair_attempted ? " · 已自修 1 次" : ""}
              </p>
              {issues.length > 0 ? (
                <ul className="pa-trace-issues">
                  {issues.map((issue, idx) => (
                    <li key={`${issue.kind}-${idx}`} className="pa-trace-issue pa-trace-blocked">
                      <span className="pa-badge">{issue.kind}</span>
                      <span>{issue.detail}</span>
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="muted small-text">
                  {(verification?.blocked ?? summary.verified_blocked) === 0
                    ? "无被拦截主张"
                    : "存在被拦截主张"}
                </p>
              )}
            </section>
          </>
        )}
      </div>
    </details>
  );
}
