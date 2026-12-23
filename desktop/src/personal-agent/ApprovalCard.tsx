import { useState } from "react";

export interface ApprovalRequest {
  approval_id: string;
  tool: string;
  server?: string;
  read_only?: boolean;
  allow_cloud?: boolean;
  requires_approval?: boolean;
  timeout_s?: number;
  risk?: string;
  args_summary?: Record<string, string>;
  message?: string;
}

interface ApprovalCardProps {
  approval: ApprovalRequest;
  onApprove: (approvalId: string) => void | Promise<void>;
  onReject: (approvalId: string) => void | Promise<void>;
}

export default function ApprovalCard({ approval, onApprove, onReject }: ApprovalCardProps) {
  const [decision, setDecision] = useState<"pending" | "approved" | "rejected">("pending");
  const [busy, setBusy] = useState(false);

  async function decide(next: "approved" | "rejected") {
    if (decision !== "pending" || busy) return;
    setBusy(true);
    setDecision(next);
    try {
      if (next === "approved") {
        await onApprove(approval.approval_id);
      } else {
        await onReject(approval.approval_id);
      }
    } finally {
      setBusy(false);
    }
  }

  const args = Object.entries(approval.args_summary || {});

  return (
    <section className="pa-approval-card" aria-label="操作审批" role="alertdialog">
      <header className="pa-row">
        <div className="pa-row-inline">
          <strong>需要你的批准</strong>
          <span className={`pa-badge ${approval.read_only ? "pa-badge-ok" : "pa-badge-warn"}`}>
            {approval.read_only ? "只读工具" : "有副作用"}
          </span>
          <span className="pa-badge">{approval.tool}</span>
        </div>
        <small className="muted">{approval.server || "本地工具"}</small>
      </header>
      <p>{approval.message || `即将执行工具「${approval.tool}」，请确认是否批准。`}</p>
      {args.length > 0 && (
        <dl className="pa-approval-args">
          {args.map(([key, value]) => (
            <div key={key} className="pa-row">
              <dt>{key}</dt>
              <dd>{value}</dd>
            </div>
          ))}
        </dl>
      )}
      <small className="muted">
        超时上限 {approval.timeout_s ?? 30} 秒 · 凭证只会在执行边界由本地安全存储注入，不会展示或写入对话。
      </small>
      <div className="pa-actions">
        <button
          type="button"
          className="primary small"
          disabled={decision !== "pending" || busy}
          onClick={() => void decide("approved")}
        >
          {decision === "approved" ? "已批准" : "批准执行"}
        </button>
        <button
          type="button"
          className="ghost small"
          disabled={decision !== "pending" || busy}
          onClick={() => void decide("rejected")}
        >
          {decision === "rejected" ? "已拒绝" : "拒绝"}
        </button>
      </div>
    </section>
  );
}
