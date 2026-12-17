import { refKey } from "./api";
import type {
  DecisionBindingInput,
  DecisionChoice,
  DecisionConstraintInput,
  DecisionHistoryItem,
  DecisionOptionId,
  DecisionOptionInput,
  RefInput,
} from "./types";

export interface DecisionLocalDraft {
  draft_version?: number;
  task_id: string;
  base_revision: number;
  question: string;
  options: DecisionOptionInput[];
  constraints: DecisionConstraintInput[];
  bindings: DecisionBindingInput[];
  choice: DecisionChoice | null;
  rationale: string;
  next_step: string;
}

export interface LoadedDecisionDraft {
  draft: DecisionLocalDraft;
  reconfirmRequired: boolean;
}

export function decisionDraftKey(taskId: string): string {
  return `sourceloom.personal-agent.decision.task.${taskId}`;
}

export function createSampleProcurementConstraints(): DecisionConstraintInput[] {
  return [
    {
      constraint_id: "c1",
      name: "含税总价",
      kind: "amount",
      operator: "<=",
      value: "80",
      range_high: null,
      unit: "万元",
      tax_basis: "included",
      start_event: null,
      scope_note: "每套",
      source_mode: "user_defined",
      source_ref: null,
      source_span: null,
      confirmed: false,
    },
    {
      constraint_id: "c2",
      name: "签约后到货",
      kind: "duration",
      operator: "<=",
      value: "20",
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
  ];
}

export function createInitialDecisionDraft(
  taskId: string,
  revision: number,
  goal: string,
): DecisionLocalDraft {
  return {
    draft_version: 2,
    task_id: taskId,
    base_revision: revision,
    question: goal.trim() || "选择候选方案",
    options: [
      { option_id: "A", label: "方案甲", qualitative_notes: "" },
      { option_id: "B", label: "方案乙", qualitative_notes: "" },
    ],
    constraints: [
      {
        constraint_id: "c1",
        name: "",
        kind: "amount",
        operator: "<=",
        value: "",
        range_high: null,
        unit: "万元",
        tax_basis: "included",
        start_event: null,
        scope_note: null,
        source_mode: "user_defined",
        source_ref: null,
        source_span: null,
        confirmed: false,
      },
    ],
    bindings: [],
    choice: null,
    rationale: "",
    next_step: "",
  };
}

export function saveDecisionDraft(draft: DecisionLocalDraft): boolean {
  try {
    localStorage.setItem(
      decisionDraftKey(draft.task_id),
      JSON.stringify({ ...draft, draft_version: 2 }),
    );
    return true;
  } catch {
    return false;
  }
}

export function loadDecisionDraft(taskId: string): LoadedDecisionDraft | null {
  try {
    const raw = localStorage.getItem(decisionDraftKey(taskId));
    if (!raw) return null;
    const parsed = JSON.parse(raw);
    if (
      parsed?.task_id !== taskId ||
      !Array.isArray(parsed?.options) ||
      parsed.options.length !== 2 ||
      !Array.isArray(parsed?.constraints) ||
      parsed.constraints.length < 1
    ) {
      return null;
    }
    const rawDraft = parsed as DecisionLocalDraft;
    if (rawDraft.draft_version !== 2) {
      // 旧版草稿没有可验证确认来源，载入后清除自动确认标记，强制重新核对
      return {
        reconfirmRequired: true,
        draft: {
          ...rawDraft,
          draft_version: 2,
          constraints: rawDraft.constraints.map((c) => ({ ...c, confirmed: false })),
          bindings: (rawDraft.bindings || []).map((b) => ({ ...b, confirmed: false })),
        },
      };
    }
    return { draft: rawDraft, reconfirmRequired: false };
  } catch {
    return null;
  }
}

export function clearDecisionDraft(taskId: string): void {
  try {
    localStorage.removeItem(decisionDraftKey(taskId));
  } catch {
    /* ignore */
  }
}

export function collectDecisionRefs(item: DecisionHistoryItem): RefInput[] {
  const map = new Map<string, RefInput>();
  for (const b of item.recorded.bindings) {
    map.set(refKey(b.ref), b.ref);
  }
  for (const c of item.recorded.constraints) {
    if (c.source_ref) {
      map.set(refKey(c.source_ref), c.source_ref);
    }
  }
  return Array.from(map.values());
}

export function choiceLabel(
  choice: DecisionChoice,
  options: DecisionOptionInput[],
): string {
  if (choice === "defer") return "暂缓决定";
  const found = options.find((o) => o.option_id === choice);
  return found?.label || (choice === "A" ? "方案甲" : "方案乙");
}

export function makeDecisionMarkdown(item: DecisionHistoryItem): string {
  const rec = item.recorded;
  const lines: string[] = [
    "## 方案取舍记录（已由用户确认）",
    `决策问题 · ${rec.question}`,
    `最终选择 · ${choiceLabel(rec.choice, rec.options)}（记录于任务第 ${item.task_revision} 版 · ${item.created_at} · 规则 ${item.rule_version}）`,
  ];
  if (rec.rationale.trim()) {
    lines.push(`决策理由 · ${rec.rationale.trim()}`);
  }
  if (rec.next_step.trim()) {
    lines.push(`后续跟进 · ${rec.next_step.trim()}`);
  }

  lines.push(`### 硬约束核验汇总（${rec.evaluation.summary_text}）`);
  for (const c of rec.constraints) {
    const parts = rec.options.map((opt) => {
      const cell = rec.evaluation.cells.find(
        (itemCell) =>
          itemCell.constraint_id === c.constraint_id && itemCell.option_id === opt.option_id,
      );
      if (!cell) return `${opt.label}：待核实`;
      const cit = cell.citation
        ? `（出处：${cell.citation.name} · 版本 ${cell.citation.version_id}）`
        : "";
      return `${opt.label}：${cell.status_label}（${cell.display_value}）${cit}`;
    });
    lines.push(`- ${c.name}｜${parts.join("｜")}`);
  }

  if (rec.evaluation.open_questions.length) {
    lines.push(
      `### 记录时待核实事项\n${rec.evaluation.open_questions.map((q) => `- ${q}`).join("\n")}`,
    );
  }
  if (item.current_evidence_status.needs_review) {
    lines.push(`> 复核提示：${item.current_evidence_status.summary}`);
  }
  return lines.join("\n\n");
}

export function optionDisplayOrder(): DecisionOptionId[] {
  return ["A", "B"];
}
