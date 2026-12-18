import { useCallback, useEffect, useRef, useState } from "react";
import type { PreviewTarget } from "../views/DocumentPreviewModal";
import { ApiError, newRequestId, paApi } from "./api";
import FollowupEditor from "./FollowupEditor";
import type {
  FollowupCard,
  FollowupDetail,
  FollowupEvidence,
  FollowupFinding,
  FollowupOverviewResponse,
} from "./types";

const PAGE_SIZE = 10;
const POLL_MS = 12000;
const NOTICE_MS = 3000;

interface FollowupsPanelProps {
  active: boolean;
  ready: boolean;
  onOpenPreview: (target: PreviewTarget) => void;
  onReturnToConversation: (conversationId: string, messageId: string | null) => void;
  onChanged?: () => void;
  onCounts?: (counts: FollowupOverviewResponse["counts"], checkedAt: string) => void;
}

function errorMessage(err: unknown, fallback: string): string {
  return err instanceof ApiError ? err.message : fallback;
}

function locationLabel(ev: FollowupEvidence): string {
  if (ev.page !== null && ev.page !== undefined) return `第 ${ev.page} 页`;
  if (ev.sheet) return `工作表 ${ev.sheet}`;
  if (ev.heading) return ev.heading;
  return "";
}

function notifyFollowupsChanged() {
  try {
    window.dispatchEvent(new CustomEvent("pa-followups-changed", { detail: { source: "followups-panel" } }));
  } catch {
    // 忽略受限环境
  }
}

