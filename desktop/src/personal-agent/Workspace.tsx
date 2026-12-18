import { useCallback, useEffect, useMemo, useRef, useState, type FormEvent } from "react";
import { api, type KnowledgeLibrary } from "../api";
import Icon from "../Icon";
import DocumentPreviewModal, { type PreviewTarget } from "../views/DocumentPreviewModal";
import { ApiError, newRequestId, paApi, pickRefInput, refKey } from "./api";
import {
  clearNewDraft,
  clearTaskDraft,
  emptyDraft,
  loadNewDraft,
  loadTaskDraft,
  makeBrief,
  makeComparisonMarkdown,
  saveNewDraft,
  saveTaskDraft,
  topics,
  type Draft,
} from "./brief";
import Comparison from "./Comparison";
import { clearDecisionDraft } from "./decision";
import DecisionPanel from "./DecisionPanel";
import {
  describeChangedGateMessage,
  handoffContentFingerprint,
  markUnverified,
  reconcileReviewItems,
  reviewItemToSelected,
  type CopyGateState,
  type HandoffSnapshot,
  type ReviewTargetContext,
} from "./review";
import EvidenceReview from "./EvidenceReview";
import History from "./History";
import ConversationPanel from "./ConversationPanel";
import MemoryPanel from "./MemoryPanel";
import ResumePanel from "./ResumePanel";
import TaskPicker from "./TaskPicker";
import type {
  CandidateEvidence,
  CandidateResponse,
  CompareResponse,
  DecisionHistoryItem,
  RefInput,
  SavedCheckpoint,
  SavedTaskSummary,
  SelectedReference,
  TextSpanInput,
} from "./types";
import "./workspace.css";

interface PendingAction {
  kind: "new" | "switch";
  targetTaskId?: string;
}

interface ConflictState {
  currentRevision?: number;
  message: string;
}

function candidateToSelected(cand: CandidateEvidence): SelectedReference {
  if (!cand.ref) {
    throw new Error("无法选取缺少位置指纹的候选摘录");
  }
  const excerpt = cand.excerpt || cand.snippet;
  return {
    ref: cand.ref,
    name: cand.name,
    current_name: cand.name,
    ext: cand.ext,
    path: cand.path ?? null,
    state: cand.pending_update ? "pending" : "current",
    reason: cand.pending_update ? "pending_update" : null,
    saved_version_id: cand.version_id,
    current_version_id: cand.version_id,
    page: cand.page,
    sheet: cand.sheet,
    snippet: excerpt,
    saved_excerpt_available: true,
    saved_snippet: excerpt,
    current_preview: null,
    includePendingInBrief: false,
  };
}

function snapshotFingerprint(
  draft: Draft,
  refs: SelectedReference[],
): string {
  return JSON.stringify({
    goal: draft.goal.trim(),
    source: draft.source,
    terms: topics(draft.terms),
    progress: draft.progress,
    next: draft.next,
    refs: refs.map((r) => refKey(r.ref)),
  });
}

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

function initialBoot() {
  return loadNewDraft();
}

