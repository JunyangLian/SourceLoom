import { refKey } from "./api";
import { topics, type Draft } from "./brief";
import type {
  CandidateMissing,
  ReviewItem,
  ScopeIssue,
  SelectedReference,
} from "./types";

export interface ReviewTargetContext {
  active: boolean;
  ready: boolean;
  taskId: string | null;
  revision: number | null;
  source: string;
  editEpoch: number;
}

export interface HandoffSnapshot {
  taskId: string | null;
  revision: number | null;
  source: string;
  scopeLabel: string;
  scopeIssue: ScopeIssue | null;
  staleRevision: boolean;
  draft: Draft;
  items: SelectedReference[];
  missingEvidence: CandidateMissing[];
  hasCheckedCandidates: boolean;
  checkedAt: string | null;
  comparison?: { assessment: { fingerprint: string } } | null;
  decision?: { decision_id: string; fingerprint: string; needs_review: boolean } | null;
}

export interface CopyGateState {
  kind:
    | "offline"
    | "scope_unavailable"
    | "incomplete"
    | "error"
    | "stale_revision"
    | "changed"
    | "preview_out_of_sync";
  message: string;
  confirmedFingerprint: string | null;
  canConfirm: boolean;
  canRetry: boolean;
}

export type ReconcileResult =
  | { ok: true; items: SelectedReference[] }
  | { ok: false; reason: "missing" | "duplicate" | "extra" | "identity_mismatch" };

export function reviewItemToSelected(
  item: ReviewItem,
  prev?: SelectedReference,
): SelectedReference {
  return {
    ref: item.ref,
    name: item.name,
    current_name: item.current_name,
    ext: item.ext,
    path: item.path,
    state: item.state,
    reason: item.reason,
    saved_version_id: item.saved_version_id,
    current_version_id: item.current_version_id,
    page: item.page,
    sheet: item.sheet,
    snippet: item.snippet,
    saved_excerpt_available: item.saved_excerpt_available,
    saved_snippet: item.saved_snippet,
    current_preview: item.current_preview,
    includePendingInBrief: item.state === "pending" ? !!prev?.includePendingInBrief : false,
  };
}

export function isAttachable(item: SelectedReference): boolean {
  if (item.state === "current" && !!item.snippet) return true;
  if (item.state === "pending" && !!item.includePendingInBrief && !!item.snippet) return true;
  return false;
}

export function markUnverified(
  items: SelectedReference[],
  reason: string,
): SelectedReference[] {
  return items.map((item) => ({
    ...item,
    state: "check_failed",
    reason,
    path: null,
    snippet: null,
    saved_snippet: null,
    current_preview: null,
    includePendingInBrief: false,
  }));
}

export function reconcileReviewItems(
  requested: SelectedReference[],
  returned: ReviewItem[],
): ReconcileResult {
  const requestedMap = new Map<string, SelectedReference>();
  for (const prev of requested) {
    requestedMap.set(refKey(prev.ref), prev);
  }

  const matched = new Map<string, ReviewItem>();
  for (const item of returned) {
    if (!item || !item.ref) {
      return { ok: false, reason: "identity_mismatch" };
    }
    const key = refKey(item.ref);
    if (!requestedMap.has(key)) {
      return {
        ok: false,
        reason: returned.length > requested.length ? "extra" : "identity_mismatch",
      };
    }
    if (matched.has(key)) {
      return { ok: false, reason: "duplicate" };
    }
    matched.set(key, item);
  }

  if (matched.size !== requested.length) {
    return { ok: false, reason: "missing" };
  }

  // 仅响应顺序变化时按完整身份还原用户原有排列顺序与勾选标记
  const reconciled = requested.map((prev) => {
    const matchedItem = matched.get(refKey(prev.ref))!;
    return reviewItemToSelected(matchedItem, prev);
  });
  return { ok: true, items: reconciled };
}

/** 计算与时间无关的语义指纹，用于判断二次确认或预演至复制期间内容/状态是否发生实质变更。 */
export function handoffContentFingerprint(snap: HandoffSnapshot): string {
  return JSON.stringify({
    taskId: snap.taskId,
    revision: snap.revision,
    source: snap.source,
    scopeLabel: snap.scopeLabel,
    scopeIssue: snap.scopeIssue
      ? { code: snap.scopeIssue.code, message: snap.scopeIssue.message }
      : null,
    staleRevision: snap.staleRevision,
    goal: snap.draft.goal.trim(),
    terms: topics(snap.draft.terms),
    progress: snap.draft.progress.trim(),
    next: snap.draft.next.trim(),
    items: snap.items.map((it) => ({
      key: refKey(it.ref),
      state: it.state,
      reason: it.reason,
      attachable: isAttachable(it),
      includePending: !!it.includePendingInBrief,
      name: it.name,
      currentName: it.current_name,
      page: it.page,
      sheet: it.sheet,
      savedVer: it.saved_version_id,
      curVer: it.current_version_id,
      snippet: isAttachable(it) ? it.snippet : null,
    })),
    missingEvidence: snap.missingEvidence,
    hasCheckedCandidates: snap.hasCheckedCandidates,
    comparisonFp: snap.comparison?.assessment.fingerprint ?? null,
    decisionFp: snap.decision
      ? `${snap.decision.decision_id}|${snap.decision.fingerprint}|${snap.decision.needs_review}`
      : null,
  });
}

export function describeChangedGateMessage(
  prevItems: SelectedReference[],
  nextItems: SelectedReference[],
  isSecondConfirmation: boolean,
): string {
  const prevByKey = new Map(prevItems.map((it) => [refKey(it.ref), it]));
  const newlyPending = nextItems.filter((it) => {
    const prev = prevByKey.get(refKey(it.ref));
    return it.state === "pending" && prev?.state !== "pending";
  });
  if (newlyPending.length > 0) {
    const names = newlyPending.map((it) => it.current_name || it.name).join("、");
    return `「${names}」已变为有更新待确认（默认不附原文），已刷新下方交接稿并暂停复制。可在上方勾选「本次交接附带此版本」，或核对后点击「确认复制当前交接稿」。`;
  }
  if (isSecondConfirmation) {
    return "确认期间引用状态再次发生变化，已刷新下方交接稿并暂停复制。请重新核对后再决定是否确认复制。";
  }
  return "引用状态在预览期间发生变化，已刷新下方交接稿并暂停复制。请核对后点击「确认复制当前交接稿」。";
}