export default function FollowupsPanel({
  active,
  ready,
  onOpenPreview,
  onReturnToConversation,
  onChanged,
  onCounts,
}: FollowupsPanelProps) {
  const [items, setItems] = useState<FollowupCard[]>([]);
  const [nextCursor, setNextCursor] = useState<string | null>(null);
  const [unreadTotal, setUnreadTotal] = useState(0);
  const [newCount, setNewCount] = useState(0);
  const [enabled, setEnabled] = useState(true);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [loaded, setLoaded] = useState(false);
  const [error, setError] = useState("");
  const [actionError, setActionError] = useState("");
  const [notice, setNotice] = useState("");
  const [actionBusy, setActionBusy] = useState<string | null>(null);
  const [verifyingKey, setVerifyingKey] = useState<string | null>(null);
  const [creating, setCreating] = useState(false);
  const [togglingBackground, setTogglingBackground] = useState(false);

  const loadSeqRef = useRef(0);
  const countsSeqRef = useRef(0);
  const mountedRef = useRef(true);
  const itemsRef = useRef<FollowupCard[]>([]);
  itemsRef.current = items;
  const verifyTokenRef = useRef<Map<string, number>>(new Map());
  const verifySeqRef = useRef(0);
  const scrollRef = useRef<HTMLDivElement>(null);
  const pagedRef = useRef(false);
  const noticeTimerRef = useRef<number | null>(null);

  useEffect(() => {
    mountedRef.current = true;
    return () => {
      mountedRef.current = false;
      if (noticeTimerRef.current !== null) window.clearTimeout(noticeTimerRef.current);
    };
  }, []);

  const showNotice = useCallback((text: string, ttl: number = NOTICE_MS) => {
    if (noticeTimerRef.current !== null) window.clearTimeout(noticeTimerRef.current);
    setNotice(text);
    if (ttl > 0) {
      noticeTimerRef.current = window.setTimeout(() => {
        if (mountedRef.current) setNotice("");
        noticeTimerRef.current = null;
      }, ttl);
    }
  }, []);

  const applyOverviewCounts = useCallback(
    (res: FollowupOverviewResponse) => {
      setUnreadTotal(res.unread_total || 0);
      setNewCount(res.counts?.new ?? 0);
      setEnabled(!!res.state?.enabled);
      if (res.counts) onCounts?.(res.counts, res.checked_at || "");
    },
    [onCounts],
  );

  const loadOverview = useCallback(
    async (
      cursor: string | null = null,
      append = false,
      fresh = false,
    ): Promise<{ items: FollowupCard[] } | null> => {
      if (!active || !ready) return null;
      const seq = ++loadSeqRef.current;
      if (append) setLoadingMore(true);
      else setLoading(true);
      if (!append) setError("");
      try {
        const res = fresh
          ? await paApi.listFollowupsOverview(
              { cursor: cursor || undefined, limit: PAGE_SIZE },
              // 变更后的刷新不复用变更前已发出的同路径在途只读请求，避免拿到旧状态
              new AbortController().signal,
            )
          : await paApi.listFollowupsOverview({ cursor: cursor || undefined, limit: PAGE_SIZE });
        if (seq !== loadSeqRef.current || !mountedRef.current) return null;
        setItems((prev) => {
          if (!append) return res.items;
          const seen = new Set(prev.map((c) => c.followup_id));
          return [...prev, ...res.items.filter((c) => !seen.has(c.followup_id))];
        });
        setNextCursor(res.next_cursor || null);
        applyOverviewCounts(res);
        setLoaded(true);
        if (!append) pagedRef.current = false;
        return { items: res.items };
      } catch (err) {
        if (seq === loadSeqRef.current && mountedRef.current) {
          setError(errorMessage(err, "读取跟进失败，请重试。"));
        }
        return null;
      } finally {
        if (seq === loadSeqRef.current && mountedRef.current) {
          setLoading(false);
          setLoadingMore(false);
        }
      }
    },
    [active, ready, applyOverviewCounts],
  );

  // 已分页后回到窗口/后台变化时只刷新计数，不重置已加载的页
  const refreshCountsOnly = useCallback(async () => {
    if (!active || !ready) return;
    const seq = ++countsSeqRef.current;
    try {
      const res = await paApi.listFollowupsOverview({ limit: 1 }, new AbortController().signal);
      if (seq !== countsSeqRef.current || !mountedRef.current) return;
      applyOverviewCounts(res);
    } catch {
      // 保留已有计数
    }
  }, [active, ready, applyOverviewCounts]);

  // 进入页面、恢复焦点、后台变化与页面可见时刷新；分页浏览时只同步计数并保留位置
  useEffect(() => {
    if (!active || !ready) return;
    void loadOverview(null, false, true);
    const refresh = () => {
      if (pagedRef.current) void refreshCountsOnly();
      else void loadOverview(null, false, true);
    };
    const onFocus = () => refresh();
    const onVisible = () => {
      if (document.visibilityState === "visible") refresh();
    };
    const onExternalChange = (ev: Event) => {
      const detail = (ev as CustomEvent).detail as { source?: string } | undefined;
      if (detail?.source === "followups-panel") return;
      void loadOverview(null, false, true);
    };
    window.addEventListener("focus", onFocus);
    window.addEventListener("pa-followups-changed", onExternalChange);
    document.addEventListener("visibilitychange", onVisible);
    const timer = window.setInterval(() => {
      if (document.visibilityState === "hidden" || actionBusy) return;
      if (pagedRef.current) void refreshCountsOnly();
      else void loadOverview(null, false);
    }, POLL_MS);
    return () => {
      window.removeEventListener("focus", onFocus);
      window.removeEventListener("pa-followups-changed", onExternalChange);
      document.removeEventListener("visibilitychange", onVisible);
      window.clearInterval(timer);
    };
  }, [active, ready, loadOverview, refreshCountsOnly, actionBusy]);

  function handleScroll() {
    const el = scrollRef.current;
    if (!el || !nextCursor || loadingMore || loading || !ready) return;
    if (el.scrollHeight - el.scrollTop - el.clientHeight < 240) {
      void loadMore();
    }
  }

  async function loadMore() {
    if (!nextCursor || loadingMore || loading) return;
    pagedRef.current = true;
    await loadOverview(nextCursor, true);
  }

  async function refreshAfterMutation() {
    await loadOverview(null, false, true);
    notifyFollowupsChanged();
    onChanged?.();
  }

  async function handleToggleBackground() {
    if (togglingBackground) return;
    setTogglingBackground(true);
    setActionError("");
    try {
      const next = !enabled;
      await paApi.setFollowupsEnabled(next);
      await refreshAfterMutation();
      showNotice(next ? "已暂停后台跟进：不会自动检查新材料，恢复后继续。" : "已恢复后台跟进。");
    } catch (err) {
      setActionError(errorMessage(err, "切换后台跟进失败，请重试。"));
    } finally {
      setTogglingBackground(false);
    }
  }

  async function handleSeen(card: FollowupCard) {
    if (actionBusy) return;
    setActionBusy(`seen:${card.followup_id}`);
    setActionError("");
    try {
      await paApi.markFollowupSeen(card.followup_id);
      await refreshAfterMutation();
      showNotice("", 0);
    } catch (err) {
      setActionError(errorMessage(err, "标记看过失败，请重试。"));
    } finally {
      setActionBusy(null);
    }
  }

  async function handleFeedback(card: FollowupCard, finding: FollowupFinding, feedback: "resolved" | "wrong_link") {
    if (actionBusy) return;
    setActionBusy(`${feedback}:${finding.finding_id}`);
    setActionError("");
    try {
      await paApi.feedbackFinding(finding.finding_id, feedback);
      const res = await loadOverview(null, false, true);
      notifyFollowupsChanged();
      onChanged?.();
      if (feedback === "resolved") {
        showNotice("已标记为已解决。");
      } else {
        const refreshed = res?.items.find((c) => c.followup_id === card.followup_id);
        if (refreshed?.status === "active") {
          showNotice("已纠正错误关联，已继续跟进。");
        } else if (refreshed) {
          showNotice(
            `已纠正错误关联，跟进${refreshed.status_label}${refreshed.stopped_reason_label ? `：${refreshed.stopped_reason_label}` : "。"}`,
          );
        } else {
          showNotice("已纠正错误关联，已更新跟进状态。");
        }
      }
    } catch (err) {
      setActionError(errorMessage(err, "提交反馈失败，请重试。"));
    } finally {
      setActionBusy(null);
    }
  }

  async function handleRetry(card: FollowupCard) {
    if (actionBusy || !card.retry_finding_id) return;
    setActionBusy(`retry:${card.followup_id}`);
    setActionError("");
    try {
      await paApi.retryFinding(card.retry_finding_id);
      await refreshAfterMutation();
      showNotice("已重新排队核实，后台会继续复核。");
    } catch (err) {
      setActionError(errorMessage(err, "重试核实失败，请重试。"));
    } finally {
      setActionBusy(null);
    }
  }

  async function handleLifecycle(card: FollowupCard, action: "pause" | "resume" | "resolve" | "cancel") {
    if (actionBusy) return;
    setActionBusy(`${action}:${card.followup_id}`);
    setActionError("");
    try {
      if (action === "cancel") await paApi.cancelFollowup(card.followup_id);
      else await paApi.followupAction(card.followup_id, action);
      await refreshAfterMutation();
      showNotice(
        { pause: "已暂停该跟进。", resume: "已继续跟进。", resolve: "已结束该跟进。", cancel: "已取消该跟进。" }[action],
      );
    } catch (err) {
      setActionError(errorMessage(err, "操作失败，请重试。"));
    } finally {
      setActionBusy(null);
    }
  }

  async function handleVerify(card: FollowupCard, finding: FollowupFinding, ev: FollowupEvidence, index: number) {
    if (actionBusy) return;
    const key = `${finding.finding_id}:${index}`;
    const token = ++verifySeqRef.current;
    verifyTokenRef.current.set(finding.finding_id, token);
    setVerifyingKey(key);
    setActionError("");
    try {
      const res = await paApi.verifyFindingEvidence(finding.finding_id, index);
      if (!mountedRef.current || verifyTokenRef.current.get(finding.finding_id) !== token) return;
      const current = itemsRef.current.find((c) => c.followup_id === card.followup_id);
      const stillPresent =
        !!current &&
        (current.primary?.finding_id === finding.finding_id ||
          current.others.some((o) => o.finding_id === finding.finding_id));
      if (res.state === "current" && res.path && res.ref) {
        if (!stillPresent) {
          // 旧 UI 迟到响应：卡片已失效，不打开过期原文，仅刷新计数
          await loadOverview(null, false, true);
          return;
        }
        onOpenPreview({
          locationId: res.ref.location_id,
          name: res.current_name || res.name || ev.doc_name || "原文",
          ext: res.ext || "md",
          path: res.path,
          focus: {
            page: res.page ?? ev.page ?? null,
            sheet: res.sheet ?? ev.sheet ?? null,
            snippet: res.snippet || ev.snippet || ev.excerpt || "",
            match: "",
          },
        });
      } else {
        showNotice(res.notice || "原依据已不可用，已移除过期摘录。");
        await refreshAfterMutation();
      }
    } catch (err) {
      if (!mountedRef.current) return;
      showNotice(errorMessage(err, "打开前核验失败，来源已变化或不可用。"));
      await refreshAfterMutation();
    } finally {
      if (mountedRef.current) setVerifyingKey((cur) => (cur === key ? null : cur));
    }
  }

  // 一次性目标的原依据失效后：用新幂等键重新建立跟进，不重新激活已结束的旧记录
  async function handleReopen(card: FollowupCard) {
    if (actionBusy) return;
    setActionBusy(`reopen:${card.followup_id}`);
    setActionError("");
    try {
      await paApi.createFollowup({
        gap_text: card.gap_text,
        question_text: card.question_text,
        subject: card.subject,
        qualifiers: card.qualifiers,
        scope_type: card.scope_type === "source" ? "source" : card.scope_type === "task" ? "task" : "all",
        scope_source_id: card.scope_source_id,
        conversation_id: card.conversation_id,
        message_id: card.message_id,
        completion: { once: (card.completion?.once as boolean | undefined) ?? true },
        idempotency_key: newRequestId(),
      });
      pagedRef.current = false;
      await refreshAfterMutation();
      showNotice("已重新跟进");
    } catch (err) {
      setActionError(errorMessage(err, "重新跟进失败，请重试。"));
    } finally {
      setActionBusy(null);
    }
  }

  function handleSaved(_detail: FollowupDetail) {
    setCreating(false);
    pagedRef.current = false;
    showNotice("已建立跟进");
    void refreshAfterMutation();
  }

  const actionDisabled = !!actionBusy || togglingBackground;

  return (
    <div className="pa-chat-main pa-followups-main" role="region" aria-label="跟进">
      <div className="pa-chat-topbar pa-followups-topbar">
        <div className="pa-chat-topbar-title">
          <strong>跟进</strong>
          <small className="pa-muted" title={unreadTotal > 0 ? `${unreadTotal} 条来源未读` : undefined}>
            {newCount > 0 ? `${newCount} 条有更新的跟进` : "资料入库时自动核对，只读不改动记忆"}
          </small>
        </div>
        <div className="pa-followups-topbar-actions">
          <button
            type="button"
            className="primary small"
            disabled={!ready || togglingBackground}
            onClick={() => setCreating((v) => !v)}
          >
            {creating ? "收起" : "新建跟进"}
          </button>
          <button
            type="button"
            className="ghost small"
            disabled={!ready || togglingBackground}
            onClick={() => void handleToggleBackground()}
          >
            {enabled ? "暂停后台跟进" : "恢复后台跟进"}
          </button>
          <button
            type="button"
            className="ghost small"
            disabled={!ready || loading}
            onClick={() => void loadOverview(null, false, true)}
          >
            {loading ? "刷新中…" : "刷新"}
          </button>
        </div>
      </div>

      <div className="pa-followups-scroll" ref={scrollRef} onScroll={handleScroll}>
        {!enabled && (
          <p className="pa-followups-banner" role="status">
            后台跟进已暂停：不会自动检查新材料，恢复后继续。
          </p>
        )}
        {notice && (
          <p className="pa-followups-notice" role="status">
            {notice}
          </p>
        )}
        {actionError && (
          <p className="pa-error" role="alert">
            {actionError}
          </p>
        )}
        {creating && (
          <FollowupEditor
            initialText=""
            onCancel={() => setCreating(false)}
            onSaved={handleSaved}
          />
        )}
        {error && (
          <div className="pa-error" role="alert">
            <span>{error}</span>
            <button type="button" className="ghost small" onClick={() => void loadOverview(null, false, true)}>
              重试
            </button>
          </div>
        )}
        {loading && !loaded && <p className="pa-followups-empty">正在读取跟进…</p>}
        {loaded && items.length === 0 && !creating && (
          <div className="pa-followups-empty">
            <p>还没有跟进事项。</p>
            <p className="pa-muted">可以在对话里的缺口旁点「帮我留意」，或点上方「新建跟进」。</p>
          </div>
        )}
        {items.map((card) => (
          <FollowupCardView
            key={card.followup_id}
            card={card}
            disabled={actionDisabled}
            busyAction={actionBusy}
            verifyingKey={verifyingKey}
            onSeen={() => void handleSeen(card)}
            onVerify={(finding, ev, idx) => void handleVerify(card, finding, ev, idx)}
            onFeedback={(finding, feedback) => void handleFeedback(card, finding, feedback)}
            onRetry={() => void handleRetry(card)}
            onLifecycle={(action) => void handleLifecycle(card, action)}
            onReopen={() => void handleReopen(card)}
            onReturn={() => {
              if (card.conversation_id) onReturnToConversation(card.conversation_id, card.message_id);
            }}
          />
        ))}
        {loadingMore && <p className="pa-followups-empty">正在加载更多…</p>}
        {nextCursor && !loadingMore && (
          <div className="pa-followups-more">
            <button type="button" className="ghost small" disabled={loading} onClick={() => void loadMore()}>
              加载更多
            </button>
          </div>
        )}
      </div>
    </div>
  );
}