export default function Workspace({ active, ready }: { active: boolean; ready: boolean }) {
  const [boot] = useState(initialBoot);
  const [draft, setDraft] = useState<Draft>(boot.draft);
  const [hasLegacyDraft, setHasLegacyDraft] = useState(boot.fromLegacy && boot.hasStored);
  const [storage, setStorage] = useState<"ok" | "unreadable" | "failed">(
    boot.readable ? "ok" : "unreadable",
  );

  // Saved task session identity
  const [taskId, setTaskId] = useState<string | null>(null);
  const [revision, setRevision] = useState<number | null>(null);
  const [savedSourceLabel, setSavedSourceLabel] = useState<string>("");
  const [savedAt, setSavedAt] = useState<string | null>(null);
  const [scopeIssue, setScopeIssue] = useState<{ code: string; message: string } | null>(null);
  const [selectedRefs, setSelectedRefs] = useState<SelectedReference[]>([]);
  const [checkedAt, setCheckedAt] = useState<string | null>(null);
  const [baselineFp, setBaselineFp] = useState<string>(() => snapshotFingerprint(emptyDraft, []));
  const [relevanceOrigin, setRelevanceOrigin] = useState<string>("");

  // Candidates & library state
  const [libraries, setLibraries] = useState<KnowledgeLibrary[]>([]);
  const [libraryError, setLibraryError] = useState(false);
  const [libRefresh, setLibRefresh] = useState(0);
  const [packet, setPacket] = useState<CandidateResponse | null>(null);
  const [replacingItem, setReplacingItem] = useState<SelectedReference | null>(null);

  // Task list & history drawers
  const [pickerOpen, setPickerOpen] = useState(false);
  const [tasks, setTasks] = useState<SavedTaskSummary[]>([]);
  const [tasksTotal, setTasksTotal] = useState(0);
  const [tasksLoading, setTasksLoading] = useState(false);
  const [tasksError, setTasksError] = useState("");
  const [taskQuery, setTaskQuery] = useState("");

  const [historyOpen, setHistoryOpen] = useState(false);
  const [historyItems, setHistoryItems] = useState<SavedCheckpoint[]>([]);
  const [historyTotal, setHistoryTotal] = useState(0);
  const [historyLoading, setHistoryLoading] = useState(false);
  const [historyError, setHistoryError] = useState("");

  // Operation state, conflicts, modals
  const [busy, setBusy] = useState(false);
  const [saving, setSaving] = useState(false);
  const [reviewing, setReviewing] = useState(false);
  const [error, setError] = useState("");
  const [statusNote, setStatusNote] = useState("");
  const [conflict, setConflict] = useState<ConflictState | null>(null);
  const [dirtyPrompt, setDirtyPrompt] = useState<PendingAction | null>(null);
  const [deleteConfirm, setDeleteConfirm] = useState(false);
  const [preview, setPreview] = useState<PreviewTarget | null>(null);
  const [showText, setShowText] = useState(false);
  const [previewOutOfSync, setPreviewOutOfSync] = useState(false);
  const [notesOnlyBrief, setNotesOnlyBrief] = useState(false);
  const [copyStatus, setCopyStatus] = useState("");
  const [copyGate, setCopyGate] = useState<CopyGateState | null>(null);
  const [reviewError, setReviewError] = useState("");

  // Beta 3: two-excerpt comparison state
  const [savedRefKeys, setSavedRefKeys] = useState<string[]>([]);
  const [compareOpen, setCompareOpen] = useState(false);
  const [compareLeftKey, setCompareLeftKey] = useState("");
  const [compareRightKey, setCompareRightKey] = useState("");
  const [compareFocus, setCompareFocus] = useState("");
  const [compareLeftSpan, setCompareLeftSpan] = useState<TextSpanInput | null>(null);
  const [compareRightSpan, setCompareRightSpan] = useState<TextSpanInput | null>(null);
  const [compareResult, setCompareResult] = useState<CompareResponse | null>(null);
  const [compareAttached, setCompareAttached] = useState(false);
  const [compareInvalidNotice, setCompareInvalidNotice] = useState("");
  const [compareError, setCompareError] = useState("");
  const [comparing, setComparing] = useState(false);

  // Beta 4: two-option decision state
  const [decisionOpen, setDecisionOpen] = useState(false);
  const [attachedDecision, setAttachedDecision] = useState<DecisionHistoryItem | null>(null);
  const [decisionInvalidNotice, setDecisionInvalidNotice] = useState("");

  // Async guards & idempotent request_id
  const taskOpSeqRef = useRef(0);
  const taskAbortRef = useRef<AbortController | null>(null);
  const candSeqRef = useRef(0);
  const candAbortRef = useRef<AbortController | null>(null);
  const listSeqRef = useRef(0);
  const listAbortRef = useRef<AbortController | null>(null);
  const compareSeqRef = useRef(0);
  const compareAbortRef = useRef<AbortController | null>(null);
  const reviewSeqRef = useRef(0);
  const reviewAbortRef = useRef<AbortController | null>(null);
  const reviewModeRef = useRef<"preview" | "copy" | "confirm" | "manual" | "passive" | null>(null);
  const editEpochRef = useRef(0);
  const copyingRef = useRef(false);
  const prevActiveRef = useRef(active);
  const pendingReqRef = useRef<{ fp: string; requestId: string } | null>(null);
  const initialListLoadedRef = useRef(false);
  const manualSectionRef = useRef<HTMLDivElement | null>(null);

  const [viewMode, setViewMode] = useState<"chat" | "memory" | "resume" | "manual">("chat");
  const [focusMemoryId, setFocusMemoryId] = useState<string | null>(null);
  const [memoryRevisionTick, setMemoryRevisionTick] = useState(0);
  const manualOpen = viewMode === "manual";

  const terms = useMemo(() => topics(draft.terms), [draft.terms]);
  const invalidTerms = terms.length > 6 || terms.some((w) => w.length > 100);
  const library = libraries.find((item) => item.library_id === draft.source);
  const scopeUnavailable =
    !!scopeIssue || (!!draft.source && ((!library && libraries.length > 0) || (!library && !!taskId) || libraryError));
  const scopeLabel = taskId
    ? (draft.source ? (library?.name ?? (savedSourceLabel || "原知识库不可用")) : "全部知识库")
    : (draft.source ? (library?.name ?? "原知识库不可用") : "全部知识库");

  const currentFp = useMemo(() => snapshotFingerprint(draft, selectedRefs), [draft, selectedRefs]);
  const isDirty = taskId !== null
    ? currentFp !== baselineFp
    : Boolean(draft.goal.trim() || draft.progress.trim() || draft.next.trim() || terms.length || selectedRefs.length);
  const queryTopicsFp = useMemo(
    () => JSON.stringify({ goal: draft.goal.trim(), terms }),
    [draft.goal, terms],
  );
  const relevanceWarning =
    taskId !== null && !!relevanceOrigin && relevanceOrigin !== queryTopicsFp && selectedRefs.some((r) => r.state === "current");

  const hasUnsavedRefs = useMemo(() => {
    if (taskId === null) return selectedRefs.length > 0;
    const curKeys = selectedRefs.map((r) => refKey(r.ref));
    return curKeys.length !== savedRefKeys.length || curKeys.some((k, i) => k !== savedRefKeys[i]);
  }, [taskId, selectedRefs, savedRefKeys]);

  const canFind = !!draft.goal.trim() && !invalidTerms && !busy && !saving && !scopeUnavailable;
  const canSave = !!draft.goal.trim() && !invalidTerms && !busy && !saving && ready;
  const canPreviewOrCopy = !!draft.goal.trim() && !invalidTerms && !busy && !saving && !reviewing;

  const activeCtxRef = useRef<ReviewTargetContext>({
    active,
    ready,
    taskId,
    revision,
    source: draft.source,
    editEpoch: editEpochRef.current,
  });
  activeCtxRef.current = {
    active,
    ready,
    taskId,
    revision,
    source: draft.source,
    editEpoch: editEpochRef.current,
  };

  const latestStateRef = useRef({
    draft,
    selectedRefs,
    scopeLabel,
    scopeIssue,
    checkedAt,
    packet,
    conflict,
    compareResult,
    compareAttached,
    attachedDecision,
  });
  latestStateRef.current = {
    draft,
    selectedRefs,
    scopeLabel,
    scopeIssue,
    checkedAt,
    packet,
    conflict,
    compareResult,
    compareAttached,
    attachedDecision,
  };

  function invalidateComparison(notice = "") {
    compareSeqRef.current += 1;
    compareAbortRef.current?.abort();
    compareAbortRef.current = null;
    setComparing(false);
    setCompareResult(null);
    setCompareAttached(false);
    setCompareLeftSpan(null);
    setCompareRightSpan(null);
    setCompareError("");
    setCompareInvalidNotice(notice);
  }

  function bumpEditEpoch({
    clearGate = true,
    invalidatePreview = false,
  }: { clearGate?: boolean; invalidatePreview?: boolean } = {}) {
    editEpochRef.current += 1;
    activeCtxRef.current = { ...activeCtxRef.current, editEpoch: editEpochRef.current };
    reviewSeqRef.current += 1;
    reviewAbortRef.current?.abort();
    reviewAbortRef.current = null;
    reviewModeRef.current = null;
    if (clearGate) setCopyGate(null);
    if (invalidatePreview && showText) setPreviewOutOfSync(true);
  }

  const brief = useMemo(
    () =>
      makeBrief({
        draft,
        scopeLabel,
        revision,
        checkedAt,
        references: selectedRefs,
        missingEvidence: packet?.missing_evidence ?? [],
        hasCheckedCandidates: packet !== null,
        notesOnly: notesOnlyBrief,
        comparison: compareAttached ? compareResult : null,
        decision: attachedDecision,
      }),
    [draft, scopeLabel, revision, checkedAt, selectedRefs, packet, notesOnlyBrief, compareAttached, compareResult, attachedDecision],
  );

  // Close transient modals & abort in-flight review/compare when tab becomes inactive
  useEffect(() => {
    if (!active) {
      reviewSeqRef.current += 1;
      reviewAbortRef.current?.abort();
      reviewAbortRef.current = null;
      reviewModeRef.current = null;
      compareSeqRef.current += 1;
      compareAbortRef.current?.abort();
      compareAbortRef.current = null;
      setPreview(null);
      setPickerOpen(false);
      setHistoryOpen(false);
      setDeleteConfirm(false);
      setDirtyPrompt(null);
    }
  }, [active]);

  // Fetch libraries when active & ready
  useEffect(() => {
    if (!active || !ready) return;
    let alive = true;
    api
      .libraries()
      .then(({ items }) => {
        if (alive) {
          setLibraries(items);
          setLibraryError(false);
        }
      })
      .catch(() => {
        if (alive) setLibraryError(true);
      });
    return () => {
      alive = false;
    };
  }, [active, ready, libRefresh]);

  const fetchTaskList = useCallback(
    async (q: string, offset = 0, append = false) => {
      if (!ready) return;
      listAbortRef.current?.abort();
      const ctrl = new AbortController();
      listAbortRef.current = ctrl;
      const seq = ++listSeqRef.current;
      setTasksLoading(true);
      setTasksError("");
      try {
        const res = await paApi.listTasks({ q, limit: 20, offset }, ctrl.signal);
        if (seq !== listSeqRef.current) return;
        setTasks((prev) => (append ? [...prev, ...res.items] : res.items));
        setTasksTotal(res.total);
      } catch (err) {
        if (seq !== listSeqRef.current || isAbortError(err)) return;
        setTasksError("未能读取任务列表，请重试。");
      } finally {
        if (seq === listSeqRef.current) setTasksLoading(false);
      }
    },
    [ready],
  );

  // Fetch first page of task list once when Personal Agent becomes active & ready
  useEffect(() => {
    if (!active || !ready || initialListLoadedRef.current) return;
    initialListLoadedRef.current = true;
    void fetchTaskList("", 0, false);
  }, [active, ready, fetchTaskList]);

  // Helper to update editable form + localStorage safely
  function updateDraft(changes: Partial<Draft>) {
    bumpEditEpoch({ clearGate: true, invalidatePreview: true });
    const next = { ...draft, ...changes };
    setDraft(next);
    setCopyStatus("");
    setStatusNote("");
    setError("");
    setConflict(null);
    setNotesOnlyBrief(false);

    if (taskId === null && ("goal" in changes || "terms" in changes || "source" in changes)) {
      setPacket(null);
      setReplacingItem(null);
      setShowText(false);
      setPreviewOutOfSync(false);
      if ("source" in changes) {
        setSelectedRefs([]);
        setScopeIssue(null);
      }
    }
    if (taskId !== null && ("goal" in changes || "terms" in changes)) {
      setPacket(null);
      setShowText(false);
      setPreviewOutOfSync(false);
    }

    if (storage === "unreadable") return;
    const ok = taskId !== null && revision !== null
      ? saveTaskDraft(taskId, revision, next)
      : saveNewDraft(next);
    setStorage(ok ? "ok" : "failed");
  }

  function resetToNewDraft(clearStored = false) {
    taskAbortRef.current?.abort();
    candAbortRef.current?.abort();
    taskOpSeqRef.current += 1;
    candSeqRef.current += 1;
    pendingReqRef.current = null;
    invalidateComparison();
    setCompareOpen(false);
    setCompareLeftKey("");
    setCompareRightKey("");
    setCompareFocus("");
    setDecisionOpen(false);
    setAttachedDecision(null);
    setDecisionInvalidNotice("");
    setSavedRefKeys([]);
    bumpEditEpoch({ clearGate: true });

    setTaskId(null);
    setRevision(null);
    setSavedSourceLabel("");
    setSavedAt(null);
    setScopeIssue(null);
    setSelectedRefs([]);
    setCheckedAt(null);
    setPacket(null);
    setReplacingItem(null);
    setConflict(null);
    setError("");
    setReviewError("");
    setStatusNote("");
    setCopyStatus("");
    setShowText(false);
    setPreviewOutOfSync(false);
    setNotesOnlyBrief(false);
    setDeleteConfirm(false);
    setHistoryOpen(false);
    setDraft(emptyDraft);
    setBaselineFp(snapshotFingerprint(emptyDraft, []));
    setRelevanceOrigin("");

    if (clearStored) {
      clearNewDraft(true);
      setHasLegacyDraft(false);
      setStorage("ok");
    } else if (storage !== "unreadable") {
      setStorage(saveNewDraft(emptyDraft) ? "ok" : "failed");
    }
  }

  function branchToNewScope() {
    taskAbortRef.current?.abort();
    candAbortRef.current?.abort();
    taskOpSeqRef.current += 1;
    candSeqRef.current += 1;
    pendingReqRef.current = null;
    invalidateComparison();
    setCompareOpen(false);
    setCompareLeftKey("");
    setCompareRightKey("");
    setDecisionOpen(false);
    setAttachedDecision(null);
    setDecisionInvalidNotice("");
    setSavedRefKeys([]);
    bumpEditEpoch({ clearGate: true });

    const cloned: Draft = {
      goal: draft.goal,
      source: "",
      terms: draft.terms,
      progress: draft.progress,
      next: draft.next,
    };
    setTaskId(null);
    setRevision(null);
    setSavedSourceLabel("");
    setSavedAt(null);
    setScopeIssue(null);
    setSelectedRefs([]);
    setCheckedAt(null);
    setPacket(null);
    setReplacingItem(null);
    setConflict(null);
    setError("");
    setReviewError("");
    setCopyStatus("");
    setShowText(false);
    setPreviewOutOfSync(false);
    setNotesOnlyBrief(false);
    setDraft(cloned);
    setBaselineFp(snapshotFingerprint(emptyDraft, []));
    setStatusNote("已保留原任务文字为新草稿，请选择新范围后再查找依据或保存。");
    if (storage !== "unreadable") {
      setStorage(saveNewDraft(cloned) ? "ok" : "failed");
    }
  }

  async function openTask(targetId: string, { forceDiscardDraft = false } = {}) {
    if (!ready) return;
    taskAbortRef.current?.abort();
    candAbortRef.current?.abort();
    invalidateComparison();
    setCompareOpen(false);
    setAttachedDecision(null);
    setDecisionInvalidNotice("");
    bumpEditEpoch({ clearGate: true });
    const ctrl = new AbortController();
    taskAbortRef.current = ctrl;
    const seq = ++taskOpSeqRef.current;

    setBusy(true);
    setError("");
    setReviewError("");
    setStatusNote("");
    setConflict(null);
    setCopyStatus("");
    setNotesOnlyBrief(false);
    setShowText(false);
    setPreviewOutOfSync(false);
    setDeleteConfirm(false);
    setReplacingItem(null);
    setPacket(null);

    try {
      const detail = await paApi.getTask(targetId, ctrl.signal);
      if (seq !== taskOpSeqRef.current) return;

      const cp = detail.checkpoint;
      const serverDraft: Draft = {
        goal: cp.goal,
        source: detail.task.source_id ?? "",
        terms: cp.hard_constraints.join("\n"),
        progress: cp.progress,
        next: cp.next_step,
      };

      const refs: SelectedReference[] = detail.review.items.map((item) => reviewItemToSelected(item));
      const fp = snapshotFingerprint(serverDraft, refs);

      let activeDraft = serverDraft;
      let restoredNote = "";
      if (!forceDiscardDraft) {
        const localSaved = loadTaskDraft(detail.task.task_id);
        if (localSaved && !localSaved.readable) {
          setStorage("unreadable");
          restoredNote = "发现损坏的任务本机草稿，已保留服务端已保存内容。";
        } else if (localSaved && localSaved.readable && localSaved.hasStored) {
          const localClean: Draft = { ...localSaved.draft, source: serverDraft.source };
          if (snapshotFingerprint(localClean, refs) !== fp) {
            activeDraft = localClean;
            restoredNote =
              localSaved.baseRevision === detail.task.revision
                ? "已恢复本机未保存的编辑草稿。"
                : `本机草稿基于第 ${localSaved.baseRevision} 次记录；当前云端/本地库为第 ${detail.task.revision} 次。`;
          } else {
            clearTaskDraft(detail.task.task_id);
          }
        }
      } else {
        clearTaskDraft(detail.task.task_id);
      }

      editEpochRef.current += 1;
      setTaskId(detail.task.task_id);
      setRevision(detail.task.revision);
      setSavedSourceLabel(detail.task.source_label);
      setSavedAt(cp.saved_at);
      setScopeIssue(detail.review.scope_issue);
      setSelectedRefs(refs);
      setSavedRefKeys(cp.evidence_refs.map((r) => refKey(r)));
      const curItems = refs.filter((r) => r.state === "current");
      setCompareLeftKey(curItems[0] ? refKey(curItems[0].ref) : "");
      setCompareRightKey(curItems[1] ? refKey(curItems[1].ref) : "");
      setCompareFocus((cp.hard_constraints[0] || cp.goal || "").slice(0, 100));
      setCheckedAt(detail.review.checked_at);
      setDraft(activeDraft);
      setBaselineFp(fp);
      setRelevanceOrigin(JSON.stringify({ goal: cp.goal.trim(), terms: cp.hard_constraints }));
      setHasLegacyDraft(false);
      pendingReqRef.current = null;
      if (restoredNote) setStatusNote(restoredNote);
    } catch (err) {
      if (seq !== taskOpSeqRef.current || isAbortError(err)) return;
      if (err instanceof ApiError && err.status === 404) {
        setError("该任务不存在或已被删除。");
        void fetchTaskList(taskQuery, 0, false);
      } else {
        setError(err instanceof Error ? err.message : "未能打开任务，请检查本地核心后重试。");
      }
    } finally {
      if (seq === taskOpSeqRef.current) setBusy(false);
    }
  }

  // 统一被动复核：窗口切回或切回「Personal Agent」页签时只读核对，不覆盖编辑区且不打断主动预览/复制
  useEffect(() => {
    const becameActive = !prevActiveRef.current && active;
    prevActiveRef.current = active;
    if (!active || !ready || !taskId || revision === null) return;

    const triggerPassiveReview = () => {
      if (document.visibilityState === "hidden") return;
      if (copyingRef.current || saving || reviewModeRef.current !== null) return;
      if (!latestStateRef.current.selectedRefs.length) return;
      void runUnifiedReview("passive");
    };

    if (becameActive) {
      triggerPassiveReview();
    }
    const onVisibility = () => {
      if (document.visibilityState === "visible") triggerPassiveReview();
    };
    document.addEventListener("visibilitychange", onVisibility);
    return () => document.removeEventListener("visibilitychange", onVisibility);
  }, [active, ready, taskId, revision]);

  async function collectCandidates(event?: FormEvent, focusAssetId?: string) {
    event?.preventDefault();
    if (!canFind || !ready) return;

    candAbortRef.current?.abort();
    const ctrl = new AbortController();
    candAbortRef.current = ctrl;
    const seq = ++candSeqRef.current;

    setBusy(true);
    setError("");
    setCopyStatus("");
    setCopyGate(null);
    if (!focusAssetId) setReplacingItem(null);

    try {
      const data = await paApi.candidates(
        {
          goal: draft.goal.trim(),
          hard_constraints: terms,
          source_id: taskId ? undefined : (draft.source || null),
          task_id: taskId || undefined,
          focus_asset_id: focusAssetId || undefined,
        },
        ctrl.signal,
      );
      if (seq !== candSeqRef.current) return;
      if ((data.scope.source_id ?? "") !== draft.source) {
        throw new Error("返回范围与当前选择不符");
      }
      setPacket(data);
      setRelevanceOrigin(queryTopicsFp);
      setCheckedAt(data.checked_at);
    } catch (err) {
      if (seq !== candSeqRef.current || isAbortError(err)) return;
      if (err instanceof ApiError && err.code === "scope_unavailable") {
        setScopeIssue({ code: "scope_unavailable", message: err.message });
      }
      setError("未能核对资料，请检查本地核心和知识库范围后重试。");
    } finally {
      if (seq === candSeqRef.current) setBusy(false);
    }
  }

  function getRequestIdForCurrentPayload(fp: string): string {
    if (pendingReqRef.current && pendingReqRef.current.fp === fp) {
      return pendingReqRef.current.requestId;
    }
    const id = newRequestId();
    pendingReqRef.current = { fp, requestId: id };
    return id;
  }

  async function saveTask({ asNew = false } = {}): Promise<boolean> {
    if (!canSave) return false;
    const requestId = getRequestIdForCurrentPayload(`${asNew ? "new" : (taskId ?? "new")}|${currentFp}`);
    setSaving(true);
    setError("");
    setStatusNote("");
    setConflict(null);

    const refs: RefInput[] = asNew
      ? selectedRefs
          .filter((r) => r.state === "current" || r.state === "pending")
          .map((r) => pickRefInput(r.ref))
      : selectedRefs.map((r) => pickRefInput(r.ref));

    try {
      if (taskId === null || asNew) {
        const created = await paApi.createTask({
          request_id: requestId,
          goal: draft.goal.trim(),
          source_id: draft.source || null,
          hard_constraints: terms,
          progress: draft.progress,
          next_step: draft.next,
          references: refs,
        });
        pendingReqRef.current = null;
        if (!asNew) clearNewDraft(hasLegacyDraft);
        setHasLegacyDraft(false);
        await openTask(created.task_id, { forceDiscardDraft: true });
        setStatusNote(`已保存到任务（第 ${created.revision} 次）。`);
        void fetchTaskList(taskQuery, 0, false);
        return true;
      }

      const updated = await paApi.updateTask(taskId, {
        request_id: requestId,
        base_revision: revision ?? 1,
        goal: draft.goal.trim(),
        hard_constraints: terms,
        progress: draft.progress,
        next_step: draft.next,
        references: refs,
      });
      pendingReqRef.current = null;
      clearTaskDraft(taskId);
      await openTask(taskId, { forceDiscardDraft: true });
      setStatusNote(`已保存第 ${updated.revision} 次检查点。`);
      void fetchTaskList(taskQuery, 0, false);
      return true;
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        if (err.code === "revision_conflict") {
          setConflict({
            currentRevision: err.currentRevision,
            message: err.message || "任务已在其他窗口更新，请查看最新记录或把我的文字另存为新任务。",
          });
        } else {
          setError(err.message || "引用或范围已变化，请重新核对后再保存。");
        }
      } else {
        setError(err instanceof Error ? err.message : "保存失败，本地输入已保留，可重试保存。");
      }
      return false;
    } finally {
      setSaving(false);
    }
  }

  async function saveAsNewFromConflict() {
    // 409 时仅把用户手写文字（加仍有效的引用）保存为新任务，绝不丢失用户输入
    pendingReqRef.current = null;
    await saveTask({ asNew: true });
  }

  function handleNewOrSwitch(action: PendingAction) {
    setViewMode("manual");
    if (manualSectionRef.current) manualSectionRef.current.scrollTop = 0;
    if (isDirty) {
      setDirtyPrompt(action);
      return;
    }
    if (action.kind === "new") {
      resetToNewDraft(false);
    } else if (action.targetTaskId) {
      void openTask(action.targetTaskId);
    }
  }

  async function confirmDirtyAction(mode: "save" | "discard" | "cancel") {
    const action = dirtyPrompt;
    setDirtyPrompt(null);
    if (!action || mode === "cancel") return;
    if (mode === "save") {
      const ok = await saveTask();
      if (!ok) return;
    } else if (taskId !== null) {
      clearTaskDraft(taskId);
      setDraft(emptyDraft);
      setBaselineFp(snapshotFingerprint(emptyDraft, []));
      setSelectedRefs([]);
    } else {
      clearNewDraft(true);
      setHasLegacyDraft(false);
      setDraft(emptyDraft);
      setBaselineFp(snapshotFingerprint(emptyDraft, []));
      setSelectedRefs([]);
    }
    if (action.kind === "new") {
      resetToNewDraft(mode === "discard");
    } else if (action.targetTaskId) {
      void openTask(action.targetTaskId, { forceDiscardDraft: mode === "discard" });
    }
  }

  async function loadHistory(offset = 0, append = false) {
    if (!taskId || !ready) return;
    setHistoryLoading(true);
    setHistoryError("");
    try {
      const res = await paApi.history(taskId, { limit: 20, offset });
      setHistoryItems((prev) => (append ? [...prev, ...res.items] : res.items));
      setHistoryTotal(res.total);
    } catch {
      setHistoryError("未能读取保存历史，请重试。");
    } finally {
      setHistoryLoading(false);
    }
  }

  async function performDelete() {
    if (!taskId || revision === null) return;
    setBusy(true);
    setError("");
    try {
      await paApi.deleteTask(taskId, revision);
      clearTaskDraft(taskId);
      clearDecisionDraft(taskId);
      setDeleteConfirm(false);
      resetToNewDraft(false);
      setStatusNote("已删除该任务及其保存记录，知识库文件未受影响。");
      void fetchTaskList(taskQuery, 0, false);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setDeleteConfirm(false);
        setConflict({
          currentRevision: err.currentRevision,
          message: "任务已在其他窗口更新，请查看最新记录后再决定是否删除。",
        });
      } else {
        setError(err instanceof Error ? err.message : "删除失败，请重试。");
      }
    } finally {
      setBusy(false);
    }
  }

  function toggleCandidate(cand: CandidateEvidence) {
    if (!cand.ref) return;
    const key = refKey(cand.ref);
    invalidateComparison();
    bumpEditEpoch({ clearGate: true });
    setCopyStatus("");
    if (selectedRefs.some((item) => refKey(item.ref) === key)) {
      setSelectedRefs((prev) => prev.filter((item) => refKey(item.ref) !== key));
      return;
    }
    if (selectedRefs.length >= 8) {
      setError("单个检查点最多选择 8 条原文依据。");
      return;
    }
    setSelectedRefs((prev) => [...prev, candidateToSelected(cand)]);
  }

  function replaceWithCandidate(cand: CandidateEvidence) {
    if (!cand.ref || !replacingItem) return;
    invalidateComparison();
    bumpEditEpoch({ clearGate: true });
    const targetKey = refKey(replacingItem.ref);
    const replacement = candidateToSelected(cand);
    const newKey = refKey(replacement.ref);
    setSelectedRefs((prev) => {
      const filtered = prev.filter((item) => refKey(item.ref) !== newKey);
      return filtered.map((item) => (refKey(item.ref) === targetKey ? replacement : item));
    });
    setReplacingItem(null);
    setCopyStatus("");
  }

  function removeRef(target: SelectedReference) {
    invalidateComparison();
    bumpEditEpoch({ clearGate: true });
    const key = refKey(target.ref);
    setSelectedRefs((prev) => prev.filter((item) => refKey(item.ref) !== key));
    if (replacingItem && refKey(replacingItem.ref) === key) {
      setReplacingItem(null);
    }
    setCopyStatus("");
  }

  function compareResultStillValid(
    comp: CompareResponse,
    items: SelectedReference[],
    staleRevision: boolean,
    nextScopeIssue: { code: string; message: string } | null,
  ): boolean {
    if (staleRevision || nextScopeIssue) return false;
    const byKey = new Map(items.map((it) => [refKey(it.ref), it]));
    const left = byKey.get(refKey(comp.left.ref));
    const right = byKey.get(refKey(comp.right.ref));
    if (!left || !right) return false;
    if (left.state !== "current" || right.state !== "current") return false;
    if (left.snippet !== comp.left.snippet || right.snippet !== comp.right.snippet) return false;
    return true;
  }

  async function runCompare(
    override?: { leftSpan?: TextSpanInput | null; rightSpan?: TextSpanInput | null },
  ) {
    if (!ready || busy || comparing || taskId === null || revision === null || hasUnsavedRefs) return;
    if (!compareLeftKey || !compareRightKey || compareLeftKey === compareRightKey) {
      setCompareError("请选择两条不同的「版本未变」依据再对照。");
      return;
    }
    const leftItem = selectedRefs.find((r) => refKey(r.ref) === compareLeftKey && r.state === "current");
    const rightItem = selectedRefs.find((r) => refKey(r.ref) === compareRightKey && r.state === "current");
    if (!leftItem || !rightItem) {
      setCompareError("仅支持对当前「版本未变」的已保存依据生成对照。");
      return;
    }
    const focusText = compareFocus.trim();
    if (!focusText) {
      setCompareError("请先填写需要核对的事项。");
      return;
    }

    const startCtx: ReviewTargetContext = { ...activeCtxRef.current };
    const nextLeftSpan = override && "leftSpan" in override ? (override.leftSpan ?? null) : compareLeftSpan;
    const nextRightSpan = override && "rightSpan" in override ? (override.rightSpan ?? null) : compareRightSpan;

    compareAbortRef.current?.abort();
    const ctrl = new AbortController();
    compareAbortRef.current = ctrl;
    const seq = ++compareSeqRef.current;

    setComparing(true);
    setCompareError("");
    setCompareInvalidNotice("");

    try {
      const res = await paApi.compare(
        {
          task_id: taskId,
          base_revision: revision,
          left_ref: pickRefInput(leftItem.ref),
          right_ref: pickRefInput(rightItem.ref),
          focus: focusText,
          left_span: nextLeftSpan,
          right_span: nextRightSpan,
        },
        ctrl.signal,
      );
      if (seq !== compareSeqRef.current) return;
      const nowCtx = activeCtxRef.current;
      if (
        nowCtx.taskId !== startCtx.taskId ||
        nowCtx.revision !== startCtx.revision ||
        nowCtx.editEpoch !== startCtx.editEpoch
      ) {
        return;
      }
      setCompareResult(res);
      setCheckedAt(res.checked_at);
    } catch (err) {
      if (seq !== compareSeqRef.current || isAbortError(err)) return;
      const nowCtx = activeCtxRef.current;
      if (
        nowCtx.taskId !== startCtx.taskId ||
        nowCtx.revision !== startCtx.revision ||
        nowCtx.editEpoch !== startCtx.editEpoch
      ) {
        return;
      }
      if (err instanceof ApiError && err.status === 409) {
        setCompareResult(null);
        setCompareAttached(false);
        if (err.code === "revision_conflict") {
          setConflict({
            currentRevision: err.currentRevision,
            message: err.message || "任务已在其他窗口更新，请查看最新记录。",
          });
        } else {
          setCompareError(err.message || "所选依据状态已变化，请先核对依据后再试。");
          void runUnifiedReview("manual");
        }
      } else {
        setCompareError(err instanceof Error ? err.message : "对照生成失败，请稍后重试。");
      }
    } finally {
      if (seq === compareSeqRef.current) setComparing(false);
    }
  }

  type UnifiedReviewOutcome =
    | { status: "aborted"; reason: "aborted" | "context_changed" | "edited" }
    | { status: "error"; items: SelectedReference[] }
    | { status: "incomplete"; items: SelectedReference[] }
    | {
        status: "ok";
        items: SelectedReference[];
        checkedAt: string;
        scopeIssue: { code: string; message: string } | null;
        staleRevision: boolean;
        currentRevision: number | null;
        postSnapshot: HandoffSnapshot;
        postFp: string;
        postBrief: string;
      };

  async function runUnifiedReview(
    mode: "preview" | "copy" | "confirm" | "manual" | "passive",
  ): Promise<UnifiedReviewOutcome> {
    const startCtx: ReviewTargetContext = { ...activeCtxRef.current };
    const snap = latestStateRef.current;
    const startRefs = snap.selectedRefs;
    const startDraft = snap.draft;
    const startTerms = topics(startDraft.terms);
    const startMissing = snap.packet?.missing_evidence ?? [];
    const startHasChecked = snap.packet !== null;
    const startScopeLabel = snap.scopeLabel;
    const startComp = snap.compareResult;
    const startCompAttached = snap.compareAttached;
    const startDecision = snap.attachedDecision;

    if (mode !== "passive") {
      reviewAbortRef.current?.abort();
    }
    const ctrl = new AbortController();
    reviewAbortRef.current = ctrl;
    reviewModeRef.current = mode;
    const seq = ++reviewSeqRef.current;

    if (mode !== "passive") {
      setReviewError("");
      setReviewing(true);
    }

    try {
      const res = await paApi.review(
        {
          task_id: startCtx.taskId,
          base_revision: startCtx.revision,
          source_id: startCtx.taskId ? undefined : (startCtx.source || null),
          goal: startDraft.goal.trim() || undefined,
          hard_constraints: startTerms,
          references: startRefs.map((r) => pickRefInput(r.ref)),
        },
        ctrl.signal,
      );

      if (seq !== reviewSeqRef.current) {
        return { status: "aborted", reason: "aborted" };
      }
      const nowCtx = activeCtxRef.current;
      if (
        nowCtx.taskId !== startCtx.taskId ||
        nowCtx.revision !== startCtx.revision ||
        nowCtx.source !== startCtx.source
      ) {
        return { status: "aborted", reason: "context_changed" };
      }
      if (nowCtx.editEpoch !== startCtx.editEpoch) {
        if (mode !== "passive") {
          setStatusNote("等待核验期间内容已修改，已取消本次核验操作，请重新核对。");
        }
        return { status: "aborted", reason: "edited" };
      }

      const reconciled = reconcileReviewItems(startRefs, res.items);
      if (!reconciled.ok) {
        const invalidated = markUnverified(startRefs, reconciled.reason);
        setSelectedRefs(invalidated);
        if (startComp) {
          invalidateComparison("核验结果不完整，已暂停沿用此前对照结论，请重试核验。");
        }
        if (startDecision) {
          setAttachedDecision(null);
          setDecisionInvalidNotice("核验结果不完整，已暂停在交接稿中附带方案决策。");
        }
        if (mode !== "passive") {
          setReviewError("核验结果不完整或引用身份不匹配，已暂停并清除缓存原文。可重试核验或仅复制个人笔记。");
        }
        return { status: "incomplete", items: invalidated };
      }

      setCheckedAt(res.checked_at);
      setScopeIssue(res.scope_issue);
      setSelectedRefs(reconciled.items);
      setPreviewOutOfSync(false);

      if (res.stale_revision) {
        setConflict({
          currentRevision: res.current_revision ?? undefined,
          message: `该任务已在其他窗口更新至第 ${res.current_revision} 次，当前编辑区尚未覆盖。`,
        });
      }

      let activeComparison: CompareResponse | null = startCompAttached ? startComp : null;
      if (startComp) {
        if (!compareResultStillValid(startComp, reconciled.items, !!res.stale_revision, res.scope_issue)) {
          invalidateComparison("所对照的依据版本或范围已变化，原有对照结果已失效，请先处理依据后再重新对照。");
          activeComparison = null;
        } else {
          const updatedComp = { ...startComp, checked_at: res.checked_at };
          setCompareResult(updatedComp);
          activeComparison = startCompAttached ? updatedComp : null;
        }
      }

      let activeDecision: DecisionHistoryItem | null = startDecision;
      if (startDecision) {
        let verifiedDecision: DecisionHistoryItem | null = null;
        let decisionCheckFailed = false;
        if (startCtx.taskId) {
          try {
            const decList = await paApi.listDecisions(startCtx.taskId, { limit: 20, offset: 0 }, ctrl.signal);
            if (seq !== reviewSeqRef.current) return { status: "aborted", reason: "aborted" };
            const postCtx = activeCtxRef.current;
            if (postCtx.taskId !== startCtx.taskId || postCtx.revision !== startCtx.revision) {
              return { status: "aborted", reason: "context_changed" };
            }
            if (postCtx.editEpoch !== startCtx.editEpoch) {
              return { status: "aborted", reason: "edited" };
            }
            verifiedDecision =
              decList.items.find((d) => d.decision_id === startDecision.decision_id) ?? null;
          } catch (dErr) {
            if (seq !== reviewSeqRef.current || isAbortError(dErr)) {
              return { status: "aborted", reason: "aborted" };
            }
            decisionCheckFailed = true;
          }
        }
        const invalidDecision =
          decisionCheckFailed ||
          !verifiedDecision ||
          verifiedDecision.current_evidence_status.needs_review ||
          !!res.stale_revision ||
          !!res.scope_issue;
        if (invalidDecision) {
          activeDecision = null;
          setAttachedDecision(null);
          setDecisionInvalidNotice("所附方案决定的依赖依据已变化、待复核或任务版本已变更，已将该推荐从交接稿移出。");
        } else if (verifiedDecision) {
          activeDecision = verifiedDecision;
          setAttachedDecision(verifiedDecision);
          setDecisionInvalidNotice("");
        }
      }

      const postSnapshot: HandoffSnapshot = {
        taskId: startCtx.taskId,
        revision: startCtx.revision,
        source: startCtx.source,
        scopeLabel: startScopeLabel,
        scopeIssue: res.scope_issue,
        staleRevision: !!res.stale_revision,
        draft: startDraft,
        items: reconciled.items,
        missingEvidence: startMissing,
        hasCheckedCandidates: startHasChecked,
        checkedAt: res.checked_at,
        comparison: activeComparison,
        decision: activeDecision
          ? {
              decision_id: activeDecision.decision_id,
              fingerprint: activeDecision.fingerprint,
              needs_review: activeDecision.current_evidence_status.needs_review,
            }
          : null,
      };
      const postFp = handoffContentFingerprint(postSnapshot);
      const postBrief = makeBrief({
        draft: startDraft,
        scopeLabel: startScopeLabel,
        revision: startCtx.revision,
        checkedAt: res.checked_at,
        references: reconciled.items,
        missingEvidence: startMissing,
        hasCheckedCandidates: startHasChecked,
        notesOnly: false,
        comparison: activeComparison,
        decision: activeDecision,
      });

      return {
        status: "ok",
        items: reconciled.items,
        checkedAt: res.checked_at,
        scopeIssue: res.scope_issue,
        staleRevision: !!res.stale_revision,
        currentRevision: res.current_revision ?? null,
        postSnapshot,
        postFp,
        postBrief,
      };
    } catch (err) {
      if (seq !== reviewSeqRef.current || isAbortError(err)) {
        return { status: "aborted", reason: "aborted" };
      }
      const nowCtx = activeCtxRef.current;
      if (
        nowCtx.taskId !== startCtx.taskId ||
        nowCtx.revision !== startCtx.revision ||
        nowCtx.source !== startCtx.source ||
        nowCtx.editEpoch !== startCtx.editEpoch
      ) {
        return { status: "aborted", reason: "context_changed" };
      }
      const failedItems = markUnverified(startRefs, "check_failed");
      setSelectedRefs(failedItems);
      if (startComp) {
        invalidateComparison("未能完成核验，已暂停沿用此前对照结论，请重试核验。");
      }
      if (startDecision) {
        setAttachedDecision(null);
        setDecisionInvalidNotice("未能完成复核，已暂停在交接稿中附带方案决策。");
      }
      if (mode !== "passive") {
        setReviewError("未能核验引用最新状态，本次未附引用原文。可重试核验或仅复制个人笔记。");
      }
      return { status: "error", items: failedItems };
    } finally {
      if (seq === reviewSeqRef.current) {
        reviewModeRef.current = null;
        if (mode !== "passive") setReviewing(false);
      }
    }
  }

  async function writeClipboard(text: string) {
    try {
      await navigator.clipboard.writeText(text);
      setCopyStatus("交接稿已复制");
    } catch {
      setShowText(true);
      setCopyStatus("请在下方选中文本手动复制");
    }
  }

  async function handlePreviewToggle() {
    if (!canPreviewOrCopy) return;
    setCopyGate(null);
    setCopyStatus("");
    if (showText && !previewOutOfSync) {
      setShowText(false);
      return;
    }
    setNotesOnlyBrief(false);
    setPreviewOutOfSync(false);
    if (selectedRefs.length > 0 && ready && !scopeUnavailable) {
      const outcome = await runUnifiedReview("preview");
      if (outcome.status === "aborted") return;
    }
    setShowText(true);
  }

  async function handleCopyClick({
    notesOnly = false,
    confirmFingerprint,
  }: { notesOnly?: boolean; confirmFingerprint?: string } = {}) {
    if (!canPreviewOrCopy || copyingRef.current) return;
    setCopyStatus("");
    setCopyGate(null);

    if (notesOnly) {
      setNotesOnlyBrief(true);
      setPreviewOutOfSync(false);
      const text = makeBrief({
        draft,
        scopeLabel,
        revision,
        checkedAt,
        references: selectedRefs,
        missingEvidence: packet?.missing_evidence ?? [],
        hasCheckedCandidates: packet !== null,
        notesOnly: true,
      });
      setShowText(true);
      await writeClipboard(text);
      return;
    }

    setNotesOnlyBrief(false);

    if (selectedRefs.length === 0 && !attachedDecision) {
      setPreviewOutOfSync(false);
      await writeClipboard(brief);
      return;
    }

    if (!ready) {
      setCopyGate({
        kind: "offline",
        confirmedFingerprint: null,
        canConfirm: false,
        canRetry: true,
        message: "本地核心当前离线，无法核验已选原文最新状态，已暂停带出处复制。可重试核验，或仅复制个人笔记。",
      });
      return;
    }

    if (scopeUnavailable) {
      setCopyGate({
        kind: "scope_unavailable",
        confirmedFingerprint: null,
        canConfirm: false,
        canRetry: false,
        message: "原知识库范围不可用，无法核验已选原文，已暂停带出处复制。可换范围另建或仅复制个人笔记。",
      });
      return;
    }

    if (showText && previewOutOfSync && !confirmFingerprint) {
      setCopyGate({
        kind: "preview_out_of_sync",
        confirmedFingerprint: null,
        canConfirm: false,
        canRetry: false,
        message: "任务文字已修改且当前预览未同步，请先点击「重新预览」核对最新交接稿后再复制。",
      });
      return;
    }

    copyingRef.current = true;
    try {
      const startRefs = selectedRefs;
      const preSnap: HandoffSnapshot = {
        taskId,
        revision,
        source: draft.source,
        scopeLabel,
        scopeIssue,
        staleRevision: !!conflict,
        draft,
        items: startRefs,
        missingEvidence: packet?.missing_evidence ?? [],
        hasCheckedCandidates: packet !== null,
        checkedAt,
        comparison: compareAttached ? compareResult : null,
        decision: attachedDecision
          ? {
              decision_id: attachedDecision.decision_id,
              fingerprint: attachedDecision.fingerprint,
              needs_review: attachedDecision.current_evidence_status.needs_review,
            }
          : null,
      };
      const preFp = handoffContentFingerprint(preSnap);

      const outcome = await runUnifiedReview(confirmFingerprint ? "confirm" : "copy");
      if (outcome.status === "aborted") {
        return;
      }
      if (outcome.status === "error") {
        setShowText(true);
        setCopyGate({
          kind: "error",
          confirmedFingerprint: null,
          canConfirm: false,
          canRetry: true,
          message: "未能核验引用状态，已暂停复制，避免误发未经核实的正文。可重试核验或仅复制个人笔记。",
        });
        return;
      }
      if (outcome.status === "incomplete") {
        setShowText(true);
        setCopyGate({
          kind: "incomplete",
          confirmedFingerprint: null,
          canConfirm: false,
          canRetry: true,
          message: "核验结果不完整或引用身份不匹配，已暂停复制，避免复用缓存原文。可重试核验或仅复制个人笔记。",
        });
        return;
      }
      if (outcome.staleRevision) {
        setShowText(true);
        setCopyGate({
          kind: "stale_revision",
          confirmedFingerprint: null,
          canConfirm: false,
          canRetry: false,
          message: "该任务已在其他窗口更新，已暂停基于旧版本的带依据复制。本地文字已保留，可查看最新记录、另存为新任务或仅复制个人笔记。",
        });
        return;
      }
      if (outcome.scopeIssue) {
        setShowText(true);
        setCopyGate({
          kind: "scope_unavailable",
          confirmedFingerprint: null,
          canConfirm: false,
          canRetry: false,
          message: "原知识库范围不可用，已暂停带依据复制。可仅复制个人笔记。",
        });
        return;
      }

      const expectedFp = confirmFingerprint ?? preFp;
      if (outcome.postFp !== expectedFp) {
        setShowText(true);
        setCopyGate({
          kind: "changed",
          confirmedFingerprint: outcome.postFp,
          canConfirm: true,
          canRetry: false,
          message: describeChangedGateMessage(startRefs, outcome.items, !!confirmFingerprint),
        });
        return;
      }

      setCopyGate(null);
      await writeClipboard(outcome.postBrief);
    } finally {
      copyingRef.current = false;
    }
  }

  async function handleCopyComparison() {
    const comp = latestStateRef.current.compareResult;
    if (!comp || !canPreviewOrCopy || copyingRef.current) return;
    setCopyStatus("");
    setCopyGate(null);
    if (!ready) {
      setCopyGate({
        kind: "offline",
        confirmedFingerprint: null,
        canConfirm: false,
        canRetry: true,
        message: "本地核心当前离线，无法核验对照依据最新状态，已暂停复制对照。可重试核验或仅复制个人笔记。",
      });
      return;
    }
    copyingRef.current = true;
    try {
      const outcome = await runUnifiedReview("copy");
      if (outcome.status === "aborted") return;
      if (outcome.status !== "ok" || outcome.staleRevision || outcome.scopeIssue) {
        invalidateComparison("对照依据未能通过复制前核验，已暂停复制，可重试或仅复制个人笔记。");
        setCopyGate({
          kind: outcome.status === "ok" ? (outcome.staleRevision ? "stale_revision" : "scope_unavailable") : "error",
          confirmedFingerprint: null,
          canConfirm: false,
          canRetry: outcome.status !== "ok",
          message: "对照依据已失效或未能通过复制前核验，已清除旧对照结论。可处理依据后重新对照，或仅复制个人笔记。",
        });
        return;
      }
      if (!compareResultStillValid(comp, outcome.items, outcome.staleRevision, outcome.scopeIssue)) {
        invalidateComparison("所对照的两段依据已发生变化，已清除旧对照并暂停复制。");
        setCopyGate({
          kind: "changed",
          confirmedFingerprint: null,
          canConfirm: false,
          canRetry: false,
          message: "所对照的原文依据已发生变化，旧对照结论已清除并暂停复制。可重新对照，或仅复制个人笔记。",
        });
        return;
      }
      const md = makeComparisonMarkdown({ ...comp, checked_at: outcome.checkedAt });
      await writeClipboard(md);
    } finally {
      copyingRef.current = false;
    }
  }

  return (
    <section className="pa-workspace" aria-label="Personal Agent 工作区">
      <header className="pa-header">
        <div className="pa-logo"><Icon name="personal-agent" size={26} /></div>
        <div className="pa-title-wrap">
          <div className="pa-row-inline">
            <h1>Personal Agent</h1>
            <span className="pa-beta">Beta</span>
          </div>
          {manualOpen && taskId !== null && (
            <small className="pa-submeta">
              {scopeLabel} · {selectedRefs.length} 条依据
              {revision !== null ? ` · 已保存 第 ${revision} 次` : ""}
              {savedAt ? `（${savedAt.slice(0, 16).replace("T", " ")}）` : ""}
            </small>
          )}
        </div>
        <div className="pa-header-actions">
          <button
            type="button"
            className="ghost small"
            onClick={() => setViewMode((m) => (m === "memory" ? "chat" : "memory"))}
          >
            {viewMode === "memory" ? "返回对话" : "我的记忆"}
          </button>
          <button
            type="button"
            className="ghost small"
            onClick={() => setViewMode((m) => (m === "resume" ? "chat" : "resume"))}
          >
            {viewMode === "resume" ? "返回对话" : "单轮续接"}
          </button>
          <button
            type="button"
            className="ghost small"
            onClick={() => setViewMode((m) => (m === "manual" ? "chat" : "manual"))}
          >
            {manualOpen ? "返回对话" : "手动工作区"}
          </button>
          <button
            type="button"
            className="ghost small"
            disabled={!ready || saving}
            onClick={() => {
              setPickerOpen(true);
              void fetchTaskList(taskQuery, 0, false);
            }}
          >
            我的任务{tasksTotal > 0 ? ` (${tasksTotal})` : ""}
          </button>
          <button
            type="button"
            className="ghost small"
            disabled={busy || saving}
            onClick={() => handleNewOrSwitch({ kind: "new" })}
          >
            <Icon name="plus" size={15} />新任务
          </button>
        </div>
      </header>

      <div ref={manualSectionRef} className="pa-scroll pa-manual-workspace" hidden={!manualOpen}>

      {taskId === null && !isDirty && tasks.length > 0 && (
        <div className="pa-resume-banner">
          <div>
            <strong>继续最近任务：</strong>
            <span>{tasks[0].goal}</span>
            <small>（{tasks[0].source_label} · 第 {tasks[0].revision} 次 · {tasks[0].ref_count} 条依据）</small>
          </div>
          <button
            type="button"
            className="primary small"
            disabled={busy}
            onClick={() => handleNewOrSwitch({ kind: "switch", targetTaskId: tasks[0].task_id })}
          >
            继续
          </button>
        </div>
      )}

      {hasLegacyDraft && taskId === null && (
        <p role="status">已载入此前在本机保留的草稿（未保存）；点击「保存进度」即可写入任务记忆。</p>
      )}

      {dirtyPrompt && (
        <div role="alert" className="pa-confirm">
          <span>当前内容有未保存修改，切换前如何处理？</span>
          <div className="pa-actions">
            <button type="button" className="primary small" disabled={!canSave} onClick={() => void confirmDirtyAction("save")}>
              保存并切换
            </button>
            <button type="button" className="ghost small" onClick={() => void confirmDirtyAction("discard")}>
              放弃本次编辑
            </button>
            <button type="button" className="ghost small" onClick={() => void confirmDirtyAction("cancel")}>
              取消
            </button>
          </div>
        </div>
      )}

      {conflict && (
        <div role="alert" className="pa-conflict-box">
          <p><strong>版本冲突：</strong>{conflict.message}</p>
          <div className="pa-actions">
            {taskId && (
              <button type="button" className="ghost small" onClick={() => void openTask(taskId, { forceDiscardDraft: true })}>
                查看最新记录
              </button>
            )}
            <button type="button" className="primary small" disabled={saving} onClick={() => void saveAsNewFromConflict()}>
              把我的文字另存为新任务
            </button>
            <button type="button" className="ghost small" onClick={() => void handleCopyClick({ notesOnly: true })}>
              复制本地草稿
            </button>
          </div>
        </div>
      )}

      {scopeIssue && (
        <div role="alert" className="pa-conflict-box">
          <p><strong>原知识库不可用：</strong>{scopeIssue.message}（仍可查看与复制你的个人笔记）</p>
          {taskId !== null && (
            <div className="pa-actions">
              <button type="button" className="ghost small" onClick={branchToNewScope}>换范围另建</button>
              <button type="button" className="ghost small" onClick={() => void handleCopyClick({ notesOnly: true })}>
                仅复制个人笔记
              </button>
            </div>
          )}
        </div>
      )}

      {taskId === null && (
        <div className="pa-intro">
          <h2>这次想推进什么？</h2>
          <p>写下目标、进度和下一步，从知识库挑选原文出处；保存后支持跨重启恢复与来源变更复核。</p>
        </div>
      )}

      <form onSubmit={(e) => void collectCandidates(e)} className="pa-compose">
        <label>任务目标
          <textarea
            rows={2}
            maxLength={500}
            disabled={busy}
            value={draft.goal}
            placeholder="例如，比较两版项目方案的验收要求"
            onChange={(e) => updateDraft({ goal: e.target.value })}
          />
        </label>
        <label>核对关键词 <small>选填 · 每行一项，最多 6 项</small>
          <textarea
            aria-label="核对关键词"
            rows={2}
            disabled={busy}
            value={draft.terms}
            maxLength={620}
            placeholder={"连续运行\n交付清单"}
            onChange={(e) => updateDraft({ terms: e.target.value })}
          />
        </label>
        {invalidTerms && <p role="alert">关键词最多 6 项，每项最多 100 字。</p>}

        <div className="pa-row">
          {taskId === null ? (
            <select
              aria-label="资料范围"
              disabled={busy || !ready}
              value={draft.source}
              onChange={(e) => updateDraft({ source: e.target.value })}
            >
              <option value="">全部知识库</option>
              {draft.source && !library && <option value={draft.source}>原知识库不可用</option>}
              {libraries.map((lib) => (
                <option key={lib.library_id} value={lib.library_id}>{lib.name}</option>
              ))}
            </select>
          ) : (
            <div className="pa-fixed-scope">
              <span>资料范围：{scopeLabel}</span>
              <button type="button" className="ghost small" disabled={busy || saving} onClick={branchToNewScope}>
                换范围另建
              </button>
            </div>
          )}

          <div className="pa-actions">
            {taskId !== null && (
              <button
                type="button"
                className="ghost small"
                disabled={busy}
                onClick={() => {
                  setHistoryOpen(true);
                  void loadHistory(0, false);
                }}
              >
                历史记录{revision ? ` (${revision})` : ""}
              </button>
            )}
            <button type="submit" className="primary small" disabled={!canFind || !ready}>
              <Icon name={packet ? "refresh" : "search"} size={16} />
              {busy ? "正在核对…" : packet ? "重新核对" : "查找依据"}
            </button>
          </div>
        </div>
      </form>

      {!ready && <p role="status">本地核心尚未就绪，可以先写进度或查看本机草稿。</p>}
      {libraryError && (
        <div role="alert" className="pa-row">
          <span>知识库列表读取失败。</span>
          <button type="button" className="ghost small" onClick={() => setLibRefresh(libRefresh + 1)}>重试</button>
        </div>
      )}
      {error && <p role="alert">{error}</p>}
      {reviewError && <p role="alert">{reviewError}</p>}
      {statusNote && <p role="status">{statusNote}</p>}
      {decisionInvalidNotice && <p role="alert">{decisionInvalidNotice}</p>}

      <EvidenceReview
        selectedRefs={selectedRefs}
        candidates={packet}
        scopeUnavailable={scopeUnavailable}
        ready={ready}
        busy={busy || saving}
        relevanceWarning={relevanceWarning}
        replacingAssetId={replacingItem?.ref.asset_id ?? null}
        checkedAt={checkedAt}
        compareAction={
          selectedRefs.length > 0 ? (
            <button
              type="button"
              className="ghost small"
              disabled={busy || saving}
              onClick={() => {
                if (!compareOpen) {
                  const curItems = selectedRefs.filter((r) => r.state === "current");
                  const curKeys = new Set(curItems.map((r) => refKey(r.ref)));
                  if (!curKeys.has(compareLeftKey)) {
                    setCompareLeftKey(curItems[0] ? refKey(curItems[0].ref) : "");
                  }
                  if (!curKeys.has(compareRightKey)) {
                    const second = curItems.find((r) => refKey(r.ref) !== compareLeftKey) ?? curItems[1];
                    setCompareRightKey(second ? refKey(second.ref) : "");
                  }
                  if (!compareFocus.trim()) {
                    const firstTerm = draft.terms.split(/\r?\n/).map((s) => s.trim()).find(Boolean);
                    setCompareFocus((firstTerm || draft.goal.trim()).slice(0, 100));
                  }
                }
                setCompareOpen((prev) => !prev);
              }}
            >
              {compareOpen ? "收起原文对照" : "对照两段原文"}
            </button>
          ) : null
        }
        decisionAction={
          <button
            type="button"
            className="ghost small"
            disabled={busy || saving}
            onClick={() => setDecisionOpen((prev) => !prev)}
          >
            {decisionOpen ? "收起方案比较" : "比较方案"}
          </button>
        }
        decisionPanel={
          <DecisionPanel
            key={taskId ?? "none"}
            open={decisionOpen}
            ready={ready}
            busy={busy || saving || reviewing}
            taskId={taskId}
            revision={revision}
            goal={draft.goal}
            selectedRefs={selectedRefs}
            savedRefKeys={new Set(savedRefKeys)}
            checkedAt={checkedAt}
            attachedDecisionId={attachedDecision?.decision_id ?? null}
            onAttachDecision={(item) => {
              bumpEditEpoch({ clearGate: true });
              setAttachedDecision(item);
              setDecisionInvalidNotice("");
            }}
            onPreviewBrief={() => void handlePreviewToggle()}
            onOpenPreview={(t) => setPreview(t)}
            onClose={() => setDecisionOpen(false)}
            onDecisionsChanged={(items) => {
              if (attachedDecision) {
                const updated = items.find((it) => it.decision_id === attachedDecision.decision_id);
                if (!updated || updated.current_evidence_status.needs_review) {
                  setAttachedDecision(null);
                  setDecisionInvalidNotice("所附方案决定的依据已待复核，已自动移出交接稿附带推荐。");
                } else {
                  setAttachedDecision(updated);
                }
              }
            }}
          />
        }
        comparePanel={
          <Comparison
            open={compareOpen}
            ready={ready}
            busy={busy || saving || reviewing}
            taskId={taskId}
            hasUnsavedRefs={hasUnsavedRefs}
            selectedRefs={selectedRefs}
            leftKey={compareLeftKey}
            rightKey={compareRightKey}
            focus={compareFocus}
            leftSpan={compareLeftSpan}
            rightSpan={compareRightSpan}
            result={compareResult}
            attached={compareAttached}
            invalidNotice={compareInvalidNotice}
            error={compareError}
            comparing={comparing}
            onLeftChange={(k) => {
              setCompareLeftKey(k);
              invalidateComparison(compareResult ? "已更换左侧依据，请重新生成对照。" : "");
            }}
            onRightChange={(k) => {
              setCompareRightKey(k);
              invalidateComparison(compareResult ? "已更换右侧依据，请重新生成对照。" : "");
            }}
            onFocusChange={(f) => {
              setCompareFocus(f);
              invalidateComparison(compareResult ? "核对事项已修改，请重新生成对照。" : "");
            }}
            onSelectSpan={(side, span) => {
              setCopyGate(null);
              setCopyStatus("");
              if (side === "left") {
                setCompareLeftSpan(span);
                void runCompare({ leftSpan: span });
              } else {
                setCompareRightSpan(span);
                void runCompare({ rightSpan: span });
              }
            }}
            onRunCompare={() => void runCompare()}
            onCopyComparison={() => void handleCopyComparison()}
            onToggleAttach={() => {
              setCompareAttached((prev) => !prev);
              bumpEditEpoch({ clearGate: true });
            }}
            onClose={() => setCompareOpen(false)}
            onOpenPreview={(t) => setPreview(t)}
          />
        }
        onToggleCandidate={toggleCandidate}
        onReplaceWithCandidate={replaceWithCandidate}
        onStartReplace={(item) => {
          setReplacingItem(item);
          void collectCandidates(undefined, item.ref.asset_id);
        }}
        onCancelReplace={() => setReplacingItem(null)}
        onRemoveRef={removeRef}
        onTogglePendingBrief={(target, checked) => {
          bumpEditEpoch({ clearGate: true });
          const key = refKey(target.ref);
          setSelectedRefs((prev) =>
            prev.map((item) => (refKey(item.ref) === key ? { ...item, includePendingInBrief: checked } : item)),
          );
          setCopyStatus("");
        }}
        onRetryReview={() => void runUnifiedReview("manual")}
        onOpenPreview={(t) => setPreview(t)}
      />

      <section className="pa-notes" aria-label="任务交接">
        <div className="pa-row">
          <h3>任务交接</h3>
          <small>
            {isDirty
              ? (storage === "failed" ? "有未保存修改（本机草稿写入受限）" : "有未保存修改 · 草稿已保留在本机")
              : taskId !== null
                ? `已保存到任务 · 第 ${revision} 次`
                : "仅保存本机草稿"}
          </small>
        </div>

        <div className="pa-columns">
          <label>当前进度
            <textarea
              rows={3}
              maxLength={4000}
              placeholder="已确认的结论、依据或分歧…"
              value={draft.progress}
              onChange={(e) => updateDraft({ progress: e.target.value })}
            />
          </label>
          <label>下一步
            <textarea
              rows={3}
              maxLength={4000}
              placeholder="下次从哪里继续？"
              value={draft.next}
              onChange={(e) => updateDraft({ next: e.target.value })}
            />
          </label>
        </div>

        <div className="pa-row pa-action-bar">
          <div className="pa-actions">
            <button
              type="button"
              className="primary small"
              disabled={!canSave}
              onClick={() => void saveTask()}
            >
              <Icon name="check" size={15} />
              {saving ? "保存中…" : "保存进度"}
            </button>
            <button
              type="button"
              className="ghost small"
              disabled={!canPreviewOrCopy}
              aria-expanded={showText}
              onClick={() => void handlePreviewToggle()}
            >
              {showText ? (previewOutOfSync ? "重新预览" : "收起交接稿") : "预览交接稿"}
            </button>
            <button
              type="button"
              className="ghost small"
              disabled={!canPreviewOrCopy}
              onClick={() => void handleCopyClick()}
            >
              <Icon name="copy" size={15} />复制 Markdown
            </button>
            <button
              type="button"
              className="ghost small"
              disabled={!canPreviewOrCopy}
              onClick={() => void handleCopyClick({ notesOnly: true })}
            >
              只复制个人笔记
            </button>
          </div>

          {taskId !== null && (
            <button
              type="button"
              className="ghost small pa-danger-btn"
              disabled={busy || saving}
              onClick={() => setDeleteConfirm(true)}
            >
              删除任务
            </button>
          )}
        </div>

        {deleteConfirm && (
          <div role="alert" className="pa-confirm">
            <span>将删除此任务及其保存记录。知识库文件不受影响。</span>
            <div className="pa-actions">
              <button type="button" className="ghost small" onClick={() => setDeleteConfirm(false)}>取消</button>
              <button type="button" className="ghost small pa-danger-btn" disabled={busy} onClick={() => void performDelete()}>
                确认删除
              </button>
            </div>
          </div>
        )}

        {copyGate && (
          <div role="alert" className="pa-confirm">
            <span>{copyGate.message}</span>
            <div className="pa-actions">
              {copyGate.canConfirm && copyGate.confirmedFingerprint && (
                <button
                  type="button"
                  className="primary small"
                  disabled={!canPreviewOrCopy}
                  onClick={() => void handleCopyClick({ confirmFingerprint: copyGate.confirmedFingerprint! })}
                >
                  确认复制当前交接稿
                </button>
              )}
              {copyGate.canRetry && (
                <button
                  type="button"
                  className="primary small"
                  disabled={!ready || reviewing}
                  onClick={() => void handleCopyClick()}
                >
                  重试核验
                </button>
              )}
              {copyGate.kind === "preview_out_of_sync" && (
                <button
                  type="button"
                  className="primary small"
                  disabled={!canPreviewOrCopy}
                  onClick={() => void handlePreviewToggle()}
                >
                  重新预览
                </button>
              )}
              <button
                type="button"
                className="ghost small"
                onClick={() => void handleCopyClick({ notesOnly: true })}
              >
                仅复制个人笔记
              </button>
            </div>
          </div>
        )}

        {copyStatus && <p role="status">{copyStatus}</p>}
        {showText && canPreviewOrCopy && (
          <textarea aria-label="交接稿正文" readOnly rows={11} value={brief} />
        )}
      </section>

      {storage === "ok" ? (
        <small>文字草稿自动保留在本机；只有点击「保存进度」并成功写入数据库后，引用与检查点才会跨重启保留。</small>
      ) : (
        <p role="alert">
          {storage === "unreadable"
            ? "原草稿无法读取。可继续编辑当前页或点击「新任务」后重新保存。"
            : "本机草稿写入受限，请及时点击「保存进度」或复制交接稿。"}
        </p>
      )}

      </div>

      <ConversationPanel
        active={active}
        ready={ready}
        hidden={viewMode !== "chat"}
        pickerOpen={pickerOpen}
        libraries={libraries}
        recentTasks={tasks}
        memoryRevisionTick={memoryRevisionTick}
        onOpenTask={(targetId) => handleNewOrSwitch({ kind: "switch", targetTaskId: targetId })}
        onOpenPreview={(t) => setPreview(t)}
        onOpenMemory={(memId) => {
          setFocusMemoryId(memId);
          setViewMode("memory");
        }}
      />

      <MemoryPanel
        active={active}
        ready={ready}
        hidden={viewMode !== "memory"}
        recentTasks={tasks}
        focusMemoryId={focusMemoryId}
        onClearFocus={() => setFocusMemoryId(null)}
        onOpenPreview={(t) => setPreview(t)}
        onMemoryMutated={() => setMemoryRevisionTick((n) => n + 1)}
      />

      <ResumePanel
        active={active}
        ready={ready}
        libraries={libraries}
        recentTasks={tasks}
        activeManualTaskId={taskId}
        pickerOpen={pickerOpen}
        manualOpen={viewMode !== "resume"}
        onShowResults={() => setViewMode("resume")}
        onOpenTask={(targetId) => handleNewOrSwitch({ kind: "switch", targetTaskId: targetId })}
        onNewTask={() => handleNewOrSwitch({ kind: "new" })}
        onOpenManual={() => setViewMode("manual")}
        onOpenPreview={(t) => setPreview(t)}
      />

      <TaskPicker
        open={pickerOpen}
        onClose={() => setPickerOpen(false)}
        tasks={tasks}
        total={tasksTotal}
        loading={tasksLoading}
        error={tasksError}
        query={taskQuery}
        onQueryChange={(q) => {
          setTaskQuery(q);
          void fetchTaskList(q, 0, false);
        }}
        activeTaskId={taskId}
        onSelect={(id) => {
          setPickerOpen(false);
          handleNewOrSwitch({ kind: "switch", targetTaskId: id });
        }}
        onLoadMore={() => void fetchTaskList(taskQuery, tasks.length, true)}
        onRetry={() => void fetchTaskList(taskQuery, 0, false)}
      />

      <History
        open={historyOpen}
        onClose={() => setHistoryOpen(false)}
        items={historyItems}
        total={historyTotal}
        loading={historyLoading}
        error={historyError}
        onLoadMore={() => void loadHistory(historyItems.length, true)}
        onRetry={() => void loadHistory(0, false)}
      />

      {active && preview && <DocumentPreviewModal target={preview} onClose={() => setPreview(null)} />}
    </section>
  );
}
