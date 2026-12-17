import { makeDecisionMarkdown } from "./decision";
import type {
  CandidateMissing,
  CompareResponse,
  CompareSide,
  DecisionHistoryItem,
  RefInput,
  SelectedReference,
} from "./types";

export const draftKey = "sourceloom.personal-agent.draft.v1";
export const newDraftKey = "sourceloom.personal-agent.draft.new.v2";
export function taskDraftKey(taskId: string): string {
  return `sourceloom.personal-agent.draft.task.${taskId}`;
}

export const emptyDraft = { goal: "", source: "", terms: "", progress: "", next: "" };
export type Draft = typeof emptyDraft;

export interface LoadedDraftResult {
  draft: Draft;
  readable: boolean;
  fromLegacy: boolean;
  hasStored: boolean;
  baseRevision?: number;
}

function parseDraftFields(raw: string): Draft {
  const data = JSON.parse(raw);
  const next = { ...emptyDraft };
  for (const key of Object.keys(next) as (keyof Draft)[]) {
    if (typeof data?.[key] !== "string") throw new Error("草稿字段无效");
    next[key] = data[key];
  }
  return next;
}

/** 启动时保留兼容旧版 v1 草稿；损坏的数据不自动清空。 */
export function loadNewDraft(): LoadedDraftResult {
  const v2 = localStorage.getItem(newDraftKey);
  if (v2 !== null) {
    try {
      return { draft: parseDraftFields(v2), readable: true, fromLegacy: false, hasStored: true };
    } catch {
      return { draft: emptyDraft, readable: false, fromLegacy: false, hasStored: true };
    }
  }
  const legacy = localStorage.getItem(draftKey);
  if (legacy !== null) {
    try {
      return { draft: parseDraftFields(legacy), readable: true, fromLegacy: true, hasStored: true };
    } catch {
      return { draft: emptyDraft, readable: false, fromLegacy: true, hasStored: true };
    }
  }
  return { draft: emptyDraft, readable: true, fromLegacy: false, hasStored: false };
}

export function saveNewDraft(draft: Draft): boolean {
  try {
    const clean: Draft = {
      goal: draft.goal,
      source: draft.source,
      terms: draft.terms,
      progress: draft.progress,
      next: draft.next,
    };
    localStorage.setItem(newDraftKey, JSON.stringify(clean));
    return true;
  } catch {
    return false;
  }
}

export function clearNewDraft(clearLegacy = false): void {
  try {
    localStorage.removeItem(newDraftKey);
    if (clearLegacy) localStorage.removeItem(draftKey);
  } catch {
    /* ignore */
  }
}

export function loadTaskDraft(taskId: string): LoadedDraftResult | null {
  const raw = localStorage.getItem(taskDraftKey(taskId));
  if (raw === null) return null;
  try {
    const parsed = JSON.parse(raw);
    if (parsed?.task_id !== taskId || typeof parsed?.base_revision !== "number") {
      throw new Error("任务草稿标识不匹配");
    }
    return {
      draft: parseDraftFields(raw),
      readable: true,
      fromLegacy: false,
      hasStored: true,
      baseRevision: parsed.base_revision,
    };
  } catch {
    return { draft: emptyDraft, readable: false, fromLegacy: false, hasStored: true };
  }
}

export function saveTaskDraft(taskId: string, baseRevision: number, draft: Draft): boolean {
  try {
    localStorage.setItem(
      taskDraftKey(taskId),
      JSON.stringify({
        task_id: taskId,
        base_revision: baseRevision,
        goal: draft.goal,
        source: draft.source,
        terms: draft.terms,
        progress: draft.progress,
        next: draft.next,
      }),
    );
    return true;
  } catch {
    return false;
  }
}

export function clearTaskDraft(taskId: string): void {
  try {
    localStorage.removeItem(taskDraftKey(taskId));
  } catch {
    /* ignore */
  }
}

/** 保持 Beta 1 测试工具导出的兼容读取函数。 */
export function loadDraft(): Draft {
  const saved = localStorage.getItem(draftKey);
  if (!saved) return emptyDraft;
  return parseDraftFields(saved);
}

export function topics(terms: string): string[] {
  return [...new Set(terms.split(/\r?\n/).map((s) => s.trim()).filter(Boolean))];
}

export function refCitation(item: Pick<SelectedReference, "name" | "current_name" | "page" | "sheet" | "state">): string {
  const displayName = item.current_name || item.name;
  return [
    displayName,
    item.page && `第 ${item.page} 页`,
    item.sheet,
    item.state === "pending" && "有更新待确认",
  ]
    .filter(Boolean)
    .join(" · ");
}

export interface BriefOptions {
  draft: Draft;
  scopeLabel: string;
  revision: number | null;
  checkedAt: string | null;
  references: SelectedReference[];
  missingEvidence: CandidateMissing[];
  hasCheckedCandidates: boolean;
  notesOnly?: boolean;
  comparison?: CompareResponse | null;
  decision?: DecisionHistoryItem | null;
}

function sideCitationLine(side: CompareSide): string {
  const loc = [side.name, side.page && `第 ${side.page} 页`, side.sheet].filter(Boolean).join(" · ");
  return `${loc} · 版本 ${side.version_id} · 片段 ${side.ref.chunk_id}`;
}

function formatQualifiersSummary(side: CompareSide): string {
  const qs: string[] = [];
  if (side.metric_qualifier && side.metric_qualifier !== side.metric?.value && side.metric_qualifier !== side.metric?.quote) {
    qs.push(side.metric_qualifier);
  }
  for (const q of Object.values(side.qualifiers || {})) {
    const v = q.value || q.quote;
    if (v && !qs.includes(v)) qs.push(v);
  }
  if (side.sample_scope) {
    const sv = side.sample_scope.value || side.sample_scope.quote;
    if (sv && !qs.includes(sv)) qs.push(sv);
  }
  return qs.length ? qs.join(" · ") : "未提取";
}