function formatMainStatement(finding: FollowupFinding): string {
  const raw = finding.evidence[0]?.snippet || finding.evidence[0]?.excerpt || finding.summary || "";
  return String(raw)
    .replace(/\b(20\d{2})-(\d{1,2})-(\d{1,2})\b/g, (_m, y, mo, d) => `${y} 年 ${parseInt(mo, 10)} 月 ${parseInt(d, 10)} 日`)
    .replace(/有效期至/g, "有效至")
    .replace(/[。；;]\s*$/, "")
    .trim();
}

interface FollowupCardViewProps {
  card: FollowupCard;
  disabled: boolean;
  busyAction: string | null;
  verifyingKey: string | null;
  onSeen: () => void;
  onVerify: (finding: FollowupFinding, ev: FollowupEvidence, index: number) => void;
  onFeedback: (finding: FollowupFinding, feedback: "resolved" | "wrong_link") => void;
  onRetry: () => void;
  onLifecycle: (action: "pause" | "resume" | "resolve" | "cancel") => void;
  onReopen: () => void;
  onReturn: () => void;
}

function EvidenceRow({
  finding,
  ev,
  index,
  verifyingKey,
  disabled,
  primaryAction = false,
  onVerify,
}: {
  finding: FollowupFinding;
  ev: FollowupEvidence;
  index: number;
  verifyingKey: string | null;
  disabled: boolean;
  primaryAction?: boolean;
  onVerify: (finding: FollowupFinding, ev: FollowupEvidence, index: number) => void;
}) {
  const evIndex = ev.evidence_index ?? index;
  const key = `${finding.finding_id}:${evIndex}`;
  const verifying = verifyingKey === key;
  const loc = locationLabel(ev);
  const snippet = ev.snippet || ev.excerpt || "";
  return (
    <div className="pa-followup-evidence">
      <div className="pa-ref-title">
        <span className="pa-badge">{ev.doc_name || "原件"}</span>
        {loc && <span className="pa-muted">{loc}</span>}
        <button
          type="button"
          className={primaryAction ? "primary small" : "ghost small"}
          disabled={disabled || verifying}
          onClick={() => onVerify(finding, ev, evIndex)}
        >
          {verifying ? "核验中…" : "查看原文"}
        </button>
      </div>
      {snippet && <p className="pa-snippet">{snippet}</p>}
    </div>
  );
}

