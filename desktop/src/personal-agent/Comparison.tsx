import type { PreviewTarget } from "../views/DocumentPreviewModal";
import { refKey } from "./api";
import { refCitation } from "./brief";
import type {
  CompareResponse,
  CompareSide,
  CompareStatus,
  SelectedReference,
  TextSpanInput,
} from "./types";

interface ComparisonProps {
  open: boolean;
  ready: boolean;
  busy: boolean;
  taskId: string | null;
  hasUnsavedRefs: boolean;
  selectedRefs: SelectedReference[];
  leftKey: string;
  rightKey: string;
  focus: string;
  leftSpan: TextSpanInput | null;
  rightSpan: TextSpanInput | null;
  result: CompareResponse | null;
  attached: boolean;
  invalidNotice: string;
  error: string;
  comparing: boolean;
  onLeftChange: (key: string) => void;
  onRightChange: (key: string) => void;
  onFocusChange: (focus: string) => void;
  onSelectSpan: (side: "left" | "right", span: TextSpanInput) => void;
  onRunCompare: () => void;
  onCopyComparison: () => void;
  onToggleAttach: () => void;
  onClose: () => void;
  onOpenPreview: (target: PreviewTarget) => void;
}

/** 按 Unicode 码点切片，匹配后端 Python str 下标，避免四字节 Emoji 下标偏移。 */
export function sliceCodePoints(
  text: string,
  start: number,
  end: number,
): [string, string, string] {
  const cps = Array.from(text);
  const safeStart = Math.max(0, Math.min(start, cps.length));
  const safeEnd = Math.max(safeStart, Math.min(end, cps.length));
  return [
    cps.slice(0, safeStart).join(""),
    cps.slice(safeStart, safeEnd).join(""),
    cps.slice(safeEnd).join(""),
  ];
}

function statusBadgeClass(status: CompareStatus): string {
  switch (status) {
    case "numeric_consistent":
      return "pa-badge pa-badge-ok";
    case "possible_conflict":
      return "pa-badge pa-badge-bad";
    default:
      return "pa-badge pa-badge-warn";
  }
}

function formatQualifiers(side: CompareSide): string {
  const vals: string[] = [];
  if (side.metric_qualifier && side.metric_qualifier !== side.metric?.value && side.metric_qualifier !== side.metric?.quote) {
    vals.push(side.metric_qualifier);
  }
  for (const q of Object.values(side.qualifiers || {})) {
    const v = q.value || q.quote;
    if (v && !vals.includes(v)) vals.push(v);
  }
  if (side.sample_scope) {
    const sv = side.sample_scope.value || side.sample_scope.quote;
    if (sv && !vals.includes(sv)) vals.push(sv);
  }
  return vals.length ? vals.join(" · ") : "未提取";
}

function renderSnippet(side: CompareSide) {
  const span = side.selected_span;
  if (!span) return <blockquote className="pa-compare-quote">{side.snippet}</blockquote>;
  const [before, mid, after] = sliceCodePoints(side.snippet, span.start, span.end);
  return (
    <blockquote className="pa-compare-quote">
      {before}
      <mark>{mid}</mark>
      {after}
    </blockquote>
  );
}

