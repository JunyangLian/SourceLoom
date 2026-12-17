import { useEffect, useLayoutEffect, useRef, useState, type FormEvent } from "react";
import type { KnowledgeLibrary } from "../api";
import Icon from "../Icon";
import type { PreviewTarget } from "../views/DocumentPreviewModal";
import { ApiError, paApi, pickRefInput, refKey } from "./api";
import type {
  ResumeCandidate,
  ResumeEvidenceItem,
  ResumeResponse,
  SavedTaskSummary,
} from "./types";

export interface LockedResumeTask {
  task_id: string;
  goal: string;
  revision: number;
  source_id: string | null;
  source_label: string;
}

interface ResumePanelProps {
  active: boolean;
  ready: boolean;
  libraries: KnowledgeLibrary[];
  recentTasks: SavedTaskSummary[];
  activeManualTaskId: string | null;
  pickerOpen: boolean;
  manualOpen: boolean;
  onShowResults: () => void;
  onOpenTask: (taskId: string) => void;
  onNewTask: () => void;
  onOpenManual: () => void;
  onOpenPreview: (target: PreviewTarget) => void;
}

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

function formatShortTime(ts?: string | null): string {
  if (!ts) return "";
  return ts.slice(0, 16).replace("T", " ");
}

function locationLabel(page: number | null, sheet: string | null): string {
  if (page !== null && page !== undefined) return `第 ${page} 页`;
  if (sheet) return `工作表 ${sheet}`;
  return "片段位置";
}