function FollowupCardView({
  card,
  disabled,
  busyAction,
  verifyingKey,
  onSeen,
  onVerify,
  onFeedback,
  onRetry,
  onLifecycle,
  onReopen,
  onReturn,
}: FollowupCardViewProps) {
  const primary = card.primary;
  const showMissingFirst = !!primary && primary.provisional && primary.pending.length > 0;
  const collapsedRefs = card.card_state === "following" || !!primary?.provisional;
  const activeLike = card.status === "active" || card.status === "paused";
  const canResolveFeedback = !!primary && (activeLike || card.stopped_reason === "evidence_found");
  const canWrongLink =
    !!primary && card.status !== "cancelled" && card.status !== "expired";
  const mainStatement = primary ? formatMainStatement(primary) : "";
  return (
    <article className={`pa-followup-card is-${card.card_state}`} aria-label={`跟进 ${card.title}`}>
      <header className="pa-followup-card-head">
        <div className="pa-followup-title-row">
          {card.unread_count > 0 && <span className="pa-badge pa-badge-new">新发现</span>}
          <h3>{card.title}</h3>
          <span className={`pa-badge pa-followup-status status-${card.card_state}`}>{card.status_label}</span>
        </div>
        <small className="pa-followup-origin">
          {card.conversation_title
            ? `来自你在「${card.conversation_title}」对话中提出的问题。`
            : `等什么：${card.gap_text}`}
        </small>
      </header>

      {card.stopped_reason_label && card.status !== "active" && (
        <p className="pa-followup-stop">{card.stopped_reason_label}</p>
      )}

      {card.pending_reason && (
        <p className="pa-followup-pending">
          <span className="pa-badge pa-badge-warn">待核实</span> {card.pending_reason}
        </p>
      )}

      {primary && (
        <div className="pa-followup-primary">
          {showMissingFirst && (
            <div className="pa-followup-missing">
              <strong>还缺什么：</strong>
              <ul>
                {primary.pending.map((p, i) => (
                  <li key={i}>{p}</li>
                ))}
              </ul>
            </div>
          )}
          <p className="pa-followup-summary">{mainStatement}</p>
          {primary.evidence.length > 0 && collapsedRefs && (
            <details className="pa-followup-refs">
              <summary>参考资料（{primary.evidence.length}）</summary>
              {primary.evidence.map((ev, idx) => (
                <EvidenceRow
                  key={`${primary.finding_id}:${idx}`}
                  finding={primary}
                  ev={ev}
                  index={idx}
                  verifyingKey={verifyingKey}
                  disabled={disabled}
                  onVerify={onVerify}
                />
              ))}
            </details>
          )}
          {primary.evidence.length > 0 && !collapsedRefs && (
            <div className="pa-followup-refs-open">
              {primary.evidence.map((ev, idx) => (
                <EvidenceRow
                  key={`${primary.finding_id}:${idx}`}
                  finding={primary}
                  ev={ev}
                  index={idx}
                  verifyingKey={verifyingKey}
                  disabled={disabled}
                  primaryAction={idx === 0}
                  onVerify={onVerify}
                />
              ))}
            </div>
          )}
        </div>
      )}

      {card.others.length > 0 && (
        <details className="pa-followup-others">
          <summary>
            其他来源（{card.others.length}）{card.card_state === "found" ? " · 历史或待核实材料已折叠" : ""}
          </summary>
          {card.others.map((f) => (
            <div key={f.finding_id} className="pa-followup-other">
              <p className="pa-followup-summary">{formatMainStatement(f)}</p>
              {f.provisional && f.pending.length > 0 && (
                <p className="pa-followup-pending-note">{f.pending.join(" ")}</p>
              )}
              {f.evidence.map((ev, idx) => (
                <EvidenceRow
                  key={`${f.finding_id}:${idx}`}
                  finding={f}
                  ev={ev}
                  index={idx}
                  verifyingKey={verifyingKey}
                  disabled={disabled}
                  onVerify={onVerify}
                />
              ))}
            </div>
          ))}
        </details>
      )}

      <footer className="pa-followup-actions">
        {(card.can_reopen || card.status_label === "原依据已失效") && (
          <button
            type="button"
            className="primary small"
            disabled={disabled || busyAction === `reopen:${card.followup_id}`}
            onClick={onReopen}
          >
            重新跟进
          </button>
        )}
        {primary && canResolveFeedback && (
          <button
            type="button"
            className="ghost small"
            disabled={disabled || busyAction === `resolved:${primary.finding_id}`}
            onClick={() => onFeedback(primary, "resolved")}
          >
            已解决
          </button>
        )}
        {primary && canWrongLink && (
          <button
            type="button"
            className="ghost small"
            disabled={disabled || busyAction === `wrong_link:${primary.finding_id}`}
            onClick={() => onFeedback(primary, "wrong_link")}
          >
            关联错了
          </button>
        )}
        {card.can_retry && (
          <button
            type="button"
            className="ghost small"
            disabled={disabled || busyAction === `retry:${card.followup_id}`}
            onClick={onRetry}
          >
            重试核实
          </button>
        )}
        {card.unread_count > 0 && (
          <button
            type="button"
            className="ghost small"
            disabled={disabled || busyAction === `seen:${card.followup_id}`}
            onClick={onSeen}
          >
            看过
          </button>
        )}
        {card.conversation_id && (
          <button type="button" className="ghost small" disabled={disabled} onClick={onReturn}>
            回到原对话
          </button>
        )}
        {card.status === "active" && (
          <>
            <button
              type="button"
              className="ghost small"
              disabled={disabled || busyAction === `pause:${card.followup_id}`}
              onClick={() => onLifecycle("pause")}
            >
              暂停
            </button>
            <button
              type="button"
              className="ghost small"
              disabled={disabled || busyAction === `resolve:${card.followup_id}`}
              onClick={() => onLifecycle("resolve")}
            >
              结束
            </button>
            <button
              type="button"
              className="ghost small"
              disabled={disabled || busyAction === `cancel:${card.followup_id}`}
              onClick={() => onLifecycle("cancel")}
            >
              取消跟进
            </button>
          </>
        )}
        {card.status === "paused" && (
          <>
            <button
              type="button"
              className="ghost small"
              disabled={disabled || busyAction === `resume:${card.followup_id}`}
              onClick={() => onLifecycle("resume")}
            >
              继续
            </button>
            <button
              type="button"
              className="ghost small"
              disabled={disabled || busyAction === `cancel:${card.followup_id}`}
              onClick={() => onLifecycle("cancel")}
            >
              取消跟进
            </button>
          </>
        )}
      </footer>
    </article>
  );
}
