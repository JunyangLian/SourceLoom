import {
  Fragment,
  useCallback,
  useEffect,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";
import type { KnowledgeLibrary } from "../api";
import Icon from "../Icon";
import type { PreviewTarget } from "../views/DocumentPreviewModal";
import { ApiError, newRequestId, paApi } from "./api";
import ArtifactDrawer from "./ArtifactDrawer";
import FollowupEditor from "./FollowupEditor";
import FollowupsPanel from "./FollowupsPanel";
import TurnTraceCard from "./TurnTraceCard";
import type {
  ConversationBlock,
  ConversationCitation,
  ConversationDeletePreview,
  ConversationMessage,
  ConversationSummary,
  FollowupCard,
  FollowupDetail,
  SavedTaskSummary,
  SkillSummary,
  TurnSseEvent,
  UsageSummary,
} from "./types";

const ACTIVE_CONV_STORAGE_KEY = "pa_active_conversation_v1";
const NEW_CHAT_KEY = "__new__";

interface ConversationPanelProps {
  active: boolean;
  ready: boolean;
  hidden: boolean;
  pickerOpen: boolean;
  libraries: KnowledgeLibrary[];
  recentTasks: SavedTaskSummary[];
  memoryRevisionTick?: number;
  onOpenTask: (taskId: string) => void;
  onOpenPreview: (target: PreviewTarget) => void;
  onOpenMemory?: (memoryId: string) => void;
}

interface StreamingState {
  requestId: string;
  userText: string;
  stage: string;
  citations: ConversationCitation[];
  blocks: ConversationBlock[];
  cancelRequested: boolean;
}

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

function formatShortTime(ts?: string | null): string {
  if (!ts) return "";
  return ts.slice(0, 16).replace("T", " ");
}

function formatUsageLine(usage: UsageSummary): string {
  const total = (usage.input_tokens || 0) + (usage.output_tokens || 0);
  const cost = Number(usage.estimated_cost || 0);
  const parts = [`${usage.calls} 次调用`, `${total.toLocaleString()} tokens`];
  if (cost > 0) parts.push(`≈¥${cost.toFixed(4)}`);
  return parts.join(" · ");
}

function BlockContentWithCitations({
  text,
  onJump,
}: {
  text: string;
  onJump: (n: number) => void;
}) {
  const parts = String(text || "").split(/(\[E\d+\])/g);
  return (
    <p className="pa-chat-block-text">
      {parts.map((part, idx) => {
        const match = /^\[E(\d+)\]$/.exec(part);
        if (!match) return <Fragment key={idx}>{part}</Fragment>;
        return (
          <button
            key={idx}
            type="button"
            className="pa-cite-jump"
            aria-label={`跳转到原文引用 ${part}`}
            onClick={() => onJump(Number(match[1]))}
          >
            {part}
          </button>
        );
      })}
    </p>
  );
}

function locationLabel(page: number | null, sheet: string | null): string {
  if (page !== null && page !== undefined) return `第 ${page} 页`;
  if (sheet) return `工作表 ${sheet}`;
  return "片段位置";
}

function readStoredConvId(): string | null {
  try {
    const val = localStorage.getItem(ACTIVE_CONV_STORAGE_KEY);
    return val && val.trim() ? val.trim() : null;
  } catch {
    return null;
  }
}

function writeStoredConvId(id: string | null): void {
  try {
    if (id) localStorage.setItem(ACTIVE_CONV_STORAGE_KEY, id);
    else localStorage.removeItem(ACTIVE_CONV_STORAGE_KEY);
  } catch {
    // 忽略受限存储模式
  }
}

function stageLabel(stage?: string): string {
  switch (stage) {
    case "queued":
      return "正在准备…";
    case "retrieving":
      return "正在跨库核对依据…";
    case "synthesizing":
      return "正在整理答案…";
    default:
      return stage || "正在处理…";
  }
}

const SYSTEM_GAP_RE = /(模型|权限|超时|离线|额度|未授权|授权|未启用|无法连接|网络|服务暂不可用|生成失败|降级提示)/;

function isConcreteGap(msg: ConversationMessage, gap: string): boolean {
  if (msg.role !== "assistant" || msg.status !== "completed") return false;
  const text = (gap || "").trim();
  if (text.length < 4) return false;
  if (SYSTEM_GAP_RE.test(text)) return false;
  return true;
}

function gapToFollowupText(gap: string): string {
  const quoted = gap.match(/「([^」]{3,80})」/);
  if (quoted && quoted[1]) return quoted[1].trim();
  return gap.replace(/^[•\-\s]+/, "").trim();
}

function notifyFollowupsChanged() {
  try {
    window.dispatchEvent(new CustomEvent("pa-followups-changed", { detail: { source: "conversation-panel" } }));
  } catch {
    // 忽略受限环境
  }
}

export default function ConversationPanel({
  active,
  ready,
  hidden,
  pickerOpen,
  libraries,
  recentTasks,
  memoryRevisionTick = 0,
  onOpenTask,
  onOpenPreview,
  onOpenMemory,
}: ConversationPanelProps) {
  const [sidebarCollapsed, setSidebarCollapsed] = useState(false);
  const [conversations, setConversations] = useState<ConversationSummary[]>([]);
  const [convTotal, setConvTotal] = useState(0);
  const [convSearch, setConvSearch] = useState("");
  const [convLoading, setConvLoading] = useState(false);
  const [convError, setConvError] = useState("");

  const [activeConvId, setActiveConvId] = useState<string | null>(() => readStoredConvId());
  const activeConvIdRef = useRef<string | null>(activeConvId);
  activeConvIdRef.current = activeConvId;

  const [messagesByConv, setMessagesByConv] = useState<Record<string, ConversationMessage[]>>({});
  const [cursorByConv, setCursorByConv] = useState<Record<string, string | null>>({});
  const [hasMoreByConv, setHasMoreByConv] = useState<Record<string, boolean>>({});
  const [msgsLoading, setMsgsLoading] = useState(false);
  const [msgsError, setMsgsError] = useState("");

  // 逐会话草稿与待关联任务，切换对话互不串味
  const [draftsByConv, setDraftsByConv] = useState<Record<string, string>>({});
  const [newTaskLink, setNewTaskLink] = useState<SavedTaskSummary | null>(null);

  // 重命名、删除确认与流式状态按会话隔离
  const [renamingId, setRenamingId] = useState<string | null>(null);
  const [renameText, setRenameText] = useState("");
  const [deletingId, setDeletingId] = useState<string | null>(null);
  const [deletePreview, setDeletePreview] = useState<ConversationDeletePreview | null>(null);
  const [deleteStandalone, setDeleteStandalone] = useState(false);
  const [savedMemNoticeByMsg, setSavedMemNoticeByMsg] = useState<Record<string, { id: string; text: string }>>({});
  const [convActionBusy, setConvActionBusy] = useState<string | null>(null);

  const [streamsByConv, setStreamsByConv] = useState<Record<string, StreamingState>>({});
  const streamCtrlsRef = useRef<Map<string, AbortController>>(new Map());
  const listSeqRef = useRef(0);
  const listAbortRef = useRef<AbortController | null>(null);
  const msgsSeqRef = useRef(0);
  const msgsAbortRef = useRef<AbortController | null>(null);
  const initialLoadedRef = useRef(false);
  const creatingTurnRef = useRef(false);

  const [citationAlerts, setCitationAlerts] = useState<Record<string, string>>({});
  const [availableSkills, setAvailableSkills] = useState<SkillSummary[]>([]);
  const [savedSkillNoticeByMsg, setSavedSkillNoticeByMsg] = useState<Record<string, string>>({});
  const [artifactMessageId, setArtifactMessageId] = useState<string | null>(null);
  const skillsLoadedRef = useRef(false);
  const [reviewBusyKey, setReviewBusyKey] = useState<string | null>(null);
  const [turnErrorByConv, setTurnErrorByConv] = useState<Record<string, string>>({});

  // Beta 5.4B：主区在对话与跟进之间切换；跟进入口固定在会话列表顶部
  const [mainView, setMainView] = useState<"chat" | "followups">("chat");
  const [followupCounts, setFollowupCounts] = useState<{ new: number; unread: number }>({ new: 0, unread: 0 });
  const followupCountsAtRef = useRef("");
  const followupBadgeSeqRef = useRef(0);
  const [followupEditor, setFollowupEditor] = useState<{ messageId: string; gapText: string } | null>(null);
  const [followupNoticeByMsg, setFollowupNoticeByMsg] = useState<Record<string, { text: string; followupId: string }>>({});
  const followupNoticeRef = useRef(followupNoticeByMsg);
  followupNoticeRef.current = followupNoticeByMsg;
  const followupNoticeTokensRef = useRef<Record<string, number>>({});
  const followupNoticeSeqRef = useRef(0);
  const [followupReceiptByMsg, setFollowupReceiptByMsg] = useState<Record<string, string>>({});
  const followupReceiptTimersRef = useRef<Record<string, number>>({});
  const [highlightMessageId, setHighlightMessageId] = useState<string | null>(null);
  const highlightTimerRef = useRef<number | null>(null);

  // 滚动位置管理：用户上翻时保持阅读位置，提供“回到底部”
  const scrollRef = useRef<HTMLDivElement>(null);
  const inputRef = useRef<HTMLTextAreaElement>(null);
  const userScrolledUpRef = useRef(false);
  const [showScrollBottom, setShowScrollBottom] = useState(false);
  const prevMsgCountRef = useRef(0);
  const prevMemTickRef = useRef(memoryRevisionTick);
  const needsMemReloadRef = useRef(false);

  const convKey = activeConvId ?? NEW_CHAT_KEY;
  const activeConv = useMemo(
    () => (activeConvId ? conversations.find((c) => c.conversation_id === activeConvId) ?? null : null),
    [activeConvId, conversations],
  );
  const currentMessages = activeConvId ? messagesByConv[activeConvId] ?? [] : [];
  const currentStream = activeConvId ? streamsByConv[activeConvId] ?? null : null;
  const currentDraft = draftsByConv[convKey] ?? "";
  const currentTurnError = turnErrorByConv[convKey] ?? "";
  const hasMoreMsgs = activeConvId ? !!hasMoreByConv[activeConvId] : false;
  const nextCursor = activeConvId ? cursorByConv[activeConvId] ?? null : null;

  // 输入框随多行内容向上扩展
  useLayoutEffect(() => {
    const input = inputRef.current;
    if (!input || !active || hidden) return;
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
  }, [active, hidden, currentDraft, sidebarCollapsed]);

  const loadMessages = useCallback(
    async (convId: string, cursor?: string | null, prepend = false) => {
      if (!active || !ready) return;
      msgsAbortRef.current?.abort();
      const ctrl = new AbortController();
      msgsAbortRef.current = ctrl;
      const seq = ++msgsSeqRef.current;
      setMsgsLoading(true);
      setMsgsError("");
      const prevHeight = prepend && scrollRef.current ? scrollRef.current.scrollHeight : 0;
      const prevTop = prepend && scrollRef.current ? scrollRef.current.scrollTop : 0;

      try {
        const res = await paApi.listMessages(
          convId,
          { cursor: cursor || undefined, limit: 30 },
          ctrl.signal,
        );
        if (seq !== msgsSeqRef.current || ctrl.signal.aborted) return;
        const items = Array.isArray(res?.items) ? res.items : [];
        if (res?.conversation) {
          setConversations((prev) =>
            prev.map((c) => (c.conversation_id === convId ? res.conversation : c)),
          );
        }
        setMessagesByConv((prev) => {
          const existing = prev[convId] ?? [];
          if (!prepend) return { ...prev, [convId]: items };
          const seen = new Set(existing.map((m) => m.message_id));
          const merged = [...items.filter((m) => !seen.has(m.message_id)), ...existing];
          return { ...prev, [convId]: merged };
        });
        setCursorByConv((prev) => ({ ...prev, [convId]: res?.next_cursor ?? null }));
        setHasMoreByConv((prev) => ({ ...prev, [convId]: !!res?.has_more }));

        if (prepend && scrollRef.current) {
          requestAnimationFrame(() => {
            if (!scrollRef.current) return;
            const delta = scrollRef.current.scrollHeight - prevHeight;
            scrollRef.current.scrollTop = prevTop + Math.max(0, delta);
          });
        }
      } catch (err) {
        if (seq !== msgsSeqRef.current || isAbortError(err)) return;
        setMsgsError(err instanceof ApiError ? err.message : "读取对话消息失败，请重试。");
      } finally {
        if (seq === msgsSeqRef.current) setMsgsLoading(false);
      }
    },
    [active, ready],
  );

  const loadConversations = useCallback(
    async (q: string, autoSelect = false) => {
      if (!active || !ready) return;
      listAbortRef.current?.abort();
      const ctrl = new AbortController();
      listAbortRef.current = ctrl;
      const seq = ++listSeqRef.current;
      setConvLoading(true);
      setConvError("");
      try {
        const res = await paApi.listConversations({ q: q || undefined, limit: 50, offset: 0 }, ctrl.signal);
        if (seq !== listSeqRef.current || ctrl.signal.aborted) return;
        const items = Array.isArray(res?.items) ? res.items : [];
        setConversations(items);
        setConvTotal(typeof res?.total === "number" ? res.total : items.length);

        if (autoSelect) {
          const curId = activeConvIdRef.current;
          const curValid = curId ? items.find((c) => c.conversation_id === curId) : null;
          if (curValid) {
            void loadMessages(curValid.conversation_id);
          } else if (curId && !curValid && items.length > 0) {
            const fallbackId = items[0].conversation_id;
            setActiveConvId(fallbackId);
            writeStoredConvId(fallbackId);
            void loadMessages(fallbackId);
          } else if (curId && !curValid && items.length === 0) {
            setActiveConvId(null);
            writeStoredConvId(null);
          }
        }
      } catch (err) {
        if (seq !== listSeqRef.current || isAbortError(err)) return;
        setConvError(err instanceof ApiError ? err.message : "读取对话列表失败，请重试。");
      } finally {
        if (seq === listSeqRef.current) setConvLoading(false);
      }
    },
    [active, ready, loadMessages],
  );

  // 仅当标签页真正激活且本地核心就绪时拉取，避免非激活状态产生请求
  useEffect(() => {
    if (!active || !ready) return;
    if (!initialLoadedRef.current) {
      initialLoadedRef.current = true;
      void loadConversations(convSearch, true);
    }
  }, [active, ready, convSearch, loadConversations]);

  // M3：仅当用户输入 `/` 时懒加载启用中的技能，避免无谓网络请求
  useEffect(() => {
    if (!active || !ready) return;
    if (!currentDraft.trimStart().startsWith("/") || skillsLoadedRef.current) return;
    skillsLoadedRef.current = true;
    paApi.listSkills(false)
      .then((res) => {
        setAvailableSkills(Array.isArray(res?.items) ? res.items : []);
      })
      .catch(() => {
        skillsLoadedRef.current = false;
      });
  }, [active, ready, currentDraft]);

  // 切换标签离开或失活时中断列表与分页请求
  useEffect(() => {
    if (!active) {
      listAbortRef.current?.abort();
      msgsAbortRef.current?.abort();
      for (const ctrl of streamCtrlsRef.current.values()) {
        ctrl.abort();
      }
      streamCtrlsRef.current.clear();
    }
  }, [active]);

  // 当「我的记忆」发生彻删、修改或撤销时，清空其他会话缓存并在回到对话页时刷新当前消息
  useEffect(() => {
    if (memoryRevisionTick === prevMemTickRef.current) return;
    prevMemTickRef.current = memoryRevisionTick;
    setSavedMemNoticeByMsg({});
    setMessagesByConv((prev) => {
      const curId = activeConvIdRef.current;
      if (!curId || !(curId in prev)) return {};
      return { [curId]: prev[curId] };
    });
    needsMemReloadRef.current = true;
    if (active && ready && !hidden && activeConvIdRef.current) {
      needsMemReloadRef.current = false;
      void loadMessages(activeConvIdRef.current);
    }
  }, [memoryRevisionTick, active, ready, hidden, loadMessages]);

  useEffect(() => {
    if (active && ready && !hidden && needsMemReloadRef.current && activeConvIdRef.current) {
      needsMemReloadRef.current = false;
      void loadMessages(activeConvIdRef.current);
    }
  }, [active, ready, hidden, loadMessages]);

  // 跟进计数：以 counts.new（未读目标数）作为“有更新的跟进”，unread_total 仅作来源条数
  const applyFollowupCounts = useCallback(
    (counts?: { new?: number; unread?: number } | null, checkedAt?: string | null) => {
      if (!counts) return;
      const at = checkedAt || "";
      if (at && followupCountsAtRef.current && at < followupCountsAtRef.current) return;
      if (at) followupCountsAtRef.current = at;
      setFollowupCounts({ new: Number(counts.new ?? 0), unread: Number(counts.unread ?? 0) });
    },
    [],
  );

  const refreshFollowupUnread = useCallback(async () => {
    if (!active || !ready) return;
    const seq = ++followupBadgeSeqRef.current;
    try {
      const res = await paApi.listFollowupsOverview({ limit: 1 }, new AbortController().signal);
      if (seq !== followupBadgeSeqRef.current) return;
      applyFollowupCounts(res?.counts, res?.checked_at);
    } catch {
      // 徽标刷新失败不打断对话
    }
  }, [active, ready, applyFollowupCounts]);

  function describeFollowupCard(card: FollowupCard): string {
    const p = card.primary;
    if (p) {
      if (!p.provisional) return `已找到：${p.summary}`;
      return `仍在跟进：${p.pending?.[0] || p.summary}`;
    }
    if (card.pending_reason) return `待核实：${card.pending_reason}`;
    if (card.can_reopen || card.status_label === "原依据已失效") {
      return card.stopped_reason_label || "此前找到的原文已变化，需重新核对。";
    }
    if (card.status === "paused") return "跟进已暂停。";
    if (card.status === "cancelled") return card.stopped_reason_label ? `跟进已取消：${card.stopped_reason_label}` : "跟进已取消。";
    if (card.status === "expired") return card.stopped_reason_label ? `跟进已到期：${card.stopped_reason_label}` : "跟进已到期。";
    if (card.status === "resolved") return `跟进已${card.status_label}。`;
    return "已开始留意：资料入库并符合条件时会在「跟进」里提醒你。";
  }

  // 原对话内的跟进结论按跟进 ID 取最新概览，变化后及时更新或清除过时摘要
  async function refreshFollowupNotice(messageId: string, followupId: string) {
    const token = ++followupNoticeSeqRef.current;
    followupNoticeTokensRef.current[messageId] = token;
    try {
      const res = await paApi.listFollowupsOverview(
        { followup_id: followupId, limit: 1 },
        new AbortController().signal,
      );
      if (followupNoticeTokensRef.current[messageId] !== token) return;
      const card = res?.items?.find((c) => c.followup_id === followupId);
      setFollowupNoticeByMsg((prev) => {
        const next = { ...prev };
        if (!card) {
          delete next[messageId];
          return next;
        }
        next[messageId] = { followupId, text: describeFollowupCard(card) };
        return next;
      });
    } catch {
      // 暂时保留已有结论，不打断对话
    }
  }

  function refreshFollowupNotices() {
    for (const [messageId, item] of Object.entries(followupNoticeRef.current)) {
      void refreshFollowupNotice(messageId, item.followupId);
    }
  }

  useEffect(() => {
    if (!active || !ready) return;
    void refreshFollowupUnread();
    const onChange = () => {
      void refreshFollowupUnread();
      refreshFollowupNotices();
    };
    const onFocus = () => {
      void refreshFollowupUnread();
      refreshFollowupNotices();
    };
    const onVisible = () => {
      if (document.visibilityState === "visible") {
        void refreshFollowupUnread();
        refreshFollowupNotices();
      }
    };
    window.addEventListener("pa-followups-changed", onChange);
    window.addEventListener("focus", onFocus);
    document.addEventListener("visibilitychange", onVisible);
    const timer = window.setInterval(() => {
      if (document.visibilityState !== "hidden" && mainView === "chat") {
        void refreshFollowupUnread();
        refreshFollowupNotices();
      }
    }, 15000);
    return () => {
      window.removeEventListener("pa-followups-changed", onChange);
      window.removeEventListener("focus", onFocus);
      document.removeEventListener("visibilitychange", onVisible);
      window.clearInterval(timer);
    };
  }, [active, ready, mainView, refreshFollowupUnread]);

  useEffect(
    () => () => {
      if (highlightTimerRef.current !== null) window.clearTimeout(highlightTimerRef.current);
      for (const t of Object.values(followupReceiptTimersRef.current)) window.clearTimeout(t);
    },
    [],
  );

  // 消息增长或流式块追加时：仅当用户未上翻阅读时自动滚动到底部
  useLayoutEffect(() => {
    const el = scrollRef.current;
    if (!el || hidden || mainView !== "chat") return;
    const totalCount =
      currentMessages.length + (currentStream ? 1 + currentStream.blocks.length : 0);
    const changed = totalCount !== prevMsgCountRef.current;
    prevMsgCountRef.current = totalCount;
    if (!changed) return;
    if (!userScrolledUpRef.current) {
      el.scrollTop = el.scrollHeight;
      setShowScrollBottom(false);
    }
  }, [hidden, activeConvId, currentMessages.length, currentStream]);

  function handleMessagesScroll() {
    const el = scrollRef.current;
    if (!el) return;
    const distanceFromBottom = el.scrollHeight - el.scrollTop - el.clientHeight;
    const up = distanceFromBottom > 48;
    userScrolledUpRef.current = up;
    setShowScrollBottom(up);
  }

  function scrollToBottom() {
    const el = scrollRef.current;
    if (!el) return;
    el.scrollTop = el.scrollHeight;
    userScrolledUpRef.current = false;
    setShowScrollBottom(false);
  }

  function selectConversation(convId: string | null) {
    setMainView("chat");
    setActiveConvId(convId);
    writeStoredConvId(convId);
    userScrolledUpRef.current = false;
    setShowScrollBottom(false);
    setMsgsError("");
    setDeletingId(null);
    if (convId && !(convId in messagesByConv)) {
      void loadMessages(convId);
    }
    requestAnimationFrame(() => inputRef.current?.focus());
  }

  function startNewConversation() {
    setNewTaskLink(null);
    selectConversation(null);
  }

  function openFollowupEditorFor(messageId: string, gap: string) {
    setFollowupEditor({ messageId, gapText: gapToFollowupText(gap) });
  }

  function showFollowupReceipt(messageId: string, text = "已建立跟进") {
    setFollowupReceiptByMsg((prev) => ({ ...prev, [messageId]: text }));
    const existing = followupReceiptTimersRef.current[messageId];
    if (existing) window.clearTimeout(existing);
    followupReceiptTimersRef.current[messageId] = window.setTimeout(() => {
      delete followupReceiptTimersRef.current[messageId];
      setFollowupReceiptByMsg((prev) => {
        const next = { ...prev };
        delete next[messageId];
        return next;
      });
    }, 3000);
  }

  function handleFollowupSaved(detail: FollowupDetail, messageId: string) {
    setFollowupEditor(null);
    showFollowupReceipt(messageId, "已建立跟进");
    void refreshFollowupNotice(messageId, detail.followup_id);
    void refreshFollowupUnread();
    notifyFollowupsChanged();
  }

  // “回到原对话”：定位到对应历史消息（必要时补取分页），保留当前线程草稿
  async function openConversationAtMessage(convId: string, messageId: string | null) {
    setMainView("chat");
    setActiveConvId(convId);
    writeStoredConvId(convId);
    setDeletingId(null);
    setMsgsError("");
    userScrolledUpRef.current = false;
    setShowScrollBottom(false);
    if (messageId) setHighlightMessageId(messageId);
    try {
      const collected: ConversationMessage[] = [];
      const seen = new Set<string>();
      let cursor: string | undefined;
      let found = false;
      for (let page = 0; page < 12; page += 1) {
        const res = await paApi.listMessages(convId, { cursor: cursor || undefined, limit: 30 });
        const items = Array.isArray(res?.items) ? res.items : [];
        for (const it of items) {
          if (!seen.has(it.message_id)) {
            seen.add(it.message_id);
            collected.push(it);
          }
          if (messageId && it.message_id === messageId) found = true;
        }
        setCursorByConv((prev) => ({ ...prev, [convId]: res?.next_cursor ?? null }));
        setHasMoreByConv((prev) => ({ ...prev, [convId]: !!res?.has_more }));
        if (found || !res?.has_more || !res?.next_cursor) break;
        cursor = res.next_cursor;
      }
      collected.sort((a, b) => a.seq - b.seq);
      if (collected.length > 0) {
        setMessagesByConv((prev) => ({ ...prev, [convId]: collected }));
      } else if (!(convId in messagesByConv)) {
        void loadMessages(convId);
      }
    } catch {
      if (!(convId in messagesByConv)) void loadMessages(convId);
    }
    if (highlightTimerRef.current !== null) window.clearTimeout(highlightTimerRef.current);
    highlightTimerRef.current = window.setTimeout(() => setHighlightMessageId(null), 3200);
    requestAnimationFrame(() => {
      window.setTimeout(() => {
        const container = scrollRef.current;
        if (!container) return;
        const target = messageId
          ? (container.querySelector(`[data-message-id="${messageId}"]`) as HTMLElement | null)
          : null;
        if (target) {
          target.scrollIntoView({ block: "center", behavior: "smooth" });
        } else {
          container.scrollTop = container.scrollHeight;
        }
      }, 80);
    });
  }

  async function handleRenameSubmit(convId: string) {
    const nextTitle = renameText.trim();
    if (!nextTitle) return;
    setConvActionBusy(convId);
    try {
      const updated = await paApi.updateConversation(convId, { title: nextTitle });
      setConversations((prev) =>
        prev.map((c) => (c.conversation_id === convId ? updated : c)),
      );
      setRenamingId(null);
      setRenameText("");
    } catch (err) {
      setConvError(err instanceof ApiError ? err.message : "重命名失败，请重试。");
    } finally {
      setConvActionBusy(null);
    }
  }

  async function handleTogglePin(conv: ConversationSummary) {
    setConvActionBusy(conv.conversation_id);
    try {
      const updated = await paApi.updateConversation(conv.conversation_id, {
        pinned: !conv.pinned,
      });
      setConversations((prev) => {
        const mapped = prev.map((c) =>
          c.conversation_id === conv.conversation_id ? updated : c,
        );
        return [...mapped].sort((a, b) => {
          if (a.pinned !== b.pinned) return a.pinned ? -1 : 1;
          const aTime = a.pinned ? a.pinned_at || a.updated_at : a.last_message_at || a.updated_at;
          const bTime = b.pinned ? b.pinned_at || b.updated_at : b.last_message_at || b.updated_at;
          return bTime.localeCompare(aTime);
        });
      });
    } catch (err) {
      setConvError(err instanceof ApiError ? err.message : "置顶操作失败，请重试。");
    } finally {
      setConvActionBusy(null);
    }
  }

  async function handleUnlinkTask(conv: ConversationSummary) {
    setConvActionBusy(conv.conversation_id);
    try {
      const updated = await paApi.updateConversation(conv.conversation_id, {
        task_id: null,
      });
      setConversations((prev) =>
        prev.map((c) => (c.conversation_id === conv.conversation_id ? updated : c)),
      );
    } catch (err) {
      setConvError(err instanceof ApiError ? err.message : "解除任务关联失败，请重试。");
    } finally {
      setConvActionBusy(null);
    }
  }

  async function beginDeleteConversation(convId: string) {
    setDeletingId(convId);
    setDeletePreview(null);
    setDeleteStandalone(false);
    try {
      const preview = await paApi.previewDeleteConversation(convId);
      if (preview && typeof preview.derived_auto_count === "number") {
        setDeletePreview(preview);
      }
    } catch {
      // 预览失败不影响确认删除
    }
  }

  async function handleConfirmDelete(convId: string) {
    setConvActionBusy(convId);
    const ctrl = streamCtrlsRef.current.get(convId);
    if (ctrl) {
      ctrl.abort();
      streamCtrlsRef.current.delete(convId);
    }
    try {
      await paApi.deleteConversation(convId, deleteStandalone);
      setConversations((prev) => {
        const remaining = prev.filter((c) => c.conversation_id !== convId);
        if (activeConvIdRef.current === convId) {
          const nextId = remaining[0]?.conversation_id ?? null;
          setActiveConvId(nextId);
          writeStoredConvId(nextId);
          if (nextId && !(nextId in messagesByConv)) {
            void loadMessages(nextId);
          }
        }
        return remaining;
      });
      setConvTotal((n) => Math.max(0, n - 1));
      setDeletingId(null);
      setDeletePreview(null);
      setDeleteStandalone(false);
      setStreamsByConv((prev) => {
        const copy = { ...prev };
        delete copy[convId];
        return copy;
      });
      setMessagesByConv((prev) => {
        const copy = { ...prev };
        delete copy[convId];
        return copy;
      });
      void refreshFollowupUnread();
    } catch (err) {
      setConvError(err instanceof ApiError ? err.message : "删除对话失败，请重试。");
    } finally {
      setConvActionBusy(null);
    }
  }

  function appendMessagesLocal(convId: string, newItems: ConversationMessage[]) {
    setMessagesByConv((prev) => {
      const existing = prev[convId] ?? [];
      const byId = new Map(existing.map((m) => [m.message_id, m]));
      for (const item of newItems) {
        byId.set(item.message_id, item);
      }
      const next = Array.from(byId.values()).sort((a, b) => a.seq - b.seq);
      return { ...prev, [convId]: next };
    });
  }

  async function submitTurn(
    textRaw: string,
    opts?: { taskId?: string | null; baseRevision?: number | null; replyToMessageId?: string | null },
  ) {
    const trimmed = textRaw.trim();
    if (!trimmed || !ready || creatingTurnRef.current) return;

    let targetConvId = activeConvId;
    const draftKeyBeforeCreate = convKey;
    const requestId = newRequestId();
    let optimisticUserAdded = false;
    const optimisticId = `local_user_${requestId}`;
    creatingTurnRef.current = true;

    // 清空当前发送框草稿（若随后创建失败会恢复）
    setDraftsByConv((prev) => ({ ...prev, [draftKeyBeforeCreate]: "" }));
    setTurnErrorByConv((prev) => ({ ...prev, [draftKeyBeforeCreate]: "" }));

    try {
      if (!targetConvId) {
        const created = await paApi.createConversation({
          task_id: opts?.taskId ?? newTaskLink?.task_id ?? null,
        });
        targetConvId = created.conversation_id;
        setConversations((prev) => [created, ...prev]);
        setConvTotal((n) => n + 1);
        setActiveConvId(targetConvId);
        writeStoredConvId(targetConvId);
        setNewTaskLink(null);
      }

      const convId = targetConvId;
      // 如果已有同会话活动流，阻止重复提交
      if (streamCtrlsRef.current.has(convId)) return;
      creatingTurnRef.current = false;

      const existingList = messagesByConv[convId] ?? [];
      const maxSeq = existingList.reduce((acc, m) => (m.seq > acc ? m.seq : acc), 0);
      const nowIso = new Date().toISOString();
      const optimisticUserMsg: ConversationMessage = {
        message_id: optimisticId,
        conversation_id: convId,
        seq: maxSeq + 0.5,
        role: "user",
        request_id: requestId,
        reply_to_message_id: opts?.replyToMessageId ?? null,
        status: "completed",
        mode: "local",
        scope: { source_id: null, source_label: "全部知识库" },
        content: trimmed,
        blocks: [],
        gaps: [],
        clarification: null,
        citations: [],
        invalidated_citations: [],
        stats: { model_calls: 0, retrieval_calls: 0, elapsed_ms: 0 },
        created_at: nowIso,
        updated_at: nowIso,
      };
      appendMessagesLocal(convId, [optimisticUserMsg]);
      optimisticUserAdded = true;

      const ctrl = new AbortController();
      streamCtrlsRef.current.set(convId, ctrl);
      setStreamsByConv((prev) => ({
        ...prev,
        [convId]: {
          requestId,
          userText: trimmed,
          stage: "queued",
          citations: [],
          blocks: [],
          cancelRequested: false,
        },
      }));

      let finalAssistantMsg: ConversationMessage | null = null;
      let resolvedUserMsgId: string | null = null;

      await paApi.streamTurn(
        convId,
        {
          request_id: requestId,
          text: trimmed,
          task_id: opts?.taskId ?? undefined,
          base_revision: opts?.baseRevision ?? undefined,
          reply_to_message_id: opts?.replyToMessageId ?? undefined,
        },
        (evt: TurnSseEvent) => {
          // 仅更新对应的 convId；若用户已切去别的对话，仍按 convId 更新后台态，绝不串进当前视图
          if (evt.conversation_id && evt.conversation_id !== convId) return;
          if (evt.event === "started") {
            if (evt.user_message_id) {
              resolvedUserMsgId = evt.user_message_id;
              setMessagesByConv((prev) => {
                const list = prev[convId] ?? [];
                return {
                  ...prev,
                  [convId]: list.map((m) =>
                    m.message_id === optimisticId ? { ...m, message_id: evt.user_message_id! } : m,
                  ),
                };
              });
            }
          } else if (evt.event === "progress") {
            setStreamsByConv((prev) => {
              const cur = prev[convId];
              if (!cur || cur.requestId !== requestId) return prev;
              return { ...prev, [convId]: { ...cur, stage: evt.stage || cur.stage } };
            });
          } else if (evt.event === "evidence") {
            setStreamsByConv((prev) => {
              const cur = prev[convId];
              if (!cur || cur.requestId !== requestId) return prev;
              return {
                ...prev,
                [convId]: {
                  ...cur,
                  citations: Array.isArray(evt.citations) ? evt.citations : [],
                },
              };
            });
          } else if (evt.event === "block" && evt.block) {
            setStreamsByConv((prev) => {
              const cur = prev[convId];
              if (!cur || cur.requestId !== requestId) return prev;
              const idx = typeof evt.index === "number" ? evt.index : cur.blocks.length;
              const nextBlocks = cur.blocks.filter(Boolean);
              if (idx >= 0 && idx < nextBlocks.length) {
                nextBlocks[idx] = evt.block!;
              } else {
                nextBlocks.push(evt.block!);
              }
              return { ...prev, [convId]: { ...cur, blocks: nextBlocks } };
            });
          } else if (
            (evt.event === "done" || evt.event === "cancelled") &&
            evt.message &&
            typeof evt.message === "object"
          ) {
            finalAssistantMsg = evt.message;
          } else if (evt.event === "error") {
            const errMsg = typeof evt.message === "string" ? evt.message : "生成未能完成。";
            setTurnErrorByConv((prev) => ({ ...prev, [convId]: errMsg }));
          }
        },
        ctrl.signal,
      );

      if (finalAssistantMsg) {
        const delivered = finalAssistantMsg as ConversationMessage;
        setMessagesByConv((prev) => {
          const existing = prev[convId] ?? [];
          const normalized = existing.map((m) => {
            if (resolvedUserMsgId && m.message_id === resolvedUserMsgId) {
              return { ...m, seq: Math.min(m.seq, delivered.seq - 0.5) };
            }
            if (m.message_id === optimisticId) {
              return { ...m, seq: Math.min(m.seq, delivered.seq - 0.5) };
            }
            return m;
          });
          const byId = new Map(normalized.map((m) => [m.message_id, m]));
          byId.set(delivered.message_id, delivered);
          const next = Array.from(byId.values()).sort((a, b) => a.seq - b.seq);
          return { ...prev, [convId]: next };
        });
        setConversations((prev) =>
          prev.map((c) => {
            if (c.conversation_id !== convId) return c;
            const userDelta = resolvedUserMsgId ? 1 : 0;
            const nextTaskId = opts?.taskId ?? c.linked_task_id;
            return {
              ...c,
              message_count: Math.max(c.message_count + 1 + userDelta, 2),
              last_message_at: delivered.created_at,
              updated_at: delivered.updated_at,
              linked_task_id: nextTaskId,
            };
          }),
        );
        // 若关联任务或标题有自动更新，静默同步侧栏元数据
        void paApi
          .listConversations({ q: convSearch || undefined, limit: 50, offset: 0 })
          .then((res) => {
            if (Array.isArray(res?.items)) {
              setConversations(res.items);
              setConvTotal(typeof res.total === "number" ? res.total : res.items.length);
            }
          })
          .catch(() => {});
      }
    } catch (err) {
      if (isAbortError(err)) {
        return;
      }
      if (!optimisticUserAdded) {
        setDraftsByConv((prev) => ({ ...prev, [draftKeyBeforeCreate]: trimmed }));
      }
      const errKey = targetConvId ?? draftKeyBeforeCreate;
      setTurnErrorByConv((prev) => ({
        ...prev,
        [errKey]: err instanceof ApiError ? err.message : "发送失败，请重试。",
      }));
    } finally {
      creatingTurnRef.current = false;
      if (targetConvId) {
        const storedCtrl = streamCtrlsRef.current.get(targetConvId);
        if (storedCtrl) {
          streamCtrlsRef.current.delete(targetConvId);
        }
        setStreamsByConv((prev) => {
          const cur = prev[targetConvId!];
          if (!cur || cur.requestId !== requestId) return prev;
          const copy = { ...prev };
          delete copy[targetConvId!];
          return copy;
        });
      }
    }
  }

  async function handleStopTurn(convId: string) {
    const cur = streamsByConv[convId];
    if (!cur) return;
    setStreamsByConv((prev) => {
      const s = prev[convId];
      if (!s) return prev;
      return { ...prev, [convId]: { ...s, cancelRequested: true } };
    });
    const ctrl = streamCtrlsRef.current.get(convId);
    ctrl?.abort();
    streamCtrlsRef.current.delete(convId);
    try {
      await paApi.cancelTurn(convId, cur.requestId);
    } catch {
      // 忽略重复取消错误
    }
    setStreamsByConv((prev) => {
      const copy = { ...prev };
      delete copy[convId];
      return copy;
    });
    // 重载已保存的部分/已停止消息状态
    void loadMessages(convId);
  }

  async function handleReviewCitation(
    convId: string,
    msg: ConversationMessage,
    cite: ConversationCitation,
  ) {
    const busyKey = `${msg.message_id}:${cite.n}`;
    setReviewBusyKey(busyKey);
    setCitationAlerts((prev) => {
      const next = { ...prev };
      delete next[msg.message_id];
      return next;
    });

    try {
      const verified = await paApi.reviewCitation(convId, msg.message_id, cite.n);
      if (verified.state !== "current" || !verified.path) {
        // 原件已变化或撤出：立即撤销本地相关推论并展示“来源已变化，重新查找”，同步清空模型缺口
        setMessagesByConv((prev) => {
          const list = prev[convId] ?? [];
          return {
            ...prev,
            [convId]: list.map((item) => {
              if (item.message_id !== msg.message_id) return item;
              const remainingCitations = item.citations.filter((c) => c.n !== cite.n);
              const nextBlocks = item.blocks.filter((blk) => {
                if (blk.citations.includes(cite.n) && (blk.kind === "inference" || blk.kind === "suggestion")) {
                  return false;
                }
                if (item.mode === "assisted" && (blk.kind === "inference" || blk.kind === "suggestion")) {
                  return false;
                }
                return true;
              });
              const alreadyInvalidated = item.invalidated_citations.some((ch) => ch.n === cite.n);
              const nextInvalidated = alreadyInvalidated
                ? item.invalidated_citations
                : [
                    ...item.invalidated_citations,
                    {
                      n: cite.n,
                      origin: cite.origin,
                      name: verified.current_name || cite.name,
                      state: verified.state,
                      reason: verified.reason,
                      notice: verified.notice || "来源已变化，重新查找",
                      ref: cite.ref,
                    },
                  ];
              return {
                ...item,
                status: "invalidated",
                citations: item.mode === "assisted"
                  ? remainingCitations.map((c) => ({ ...c, model_selected: false }))
                  : remainingCitations,
                blocks: nextBlocks,
                gaps: item.mode === "assisted" ? [] : item.gaps,
                invalidated_citations: nextInvalidated,
              };
            }),
          };
        });
        setCitationAlerts((prev) => ({
          ...prev,
          [msg.message_id]: `《${cite.name}》来源已变化，已停止打开旧摘录，请重新查找。`,
        }));
        return;
      }

      onOpenPreview({
        locationId: verified.ref.location_id,
        name: verified.current_name || verified.name || cite.name,
        ext: verified.ext || cite.ext || "md",
        path: verified.path,
        focus: {
          page: verified.page ?? cite.page,
          sheet: verified.sheet ?? cite.sheet,
          snippet: verified.snippet || cite.excerpt,
          match: "",
          asset_id: verified.ref.asset_id,
          version_id: verified.ref.version_id,
          start: verified.ref.start,
          end: verified.ref.end,
          quote: verified.snippet || cite.excerpt,
        },
      });
    } catch (err) {
      setMessagesByConv((prev) => {
        const list = prev[convId] ?? [];
        return {
          ...prev,
          [convId]: list.map((item) => {
            if (item.message_id !== msg.message_id) return item;
            return {
              ...item,
              status: "invalidated",
              blocks: item.blocks.filter((blk) => blk.kind !== "suggestion" && blk.kind !== "inference"),
              gaps: item.mode === "assisted" ? [] : item.gaps,
            };
          }),
        };
      });
      setCitationAlerts((prev) => ({
        ...prev,
        [msg.message_id]:
          err instanceof ApiError
            ? `核验失败：${err.message}`
            : "打开前核验失败，来源已变化或不可用，请重新查找。",
      }));
    } finally {
      setReviewBusyKey(null);
    }
  }

  async function handleQuickRemember(convId: string, msg: ConversationMessage) {
    const rawText = (msg.content || msg.blocks.map((b) => b.content).join("；")).trim();
    if (!rawText) return;
    const title = rawText.slice(0, 24) + (rawText.length > 24 ? "…" : "");
    try {
      const created = await paApi.createMemory({
        category: msg.role === "user" ? "preference" : "source_note",
        title,
        content: rawText.slice(0, 400),
        why_remembered: "用户在对话中点击「记住这条」",
        scope_type: activeConv?.linked_task_id ? "task" : "global",
        scope_task_id: activeConv?.linked_task_id ?? null,
        sources: [
          {
            source_kind: "conversation_message",
            conversation_id: convId,
            message_id: msg.message_id,
            excerpt: rawText.slice(0, 200),
          },
        ],
      });
      setSavedMemNoticeByMsg((prev) => ({
        ...prev,
        [msg.message_id]: { id: created.memory_id, text: "已保存到我的记忆" },
      }));
    } catch (err) {
      setConvError(err instanceof ApiError ? err.message : "记住该条内容失败。");
    }
  }

  async function handleQuickSaveSkill(convId: string, msg: ConversationMessage) {
    try {
      const saved = await paApi.saveAsSkill(convId, msg.message_id, {});
      setSavedSkillNoticeByMsg((prev) => ({
        ...prev,
        [msg.message_id]: `已存为 Skill：${saved.name}`,
      }));
    } catch (err) {
      setConvError(err instanceof ApiError ? err.message : "存为 Skill 失败。");
    }
  }

  function findOriginalPrompt(messages: ConversationMessage[], assistantMsg: ConversationMessage): string {
    if (assistantMsg.reply_to_message_id) {
      const target = messages.find((m) => m.message_id === assistantMsg.reply_to_message_id);
      if (target) return target.content;
    }
    const idx = messages.findIndex((m) => m.message_id === assistantMsg.message_id);
    for (let i = idx - 1; i >= 0; i -= 1) {
      if (messages[i].role === "user") return messages[i].content;
    }
    return "";
  }

  function handleFormSubmit(e: FormEvent) {
    e.preventDefault();
    if (!ready || currentStream) return;
    if (!currentDraft.trim()) return;
    void submitTurn(currentDraft);
  }

  const effectiveTaskLink = activeConv?.linked_task ?? newTaskLink;

  return (
    <section
      className="pa-chat-shell"
      aria-label="Personal Agent 对话"
      hidden={hidden}
      data-sidebar-collapsed={sidebarCollapsed ? "true" : "false"}
    >
      {!sidebarCollapsed && (
        <aside className="pa-chat-sidebar" aria-label="对话列表">
          <div className="pa-chat-sidebar-top">
            <button
              type="button"
              className="primary small pa-chat-new-btn"
              disabled={!ready}
              onClick={startNewConversation}
            >
              <Icon name="plus" size={14} />新建对话
            </button>
            <button
              type="button"
              className="ghost small"
              aria-label="收起侧栏"
              title="收起会话栏"
              onClick={() => setSidebarCollapsed(true)}
            >
              收起
            </button>
          </div>

          <button
            type="button"
            className={`pa-followups-entry ${mainView === "followups" ? "is-active" : ""}`}
            aria-label="跟进"
            aria-current={mainView === "followups" ? "page" : undefined}
            onClick={() => {
              setMainView("followups");
              void refreshFollowupUnread();
            }}
          >
            <span className="pa-followups-entry-label">跟进</span>
            {followupCounts.new > 0 ? (
              <span className="pa-badge pa-badge-new" title={followupCounts.unread > 0 ? `${followupCounts.unread} 条来源未读` : undefined}>
                {followupCounts.new} 条有更新的跟进
              </span>
            ) : (
              <small className="pa-muted">资料入库时自动留意</small>
            )}
          </button>

          <div className="pa-chat-search-box">
            <input
              type="search"
              aria-label="搜索对话"
              placeholder="搜索对话…"
              value={convSearch}
              onChange={(e) => {
                const nextQ = e.target.value;
                setConvSearch(nextQ);
                void loadConversations(nextQ, false);
              }}
            />
          </div>

          {convError && (
            <div className="pa-chat-sidebar-err">
              <span>{convError}</span>
              <button type="button" className="ghost small" onClick={() => void loadConversations(convSearch, false)}>
                重试
              </button>
            </div>
          )}

          <ul className="pa-conv-list">
            {conversations.map((conv) => {
              const isSelected = conv.conversation_id === activeConvId;
              const isRenaming = renamingId === conv.conversation_id;
              const isDeleting = deletingId === conv.conversation_id;
              const isBusy = convActionBusy === conv.conversation_id;
              return (
                <li
                  key={conv.conversation_id}
                  className={`pa-conv-item ${isSelected ? "is-active" : ""}`}
                >
                  {isRenaming ? (
                    <div className="pa-conv-rename-row">
                      <input
                        type="text"
                        aria-label="重命名对话标题"
                        value={renameText}
                        maxLength={120}
                        onChange={(e) => setRenameText(e.target.value)}
                        onKeyDown={(e) => {
                          if (e.key === "Enter") {
                            e.preventDefault();
                            void handleRenameSubmit(conv.conversation_id);
                          } else if (e.key === "Escape") {
                            setRenamingId(null);
                            setRenameText("");
                          }
                        }}
                      />
                      <div className="pa-row-inline">
                        <button
                          type="button"
                          className="primary small"
                          disabled={isBusy || !renameText.trim()}
                          onClick={() => void handleRenameSubmit(conv.conversation_id)}
                        >
                          保存
                        </button>
                        <button
                          type="button"
                          className="ghost small"
                          onClick={() => {
                            setRenamingId(null);
                            setRenameText("");
                          }}
                        >
                          取消
                        </button>
                      </div>
                    </div>
                  ) : (
                    <>
                      <button
                        type="button"
                        className="pa-conv-select"
                        aria-label={`打开对话 ${conv.title}`}
                        aria-current={isSelected ? "true" : undefined}
                        onClick={() => selectConversation(conv.conversation_id)}
                      >
                        <div className="pa-conv-title-row">
                          {conv.pinned && <span className="pa-badge pa-badge-ok">置顶</span>}
                          <span className="pa-conv-title">{conv.title}</span>
                        </div>
                        <small className="pa-conv-meta">
                          {conv.linked_task ? `${conv.linked_task.goal} · ` : ""}
                          {conv.message_count} 条 · {formatShortTime(conv.last_message_at || conv.updated_at)}
                        </small>
                      </button>

                      <div className="pa-conv-actions">
                        <button
                          type="button"
                          className="ghost small"
                          disabled={isBusy}
                          aria-label={`${conv.pinned ? "取消置顶" : "置顶"} ${conv.title}`}
                          onClick={() => void handleTogglePin(conv)}
                        >
                          {conv.pinned ? "取消置顶" : "置顶"}
                        </button>
                        <button
                          type="button"
                          className="ghost small"
                          disabled={isBusy}
                          aria-label={`重命名 ${conv.title}`}
                          onClick={() => {
                            setRenamingId(conv.conversation_id);
                            setRenameText(conv.title);
                            setDeletingId(null);
                          }}
                        >
                          重命名
                        </button>
                        {isDeleting ? (
                          <div className="pa-conv-del-box">
                            {deletePreview &&
                              (deletePreview.derived_auto_count > 0 || deletePreview.standalone_user_count > 0) && (
                                <small className="pa-conv-del-meta">
                                  关联记忆：{deletePreview.derived_auto_count} 条自动记录将停用，
                                  {deletePreview.standalone_user_count} 条独立记录默认保留
                                </small>
                              )}
                            {deletePreview?.followups && deletePreview.followups.total > 0 && (
                              <small className="pa-conv-del-meta">
                                关联跟进：{deletePreview.followups.total} 项
                                {deletePreview.followups.active > 0
                                  ? `（${deletePreview.followups.active} 项进行中）`
                                  : ""}
                                将随对话删除
                              </small>
                            )}
                            {deletePreview && deletePreview.standalone_user_count > 0 && (
                              <label className="pa-inline-check">
                                <input
                                  type="checkbox"
                                  checked={deleteStandalone}
                                  onChange={(e) => setDeleteStandalone(e.target.checked)}
                                />
                                同时移入回收站（独立记忆）
                              </label>
                            )}
                            <span className="pa-conv-del-confirm">
                              <button
                                type="button"
                                className="danger small"
                                disabled={isBusy}
                                onClick={() => void handleConfirmDelete(conv.conversation_id)}
                              >
                                确认删除
                              </button>
                              <button
                                type="button"
                                className="ghost small"
                                onClick={() => {
                                  setDeletingId(null);
                                  setDeletePreview(null);
                                }}
                              >
                                取消
                              </button>
                            </span>
                          </div>
                        ) : (
                          <button
                            type="button"
                            className="ghost small"
                            disabled={isBusy}
                            aria-label={`删除 ${conv.title}`}
                            onClick={() => void beginDeleteConversation(conv.conversation_id)}
                          >
                            删除
                          </button>
                        )}
                      </div>
                    </>
                  )}
                </li>
              );
            })}
            {!convLoading && conversations.length === 0 && (
              <li className="pa-conv-empty">
                {convSearch ? "没有匹配的对话" : `还没有历史对话${convTotal > 0 ? "" : "，直接在右侧开始提问"}`}
              </li>
            )}
          </ul>
        </aside>
      )}

      {mainView === "followups" ? (
        <FollowupsPanel
          active={active && !hidden && ready}
          ready={ready}
          onOpenPreview={onOpenPreview}
          onReturnToConversation={(convId, msgId) => void openConversationAtMessage(convId, msgId)}
          onChanged={() => void refreshFollowupUnread()}
          onCounts={applyFollowupCounts}
        />
      ) : (
      <div className="pa-chat-main">
        <div className="pa-chat-topbar">
          {sidebarCollapsed && (
            <button
              type="button"
              className="ghost small"
              onClick={() => setSidebarCollapsed(false)}
            >
              展开会话栏
            </button>
          )}
          <div className="pa-chat-topbar-title">
            <strong>{activeConv ? activeConv.title : "新对话"}</strong>
            {activeConv?.pinned && <span className="pa-badge pa-badge-ok">置顶</span>}
          </div>

          {effectiveTaskLink && (
            <div className="pa-chat-task-pill">
              <span>
                关联任务：{effectiveTaskLink.goal}（{effectiveTaskLink.source_label} · 第{" "}
                {effectiveTaskLink.revision} 版）
              </span>
              <button
                type="button"
                className="ghost small"
                onClick={() => onOpenTask(effectiveTaskLink.task_id)}
              >
                打开手动区
              </button>
              <button
                type="button"
                className="ghost small"
                onClick={() => {
                  if (activeConv) void handleUnlinkTask(activeConv);
                  else setNewTaskLink(null);
                }}
              >
                解除关联
              </button>
            </div>
          )}
        </div>

        <div className="pa-chat-messages-wrap">
          <div
            ref={scrollRef}
            className="pa-chat-messages"
            role="log"
            aria-label="对话消息记录"
            onScroll={handleMessagesScroll}
          >
            {hasMoreMsgs && activeConvId && (
              <div className="pa-chat-load-more">
                <button
                  type="button"
                  className="ghost small"
                  disabled={msgsLoading}
                  onClick={() => void loadMessages(activeConvId, nextCursor, true)}
                >
                  {msgsLoading ? "正在加载…" : "加载更早消息"}
                </button>
              </div>
            )}

            {msgsError && (
              <div className="pa-error" role="alert">
                <span>{msgsError}</span>
                {activeConvId && (
                  <button
                    type="button"
                    className="ghost small"
                    onClick={() => void loadMessages(activeConvId)}
                  >
                    重试
                  </button>
                )}
              </div>
            )}

            {currentMessages.length === 0 && !currentStream && !msgsLoading && (
              <div className="pa-chat-welcome">
                <span className="pa-welcome-icon"><Icon name="personal-agent" size={38} /></span>
                <h2>想查什么，或接着哪项任务做？</h2>
                <p>
                  默认跨全部知识库只读检索（当前 {libraries.length} 个库）；关联旧任务后仍可在外库查找，所有引用均需核验原件后方可打开。
                </p>
                {!hidden && !pickerOpen && recentTasks.length > 0 && !activeConvId && (
                  <div className="pa-resume-recent">
                    <small className="pa-muted">可选关联任务后直接提问（也可直接输入）：</small>
                    {recentTasks.slice(0, 3).map((t) => (
                      <div key={t.task_id} className="pa-resume-chip-group">
                        <button
                          type="button"
                          className="ghost pa-resume-chip"
                          onClick={() => setNewTaskLink(t)}
                        >
                          <span>{t.goal}</span>
                          <small>{t.source_label} · 第 {t.revision} 次</small>
                        </button>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            )}

            {currentMessages.map((msg) => {
              if (msg.role === "user") {
                return (
                  <div
                    key={msg.message_id}
                    data-message-id={msg.message_id}
                    className={`pa-question ${highlightMessageId === msg.message_id ? "is-highlighted" : ""}`}
                  >
                    {msg.content}
                  </div>
                );
              }

              const msgAlert = citationAlerts[msg.message_id];
              const hasInvalidation =
                msg.status === "invalidated" || msg.invalidated_citations.length > 0 || !!msgAlert;
              const promptToRetry = findOriginalPrompt(currentMessages, msg);

              return (
                <Fragment key={msg.message_id}>
                <article
                  data-message-id={msg.message_id}
                  className={`pa-chat-assistant-card ${hasInvalidation ? "is-invalidated" : ""} ${highlightMessageId === msg.message_id ? "is-highlighted" : ""}`}
                  aria-label="助手整理结果"
                >
                  {msg.trace_summary && (
                    <TurnTraceCard
                      summary={msg.trace_summary}
                      onLoadDetail={
                        activeConvId
                          ? () => paApi.getMessageTrace(activeConvId, msg.message_id)
                          : undefined
                      }
                    />
                  )}
                  <div className="pa-chat-card-meta">
                    <span className="pa-badge">范围：{msg.scope?.source_label || "全部知识库"}</span>
                    {msg.mode === "assisted" && <span className="pa-badge">模型辅助</span>}
                    {msg.status === "cancelled" && <span className="pa-badge pa-badge-warn">已停止</span>}
                    {msg.status === "invalidated" && (
                      <span className="pa-badge pa-badge-bad">来源已变化</span>
                    )}
                    {msg.status === "error" && <span className="pa-badge pa-badge-bad">未能完成</span>}
                    {activeConvId && msg.status === "completed" && (
                      <button
                        type="button"
                        className="ghost small pa-remember-btn"
                        onClick={() => void handleQuickRemember(activeConvId, msg)}
                      >
                        记住这条
                      </button>
                    )}
                    {activeConvId && msg.status === "completed" && (
                      <button
                        type="button"
                        className="ghost small"
                        onClick={() => void handleQuickSaveSkill(activeConvId, msg)}
                      >
                        {savedSkillNoticeByMsg[msg.message_id] || "存为 Skill"}
                      </button>
                    )}
                    {activeConvId && msg.status === "completed" && (
                      <button
                        type="button"
                        className="ghost small"
                        onClick={() => setArtifactMessageId(msg.message_id)}
                      >
                        导出成品
                      </button>
                    )}
                    {savedMemNoticeByMsg[msg.message_id] && (
                      <button
                        type="button"
                        className="ghost small"
                        onClick={() => onOpenMemory?.(savedMemNoticeByMsg[msg.message_id].id)}
                      >
                        {savedMemNoticeByMsg[msg.message_id].text}（查看）
                      </button>
                    )}
                  </div>

                  {msg.memories && msg.memories.length > 0 && (
                    <div className="pa-chat-memories" aria-label="调用的个人记忆">
                      {msg.memories.map((mem) => (
                        <div key={`${mem.id}-${mem.memory_id}`} className="pa-mem-pill-card">
                          <div className="pa-row">
                            <div className="pa-ref-title">
                              <span className="pa-badge pa-badge-mem">{mem.id}</span>
                              <span className="pa-badge">{mem.category_label}</span>
                              {mem.used && <span className="pa-badge">已采用</span>}
                              <strong>{mem.title}</strong>
                              <small className="pa-muted">{mem.scope_label}</small>
                            </div>
                            <button
                              type="button"
                              className="ghost small"
                              onClick={() => onOpenMemory?.(mem.memory_id)}
                            >
                              查看记忆 {mem.id}
                            </button>
                          </div>
                          <p className="pa-mem-pill-text">{mem.content}</p>
                          {mem.source_warning && (
                            <p className="pa-ref-reason">{mem.source_warning}</p>
                          )}
                        </div>
                      ))}
                    </div>
                  )}

                  {msg.blocks.length > 0 ? (
                    <div className="pa-chat-blocks">
                      {msg.blocks.map((blk, idx) => (
                        <section key={idx} className={`pa-chat-block pa-chat-block-${blk.kind}`}>
                          <strong className="pa-chat-block-label">{blk.label}</strong>
                          <BlockContentWithCitations
                            text={blk.content}
                            onJump={(n) => {
                              const cite = msg.citations.find((c) => c.n === n);
                              if (cite && activeConvId) void handleReviewCitation(activeConvId, msg, cite);
                            }}
                          />
                        </section>
                      ))}
                    </div>
                  ) : (
                    msg.content && (
                      <BlockContentWithCitations
                        text={msg.content}
                        onJump={(n) => {
                          const cite = msg.citations.find((c) => c.n === n);
                          if (cite && activeConvId) void handleReviewCitation(activeConvId, msg, cite);
                        }}
                      />
                    )
                  )}

                  {msg.clarification && (
                    <div className="pa-chat-clarify">
                      <p>{msg.clarification.message}</p>
                      <div className="pa-chat-clarify-options">
                        {msg.clarification.candidates.map((cand, i) => (
                          <button
                            key={cand.task_id || cand.source_id || i}
                            type="button"
                            className="ghost small"
                            disabled={!!currentStream}
                            onClick={() => {
                              const orig = msg.clarification?.original_message || promptToRetry;
                              if (msg.clarification?.kind === "choose_task" && cand.task_id) {
                                void submitTurn(orig, {
                                  taskId: cand.task_id,
                                  baseRevision: cand.revision ?? null,
                                  replyToMessageId: msg.message_id,
                                });
                              } else if (cand.label) {
                                void submitTurn(`只在${cand.label}中：${orig}`, {
                                  replyToMessageId: msg.message_id,
                                });
                              }
                            }}
                          >
                            {cand.goal
                              ? `${cand.goal}（${cand.source_label ?? ""} · 第 ${cand.revision ?? 1} 版）`
                              : cand.label}
                          </button>
                        ))}
                      </div>
                    </div>
                  )}

                  {msg.citations.length > 0 && (
                    <div className="pa-chat-citations" aria-label="原文依据">
                      {msg.citations.map((cite) => {
                        const busyKey = `${msg.message_id}:${cite.n}`;
                        const busy = reviewBusyKey === busyKey;
                        const alsoLabels = cite.also_in?.map((x) => x.source_label).filter(Boolean) ?? [];
                        return (
                          <div key={`${cite.n}-${cite.name}`} className="pa-ref-card">
                            <div className="pa-row">
                              <div className="pa-ref-title">
                                <span className="pa-badge">[{cite.n}]</span>
                                <span className="pa-badge">{cite.source_label || "知识库"}</span>
                                <strong>{cite.name}</strong>
                                <span className="pa-muted">{locationLabel(cite.page, cite.sheet)}</span>
                                {alsoLabels.length > 0 && (
                                  <small className="pa-muted">（同内容亦见于：{alsoLabels.join("、")}）</small>
                                )}
                              </div>
                              <button
                                type="button"
                                className="ghost small"
                                disabled={busy || !ready}
                                onClick={() => {
                                  if (activeConvId) void handleReviewCitation(activeConvId, msg, cite);
                                }}
                              >
                                {busy ? "核验中…" : "查看原文"}
                              </button>
                            </div>
                            {cite.state !== "current" ? (
                              <p className="pa-ref-reason">{cite.notice || "来源已变化，重新查找"}</p>
                            ) : (
                              cite.excerpt && <p className="pa-snippet">{cite.excerpt}</p>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  )}

                  {hasInvalidation && (
                    <div className="pa-chat-invalidation" role="alert">
                      <div className="pa-row">
                        <strong>来源已变化，重新查找</strong>
                        {promptToRetry && (
                          <button
                            type="button"
                            className="primary small"
                            disabled={!!currentStream}
                            onClick={() => void submitTurn(promptToRetry)}
                          >
                            重新查找
                          </button>
                        )}
                      </div>
                      {msgAlert && <p className="pa-ref-reason">{msgAlert}</p>}
                      {msg.invalidated_citations.map((ch, idx) => (
                        <p key={idx} className="pa-ref-reason">
                          《{ch.name}》：{ch.notice || "来源已变化，重新查找"}
                        </p>
                      ))}
                    </div>
                  )}

                  {msg.maintenance_actions && msg.maintenance_actions.length > 0 && (
                    <div className="pa-chat-maint-notice" role="status" aria-label="自动记忆变更提示">
                      <span>
                        {(() => {
                          const activeActs = msg.maintenance_actions!.filter((a) => !a.undone);
                          const createdN = activeActs.filter((a) => a.action_type === "created").length;
                          const updatedN = activeActs.filter((a) => a.action_type === "updated").length;
                          const conflictN = activeActs.filter((a) => a.action_type === "conflict" && !a.resolved).length;
                          const parts: string[] = [];
                          if (createdN) parts.push(`已记住 ${createdN} 条`);
                          if (updatedN) parts.push(`更新 ${updatedN} 条`);
                          if (conflictN) parts.push(`有 ${conflictN} 条冲突`);
                          if (!parts.length) return "自动维护已处理（可前往我的记忆查看或撤销）";
                          return parts.join(" / ");
                        })()}
                      </span>
                      <div className="pa-row-inline">
                        {msg.maintenance_actions.find((a) => a.memory_id && !a.undone) && (
                          <button
                            type="button"
                            className="ghost small"
                            onClick={() => {
                              const first = msg.maintenance_actions!.find((a) => a.memory_id && !a.undone);
                              if (first?.memory_id) onOpenMemory?.(first.memory_id);
                            }}
                          >
                            查看变更
                          </button>
                        )}
                        {msg.maintenance_actions
                          .filter((a) => !a.undone && (a.action_type === "created" || a.action_type === "updated"))
                          .slice(0, 1)
                          .map((act) => (
                            <button
                              key={act.action_id}
                              type="button"
                              className="ghost small"
                              onClick={() => {
                                void paApi.undoMaintenanceAction(act.action_id).then((undoneAct) => {
                                  if (!activeConvId) return;
                                  setMessagesByConv((prev) => ({
                                    ...prev,
                                    [activeConvId]: (prev[activeConvId] ?? []).map((item) =>
                                      item.message_id === msg.message_id
                                        ? {
                                            ...item,
                                            maintenance_actions: (item.maintenance_actions ?? []).map((x) =>
                                              x.action_id === act.action_id ? undoneAct : x,
                                            ),
                                          }
                                        : item,
                                    ),
                                  }));
                                });
                              }}
                            >
                              撤销自动记住
                            </button>
                          ))}
                      </div>
                    </div>
                  )}

                  {msg.gaps.length > 0 && (
                    <details className="pa-gaps-toggle">
                      <summary>
                        缺口与待核对提示（{msg.gaps.length}）
                        {msg.gaps.some((g) => isConcreteGap(msg, g)) && activeConvId ? " · 可帮我留意" : ""}
                      </summary>
                      <div className="pa-gaps">
                        {msg.gaps.map((g, i) => (
                          <div key={i} className="pa-gap-row">
                            <p>• {g}</p>
                            {isConcreteGap(msg, g) && activeConvId && (
                              <button
                                type="button"
                                className="ghost small pa-gap-followup-btn"
                                onClick={() => openFollowupEditorFor(msg.message_id, g)}
                              >
                                帮我留意
                              </button>
                            )}
                          </div>
                        ))}
                      </div>
                    </details>
                  )}

                  {msg.usage_summary && msg.usage_summary.calls > 0 && (
                    <details className="pa-usage-details small-text">
                      <summary>{formatUsageLine(msg.usage_summary)}</summary>
                      <div className="pa-usage-rows">
                        {msg.usage_summary.by_model.map((item, idx) => (
                          <div key={`${item.model}-${item.tier}-${idx}`} className="pa-row">
                            <span>
                              {item.tier === "fast" ? "快速" : "主模型"} · {item.model || "未知模型"}
                            </span>
                            <span>
                              {item.calls} 次 · {(item.input_tokens + item.output_tokens).toLocaleString()} tokens
                              {item.estimated_cost > 0 ? ` · ≈¥${item.estimated_cost.toFixed(4)}` : ""}
                            </span>
                          </div>
                        ))}
                      </div>
                    </details>
                  )}
                </article>
                {followupEditor?.messageId === msg.message_id && activeConvId && (
                  <FollowupEditor
                    compact
                    initialText={followupEditor.gapText}
                    conversationId={activeConvId}
                    messageId={msg.message_id}
                    questionText={promptToRetry}
                    onCancel={() => setFollowupEditor(null)}
                    onSaved={(detail) => handleFollowupSaved(detail, msg.message_id)}
                  />
                )}
                {(followupReceiptByMsg[msg.message_id] || followupNoticeByMsg[msg.message_id]) && (
                  <div className="pa-followup-inline-notice" role="status">
                    {followupReceiptByMsg[msg.message_id] && (
                      <span className="pa-followup-receipt">{followupReceiptByMsg[msg.message_id]}</span>
                    )}
                    {followupNoticeByMsg[msg.message_id] && (
                      <span className="pa-followup-inline-text">{followupNoticeByMsg[msg.message_id].text}</span>
                    )}
                    {followupNoticeByMsg[msg.message_id] && (
                      <button type="button" className="ghost small" onClick={() => setMainView("followups")}>
                        查看跟进
                      </button>
                    )}
                  </div>
                )}
                </Fragment>
              );
            })}

            {currentStream && (
              <article className="pa-chat-assistant-card is-streaming" aria-label="正在生成回复">
                <div className="pa-chat-card-meta">
                  <span className="pa-badge">{currentStream.cancelRequested ? "正在停止…" : stageLabel(currentStream.stage)}</span>
                </div>
                {currentStream.blocks.length > 0 && (
                  <div className="pa-chat-blocks">
                    {currentStream.blocks.filter(Boolean).map((blk, idx) => (
                      <section key={idx} className={`pa-chat-block pa-chat-block-${blk.kind}`}>
                        <strong className="pa-chat-block-label">{blk.label}</strong>
                        <p className="pa-chat-block-text">{blk.content}</p>
                      </section>
                    ))}
                  </div>
                )}
                {currentStream.citations.length > 0 && (
                  <div className="pa-chat-citations" aria-label="已核对依据">
                    {currentStream.citations.map((cite) => (
                      <div key={cite.n} className="pa-ref-card">
                        <div className="pa-ref-title">
                          <span className="pa-badge">[{cite.n}]</span>
                          <span className="pa-badge">{cite.source_label}</span>
                          <strong>{cite.name}</strong>
                          <span className="pa-muted">{locationLabel(cite.page, cite.sheet)}</span>
                        </div>
                        {cite.excerpt && <p className="pa-snippet">{cite.excerpt}</p>}
                      </div>
                    ))}
                  </div>
                )}
              </article>
            )}

            {currentTurnError && (
              <div className="pa-error" role="alert">
                {currentTurnError}
              </div>
            )}
          </div>

          {showScrollBottom && (
            <button
              type="button"
              className="ghost small pa-scroll-bottom-btn"
              onClick={scrollToBottom}
            >
              回到底部
            </button>
          )}
        </div>

        <form className="pa-chat-composer" onSubmit={handleFormSubmit} aria-label="对话发送栏">
          {currentDraft.trimStart().startsWith("/") && availableSkills.length > 0 && (
            <div className="pa-skill-quick" role="listbox" aria-label="可用技能快捷列表">
              {availableSkills
                .filter((sk) => {
                  const q = currentDraft.trim().slice(1).toLowerCase();
                  return !q || sk.slug.toLowerCase().includes(q) || sk.name.toLowerCase().includes(q);
                })
                .slice(0, 5)
                .map((sk) => (
                  <button
                    key={sk.skill_id}
                    type="button"
                    className="ghost small"
                    onClick={() => setDraftsByConv((prev) => ({
                      ...prev,
                      [convKey]: `/${sk.slug} `,
                    }))}
                  >
                    /{sk.slug} · {sk.name}
                  </button>
                ))}
            </div>
          )}
          <textarea
            ref={inputRef}
            className="pa-resume-input"
            aria-label="对话输入框"
            rows={1}
            maxLength={4000}
            value={currentDraft}
            placeholder="输入问题，按 Enter 发送，Shift + Enter 换行…"
            onChange={(e) =>
              setDraftsByConv((prev) => ({ ...prev, [convKey]: e.target.value }))
            }
            onKeyDown={(e) => {
              if (e.key !== "Enter" || e.shiftKey || e.nativeEvent.isComposing || e.keyCode === 229) {
                return;
              }
              e.preventDefault();
              if (!e.repeat && !currentStream && ready && currentDraft.trim()) {
                void submitTurn(currentDraft);
              }
            }}
          />
          <div className="pa-composer-tools">
            <small className="pa-key-hint">Enter 发送 · Shift + Enter 换行 · 默认跨库只读检索</small>
            {currentStream && activeConvId ? (
              <button
                type="button"
                className="pa-send pa-stop-btn"
                aria-label="停止生成"
                onClick={() => void handleStopTurn(activeConvId)}
              >
                <svg width="16" height="16" viewBox="0 0 18 18" aria-hidden="true">
                  <rect x="3" y="3" width="12" height="12" rx="2" fill="currentColor" />
                </svg>
                <span>停止</span>
              </button>
            ) : (
              <button
                type="submit"
                className="pa-send"
                disabled={!ready || !currentDraft.trim()}
                aria-label="发送消息"
                title="发送 (Enter)"
              >
                <svg
                  width="20"
                  height="20"
                  viewBox="0 0 24 24"
                  fill="none"
                  stroke="currentColor"
                  strokeWidth="2.4"
                  strokeLinecap="round"
                  strokeLinejoin="round"
                  aria-hidden="true"
                >
                  <path d="M12 20V4m-7 7 7-7 7 7" />
                </svg>
              </button>
            )}
          </div>
        </form>
      </div>
      )}
      {artifactMessageId && activeConvId && (
        <ArtifactDrawer
          conversationId={activeConvId}
          messageId={artifactMessageId}
          onClose={() => setArtifactMessageId(null)}
        />
      )}
    </section>
  );
}
