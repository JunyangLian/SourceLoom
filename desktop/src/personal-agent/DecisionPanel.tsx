import { useEffect, useMemo, useRef, useState } from "react";
import type { PreviewTarget } from "../views/DocumentPreviewModal";
import { ApiError, newRequestId, paApi, pickRefInput, refKey } from "./api";
import {
  choiceLabel,
  createInitialDecisionDraft,
  createSampleProcurementConstraints,
  loadDecisionDraft,
  saveDecisionDraft,
  type DecisionLocalDraft,
} from "./decision";
import DecisionEvidencePicker from "./DecisionEvidencePicker";
import type {
  ConstraintKind,
  ConstraintOperator,
  DecisionBindingInput,
  DecisionCellResult,
  DecisionChoice,
  DecisionConstraintInput,
  DecisionEvaluateResponse,
  DecisionHistoryItem,
  DecisionOptionId,
  RelationMode,
  SelectedReference,
  TaxBasis,
  TextSpanInput,
} from "./types";

interface DecisionPanelProps {
  open: boolean;
  ready: boolean;
  busy: boolean;
  taskId: string | null;
  revision: number | null;
  goal: string;
  selectedRefs: SelectedReference[];
  savedRefKeys: Set<string>;
  checkedAt?: string | null;
  attachedDecisionId: string | null;
  onAttachDecision: (item: DecisionHistoryItem | null) => void;
  onPreviewBrief: () => void;
  onOpenPreview: (target: PreviewTarget) => void;
  onClose: () => void;
  onDecisionsChanged: (items: DecisionHistoryItem[]) => void;
}

const AMOUNT_UNITS = ["万元", "元", "亿元", "USD", "美元"];
const DURATION_UNITS = ["工作日", "自然日", "小时", "分钟", "秒", "天", "月"];
const START_EVENTS = ["", "签约后", "合同生效后", "收到预付款后", "发货后", "中标后", "到货后", "验收后", "开工后", "下单后"];
const SCOPE_NOTES = ["", "每套", "整批"];

function cellBadgeClass(status: DecisionCellResult["status"]): string {
  if (status === "pass") return "pa-badge pa-badge-ok";
  if (status === "fail") return "pa-badge pa-badge-bad";
  return "pa-badge pa-badge-warn";
}

function opText(c: DecisionConstraintInput): string {
  const sym: Record<ConstraintOperator, string> = {
    "<=": "≤",
    "<": "<",
    ">=": "≥",
    ">": ">",
    "==": "=",
    range: "~",
  };
  if (c.operator === "range" && c.range_high) {
    return `${c.value}~${c.range_high} ${c.unit}`;
  }
  return `${sym[c.operator]} ${c.value} ${c.unit}`;
}

