import type { PreviewTarget } from "../views/DocumentPreviewModal";
import { refKey } from "./api";
import { refCitation } from "./brief";
import { sliceCodePoints } from "./Comparison";
import type {
  DecisionBindingInput,
  DecisionCellResult,
  DecisionConstraintInput,
  DecisionOptionId,
  RelationMode,
  SelectedReference,
  TextSpanInput,
} from "./types";

interface DecisionEvidencePickerProps {
  open: boolean;
  optionId: DecisionOptionId;
  optionLabel: string;
  constraint: DecisionConstraintInput;
  selectedRefs: SelectedReference[];
  savedRefKeys: Set<string>;
  currentBinding: DecisionBindingInput | null;
  cell: DecisionCellResult | null;
  busy: boolean;
  onSelectRef: (refKeyStr: string) => void;
  onChangeSpan: (span: TextSpanInput | null) => void;
  onChangeRelation: (mode: RelationMode) => void;
  onConfirmToggle: (confirmed: boolean) => void;
  onClearBinding: () => void;
  onOpenPreview: (target: PreviewTarget) => void;
  onClose: () => void;
}

export default function DecisionEvidencePicker({
  open,
  optionId,
  optionLabel,
  constraint,
  selectedRefs,
  savedRefKeys,
  currentBinding,
  cell,
  busy,
  onSelectRef,
  onChangeSpan,
  onChangeRelation,
  onConfirmToggle,
  onClearBinding,
  onOpenPreview,
  onClose,
}: DecisionEvidencePickerProps) {
  if (!open) return null;

  const eligibleRefs = selectedRefs.filter(
    (item) => item.state === "current" && !!item.snippet && savedRefKeys.has(refKey(item.ref)),
  );
  const activeRefKey = currentBinding ? refKey(currentBinding.ref) : "";
  const activeRefItem = selectedRefs.find((r) => refKey(r.ref) === activeRefKey) ?? null;

  const candidates = cell?.candidates ?? [];
  const activeSpan = currentBinding?.span ?? null;
  const snippet = cell?.citation?.snippet || activeRefItem?.snippet || "";
  const highlightSpan = activeSpan || (cell?.selected_span ? { start: cell.selected_span.start, end: cell.selected_span.end } : null);

  return (
    <section
      className="pa-compare-panel pa-decision-picker"
      aria-label={`选择 ${optionLabel} · ${constraint.name} 的原文依据`}
    >
      <div className="pa-row">
        <div>
          <h4>
            绑定依据 · {optionLabel} / {constraint.name}
          </h4>
          <small>
            只可选用已保存至本任务且当前有效的摘录；勾选带入后需确认用于本约束。
          </small>
        </div>
        <button type="button" className="ghost small" onClick={onClose}>
          完成选择
        </button>
      </div>

      {eligibleRefs.length === 0 ? (
        <p role="status">
          当前没有可用于决定的已保存有效依据。请先在上方挑选依据并点击「保存进度」，或处理待复核资料。
        </p>
      ) : (
        <div className="pa-compare-controls">
          <label>
            选择已保存依据
            <select
              aria-label={`为 ${optionLabel} ${constraint.name} 选择原文依据`}
              value={activeRefKey}
              disabled={busy}
              onChange={(e) => onSelectRef(e.target.value)}
            >
              <option value="">暂不绑定（待核实）</option>
              {eligibleRefs.map((item) => {
                const k = refKey(item.ref);
                return (
                  <option key={k} value={k}>
                    {refCitation(item)} · 片段 {item.ref.chunk_id}
                  </option>
                );
              })}
            </select>
          </label>

          {activeRefItem && (
            <div className="pa-ref-card">
              <div className="pa-row">
                <div className="pa-row-inline">
                  <strong>{refCitation(activeRefItem)}</strong>
                  {currentBinding && !currentBinding.confirmed ? (
                    <span className="pa-badge pa-badge-warn">已选材料，待确认用途</span>
                  ) : currentBinding?.confirmed ? (
                    <span className="pa-badge pa-badge-ok">已确认用于本约束</span>
                  ) : null}
                </div>
                <div className="pa-actions">
                  {activeRefItem.path && (
                    <button
                      type="button"
                      className="ghost small"
                      onClick={() =>
                        onOpenPreview({
                          locationId: activeRefItem.ref.location_id,
                          name: activeRefItem.current_name || activeRefItem.name,
                          ext: activeRefItem.ext || "",
                          path: activeRefItem.path || "",
                          focus: {
                            page: activeRefItem.page,
                            sheet: activeRefItem.sheet,
                            snippet,
                            match: highlightSpan && snippet ? sliceCodePoints(snippet, highlightSpan.start, highlightSpan.end)[1] : "",
                          },
                        })
                      }
                    >
                      查看原文
                    </button>
                  )}
                  <button
                    type="button"
                    className="ghost small"
                    disabled={busy}
                    onClick={onClearBinding}
                  >
                    移除绑定
                  </button>
                </div>
              </div>

              {snippet && (
                <blockquote className="pa-compare-quote">
                  {highlightSpan ? (
                    (() => {
                      const [before, mid, after] = sliceCodePoints(
                        snippet,
                        highlightSpan.start,
                        highlightSpan.end,
                      );
                      return (
                        <>
                          {before}
                          <mark className="pa-compare-mark">{mid}</mark>
                          {after}
                        </>
                      );
                    })()
                  ) : (
                    snippet
                  )}
                </blockquote>
              )}

              {candidates.length > 1 && (
                <div className="pa-compare-candidates">
                  <small>
                    {cell?.reason_code === "needs_selection"
                      ? "该段含多个数值（例如分项费与总价），请明确点选用于本约束的数值："
                      : "切换所引用的具体数值："}
                  </small>
                  <div className="pa-actions">
                    {candidates.map((cand) => {
                      const selected =
                        (activeSpan?.start === cand.start && activeSpan?.end === cand.end) ||
                        (!activeSpan &&
                          cell?.selected_span?.start === cand.start &&
                          cell?.selected_span?.end === cand.end);
                      return (
                        <button
                          key={`${cand.start}-${cand.end}-${optionId}`}
                          type="button"
                          aria-pressed={selected}
                          disabled={busy}
                          className={selected ? "primary small" : "ghost small"}
                          onClick={() =>
                            onChangeSpan({ start: cand.start, end: cand.end })
                          }
                        >
                          {cand.quote}
                        </button>
                      );
                    })}
                  </div>
                </div>
              )}

              {constraint.kind === "amount" && currentBinding && (
                <label className="pa-inline-check">
                  <input
                    type="checkbox"
                    disabled={busy}
                    checked={currentBinding.relation_mode === "quote_against_budget"}
                    onChange={(e) =>
                      onChangeRelation(
                        e.target.checked ? "quote_against_budget" : "same_metric",
                      )
                    }
                  />
                  确认以「方案报价对照预算上限」关系核验（两者并非同义词）
                </label>
              )}

              {currentBinding && (
                <div className="pa-row">
                  <label className="pa-inline-check">
                    <input
                      type="checkbox"
                      disabled={busy}
                      checked={currentBinding.confirmed}
                      onChange={(e) => onConfirmToggle(e.target.checked)}
                    />
                    已核对对象与口径，确认用于本约束
                  </label>
                </div>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}