export default function Comparison({
  open,
  ready,
  busy,
  taskId,
  hasUnsavedRefs,
  selectedRefs,
  leftKey,
  rightKey,
  focus,
  leftSpan,
  rightSpan,
  result,
  attached,
  invalidNotice,
  error,
  comparing,
  onLeftChange,
  onRightChange,
  onFocusChange,
  onSelectSpan,
  onRunCompare,
  onCopyComparison,
  onToggleAttach,
  onClose,
  onOpenPreview,
}: ComparisonProps) {
  if (!open) return null;

  const eligibleRefs = selectedRefs.filter((item) => item.state === "current");
  const blockedRefs = selectedRefs.filter((item) => item.state !== "current");
  const leftRef = eligibleRefs.find((item) => refKey(item.ref) === leftKey) ?? null;
  const rightRef = eligibleRefs.find((item) => refKey(item.ref) === rightKey) ?? null;
  const sameSide = !!leftKey && leftKey === rightKey;
  const sameSourceAsset =
    !!leftRef && !!rightRef && !sameSide && leftRef.ref.asset_id === rightRef.ref.asset_id;

  let eligibilityMessage = "";
  if (taskId === null || hasUnsavedRefs) {
    eligibilityMessage = "请先点击「保存进度」，仅支持对当前已保存检查点中的「版本未变」依据做对照。";
  } else if (eligibleRefs.length < 2) {
    if (blockedRefs.length > 0) {
      eligibilityMessage =
        "当前至少有两条已选依据尚待复核或已变化/不可用，请先在上方处理「需要复核」的依据后再对照。";
    } else {
      eligibilityMessage =
        "请先从上方查找并保存至少 2 条不同位置的「版本未变」原文依据，再进行对照。";
    }
  }

  const canRun =
    ready &&
    !busy &&
    !comparing &&
    !eligibilityMessage &&
    !!leftRef &&
    !!rightRef &&
    !sameSide &&
    !!focus.trim();

  const refByKey = new Map(selectedRefs.map((r) => [refKey(r.ref), r]));
  const openSidePreview = (side: CompareSide) => {
    const matched = refByKey.get(refKey(side.ref));
    if (!matched?.path || !matched.ext) return;
    onOpenPreview({
      locationId: side.ref.location_id,
      name: side.name,
      ext: matched.ext,
      path: matched.path,
      focus: {
        page: side.page,
        sheet: side.sheet,
        snippet: side.snippet,
        match: side.selected_span?.quote || "",
      },
    });
  };

  return (
    <section className="pa-compare-panel" aria-label="两份原文对照">
      <div className="pa-row">
        <div>
          <h3>对照两段原文</h3>
          <small>仅核对当前两条有效摘录，对照结果不写入任务历史、智能检索或知识库原件。</small>
        </div>
        <button type="button" className="ghost small" onClick={onClose}>
          关闭
        </button>
      </div>

      {eligibilityMessage && <p role="status">{eligibilityMessage}</p>}
      {invalidNotice && <p role="alert">{invalidNotice}</p>}
      {error && <p role="alert">{error}</p>}

      {!eligibilityMessage && (
        <div className="pa-compare-controls">
          <div className="pa-columns">
            <label>
              左侧依据
              <select
                aria-label="左侧依据"
                value={leftKey}
                disabled={comparing || busy}
                onChange={(e) => onLeftChange(e.target.value)}
              >
                <option value="">请选择左侧依据</option>
                {eligibleRefs.map((item) => {
                  const key = refKey(item.ref);
                  return (
                    <option key={key} value={key} disabled={key === rightKey}>
                      {refCitation(item)} · 片段 {item.ref.chunk_id}
                    </option>
                  );
                })}
              </select>
            </label>
            <label>
              右侧依据
              <select
                aria-label="右侧依据"
                value={rightKey}
                disabled={comparing || busy}
                onChange={(e) => onRightChange(e.target.value)}
              >
                <option value="">请选择右侧依据</option>
                {eligibleRefs.map((item) => {
                  const key = refKey(item.ref);
                  return (
                    <option key={key} value={key} disabled={key === leftKey}>
                      {refCitation(item)} · 片段 {item.ref.chunk_id}
                    </option>
                  );
                })}
              </select>
            </label>
          </div>

          {sameSide && <p role="alert">左右两侧不能选择同一条引用。</p>}
          {sameSourceAsset && <span className="pa-badge">同源文档不同位置</span>}

          <div className="pa-row">
            <label className="pa-compare-focus-label">
              核对事项
              <input
                type="text"
                aria-label="核对事项"
                maxLength={100}
                value={focus}
                disabled={comparing || busy}
                placeholder="例如：连续运行时间、验收预算"
                onChange={(e) => onFocusChange(e.target.value)}
              />
            </label>
            <button
              type="button"
              className="primary small"
              disabled={!canRun}
              onClick={onRunCompare}
            >
              {comparing ? "正在对照…" : "生成对照"}
            </button>
          </div>
        </div>
      )}

      {result && (
        <div className="pa-compare-result">
          <div className="pa-compare-sides">
            {(["left", "right"] as const).map((sideKey) => {
              const side = result[sideKey];
              const matched = refByKey.get(refKey(side.ref));
              const activeSpan = sideKey === "left" ? leftSpan : rightSpan;
              return (
                <article key={sideKey} className="pa-compare-card">
                  <div className="pa-row">
                    <strong>
                      {sideKey === "left" ? "左侧" : "右侧"} · {side.name}
                      {side.page ? ` · 第 ${side.page} 页` : ""}
                      {side.sheet ? ` · ${side.sheet}` : ""}
                    </strong>
                    {matched?.path && (
                      <button
                        type="button"
                        className="ghost small"
                        onClick={() => openSidePreview(side)}
                      >
                        查看{sideKey === "left" ? "左侧" : "右侧"}原文
                      </button>
                    )}
                  </div>
                  <small className="pa-ref-meta">
                    版本 {side.version_id} · 片段 {side.ref.chunk_id}
                  </small>
                  {renderSnippet(side)}
                  {side.candidates.length > 1 && (
                    <div className="pa-compare-candidates">
                      <small>
                        {result.assessment.status === "needs_selection" &&
                        result.assessment.needs_selection_sides.includes(sideKey)
                          ? "该段含多个数值，请点选目标值："
                          : "可切换本段内的其他候选数值（切换后将重算上下文与结论）："}
                      </small>
                      <div className="pa-actions">
                        {side.candidates.map((cand) => {
                          const selected =
                            (activeSpan?.start === cand.start && activeSpan?.end === cand.end) ||
                            (!activeSpan &&
                              side.selected_span?.start === cand.start &&
                              side.selected_span?.end === cand.end);
                          return (
                            <button
                              key={`${cand.start}-${cand.end}`}
                              type="button"
                              aria-pressed={selected}
                              disabled={comparing || busy}
                              className={selected ? "primary small" : "ghost small"}
                              onClick={() =>
                                onSelectSpan(sideKey, { start: cand.start, end: cand.end })
                              }
                            >
                              {cand.quote}
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  )}
                </article>
              );
            })}
          </div>

          <div className="pa-compare-table-wrap">
            <table className="pa-compare-table">
              <thead>
                <tr>
                  <th>项目</th>
                  <th>{result.left.name}</th>
                  <th>{result.right.name}</th>
                </tr>
              </thead>
              <tbody>
                <tr>
                  <td>适用对象</td>
                  <td>{result.left.entity?.quote || "未提取"}</td>
                  <td>{result.right.entity?.quote || "未提取"}</td>
                </tr>
                <tr>
                  <td>指标</td>
                  <td>{result.left.metric?.value || "未提取"}</td>
                  <td>{result.right.metric?.value || "未提取"}</td>
                </tr>
                <tr>
                  <td>要求</td>
                  <td>{result.left.requirement_display || "未提取"}</td>
                  <td>{result.right.requirement_display || "未提取"}</td>
                </tr>
                <tr>
                  <td>口径限定</td>
                  <td>{formatQualifiers(result.left)}</td>
                  <td>{formatQualifiers(result.right)}</td>
                </tr>
                <tr>
                  <td>适用期</td>
                  <td>{result.left.time_scope?.quote || "未提取"}</td>
                  <td>{result.right.time_scope?.quote || "未提取"}</td>
                </tr>
              </tbody>
            </table>
          </div>

          <div className="pa-compare-blocks">
            <div>
              <strong>观察到的事实</strong>
              <ul>
                {result.assessment.observations.map((obs) => (
                  <li key={obs}>{obs}</li>
                ))}
              </ul>
            </div>
            <div>
              <div className="pa-row-inline">
                <strong>系统初步判断</strong>
                <span className={statusBadgeClass(result.assessment.status)}>
                  {result.assessment.status_label}
                </span>
              </div>
              <p>{result.assessment.summary}</p>
            </div>
            <div>
              <strong>仍待核对</strong>
              <ul>
                {result.assessment.uncertainties.map((u) => (
                  <li key={u}>{u}</li>
                ))}
              </ul>
            </div>
            {result.assessment.next_action && (
              <p className="pa-muted"><strong>建议下一步：</strong>{result.assessment.next_action}</p>
            )}
          </div>

          {!!result.assessment.technical_notes.length && (
            <details className="pa-compare-tech">
              <summary>技术细节</summary>
              <ul>
                {result.assessment.technical_notes.map((n) => (
                  <li key={n}>{n}</li>
                ))}
              </ul>
            </details>
          )}

          {result.assessment.status === "needs_selection" && (
            <p role="status" className="pa-muted">请先在上方点选目标数值，待对照完成后再复制或加入交接预览。</p>
          )}

          <div className="pa-actions">
            <button
              type="button"
              className="ghost small"
              disabled={!ready || busy || result.assessment.status === "needs_selection"}
              onClick={onCopyComparison}
            >
              复制带出处的对照
            </button>
            <button
              type="button"
              className={attached ? "primary small" : "ghost small"}
              disabled={busy || result.assessment.status === "needs_selection"}
              onClick={onToggleAttach}
            >
              {attached ? "已加入交接预览（点击移出）" : "加入交接预览"}
            </button>
            <button type="button" className="ghost small" onClick={onClose}>
              关闭
            </button>
          </div>
        </div>
      )}
    </section>
  );
}