export default function DecisionPanel({
  open,
  ready,
  busy,
  taskId,
  revision,
  goal,
  selectedRefs,
  savedRefKeys,
  checkedAt,
  attachedDecisionId,
  onAttachDecision,
  onPreviewBrief,
  onOpenPreview,
  onClose,
  onDecisionsChanged,
}: DecisionPanelProps) {
  const [draft, setDraft] = useState<DecisionLocalDraft | null>(null);
  const [evalRes, setEvalRes] = useState<DecisionEvaluateResponse | null>(null);
  const [evalStale, setEvalStale] = useState(false);
  const [staleCellKeys, setStaleCellKeys] = useState<Set<string>>(() => new Set());
  const [evaluating, setEvaluating] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const [statusNote, setStatusNote] = useState("");
  const [history, setHistory] = useState<DecisionHistoryItem[]>([]);
  const [historyTotal, setHistoryTotal] = useState(0);
  const [loadingHistory, setLoadingHistory] = useState(false);
  const [pickerCell, setPickerCell] = useState<{
    optionId: DecisionOptionId;
    constraintId: string;
  } | null>(null);

  const evalSeqRef = useRef(0);
  const listSeqRef = useRef(0);
  const pendingSaveRef = useRef<{ fp: string; requestId: string } | null>(null);
  const ctxRef = useRef({ taskId, revision });
  ctxRef.current = { taskId, revision };

  // 当任务切换或任务版本变更时重建上下文，但保留同任务的未保存本地理由与选择
  useEffect(() => {
    evalSeqRef.current += 1;
    listSeqRef.current += 1;
    pendingSaveRef.current = null;
    setPickerCell(null);
    setError("");
    setStatusNote("");
    setEvalRes(null);
    setEvalStale(false);
    setStaleCellKeys(new Set());

    if (!taskId || !revision) {
      setDraft(null);
      setHistory([]);
      setHistoryTotal(0);
      return;
    }

    const loaded = loadDecisionDraft(taskId);
    if (loaded) {
      const validKeys = new Set(
        selectedRefs.filter((r) => savedRefKeys.has(refKey(r.ref))).map((r) => refKey(r.ref)),
      );
      const filteredBindings = loaded.draft.bindings
        .filter((b) => validKeys.has(refKey(b.ref)))
        .map((b) => ({ ...b, ref: pickRefInput(b.ref) }));
      const nextDraft: DecisionLocalDraft = {
        ...loaded.draft,
        draft_version: 2,
        base_revision: revision,
        bindings: filteredBindings,
      };
      setDraft(nextDraft);
      if (loaded.reconfirmRequired) {
        saveDecisionDraft(nextDraft);
        setEvalStale(true);
        setStatusNote("检测到旧版草稿缺少确认记录，已取消自动勾选，请重新核对约束与材料用途后手动确认。");
      } else if (loaded.draft.base_revision !== revision) {
        setEvalStale(true);
        setStatusNote("任务记录已更新，已保留您填写的文字与选择，请重新核对证据并计算满足情况。");
      }
    } else {
      setDraft(createInitialDecisionDraft(taskId, revision, goal));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [taskId, revision]);

  const savedRefStatesKey = useMemo(
    () =>
      selectedRefs
        .filter((r) => savedRefKeys.has(refKey(r.ref)))
        .map((r) => `${refKey(r.ref)}:${r.state}:${r.current_version_id ?? ""}`)
        .join(";"),
    [selectedRefs, savedRefKeys],
  );

  // 当已保存依据在任务内变为待复核或不可用时，失效现有计算结果并撤销受影响绑定确认
  useEffect(() => {
    if (!draft || draft.task_id !== taskId) return;
    const refByKey = new Map(selectedRefs.map((r) => [refKey(r.ref), r]));
    let changed = false;
    const nextBindings = draft.bindings.map((b) => {
      const r = refByKey.get(refKey(b.ref));
      if (b.confirmed && (!r || r.state !== "current" || !r.snippet || !savedRefKeys.has(refKey(b.ref)))) {
        changed = true;
        return { ...b, confirmed: false };
      }
      return b;
    });
    if (changed) {
      const nextDraft: DecisionLocalDraft = { ...draft, bindings: nextBindings };
      saveDecisionDraft(nextDraft);
      setDraft(nextDraft);
      setEvalStale(true);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [savedRefStatesKey, taskId]);

  const hasUnverifiedSavedRef = useMemo(
    () => selectedRefs.some((r) => savedRefKeys.has(refKey(r.ref)) && r.state !== "current"),
    [selectedRefs, savedRefKeys],
  );

  // 打开比较面板、任务版本更新或依据核验刷新时，重拉历史决定的当前依据状态
  useEffect(() => {
    if (open && ready && taskId && revision) {
      void fetchHistory(taskId, revision);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, ready, taskId, revision, checkedAt, hasUnverifiedSavedRef]);

  async function fetchHistory(tid: string, expectedRev: number) {
    const seq = ++listSeqRef.current;
    setLoadingHistory(true);
    try {
      const res = await paApi.listDecisions(tid);
      if (
        seq !== listSeqRef.current ||
        ctxRef.current.taskId !== tid ||
        ctxRef.current.revision !== expectedRev
      ) {
        return;
      }
      setHistory(res.items);
      setHistoryTotal(res.total);
      onDecisionsChanged(res.items);
    } catch {
      /* ignore silent history failure */
    } finally {
      if (seq === listSeqRef.current) setLoadingHistory(false);
    }
  }

  function updateDraft(
    mutator: (prev: DecisionLocalDraft) => DecisionLocalDraft,
    invalidate: boolean | string[] = true,
  ) {
    setDraft((prev) => {
      if (!prev) return prev;
      const next = mutator(prev);
      saveDecisionDraft(next);
      return next;
    });
    if (invalidate === true) {
      setEvalStale(true);
      setStaleCellKeys(
        new Set(
          (draft?.constraints ?? []).flatMap((c) => [
            `A|${c.constraint_id}`,
            `B|${c.constraint_id}`,
          ]),
        ),
      );
      setStatusNote("");
    } else if (Array.isArray(invalidate) && invalidate.length > 0) {
      setEvalStale(true);
      setStaleCellKeys((prev) => {
        const next = new Set(prev);
        for (const k of invalidate) next.add(k);
        return next;
      });
      setStatusNote("");
    }
  }

  const eligibleRefs = useMemo(
    () =>
      selectedRefs.filter(
        (r) => r.state === "current" && !!r.snippet && savedRefKeys.has(refKey(r.ref)),
      ),
    [selectedRefs, savedRefKeys],
  );

  if (!open) return null;

  if (!taskId || !revision || !draft) {
    return (
      <section className="pa-compare-panel pa-decision-panel" aria-label="比较方案">
        <div className="pa-row">
          <h3>比较方案</h3>
          <button type="button" className="ghost small" onClick={onClose}>
            返回任务
          </button>
        </div>
        <p role="status">请先在下方点击「保存进度」建立当前任务，再绑定原文依据比较两个候选方案。</p>
      </section>
    );
  }

  const bindMap = new Map<string, DecisionBindingInput>();
  for (const b of draft.bindings) {
    bindMap.set(`${b.option_id}|${b.constraint_id}`, b);
  }

  const cellMap = new Map<string, DecisionCellResult>();
  if (evalRes) {
    for (const c of evalRes.evaluation.cells) {
      cellMap.set(`${c.option_id}|${c.constraint_id}`, c);
    }
  }

  async function runEvaluate(overrideDraft?: DecisionLocalDraft) {
    const target = overrideDraft ?? draft;
    if (!target || !taskId || !revision || !ready) return;
    const incomplete = target.constraints.find(
      (c) =>
        !c.name.trim() ||
        !c.value.trim() ||
        (c.operator === "range" && !(c.range_high || "").trim()),
    );
    if (incomplete) {
      setError("请填写每条硬约束的名称与目标数值，或点击「填入采购示例（待确认）」后再计算。");
      return;
    }
    const seq = ++evalSeqRef.current;
    const startTaskId = taskId;
    const startRev = revision;
    setEvaluating(true);
    setError("");
    setStatusNote("");
    try {
      const res = await paApi.evaluateDecision({
        task_id: startTaskId,
        base_revision: startRev,
        question: target.question.trim() || "选择候选方案",
        options: target.options.map((o) => ({
          option_id: o.option_id,
          label: o.label.trim() || (o.option_id === "A" ? "方案甲" : "方案乙"),
          qualitative_notes: o.qualitative_notes,
        })),
        constraints: target.constraints.map((c) => ({
          ...c,
          scope_note: c.scope_note || null,
          source_ref: c.source_ref ? pickRefInput(c.source_ref) : null,
          confirmed: Boolean(c.confirmed),
        })),
        bindings: target.bindings.map((b) => ({
          ...b,
          ref: pickRefInput(b.ref),
          confirmed: Boolean(b.confirmed),
        })),
      });
      if (
        seq !== evalSeqRef.current ||
        ctxRef.current.taskId !== startTaskId ||
        ctxRef.current.revision !== startRev
      ) {
        return;
      }
      setEvalRes(res);
      setEvalStale(false);
      setStaleCellKeys(new Set());
    } catch (err) {
      if (
        seq !== evalSeqRef.current ||
        ctxRef.current.taskId !== startTaskId ||
        ctxRef.current.revision !== startRev
      ) {
        return;
      }
      if (err instanceof ApiError) {
        setError(err.message);
        if (err.status === 409) {
          void fetchHistory(startTaskId, startRev);
        }
      } else {
        setError("评估方案约束时遇到网络或服务异常，请稍后重试。");
      }
    } finally {
      if (seq === evalSeqRef.current) setEvaluating(false);
    }
  }

  async function handleSaveDecision() {
    if (!draft || !taskId || !revision || !evalRes || evalStale || !draft.choice) return;
    if ((draft.choice === "A" || draft.choice === "B") && !draft.rationale.trim()) {
      setError("选择最终方案时，请填写选择理由或偏离说明。");
      return;
    }

    const saveFp = JSON.stringify({
      fp: evalRes.fingerprint,
      choice: draft.choice,
      rationale: draft.rationale,
      next_step: draft.next_step,
    });
    const reqId =
      pendingSaveRef.current?.fp === saveFp
        ? pendingSaveRef.current.requestId
        : newRequestId();
    pendingSaveRef.current = { fp: saveFp, requestId: reqId };

    const startTaskId = taskId;
    const startRev = revision;
    setSaving(true);
    setError("");
    setStatusNote("");
    try {
      const saved = await paApi.saveDecision({
        request_id: reqId,
        task_id: startTaskId,
        base_revision: startRev,
        question: evalRes.question,
        options: evalRes.options,
        constraints: evalRes.constraints.map((c) => ({
          ...c,
          source_ref: c.source_ref ? pickRefInput(c.source_ref) : null,
        })),
        bindings: evalRes.bindings.map((b) => ({
          ...b,
          ref: pickRefInput(b.ref),
        })),
        fingerprint: evalRes.fingerprint,
        choice: draft.choice,
        rationale: draft.rationale,
        next_step: draft.next_step,
      });
      if (ctxRef.current.taskId !== startTaskId || ctxRef.current.revision !== startRev) {
        return;
      }
      pendingSaveRef.current = null;
      setStatusNote(
        `已记录用户选择「${choiceLabel(saved.choice, evalRes.options)}」（规则 ${evalRes.evaluation.rule_version}），未修改任务原文与引用。`,
      );
      await fetchHistory(startTaskId, startRev);
    } catch (err) {
      if (ctxRef.current.taskId !== startTaskId) return;
      if (err instanceof ApiError) {
        setError(err.message);
        if (err.status === 409) {
          void fetchHistory(startTaskId, startRev);
        }
      } else {
        setError("保存决定失败，您的选择、理由和下一步文字已保留，请核对后重试。");
      }
    } finally {
      setSaving(false);
    }
  }

  function mutateBinding(
    optionId: DecisionOptionId,
    constraintId: string,
    updater: (prev: DecisionBindingInput | null) => DecisionBindingInput | null,
    autoRunEval = false,
  ) {
    if (!draft) return;
    const others = draft.bindings.filter(
      (b) => !(b.option_id === optionId && b.constraint_id === constraintId),
    );
    const cur =
      draft.bindings.find(
        (b) => b.option_id === optionId && b.constraint_id === constraintId,
      ) ?? null;
    const nextB = updater(cur);
    const computedNext: DecisionLocalDraft = {
      ...draft,
      bindings: nextB ? [...others, nextB] : others,
    };
    saveDecisionDraft(computedNext);
    setDraft(computedNext);
    setEvalStale(true);
    setStaleCellKeys((prev) => {
      const next = new Set(prev);
      next.add(`${optionId}|${constraintId}`);
      return next;
    });
    setStatusNote("");
    if (autoRunEval && ready) {
      void runEvaluate(computedNext);
    }
  }

  function updateConstraint(id: string, patch: Partial<DecisionConstraintInput>) {
    if (!draft) return;
    const oldC = draft.constraints.find((c) => c.constraint_id === id);
    if (!oldC) return;
    const semanticKeys: (keyof DecisionConstraintInput)[] = [
      "name",
      "kind",
      "operator",
      "value",
      "range_high",
      "unit",
      "tax_basis",
      "start_event",
      "scope_note",
      "source_mode",
    ];
    const semanticChanged = semanticKeys.some(
      (k) => k in patch && patch[k] !== oldC[k],
    );

    const nextConstraints = draft.constraints.map((c) => {
      if (c.constraint_id !== id) return c;
      const next: DecisionConstraintInput = { ...c, ...patch };
      if (patch.kind && patch.kind !== c.kind) {
        next.unit = patch.kind === "amount" ? "万元" : "工作日";
        next.tax_basis = patch.kind === "amount" ? "included" : "unspecified";
        next.start_event = patch.kind === "duration" ? "签约后" : null;
        next.scope_note = patch.kind === "amount" ? next.scope_note : null;
      }
      if (patch.operator && patch.operator !== "range") {
        next.range_high = null;
      }
      if (semanticChanged && !("confirmed" in patch)) {
        next.confirmed = false;
      }
      return next;
    });

    const nextBindings = semanticChanged
      ? draft.bindings.map((b) =>
          b.constraint_id === id && b.confirmed ? { ...b, confirmed: false } : b,
        )
      : draft.bindings;

    const computedNext: DecisionLocalDraft = {
      ...draft,
      constraints: nextConstraints,
      bindings: nextBindings,
    };
    saveDecisionDraft(computedNext);
    setDraft(computedNext);
    setEvalStale(true);
    setStaleCellKeys((prev) => {
      const next = new Set(prev);
      next.add(`A|${id}`);
      next.add(`B|${id}`);
      return next;
    });
    setStatusNote(
      semanticChanged ? "约束条件已改动，已撤销本条约束及相关方案依据的确认状态，请重新核对确认。" : "",
    );
  }

  function addConstraint() {
    if (!draft || draft.constraints.length >= 4) return;
    const idx = draft.constraints.length + 1;
    updateDraft((prev) => ({
      ...prev,
      constraints: [
        ...prev.constraints,
        {
          constraint_id: `c${Date.now().toString(36)}_${idx}`,
          name: "",
          kind: "duration",
          operator: "<=",
          value: "",
          range_high: null,
          unit: "工作日",
          tax_basis: "unspecified",
          start_event: "签约后",
          scope_note: null,
          source_mode: "user_defined",
          source_ref: null,
          source_span: null,
          confirmed: false,
        },
      ],
    }));
  }

  function fillSampleConstraints() {
    if (!draft) return;
    const samples = createSampleProcurementConstraints();
    const keepIds = new Set(samples.map((s) => s.constraint_id));
    const computedNext: DecisionLocalDraft = {
      ...draft,
      constraints: samples,
      bindings: draft.bindings
        .filter((b) => keepIds.has(b.constraint_id))
        .map((b) => ({ ...b, confirmed: false })),
    };
    saveDecisionDraft(computedNext);
    setDraft(computedNext);
    setEvalStale(true);
    setStaleCellKeys(new Set(samples.flatMap((c) => [`A|${c.constraint_id}`, `B|${c.constraint_id}`])));
    setError("");
    setStatusNote("已填入采购示例条件（均为未确认状态），请核对数值、口径与材料用途后手动确认。");
  }

  function removeConstraint(id: string) {
    if (!draft || draft.constraints.length <= 1) return;
    if (pickerCell?.constraintId === id) setPickerCell(null);
    updateDraft((prev) => ({
      ...prev,
      constraints: prev.constraints.filter((c) => c.constraint_id !== id),
      bindings: prev.bindings.filter((b) => b.constraint_id !== id),
    }));
  }

  const activePickerConstraint = pickerCell
    ? draft.constraints.find((c) => c.constraint_id === pickerCell.constraintId) ?? null
    : null;
  const activePickerOption = pickerCell
    ? draft.options.find((o) => o.option_id === pickerCell.optionId) ?? null
    : null;
  const activePickerBinding = pickerCell
    ? bindMap.get(`${pickerCell.optionId}|${pickerCell.constraintId}`) ?? null
    : null;
  const activePickerEvalCell = pickerCell
    ? cellMap.get(`${pickerCell.optionId}|${pickerCell.constraintId}`) ?? null
    : null;

  const selectedOptionSummary =
    draft.choice === "A" || draft.choice === "B"
      ? evalRes?.evaluation.option_summaries.find((s) => s.option_id === draft.choice) ?? null
      : null;

  return (
    <section className="pa-compare-panel pa-decision-panel" aria-label="比较方案">
      <div className="pa-row">
        <div>
          <h3>比较方案（硬约束取舍）</h3>
          <small>
            区分「已选材料」「已确认用于本约束」「系统按规则计算」与「我的决定」；最终选择只能由人作出。
          </small>
        </div>
        <button type="button" className="ghost small" onClick={onClose}>
          返回任务
        </button>
      </div>

      {hasUnverifiedSavedRef && (
        <div role="alert" className="pa-confirm">
          <span>任务内存在「需要复核」依据，对应依据变更在未处理前不能作为有效方案证据参与计算。</span>
        </div>
      )}

      {error && <p role="alert">{error}</p>}
      {statusNote && <p role="status">{statusNote}</p>}

      <div className="pa-compare-controls">
        <label>
          要做的决定
          <input
            type="text"
            aria-label="要做的决定"
            maxLength={300}
            value={draft.question}
            disabled={busy || saving}
            onChange={(e) =>
              updateDraft((prev) => ({ ...prev, question: e.target.value }))
            }
          />
        </label>

        <div className="pa-columns">
          {draft.options.map((opt) => (
            <div key={opt.option_id} className="pa-decision-opt-box">
              <label>
                方案 {opt.option_id === "A" ? "甲" : "乙"} 名称
                <input
                  type="text"
                  aria-label={`方案${opt.option_id === "A" ? "甲" : "乙"}名称`}
                  maxLength={100}
                  value={opt.label}
                  disabled={busy || saving}
                  onChange={(e) =>
                    updateDraft((prev) => ({
                      ...prev,
                      options: prev.options.map((o) =>
                        o.option_id === opt.option_id ? { ...o, label: e.target.value } : o,
                      ),
                    }))
                  }
                />
              </label>
              <label>
                定性考虑（不混入数值通过率）
                <input
                  type="text"
                  aria-label={`方案${opt.option_id === "A" ? "甲" : "乙"}定性考虑`}
                  maxLength={500}
                  placeholder="例如：售后口碑、维护便利度…"
                  value={opt.qualitative_notes}
                  disabled={busy || saving}
                  onChange={(e) =>
                    updateDraft((prev) => ({
                      ...prev,
                      options: prev.options.map((o) =>
                        o.option_id === opt.option_id
                          ? { ...o, qualitative_notes: e.target.value }
                          : o,
                      ),
                    }))
                  }
                />
              </label>
            </div>
          ))}
        </div>

        <div className="pa-row">
          <strong>硬约束条件（1 至 4 条）</strong>
          <div className="pa-actions">
            <button
              type="button"
              className="ghost small"
              disabled={busy || saving}
              onClick={fillSampleConstraints}
            >
              填入采购示例（待确认）
            </button>
            {draft.constraints.length < 4 && (
              <button
                type="button"
                className="ghost small"
                disabled={busy || saving}
                onClick={addConstraint}
              >
                添加约束
              </button>
            )}
          </div>
        </div>

        <div className="pa-decision-constraints">
          {draft.constraints.map((c) => {
            const units = c.kind === "amount" ? AMOUNT_UNITS : DURATION_UNITS;
            return (
              <div key={c.constraint_id} className="pa-decision-constraint-row">
                <div className="pa-decision-c-fields">
                  <input
                    type="text"
                    aria-label={`约束名称-${c.constraint_id}`}
                    value={c.name}
                    maxLength={100}
                    placeholder="约束名称，如：含税总价"
                    onChange={(e) =>
                      updateConstraint(c.constraint_id, { name: e.target.value })
                    }
                  />
                  <select
                    aria-label={`约束类别-${c.constraint_id}`}
                    value={c.kind}
                    onChange={(e) =>
                      updateConstraint(c.constraint_id, {
                        kind: e.target.value as ConstraintKind,
                      })
                    }
                  >
                    <option value="amount">金额</option>
                    <option value="duration">时长/交期</option>
                  </select>
                  <select
                    aria-label={`约束方向-${c.constraint_id}`}
                    value={c.operator}
                    onChange={(e) =>
                      updateConstraint(c.constraint_id, {
                        operator: e.target.value as ConstraintOperator,
                      })
                    }
                  >
                    <option value="<=">≤ 不超过</option>
                    <option value="<">&lt; 严格小于</option>
                    <option value=">=">≥ 不少于</option>
                    <option value=">">&gt; 严格大于</option>
                    <option value="==">= 等于</option>
                    <option value="range">区间</option>
                  </select>
                  <input
                    type="text"
                    aria-label={`约束阈值-${c.constraint_id}`}
                    value={c.value}
                    maxLength={40}
                    placeholder={c.kind === "amount" ? "目标数值，如 80" : "目标数值，如 20"}
                    onChange={(e) =>
                      updateConstraint(c.constraint_id, { value: e.target.value })
                    }
                  />
                  {c.operator === "range" && (
                    <input
                      type="text"
                      aria-label={`约束上限-${c.constraint_id}`}
                      value={c.range_high || ""}
                      maxLength={40}
                      placeholder="上限值"
                      onChange={(e) =>
                        updateConstraint(c.constraint_id, { range_high: e.target.value })
                      }
                    />
                  )}
                  <select
                    aria-label={`约束单位-${c.constraint_id}`}
                    value={c.unit}
                    onChange={(e) =>
                      updateConstraint(c.constraint_id, { unit: e.target.value })
                    }
                  >
                    {units.map((u) => (
                      <option key={u} value={u}>
                        {u}
                      </option>
                    ))}
                  </select>
                  {c.kind === "amount" ? (
                    <>
                      <select
                        aria-label={`含税口径-${c.constraint_id}`}
                        value={c.tax_basis}
                        onChange={(e) =>
                          updateConstraint(c.constraint_id, {
                            tax_basis: e.target.value as TaxBasis,
                          })
                        }
                      >
                        <option value="included">含税</option>
                        <option value="excluded">未税</option>
                        <option value="unspecified">不限含税口径</option>
                      </select>
                      <select
                        aria-label={`适用范围-${c.constraint_id}`}
                        value={c.scope_note || ""}
                        onChange={(e) =>
                          updateConstraint(c.constraint_id, {
                            scope_note: e.target.value || null,
                          })
                        }
                      >
                        {SCOPE_NOTES.map((sn) => (
                          <option key={sn || "none"} value={sn}>
                            {sn || "不限套数范围"}
                          </option>
                        ))}
                      </select>
                    </>
                  ) : (
                    <select
                      aria-label={`起算节点-${c.constraint_id}`}
                      value={c.start_event || ""}
                      onChange={(e) =>
                        updateConstraint(c.constraint_id, {
                          start_event: e.target.value || null,
                        })
                      }
                    >
                      {START_EVENTS.map((ev) => (
                        <option key={ev || "none"} value={ev}>
                          {ev || "不限起算点"}
                        </option>
                      ))}
                    </select>
                  )}
                  <label className="pa-inline-check">
                    <input
                      type="checkbox"
                      aria-label={`确认约束-${c.constraint_id}`}
                      checked={Boolean(c.confirmed)}
                      disabled={busy || saving}
                      onChange={(e) =>
                        updateConstraint(c.constraint_id, { confirmed: e.target.checked })
                      }
                    />
                    {c.confirmed ? "已确认本条约束" : "确认本条约束"}
                  </label>
                  <span className="pa-badge">用户设定</span>
                  {draft.constraints.length > 1 && (
                    <button
                      type="button"
                      className="ghost small"
                      onClick={() => removeConstraint(c.constraint_id)}
                    >
                      移除约束
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>

        <div className="pa-decision-matrix" role="region" aria-label="硬约束对照矩阵">
          {draft.constraints.map((c) => (
            <article key={c.constraint_id} className="pa-decision-row-card">
              <div className="pa-decision-row-head">
                <strong>
                  {c.name.trim() || "未命名约束"} · {c.value.trim() ? opText(c) : "待填写阈值"}
                </strong>
                <small>
                  {c.kind === "amount"
                    ? `${c.tax_basis === "included" ? "含税" : c.tax_basis === "excluded" ? "未税" : "不限含税"}${c.scope_note ? ` · ${c.scope_note}` : ""}`
                    : c.start_event || "不限起算点"}
                  {c.confirmed ? " · 用户设定（已确认）" : " · 用户设定（待确认）"}
                </small>
              </div>
              <div className="pa-columns">
                {draft.options.map((opt) => {
                  const key = `${opt.option_id}|${c.constraint_id}`;
                  const binding = bindMap.get(key) ?? null;
                  const cell = cellMap.get(key) ?? null;
                  const cellStale = staleCellKeys.has(key);
                  const boundRef = binding
                    ? selectedRefs.find((r) => refKey(r.ref) === refKey(binding.ref)) ?? null
                    : null;
                  return (
                    <div key={key} className="pa-decision-cell">
                      <div className="pa-row">
                        <span className="pa-decision-opt-name">{opt.label}</span>
                        {cell && !cellStale ? (
                          <span className={cellBadgeClass(cell.status)}>
                            {cell.status_label} · {cell.display_value}
                          </span>
                        ) : (
                          <span className="pa-badge pa-badge-warn">
                            {!c.confirmed
                              ? "待确认约束"
                              : binding
                                ? binding.confirmed
                                  ? "已修改 · 待重新计算"
                                  : "已选材料，待确认用途"
                                : "待绑定依据"}
                          </span>
                        )}
                      </div>

                      {cell && !cellStale ? (
                        <p className="pa-decision-cell-reason">{cell.reason}</p>
                      ) : boundRef ? (
                        <p className="pa-decision-cell-reason">
                          {binding && !binding.confirmed
                            ? `已选材料：${boundRef.current_name || boundRef.name}，待确认用途（请点击「更改依据」核对原文并勾选确认）。`
                            : `已选依据：${boundRef.current_name || boundRef.name}`}
                        </p>
                      ) : (
                        <p className="pa-decision-cell-reason pa-muted">尚未绑定原文依据。</p>
                      )}

                      <div className="pa-actions">
                        <button
                          type="button"
                          className="ghost small"
                          disabled={busy || saving}
                          onClick={() =>
                            setPickerCell({
                              optionId: opt.option_id,
                              constraintId: c.constraint_id,
                            })
                          }
                        >
                          {binding ? "更改依据" : "选择依据"}
                        </button>
                        {boundRef?.path && (
                          <button
                            type="button"
                            className="ghost small"
                            onClick={() =>
                              onOpenPreview({
                                locationId: boundRef.ref.location_id,
                                name: boundRef.current_name || boundRef.name,
                                ext: boundRef.ext || "",
                                path: boundRef.path || "",
                                focus: {
                                  page: boundRef.page,
                                  sheet: boundRef.sheet,
                                  snippet: boundRef.snippet || "",
                                  match: cell?.selected_span?.quote || "",
                                },
                              })
                            }
                          >
                            查看原文
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            </article>
          ))}
        </div>

        {activePickerConstraint && activePickerOption && (
          <DecisionEvidencePicker
            open
            optionId={activePickerOption.option_id}
            optionLabel={activePickerOption.label}
            constraint={activePickerConstraint}
            selectedRefs={selectedRefs}
            savedRefKeys={savedRefKeys}
            currentBinding={activePickerBinding}
            cell={activePickerEvalCell}
            busy={busy || evaluating || saving}
            onSelectRef={(refKeyStr) => {
              if (!refKeyStr) {
                mutateBinding(
                  activePickerOption.option_id,
                  activePickerConstraint.constraint_id,
                  () => null,
                );
                return;
              }
              const targetRef = eligibleRefs.find((r) => refKey(r.ref) === refKeyStr);
              if (!targetRef) return;
              // 选材料与确认用途严格分离：换材料或初选统一回到未确认，也不按约束名称猜预算关系
              mutateBinding(
                activePickerOption.option_id,
                activePickerConstraint.constraint_id,
                () => ({
                  option_id: activePickerOption.option_id,
                  constraint_id: activePickerConstraint.constraint_id,
                  ref: pickRefInput(targetRef.ref),
                  span: null,
                  relation_mode: "same_metric",
                  confirmed: false,
                }),
                Boolean(
                  activePickerConstraint.name.trim() &&
                    activePickerConstraint.value.trim(),
                ),
              );
            }}
            onChangeSpan={(span: TextSpanInput | null) =>
              mutateBinding(
                activePickerOption.option_id,
                activePickerConstraint.constraint_id,
                (prev) => (prev ? { ...prev, span, confirmed: false } : null),
                Boolean(
                  activePickerConstraint.name.trim() &&
                    activePickerConstraint.value.trim(),
                ),
              )
            }
            onChangeRelation={(mode: RelationMode) =>
              mutateBinding(
                activePickerOption.option_id,
                activePickerConstraint.constraint_id,
                (prev) => (prev ? { ...prev, relation_mode: mode, confirmed: false } : null),
                Boolean(
                  activePickerConstraint.name.trim() &&
                    activePickerConstraint.value.trim(),
                ),
              )
            }
            onConfirmToggle={(confirmed: boolean) =>
              mutateBinding(
                activePickerOption.option_id,
                activePickerConstraint.constraint_id,
                (prev) => (prev ? { ...prev, confirmed } : null),
                true,
              )
            }
            onClearBinding={() =>
              mutateBinding(
                activePickerOption.option_id,
                activePickerConstraint.constraint_id,
                () => null,
                true,
              )
            }
            onOpenPreview={onOpenPreview}
            onClose={() => setPickerCell(null)}
          />
        )}

        <div className="pa-row">
          <button
            type="button"
            className="primary small"
            disabled={!ready || busy || evaluating || saving}
            onClick={() => void runEvaluate()}
          >
            {evaluating ? "正在核对计算…" : evalRes && !evalStale ? "重新计算满足情况" : "计算满足情况"}
          </button>
          {evalStale && (
            <small className="pa-muted">参数或依据已改动，请重新计算后再保存决定。</small>
          )}
        </div>

        {evalRes && !evalStale && (
          <div className="pa-compare-blocks">
            <div>
              <strong>系统按规则计算汇总（不自动做决定）</strong>
              <p>{evalRes.evaluation.summary_text}</p>
              <ul>
                {evalRes.evaluation.option_summaries.map((s) => (
                  <li key={s.option_id}>
                    <strong>{s.label}</strong>（{s.overall_label}）：{s.ordered_summary}
                  </li>
                ))}
              </ul>
              {evalRes.evaluation.comparison_note && (
                <p className="pa-muted">{evalRes.evaluation.comparison_note}</p>
              )}
            </div>

            {!!evalRes.evaluation.open_questions.length && (
              <div>
                <strong>还需确认</strong>
                <ul>
                  {evalRes.evaluation.open_questions.map((q) => (
                    <li key={q}>{q}</li>
                  ))}
                </ul>
              </div>
            )}
          </div>
        )}

        <div className="pa-decision-choice-box">
          <strong>我的选择（需人工选定）</strong>
          <div className="pa-actions" role="group" aria-label="我的最终选择">
            {(
              [
                ...draft.options.map((opt): [DecisionChoice, string] => [opt.option_id, opt.label]),
                ["defer", "暂缓决定"] as [DecisionChoice, string],
              ]
            ).map(([cKey, label]) => {
              const active = draft.choice === cKey;
              return (
                <button
                  key={cKey}
                  type="button"
                  aria-pressed={active}
                  disabled={saving || busy}
                  className={active ? "primary small" : "ghost small"}
                  onClick={() =>
                    updateDraft((prev) => ({ ...prev, choice: cKey }), false)
                  }
                >
                  {label}
                </button>
              );
            })}
          </div>

          {selectedOptionSummary && !selectedOptionSummary.all_passed && (
            <div role="alert" className="pa-confirm">
              <span>
                注意：当前所选「{selectedOptionSummary.label}」仍{selectedOptionSummary.overall_label}（
                {selectedOptionSummary.ordered_summary}）。若坚持选择该方案，请在下方写明偏离原因，系统将如实保留风险提示。
              </span>
            </div>
          )}

          <div className="pa-columns">
            <label>
              选择理由
              <textarea
                aria-label="决策理由"
                rows={2}
                maxLength={4000}
                placeholder="写明为何选甲、选乙或暂缓……"
                value={draft.rationale}
                onChange={(e) =>
                  updateDraft((prev) => ({ ...prev, rationale: e.target.value }), false)
                }
              />
            </label>
            <label>
              下一步计划
              <textarea
                aria-label="决策下一步"
                rows={2}
                maxLength={4000}
                placeholder="例如：要求乙方补充盖章版书面承诺……"
                value={draft.next_step}
                onChange={(e) =>
                  updateDraft((prev) => ({ ...prev, next_step: e.target.value }), false)
                }
              />
            </label>
          </div>

          <div className="pa-actions">
            <button
              type="button"
              className="primary small"
              disabled={!ready || saving || evaluating || !evalRes || evalStale || !draft.choice}
              onClick={() => void handleSaveDecision()}
            >
              {saving ? "保存中…" : "保存我的决定"}
            </button>
            <button
              type="button"
              className="ghost small"
              onClick={onPreviewBrief}
            >
              预览交接稿
            </button>
          </div>
        </div>
      </div>

      <div className="pa-decision-history">
        <div className="pa-row">
          <strong>历史决定记录（{historyTotal}）</strong>
          {loadingHistory && <small>加载中…</small>}
        </div>
        {history.length === 0 ? (
          <small className="pa-muted">暂无已确认的决策记录。只保存个人草稿或未确认计算不会写入正式历史。</small>
        ) : (
          history.map((item) => {
            const isAttached = attachedDecisionId === item.decision_id;
            const cText = choiceLabel(item.recorded.choice, item.recorded.options);
            return (
              <article key={item.decision_id} className="pa-ref-card">
                <div className="pa-row">
                  <strong>
                    当时的决定：{cText}（第 {item.task_revision} 版 · {item.created_at.slice(0, 19).replace("T", " ")} · 规则 {item.rule_version}）
                  </strong>
                  <span
                    className={
                      item.current_evidence_status.needs_review
                        ? "pa-badge pa-badge-warn"
                        : "pa-badge pa-badge-ok"
                    }
                  >
                    {item.current_evidence_status.needs_review ? "依据已变化，待复核" : "依据当前有效"}
                  </span>
                </div>
                <p>
                  问题：{item.recorded.question} ｜ 汇总：{item.recorded.evaluation.summary_text}
                </p>
                {item.recorded.rationale && <p>理由：{item.recorded.rationale}</p>}
                {!!item.recorded.evaluation.cells.length && (
                  <ul className="pa-history-refs">
                    {item.recorded.constraints.map((rc) => {
                      const parts = item.recorded.options.map((ro) => {
                        const cell = item.recorded.evaluation.cells.find(
                          (cc) => cc.constraint_id === rc.constraint_id && cc.option_id === ro.option_id,
                        );
                        if (!cell) return `${ro.label}：待核实`;
                        const cit = cell.citation
                          ? `（${cell.citation.name} · 版本 ${cell.citation.version_id}）`
                          : "";
                        return `${ro.label}：${cell.status_label}（${cell.display_value}）${cit}`;
                      });
                      return (
                        <li key={rc.constraint_id}>
                          {rc.name}：{parts.join(" ｜ ")}
                        </li>
                      );
                    })}
                  </ul>
                )}
                {item.current_evidence_status.needs_review && (
                  <p role="alert" className="pa-muted">
                    当前依据状态：{item.current_evidence_status.summary}（仅展示当时记录的结构化数值与出处标识，不回显旧摘录正文，也不作为当前已核验推荐附入交接稿。）
                  </p>
                )}
                <div className="pa-actions">
                  <button
                    type="button"
                    className={isAttached ? "primary small" : "ghost small"}
                    disabled={item.current_evidence_status.needs_review && !isAttached}
                    onClick={() => onAttachDecision(isAttached ? null : item)}
                  >
                    {isAttached
                      ? "已附入交接稿（点击移出）"
                      : item.current_evidence_status.needs_review
                        ? "依据待复核（不可作为推荐附入）"
                        : "附入交接稿"}
                  </button>
                </div>
              </article>
            );
          })
        )}
      </div>
    </section>
  );
}