export default function ResumePanel({
  active,
  ready,
  libraries,
  recentTasks,
  activeManualTaskId,
  pickerOpen,
  manualOpen,
  onShowResults,
  onOpenTask,
  onNewTask,
  onOpenManual,
  onOpenPreview,
}: ResumePanelProps) {
  const [message, setMessage] = useState("");
  const [selectedScope, setSelectedScope] = useState<string | null>(null);
  const scrollRef = useRef<HTMLElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);

  // 输入多行时向上扩展。侧栏折叠或窗口变窄造成重新折行时也更新高度。
  useLayoutEffect(() => {
    const input = inputRef.current;
    if (!input || !active) return;
    const fit = () => {
      input.style.height = "auto";
      input.style.height = input.scrollHeight + "px";
    };
    fit();
    if (typeof ResizeObserver === "undefined") return;
    let width = input.clientWidth;
    const observer = new ResizeObserver(() => {
      if (width === input.clientWidth) return;
      width = input.clientWidth;
      fit();
    });
    observer.observe(input);
    return () => observer.disconnect();
  }, [active, message]);

  const [lockedTask, setLockedTask] = useState<LockedResumeTask | null>(null);

  const [pendingMessage, setPendingMessage] = useState("");
  const loading = !!pendingMessage;
  const [error, setError] = useState("");
  const [result, setResult] = useState<ResumeResponse | null>(null);
  const [candidateFilter, setCandidateFilter] = useState("");
  const [appliedCandidateQ, setAppliedCandidateQ] = useState<string | null>(null);
  const [previewBusyId, setPreviewBusyId] = useState<string | null>(null);
  const [previewAlert, setPreviewAlert] = useState("");
  const [suggestionNotice, setSuggestionNotice] = useState("");
  const [needsFreshRevision, setNeedsFreshRevision] = useState(false);

  const reqSeqRef = useRef(0);
  const reqAbortRef = useRef<AbortController | null>(null);
  const previewSeqRef = useRef(0);
  const previewAbortRef = useRef<AbortController | null>(null);
  const prevManualTaskRef = useRef<string | null>(activeManualTaskId);

  useLayoutEffect(() => {
    if (loading && scrollRef.current) scrollRef.current.scrollTop = 0;
  }, [loading]);

  const scopeDisplay = selectedScope
    ? (libraries.find((l) => l.library_id === selectedScope)?.name ?? "已选知识库")
    : "全部知识库";
  const visibleRecentTasks = selectedScope
    ? recentTasks.filter((t) => t.source_id === selectedScope)
    : recentTasks;

  const cancelInFlight = () => {
    reqSeqRef.current += 1;
    reqAbortRef.current?.abort();
    reqAbortRef.current = null;
    previewSeqRef.current += 1;
    previewAbortRef.current?.abort();
    previewAbortRef.current = null;
    setPendingMessage("");
    setPreviewBusyId(null);
  };

  // 页签切换失活或卸载时取消在途请求
  useEffect(() => {
    if (!active) {
      cancelInFlight();
    }
    return () => {
      cancelInFlight();
    };
  }, [active]);

  // 手动工作区切换任务时，放弃未返回的旧续接请求（R10）
  useEffect(() => {
    if (prevManualTaskRef.current !== activeManualTaskId) {
      prevManualTaskRef.current = activeManualTaskId;
      cancelInFlight();
    }
  }, [activeManualTaskId]);

  async function runResume(options: {
    text?: string;
    taskId?: string | null;
    baseRevision?: number | null;
    sourceId?: string | null;
    candidateOffset?: number;
    candidateQ?: string | null;
  } = {}) {
    if (!ready) return;
    const rawMsg = (options.text ?? message).trim();
    if (!rawMsg || loading) return;

    onShowResults();
    previewSeqRef.current += 1;
    previewAbortRef.current?.abort();
    setPreviewBusyId(null);

    reqAbortRef.current?.abort();
    const ctrl = new AbortController();
    reqAbortRef.current = ctrl;
    const seq = ++reqSeqRef.current;

    const effectiveTaskId =
      "taskId" in options ? (options.taskId ?? null) : (lockedTask?.task_id ?? null);
    const effectiveRev =
      effectiveTaskId !== null
        ? ("baseRevision" in options
            ? (options.baseRevision ?? null)
            : (lockedTask?.revision ?? null))
        : null;
    const effectiveSource =
      "sourceId" in options ? (options.sourceId ?? null) : selectedScope;

    setPendingMessage(rawMsg);
    setError("");
    setPreviewAlert("");
    setSuggestionNotice("");
    setNeedsFreshRevision(false);
    setAppliedCandidateQ(options.candidateQ ?? null);

    try {
      const res = await paApi.resume(
        {
          message: rawMsg,
          task_id: effectiveTaskId,
          base_revision: effectiveRev,
          source_id: effectiveSource,
          candidate_offset: options.candidateOffset ?? 0,
          candidate_q: options.candidateQ ?? null,
        },
        ctrl.signal,
      );
      if (seq !== reqSeqRef.current) return;
      setResult(res);
      if (res.status === "ready" || res.status === "partial") {
        setMessage((draft) => draft.trim() === rawMsg ? "" : draft);
      }
    } catch (err) {
      if (seq !== reqSeqRef.current || isAbortError(err)) return;
      if (err instanceof ApiError && err.status === 404) {
        setError("目标任务已不存在或已被删除。");
        setLockedTask(null);
      } else if (err instanceof ApiError && err.status === 409) {
        setError(err.message || "任务版本或知识库范围发生变化，请重新整理。");
      } else {
        setError(err instanceof Error ? err.message : "整理任务失败，请重试或打开手动工作区。");
      }
    } finally {
      if (seq === reqSeqRef.current) {
        setPendingMessage("");
      }
    }
  }

  function handleSubmit(e: FormEvent) {
    e.preventDefault();
    setCandidateFilter("");
    void runResume({ text: message, candidateOffset: 0, candidateQ: null });
  }

  function handleQuickChip(t: SavedTaskSummary) {
    const prompt = `${t.goal}做到哪了？把下一步需要看的材料找出来`;
    setMessage(prompt);
    setCandidateFilter("");
    void runResume({
      text: prompt,
      taskId: t.task_id,
      baseRevision: t.revision,
      sourceId: selectedScope,
    });
  }

  function handleSelectCandidate(c: ResumeCandidate) {
    const original = result?.original_message || message.trim();
    if (!original) return;
    void runResume({
      text: original,
      taskId: c.task_id,
      baseRevision: c.revision,
      sourceId: selectedScope,
      candidateOffset: 0,
      candidateQ: null,
    });
  }

  async function handleVerifiedPreview(ev: ResumeEvidenceItem) {
    if (!ready || !result?.task) return;
    previewAbortRef.current?.abort();
    const ctrl = new AbortController();
    previewAbortRef.current = ctrl;
    const seq = ++previewSeqRef.current;
    const targetTask = result.task;

    setPreviewBusyId(ev.id);
    setPreviewAlert("");

    try {
      const reviewRes = await paApi.review(
        {
          task_id: targetTask.task_id,
          base_revision: targetTask.revision,
          references: [pickRefInput(ev.ref)],
        },
        ctrl.signal,
      );
      if (seq !== previewSeqRef.current) return;

      if (reviewRes.stale_revision || reviewRes.scope_issue) {
        const isScope = Boolean(reviewRes.scope_issue);
        const noticeMsg = isScope
          ? `原知识库范围不可用（${reviewRes.scope_issue!.message}），已暂停旧建议。`
          : "任务已在其他窗口更新至新版本，旧整理结果与建议已暂停，请点击“重新整理”载入最新版。";
        const alertMsg = isScope
          ? `原知识库范围不可用（${reviewRes.scope_issue!.message}），已阻止打开旧正文。`
          : "打开前核验发现任务已更新至新版本，已阻止继续查看旧版出处。";
        setResult((prev) => {
          if (!prev || prev.task?.task_id !== targetTask.task_id) return prev;
          return {
            ...prev,
            status: "partial",
            scope: {
              ...prev.scope,
              scope_issue: reviewRes.scope_issue ?? prev.scope.scope_issue ?? null,
            },
            evidence: [],
            suggestion: null,
            gaps: prev.mode === "assisted" ? [] : prev.gaps,
          };
        });
        if (!isScope) setNeedsFreshRevision(true);
        setSuggestionNotice(noticeMsg);
        setPreviewAlert(alertMsg);
        return;
      }

      const verified = reviewRes.items[0];
      const expectedKey = refKey(ev.ref);
      if (
        reviewRes.items.length !== 1 ||
        !verified ||
        refKey(verified.ref) !== expectedKey ||
        verified.state !== "current" ||
        !verified.path
      ) {
        const nextState = verified?.state ?? "unavailable";
        const stateLabelText =
          nextState === "changed"
            ? "版本已变"
            : nextState === "pending"
              ? "有更新待确认"
              : "已撤出或不可用";
        const pauseMsg = `原建议依赖的资料《${ev.name}》（${ev.id}）状态已变为“${stateLabelText}”，已撤销旧建议，请点击“重新整理”重新核对。`;
        const curSnap = result;
        const remainingNow = (curSnap?.evidence ?? []).filter((item) => refKey(item.ref) !== expectedKey);
        const curSuggestion = curSnap?.suggestion ?? null;
        const dependsNow = Boolean(
          curSuggestion &&
            (curSuggestion.source === "model" ||
              curSuggestion.evidence_ids.includes(ev.id) ||
              curSuggestion.action.includes(ev.id) ||
              curSuggestion.action.includes(ev.name) ||
              curSuggestion.basis.includes(ev.id) ||
              curSuggestion.basis.includes(ev.name) ||
              remainingNow.length === 0),
        );
        if (dependsNow) {
          setSuggestionNotice(pauseMsg);
        }
        setResult((prev) => {
          if (!prev || prev.task?.task_id !== targetTask.task_id) return prev;
          const remainingEvidence = prev.evidence.filter((item) => refKey(item.ref) !== expectedKey);
          const alreadyListed = prev.evidence_changes.some((ch) => refKey(ch.ref) === expectedKey);
          const prevSuggestion = prev.suggestion;
          const dependsOnInvalidated = Boolean(
            prevSuggestion &&
              (prevSuggestion.source === "model" ||
                prevSuggestion.evidence_ids.includes(ev.id) ||
                prevSuggestion.action.includes(ev.id) ||
                prevSuggestion.action.includes(ev.name) ||
                prevSuggestion.basis.includes(ev.id) ||
                prevSuggestion.basis.includes(ev.name) ||
                remainingEvidence.length === 0),
          );
          return {
            ...prev,
            status: "partial",
            evidence: dependsOnInvalidated
              ? remainingEvidence.map((item) => ({ ...item, model_selected: false }))
              : remainingEvidence,
            suggestion: dependsOnInvalidated ? null : prevSuggestion,
            gaps: prev.mode === "assisted" ? [] : prev.gaps,
            evidence_changes: alreadyListed
              ? prev.evidence_changes
              : [
                  ...prev.evidence_changes,
                  {
                    origin: ev.origin,
                    origin_label: ev.origin_label,
                    name: verified?.current_name || ev.name,
                    state: nextState,
                    state_label: stateLabelText,
                    reason: verified?.reason ?? "unavailable",
                    notice: "该资料在整理后发生变动或已被移出，已停止打开旧正文。",
                    saved_version_id: ev.ref.version_id,
                    current_version_id: verified?.current_version_id ?? null,
                    page: ev.page,
                    sheet: ev.sheet,
                    ref: ev.ref,
                  },
                ],
          };
        });
        setPreviewAlert(`《${ev.name}》状态已变更或已取消入库，已拦截打开旧正文，请前往手动工作区复核或重新整理。`);
        return;
      }

      onOpenPreview({
        locationId: verified.ref.location_id,
        name: verified.current_name || verified.name,
        ext: verified.ext || ev.ext || "md",
        path: verified.path,
        focus: {
          page: verified.page,
          sheet: verified.sheet,
          snippet: verified.snippet || ev.snippet,
          match: "",
        },
      });
    } catch (err) {
      if (seq !== previewSeqRef.current || isAbortError(err)) return;
      const errNotice = "打开前核验未能完成，已暂停旧建议与原文预览，请点击“重新整理”后重试。";
      setResult((prev) => {
        if (!prev || prev.task?.task_id !== targetTask.task_id) return prev;
        return {
          ...prev,
          status: "partial",
          suggestion: null,
          gaps: prev.mode === "assisted" ? [] : prev.gaps,
        };
      });
      setSuggestionNotice(errNotice);
      setPreviewAlert(errNotice);
    } finally {
      if (seq === previewSeqRef.current) setPreviewBusyId(null);
    }
  }

  return (
    <>
      <section ref={scrollRef} className="pa-scroll pa-resume-hub" aria-label="接着上次做" hidden={manualOpen}>
        <div className="pa-thread">
          {!result && !loading && (
            <div className="pa-resume-heading">
              <span className="pa-welcome-icon"><Icon name="personal-agent" size={38} /></span>
              <h2>想接着做什么？</h2>
              <p>{visibleRecentTasks.length
                ? "说出任务名称，找回上次的进度和接下来要看的资料。"
                : "先保存一项任务，下次就能从这里接着做。"}</p>
              {!visibleRecentTasks.length && !pickerOpen && (
                <button className="ghost small" type="button" onClick={onOpenManual}>
                  <Icon name="plus" size={16} />记录任务进度
                </button>
              )}
            </div>
          )}

          {(pendingMessage || (result && result.status !== "choose_task")) && (
            <p className="pa-question">{pendingMessage || result?.original_message}</p>
          )}

          {loading && (
            <div role="status" className="pa-resume-running">
              <span>正在整理任务记录与同库材料…</span>
            </div>
          )}

          {!pickerOpen && visibleRecentTasks.length > 0 && !result && !loading && (
            <div className="pa-resume-recent" aria-label="最近可续接任务">
              <small>最近任务</small>
              <div className="pa-resume-chips">
                {visibleRecentTasks.slice(0, 5).map((t) => (
                  <span key={t.task_id} className="pa-resume-chip-group">
                    <button
                      type="button"
                      className="ghost small pa-resume-chip"
                      disabled={!ready}
                      onClick={() => handleQuickChip(t)}
                    >
                      <Icon name="chat" size={16} />
                      <span>{t.goal}</span>
                      <small>{t.source_label}</small>
                    </button>
                    <button
                      type="button"
                      className="ghost small pa-resume-lock-btn"
                      aria-label={`锁定任务 ${t.goal}`}
                      onClick={() =>
                        setLockedTask({
                          task_id: t.task_id,
                          goal: t.goal,
                          revision: t.revision,
                          source_id: t.source_id,
                          source_label: t.source_label,
                        })
                      }
                    >
                      锁定
                    </button>
                  </span>
                ))}
              </div>
            </div>
          )}

          {error && <p role="alert">{error}</p>}
          {previewAlert && <p role="alert">{previewAlert}</p>}

          {!loading && result && result.status === "no_task" && (
            <div className="pa-resume-card pa-resume-empty" aria-label="暂无匹配任务">
              <p><strong>{result.reason || "暂无相关任务记录"}</strong></p>
              <p className="pa-muted">范围：{result.scope.source_label} · 仅按真实记录回答，未生成虚构进度。</p>
              <div className="pa-actions">
                <button type="button" className="ghost small" onClick={onOpenManual}>
                  打开手动工作区
                </button>
                <button type="button" className="primary small" onClick={onNewTask}>
                  新建任务
                </button>
              </div>
            </div>
          )}

          {!loading && result && result.status === "choose_task" && (
            <div className="pa-resume-card pa-resume-choose" aria-label="选择匹配任务">
              <div className="pa-row">
                <strong>{result.reason || "找到多个可能相关的任务，请选择一个"}</strong>
                <small>共 {result.candidate_total} 项</small>
              </div>
              <p className="pa-muted">已保留原问题：{result.original_message}</p>

              <div className="pa-resume-filter-row">
                <input
                  type="search"
                  aria-label="筛选候选任务"
                  value={candidateFilter}
                  placeholder="按任务名称进一步筛选…"
                  onChange={(e) => setCandidateFilter(e.target.value)}
                />
                <button
                  type="button"
                  className="ghost small"
                  disabled={loading}
                  onClick={() =>
                    void runResume({
                      text: result.original_message,
                      taskId: null,
                      candidateOffset: 0,
                      candidateQ: candidateFilter.trim() || null,
                    })
                  }
                >
                  继续查找
                </button>
              </div>

              <ul className="pa-resume-cand-list">
                {result.candidates.map((c) => (
                  <li key={c.task_id} className="pa-resume-cand-item">
                    <div>
                      <button
                        type="button"
                        className="ghost small pa-resume-cand-btn"
                        disabled={loading}
                        onClick={() => handleSelectCandidate(c)}
                      >
                        <strong>{c.goal}</strong>
                        <span> · {c.source_label} · 第 {c.revision} 版 · {formatShortTime(c.saved_at)}</span>
                      </button>
                    </div>
                    <button
                      type="button"
                      className="ghost small"
                      onClick={() =>
                        setLockedTask({
                          task_id: c.task_id,
                          goal: c.goal,
                          revision: c.revision,
                          source_id: c.source_id,
                          source_label: c.source_label,
                        })
                      }
                    >
                      锁定
                    </button>
                  </li>
                ))}
              </ul>

              <div className="pa-row">
                <div className="pa-actions">
                  {result.candidate_offset > 0 && (
                    <button
                      type="button"
                      className="ghost small"
                      disabled={loading}
                      onClick={() =>
                        void runResume({
                          text: result.original_message,
                          taskId: null,
                          candidateOffset: Math.max(0, result.candidate_offset - 5),
                          candidateQ: appliedCandidateQ,
                        })
                      }
                    >
                      上一页
                    </button>
                  )}
                  {result.has_more_candidates && (
                    <button
                      type="button"
                      className="ghost small"
                      disabled={loading}
                      onClick={() =>
                        void runResume({
                          text: result.original_message,
                          taskId: null,
                          candidateOffset: result.candidate_offset + result.candidates.length,
                          candidateQ: appliedCandidateQ,
                        })
                      }
                    >
                      查看更多候选
                    </button>
                  )}
                </div>
                <button type="button" className="ghost small" onClick={onOpenManual}>
                  打开手动工作区
                </button>
              </div>
            </div>
          )}

          {!loading && result && (result.status === "ready" || result.status === "partial") && result.task && result.checkpoint && (
            <div className="pa-resume-result" aria-label="续接整理结果">
              <div className="pa-resume-meta-bar">
                <div className="pa-resume-meta-text">
                  <div className="pa-row-inline">
                    <strong>{result.checkpoint.goal}</strong>
                    <span className={result.mode === "assisted" ? "pa-badge pa-badge-ok" : "pa-badge"}>
                      {result.mode === "assisted" ? "模型辅助" : "本地整理"}
                    </span>
                    <span className="pa-badge">{result.task.source_label}</span>
                  </div>
                  <small>
                    第 {result.task.revision} 版 · 上次保存 {formatShortTime(result.task.saved_at)} · 本次核验{" "}
                    {formatShortTime(result.checked_at)} · {result.checkpoint.draft_notice}
                  </small>
                  {result.reason && <small className="pa-resume-reason">{result.reason}</small>}
                </div>

                <div className="pa-actions">
                  <button
                    type="button"
                    className="primary small"
                    onClick={() => onOpenTask(result.task!.task_id)}
                  >
                    继续原任务
                  </button>
                  <button
                    type="button"
                    className="ghost small"
                    onClick={() =>
                      setLockedTask({
                        task_id: result.task!.task_id,
                        goal: result.checkpoint!.goal,
                        revision: result.task!.revision,
                        source_id: result.task!.source_id,
                        source_label: result.task!.source_label,
                      })
                    }
                  >
                    锁定此任务
                  </button>
                  <button
                    type="button"
                    className="ghost small"
                    disabled={loading}
                    onClick={() =>
                      void runResume({
                        text: result.original_message,
                        taskId: result.task!.task_id,
                        baseRevision: needsFreshRevision ? null : result.task!.revision,
                        sourceId: selectedScope,
                      })
                    }
                  >
                    重新整理
                  </button>
                </div>
              </div>

              {/* 第一段：上次做到哪 */}
              <section className="pa-resume-section" aria-label="上次做到哪">
                <h3>上次做到哪</h3>
                <div className="pa-resume-two-col">
                  <div className="pa-resume-subbox">
                    <span className="pa-badge">已记录</span>
                    <strong>已记进度</strong>
                    <p>
                      {result.checkpoint.has_progress
                        ? result.checkpoint.progress
                        : "未记录具体进度"}
                    </p>
                  </div>
                  <div className="pa-resume-subbox">
                    <span className="pa-badge">当时计划</span>
                    <strong>原定下一步</strong>
                    <p>
                      {result.checkpoint.has_next_step
                        ? result.checkpoint.next_step
                        : "当时未填写下一步计划"}
                    </p>
                  </div>
                </div>

                {result.history.length > 0 && (
                  <div className="pa-resume-history-list">
                    <strong>历史检查点回顾</strong>
                    <ul>
                      {result.history.map((h) => (
                        <li key={h.revision}>
                          第 {h.revision} 版（{formatShortTime(h.saved_at)}）：进度「{h.progress || "空"}」 · 下一步「
                          {h.next_step || "空"}」
                        </li>
                      ))}
                    </ul>
                  </div>
                )}

                {result.decisions.length > 0 && (
                  <div className="pa-resume-decisions" aria-label="相关历史决定">
                    <strong>相关历史决定（已区分当时记录与今日状态）</strong>
                    {result.decisions.map((d) => (
                      <div key={d.decision_id} className="pa-resume-dec-item">
                        <div className="pa-row-inline">
                          <span className="pa-badge">当时决定 · {formatShortTime(d.created_at)}</span>
                          <strong>{d.choice_label}</strong>
                          <span
                            className={
                              d.current_status.needs_review
                                ? "pa-badge pa-badge-warn"
                                : "pa-badge pa-badge-ok"
                            }
                          >
                            今日状态：{d.current_status.needs_review ? "需复核" : "依据未变"}
                          </span>
                        </div>
                        <p>
                          当时理由：{d.rationale_missing ? "未填写决定理由（信息缺失）" : d.rationale}
                        </p>
                        <small>{d.current_status.summary}</small>
                      </div>
                    ))}
                  </div>
                )}
              </section>

              {/* 第二段：接下来做什么 */}
              {(result.suggestion || suggestionNotice) && (
                <section className="pa-resume-section" aria-label="接下来做什么">
                  <div className="pa-row-inline">
                    <h3>接下来做什么</h3>
                    {result.suggestion ? (
                      <span className="pa-badge pa-badge-warn">
                        {result.suggestion.source === "model" ? "模型建议（未写入任务）" : "本地建议（未写入任务）"}
                      </span>
                    ) : (
                      <span className="pa-badge pa-badge-bad">已暂停旧建议</span>
                    )}
                  </div>
                  {result.suggestion ? (
                    <>
                      <p className="pa-resume-action-text">{result.suggestion.action}</p>
                      <small className="pa-muted">{result.suggestion.basis}</small>
                    </>
                  ) : (
                    <div className="pa-confirm">
                      <span>{suggestionNotice}</span>
                      <div className="pa-actions">
                        <button
                          type="button"
                          className="primary small"
                          disabled={loading}
                          onClick={() =>
                            void runResume({
                              text: result.original_message,
                              taskId: result.task!.task_id,
                              baseRevision: needsFreshRevision ? null : result.task!.revision,
                              sourceId: selectedScope,
                            })
                          }
                        >
                          重新整理
                        </button>
                      </div>
                    </div>
                  )}
                </section>
              )}

              {/* 第三段：材料与变化 */}
              <section className="pa-resume-section" aria-label="材料与变化">
                <div className="pa-row">
                  <h3>材料与变化</h3>
                  <small>
                    已检索 {result.stats.retrieval_calls} 次 · 模型调用 {result.stats.model_calls} 次 ·{" "}
                    {result.stats.elapsed_ms} ms
                  </small>
                </div>

                {result.evidence.length > 0 ? (
                  <div className="pa-resume-ev-list">
                    {result.evidence.map((ev) => (
                      <article key={`${ev.id}-${refKey(ev.ref)}`} className="pa-ref-card">
                        <div className="pa-row">
                          <div className="pa-ref-title">
                            <span className="pa-badge">{ev.id}</span>
                            <span className={ev.origin === "found" ? "pa-badge pa-badge-ok" : "pa-badge"}>
                              {ev.origin_label}
                            </span>
                            <strong>{ev.name}</strong>
                            <small>{locationLabel(ev.page, ev.sheet)}</small>
                          </div>
                          <button
                            type="button"
                            className="ghost small"
                            disabled={previewBusyId === ev.id}
                            onClick={() => void handleVerifiedPreview(ev)}
                          >
                            {previewBusyId === ev.id ? "核验中…" : "查看原文"}
                          </button>
                        </div>
                        <p className="pa-snippet">{ev.snippet}</p>
                      </article>
                    ))}
                  </div>
                ) : (
                  <p className="pa-muted">当前暂无可直接展示的未变原文摘录。</p>
                )}

                {result.evidence_changes.length > 0 && (
                  <div className="pa-resume-changes" aria-label="已变化或待复核依据">
                    <strong>需复核的已有引用（已隐藏旧摘录，不进入模型）</strong>
                    {result.evidence_changes.map((ch) => (
                      <div key={refKey(ch.ref)} className="pa-ref-card pa-ref-alert">
                        <div className="pa-row">
                          <div className="pa-ref-title">
                            <span className="pa-badge pa-badge-warn">{ch.state_label}</span>
                            <strong>{ch.name}</strong>
                          </div>
                          <button
                            type="button"
                            className="ghost small"
                            onClick={() => onOpenTask(result.task!.task_id)}
                          >
                            前往手动工作区复核
                          </button>
                        </div>
                        <p className="pa-ref-reason">{ch.notice}</p>
                      </div>
                    ))}
                  </div>
                )}

                {result.gaps.length > 0 && (
                  <div className="pa-gaps">
                    {result.gaps.map((g, idx) => (
                      <p key={idx}>• {g}</p>
                    ))}
                  </div>
                )}
              </section>
            </div>
          )}
        </div>
      </section>

      <form className="pa-resume-form" onSubmit={handleSubmit} aria-label="任务续接" hidden={manualOpen}>
        {lockedTask && (
          <div className="pa-resume-lock-pill">
            <span title={lockedTask.goal}>已锁定任务：{lockedTask.goal}（{lockedTask.source_label} · 第 {lockedTask.revision} 版）</span>
            <button type="button" className="ghost small" onClick={() => setLockedTask(null)}>
              取消锁定
            </button>
          </div>
        )}
        <textarea
          ref={inputRef}
          className="pa-resume-input"
          aria-label="接着上次做输入框"
          rows={1}
          maxLength={500}
          readOnly={loading}
          value={message}
          placeholder="问问上次的进度，或找下一步要看的资料…"
          onChange={(e) => setMessage(e.target.value)}
          onKeyDown={(e) => {
            if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing || e.keyCode === 229) return;
            e.preventDefault();
            if (!e.repeat && !loading) e.currentTarget.form?.requestSubmit();
          }}
        />
        <div className="pa-composer-tools">
          <label className="pa-composer-scope" title={scopeDisplay}>
            <Icon name="library" size={16} />
            <select
              aria-label="续接知识库范围"
              value={selectedScope ?? ""}
              disabled={loading || !ready}
              onChange={(e) => {
                const next = e.target.value || null;
                setSelectedScope(next);
                if (lockedTask && next !== null && lockedTask.source_id !== next) setLockedTask(null);
              }}
            >
              <option value="">全部知识库</option>
              {libraries.map((lib) => (
                <option key={lib.library_id} value={lib.library_id}>{lib.name}</option>
              ))}
            </select>
          </label>
          <small className="pa-key-hint">Enter 发送 · Shift + Enter 换行</small>
          {loading ? (
            <button type="button" className="pa-send" onClick={cancelInFlight} aria-label="取消整理" title="取消整理">
              <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
                <rect x="3" y="3" width="12" height="12" rx="2" fill="currentColor" />
              </svg>
            </button>
          ) : (
            <button type="submit" className="pa-send" disabled={!ready || !message.trim()} aria-label="开始整理" title="开始整理 (Enter)">
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M12 20V4m-7 7 7-7 7 7" />
              </svg>
            </button>
          )}
        </div>
      </form>
    </>
  );
}