export function makeComparisonMarkdown(comp: CompareResponse): string {
  const blocks = [
    "## 两份原文对照（系统整理，待人工复核）",
    `核对事项 · ${comp.focus} ｜ 状态 · ${comp.assessment.status_label}`,
    comp.checked_at ? `核验时间 · ${comp.checked_at}` : null,
    `- 左侧：${sideCitationLine(comp.left)}\n  > ${comp.left.snippet.replace(/\r?\n/g, "\n  > ")}\n  要素 · 对象：${comp.left.entity?.quote || "未提取"} ｜ 指标：${comp.left.metric?.value || "未提取"} ｜ 要求：${comp.left.requirement_display || "未提取"} ｜ 适用期：${comp.left.time_scope?.quote || "未提取"} ｜ 口径：${formatQualifiersSummary(comp.left)}`,
    `- 右侧：${sideCitationLine(comp.right)}\n  > ${comp.right.snippet.replace(/\r?\n/g, "\n  > ")}\n  要素 · 对象：${comp.right.entity?.quote || "未提取"} ｜ 指标：${comp.right.metric?.value || "未提取"} ｜ 要求：${comp.right.requirement_display || "未提取"} ｜ 适用期：${comp.right.time_scope?.quote || "未提取"} ｜ 口径：${formatQualifiersSummary(comp.right)}`,
    `### 观察到的事实\n${comp.assessment.observations.map((o) => `- ${o}`).join("\n")}`,
    `### 系统初步判断（待人工复核）\n${comp.assessment.summary}`,
  ].filter(Boolean) as string[];

  if (comp.assessment.uncertainties.length) {
    blocks.push(`### 仍待核对\n${comp.assessment.uncertainties.map((u) => `- ${u}`).join("\n")}`);
  }
  if (comp.assessment.next_action) {
    blocks.push(`### 建议操作\n- ${comp.assessment.next_action}`);
  }
  return blocks.join("\n\n");
}

export function makeBrief(opts: BriefOptions): string {
  const {
    draft,
    scopeLabel,
    revision,
    checkedAt,
    references,
    missingEvidence,
    hasCheckedCandidates,
    notesOnly = false,
    comparison = null,
    decision = null,
  } = opts;

  const parts: string[] = [];
  const headerLines = [`# ${draft.goal.trim() || "未命名任务"}`, `资料范围 · ${scopeLabel}`];
  if (revision !== null) headerLines.push(`保存记录 · 第 ${revision} 次`);
  if (checkedAt && !notesOnly) headerLines.push(`核验时间 · ${checkedAt}`);
  parts.push(headerLines.join("\n"));

  if (draft.progress.trim()) parts.push(`## 当前进度\n${draft.progress.trim()}`);
  if (draft.next.trim()) parts.push(`## 下一步\n${draft.next.trim()}`);

  const checklist = topics(draft.terms);
  if (checklist.length) {
    parts.push("## 核对清单\n" + checklist.map((s) => `- ${s}`).join("\n"));
  }

  if (notesOnly) {
    parts.push("（本次仅复制个人笔记与核对清单，未附原文摘录。）");
    return parts.join("\n\n");
  }

  const attached: SelectedReference[] = [];
  const pendingReview: SelectedReference[] = [];

  for (const item of references) {
    if (item.state === "current" && item.snippet) {
      attached.push(item);
    } else if (item.state === "pending" && item.includePendingInBrief && item.snippet) {
      attached.push(item);
    } else {
      pendingReview.push(item);
    }
  }

  if (attached.length) {
    const blocks = ["## 本次选入的出处"];
    attached.forEach((item, index) => {
      const ref: RefInput = item.ref;
      const versionTag = item.current_version_id || item.saved_version_id;
      const body = (item.snippet || "").replace(/\r?\n/g, "\n> ");
      blocks.push(
        `[${index + 1}] ${refCitation(item)} · 版本 ${versionTag} · 片段 ${ref.chunk_id}\n> ${body}`,
      );
    });
    parts.push(blocks.join("\n\n"));
  } else if (references.length === 0) {
    parts.push(hasCheckedCandidates ? "本次未附原文摘录。" : "尚未核对资料。");
  }

  if (pendingReview.length) {
    const lines = ["## 待复核"];
    for (const item of pendingReview) {
      let note = "需要重新核验，本次未附原文";
      if (item.state === "pending") note = "有更新待确认（默认未附原文）";
      else if (item.state === "changed") note = `版本或内容已变（原版本 ${item.saved_version_id}），本次未附原文`;
      else if (item.state === "unavailable") note = `已移除或不在范围（原版本 ${item.saved_version_id}），本次未附原文`;
      else if (item.state === "check_failed") note = "本次未能核验，未附原文";
      lines.push(`- ${item.name} · ${note}。`);
    }
    parts.push(lines.join("\n"));
  }

  if (missingEvidence.length) {
    const lines = ["## 检索缺口"];
    for (const m of missingEvidence) {
      lines.push(`- ${m.topic} · ${m.reason === "budget" ? "受篇幅限制未收录" : "本次未找到"}`);
    }
    parts.push(lines.join("\n"));
  }

  if (comparison && !notesOnly) {
    parts.push(makeComparisonMarkdown(comparison));
  }

  if (decision && !notesOnly && !decision.current_evidence_status.needs_review) {
    parts.push(makeDecisionMarkdown(decision));
  }

  return parts.join("\n\n");
}
