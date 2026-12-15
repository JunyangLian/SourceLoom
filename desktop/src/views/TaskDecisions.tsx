import { useState, type FormEvent } from "react";
import { formatTime, type DecisionInput, type SavedTask, type TaskContext, type TaskDecision } from "../api";

const status = { current: "当前版本", changed: "版本或文件已变，需复核", pending: "有更新待确认", unavailable: "已移除或不在范围内" };

export function decisionText(d: TaskDecision) {
  return [
    "用户决策 · " + formatTime(d.created_at) + " · " + d.goal,
    "决定　" + d.decision, "理由　" + d.rationale,
    d.next_step && "下一步　" + d.next_step,
    ...d.evidence_refs.map((r) => "历史依据　" + r.name + " · " + status[r.state] +
      " · " + r.version_id + " · " + r.chunk_id),
  ].filter(Boolean).join("\n");
}

export default function TaskDecisions({ saved, packet, history, busy, onRecord }: {
  saved: SavedTask; packet: TaskContext | null; history: TaskDecision[]; busy: boolean;
  onRecord: (input: DecisionInput) => Promise<boolean>;
}) {
  const [decision, setDecision] = useState("");
  const [rationale, setRationale] = useState("");
  const [next, setNext] = useState("");
  const [chosen, setChosen] = useState<number[]>([]);
  async function submit(event: FormEvent) {
    event.preventDefault();
    if (!packet) return;
    const references = packet.evidence.filter((e) => chosen.includes(e.n))
      .map(({ location_id, version_id, chunk_id }) => ({ location_id, version_id, chunk_id }));
    if (await onRecord({ decision, rationale, next_step: next, references, revision: saved.revision })) {
      setDecision(""); setRationale(""); setNext(""); setChosen([]);
    }
  }
  return (
    <div className="task-decisions">
      {packet && <details>
        <summary>记录这次决定</summary>
        <form onSubmit={submit}>
          <label>决定<input required maxLength={500} disabled={busy} value={decision}
            placeholder="例如，暂缓训练，先验证片段选择" onChange={(e) => setDecision(e.target.value)} /></label>
          <label>理由<textarea required rows={2} maxLength={2000} disabled={busy} value={rationale}
            onChange={(e) => setRationale(e.target.value)} /></label>
          <label>下一步（可选）<input maxLength={500} disabled={busy} value={next}
            onChange={(e) => setNext(e.target.value)} /></label>
          {!!packet.evidence.length && <fieldset>
            <legend>关联依据（可选，保存当时的版本与片段编号）</legend>
            {packet.evidence.map((e) => <label key={e.n} className="task-check">
              <input type="checkbox" disabled={busy} checked={chosen.includes(e.n)}
                onChange={(ev) => setChosen(ev.target.checked ? [...chosen, e.n] : chosen.filter((n) => n !== e.n))} />
              <span>[{e.n}] {e.name}　{e.snippet.slice(0, 50)}</span>
            </label>)}
          </fieldset>}
          <button className="primary small" disabled={busy || !decision.trim() || !rationale.trim()}>保存决定</button>
        </form>
      </details>}
      {history.map((d) => <article key={d.decision_id}>
        <span>{formatTime(d.created_at)} · 用户决策{d.goal !== saved.goal && " · 当时目标为 " + d.goal}</span>
        <p><strong>{d.decision}</strong></p>
        <p>{d.rationale}</p>
        {d.next_step && <p>下一步 · {d.next_step}</p>}
        {d.evidence_refs.map((ref) => <details key={ref.location_id + ref.chunk_id}>
          <summary className={ref.state === "current" ? "" : "task-gap"}>
            {ref.name} · {status[ref.state]}
          </summary>
          <span>{[ref.page && "第 " + ref.page + " 页", ref.sheet, ref.version_id, ref.chunk_id].filter(Boolean).join(" · ")}</span>
        </details>)}
      </article>)}
    </div>
  );
}
