import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, formatTime } from "../api";
import type {
  AgentAnswerEvent,
  AgentDoneEvent,
  AgentEvent,
  AgentPlanEvent,
  IndexFreshness,
  KnowledgeLibrary,
  SearchItem,
  SearchResponse,
} from "../api";
import { openFile } from "../tauri";
import Icon from "../Icon";
import DocumentPreviewModal, { type PreviewTarget } from "./DocumentPreviewModal";
import Toast from "./Toast";

const SEARCH_LIMIT = 50;

const MATCH_LABEL: Record<SearchItem["match"], string> = {
  name: "文件名",
  content: "正文",
  both: "文件名 + 正文",
  semantic: "语义",
};

interface AppliedFilters {
  limit: number;
  sourceId: string;
}

function rangeLabel(item: SearchItem): string | null {
  if (item.range?.kind === "page") return `第 ${item.range.page} 页`;
  if (item.range?.kind === "text") {
    return `正文 ${item.range.startOffset}–${item.range.endOffset} 字`;
  }
  if (item.page != null) return `第 ${item.page} 页`;
  if (item.sheet) return `工作表 ${item.sheet}`;
  return null;
}

function itemKey(item: SearchItem): string {
  return `${item.location_id}:${item.asset_id}`;
}

function evidenceText(query: string, items: SearchItem[]): string {
  const lines = [`# 检索：${query}`, ""];
  items.forEach((item, index) => {
    lines.push(`## ${index + 1}. ${item.name}`);
    if (item.rel_path) lines.push(`- 路径：${item.rel_path}`);
    const range = rangeLabel(item);
    if (range) lines.push(`- 定位：${range}`);
    lines.push(`- 类型：${MATCH_LABEL[item.match]}${item.semantic ? " · 语义" : ""}`);
    if (item.stale) lines.push("- 注意：索引可能过期，请打开原文件确认");
    if (item.snippet) lines.push(`- 证据：${item.snippet.replace(/\s+/g, " ").trim()}`);
    lines.push("");
  });
  return lines.join("\n");
}

// ---------------------------------------------------------------- 智能回答

interface AgentStepView {
  id: number;
  tool: string;
  label: string;
  sub: number;
  status: "running" | "done";
  summary?: string;
  ms?: number;
}

interface AgentRound {
  question: string;
  status: "running" | "done" | "error";
  error: string | null;
  plan: AgentPlanEvent | null;
  steps: AgentStepView[];
  answer: AgentAnswerEvent | null;
  usage: AgentDoneEvent["usage"] | null;
}

function locateText(page: number | null, range: SearchItem["range"]): string | null {
  if (range?.kind === "page") return `第 ${range.page} 页`;
  if (range?.kind === "text") return `正文 ${range.startOffset}–${range.endOffset} 字`;
  if (page != null) return `第 ${page} 页`;
  return null;
}

function stepSummary(round: AgentRound): string {
  const searches = round.steps.filter((step) => step.tool === "search").length;
  const reads = round.steps.filter((step) => step.tool === "read").length;
  const subs = round.plan?.sub_questions.length ?? 1;
  if (round.status === "running") return "正在执行…";
  const seconds = round.usage ? Math.max(1, Math.round(round.usage.ms / 1000)) : null;
  return `拆成 ${subs} 个子问题 · 检索 ${searches} 次 · 阅读 ${reads} 段${seconds ? ` · ${seconds} 秒` : ""}`;
}

function CitationText({ text, onCite }: { text: string; onCite: (n: number) => void }) {
  const parts = text.split(/(\[\d{1,3}\])/g);
  return (
    <p className="agent-paragraph">
      {parts.map((part, index) => {
        const match = /^\[(\d{1,3})\]$/.exec(part);
        if (!match) return <span key={index}>{part}</span>;
        return (
          <button
            key={index}
            className="cite"
            type="button"
            title={`定位到证据 ${match[1]}`}
            onClick={() => onCite(Number(match[1]))}
          >
            {match[1]}
          </button>
        );
      })}
    </p>
  );
}

function AgentRoundView({
  round,
  index,
  highlighted,
  onCite,
  onPreview,
}: {
  round: AgentRound;
  index: number;
  highlighted: number | null;
  onCite: (round: number, n: number) => void;
  onPreview: (target: PreviewTarget) => void;
}) {
  const answer = round.answer;
  const subQuestions = round.plan?.sub_questions ?? [];
  const evidence = answer?.evidence ?? [];
  return (
    <article className="agent-round" aria-label={`第 ${index + 1} 轮问答`}>
      <div className="agent-question">{round.question}</div>

      <details className="agent-steps" open={round.status === "running"}>
        <summary>{stepSummary(round)}</summary>
        <ol>
          {round.steps.map((step) => (
            <li key={step.id} className={step.status}>
              <span className="agent-step-sub">子问题 {step.sub}</span>
              <span className="agent-step-label">{step.label}</span>
              {step.summary && <span className="agent-step-summary">{step.summary}</span>}
              {step.ms != null && <span className="muted small-text">{step.ms} ms</span>}
            </li>
          ))}
        </ol>
      </details>

      {round.error && <div className="alert warn">智能回答失败：{round.error}</div>}

      {answer && (
        <div className="agent-answer">
          {answer.mode === "fallback" && (
            <div className="alert warn">
              {answer.note ?? "未配置可用模型，以下为按检索结果整理的内容。"}
            </div>
          )}
          {answer.answer.map(([title, body], section) => (
            <section key={section} className="agent-answer-section">
              {title && <h3>{title}</h3>}
              <CitationText text={body} onCite={(n) => onCite(index, n)} />
            </section>
          ))}

          {answer.conflicts.length > 0 && (
            <div className="agent-meta">
              <h4>分歧</h4>
              <ul>
                {answer.conflicts.map((item) => <li key={item}>{item}</li>)}
              </ul>
            </div>
          )}
          {answer.gaps.length > 0 && (
            <div className="agent-meta">
              <h4>未找到</h4>
              <ul>
                {answer.gaps.map((item) => <li key={item}>{item}</li>)}
              </ul>
            </div>
          )}
          {answer.files.length > 0 && (
            <div className="agent-meta agent-files">
              <h4>参考文件</h4>
              <ul>
                {answer.files.map((file) => (
                  <li key={file.location_id}>
                    <button
                      className="link-button"
                      type="button"
                      onClick={() => onPreview({
                        name: file.name,
                        locationId: file.location_id,
                        path: file.rel_path ?? file.name,
                        ext: (file.ext || "").toLowerCase(),
                      })}
                    >
                      {file.name}
                    </button>
                    <span className="muted small-text">引用 {file.cited} 处</span>
                  </li>
                ))}
              </ul>
            </div>
          )}
        </div>
      )}

      {evidence.length > 0 && (
        <div className="agent-evidence">
          {(subQuestions.length > 0 ? subQuestions : [{ question: round.question, queries: [] }])
            .map((sub, position) => {
              const items = evidence
                .filter((item) => item.sub === position + 1)
                .sort((left, right) => Number(right.cite ?? 0) - Number(left.cite ?? 0));
              if (items.length === 0) return null;
              return (
                <div key={position} className="agent-evidence-group">
                  <div className="agent-evidence-head">
                    <span className="agent-evidence-title">
                      子问题 {position + 1} · {sub.question}
                    </span>
                    {sub.queries.length > 0 && (
                      <span className="muted small-text">
                        检索词：{sub.queries.join("、")}
                      </span>
                    )}
                    <span className="muted small-text">{items.length} 段</span>
                  </div>
                  <ol className="search-results">
                    {items.map((item) => {
                      const active = item.cite != null && highlighted === item.cite;
                      return (
                        <li
                          key={`${item.n}-${item.location_id}`}
                          data-cite={`${index}-${item.cite ?? ""}`}
                          className={`search-result${item.cite != null ? " is-cited" : ""}${active ? " is-highlighted" : ""}`}
                        >
                          <div className="search-result-head">
                            {item.cite != null && (
                              <button
                                className="cite"
                                type="button"
                                onClick={() => onCite(index, item.cite as number)}
                              >
                                {item.cite}
                              </button>
                            )}
                            <span className="search-result-name">{item.name}</span>
                            {locateText(item.page, item.range) && (
                              <span className="chip subtle">
                                {locateText(item.page, item.range)}
                              </span>
                            )}
                            <span className="search-result-actions">
                              <button
                                className="ghost small icon-label"
                                type="button"
                                onClick={() => onPreview({
                                  name: item.name,
                                  locationId: item.location_id,
                                  path: item.rel_path ?? item.name,
                                  ext: (item.ext || "").toLowerCase(),
                                })}
                              >
                                预览
                              </button>
                            </span>
                          </div>
                          {item.snippet && <p className="search-snippet">{item.snippet}</p>}
                          {item.rel_path && <div className="search-result-path">{item.rel_path}</div>}
                        </li>
                      );
                    })}
                  </ol>
                </div>
              );
            })}
        </div>
      )}
    </article>
  );
}


export default function SearchView({ ready = true }: { ready?: boolean }) {
  const [query, setQuery] = useState("");
  const [submitted, setSubmitted] = useState("");
  const [libraryId, setLibraryId] = useState("");
  const [showWeak, setShowWeak] = useState(false);
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<SearchResponse | null>(null);
  const [items, setItems] = useState<SearchItem[]>([]);
  const [applied, setApplied] = useState<AppliedFilters | null>(null);
  const [copied, setCopied] = useState(false);
  const [libraries, setLibraries] = useState<KnowledgeLibrary[]>([]);
  const [previewTarget, setPreviewTarget] = useState<PreviewTarget | null>(null);
  const [freshness, setFreshness] = useState<IndexFreshness | null>(null);
  // 智能回答：一轮问题一条记录，追问追加在同一页面上。
  const [agentOpen, setAgentOpen] = useState(false);
  const [rounds, setRounds] = useState<AgentRound[]>([]);
  const [agentRunning, setAgentRunning] = useState(false);
  const [highlight, setHighlight] = useState<{ round: number; n: number } | null>(null);
  const [followUp, setFollowUp] = useState("");
  const abortRef = useRef<AbortController | null>(null);
  const historyRef = useRef<{ question: string; answer: string }[]>([]);
  const inputRef = useRef<HTMLInputElement>(null);
  const groupFamilies = true;

  useEffect(() => {
    if (!ready) return;
    let alive = true;
    api.libraries()
      .then((data) => {
        if (alive) setLibraries(data.items);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [ready]);

  useEffect(() => {
    inputRef.current?.focus();
  }, []);

  useEffect(() => {
    if (!ready) return;
    let alive = true;
    api.freshness()
      .then((data) => {
        if (alive) setFreshness(data);
      })
      .catch(() => undefined);
    return () => {
      alive = false;
    };
  }, [ready]);

  const filters = useCallback((): AppliedFilters => ({
    limit: SEARCH_LIMIT,
    sourceId: libraryId.trim(),
  }), [libraryId]);

  const runSearch = useCallback(async (text: string) => {
    const value = text.trim();
    if (!value) return;
    const next = filters();
    setAgentOpen(false);
    setLoading(true);
    setError(null);
    setCopied(false);
    try {
      const data = await api.search(value, {
        limit: next.limit,
        sourceId: next.sourceId || undefined,
      });
      setSubmitted(value);
      setResult(data);
      setItems(data.items);
      setApplied(next);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [filters]);

  const applyEvent = useCallback((event: AgentEvent) => {
    setRounds((current) => {
      if (current.length === 0) return current;
      const next = current.slice();
      const last = next[next.length - 1];
      const round: AgentRound = { ...last, steps: [...last.steps] };
      switch (event.type) {
        case "plan":
          round.plan = event;
          break;
        case "step":
          round.steps.push({
            id: event.id, tool: event.tool, label: event.label,
            sub: event.sub, status: "running",
          });
          break;
        case "step_done":
          round.steps = round.steps.map((step) =>
            step.id === event.id
              ? { ...step, status: "done", summary: event.summary, ms: event.ms }
              : step);
          break;
        case "answer":
          round.answer = event;
          break;
        case "done":
          round.usage = event.usage;
          round.status = "done";
          break;
        case "error":
          round.error = event.message;
          round.status = "error";
          break;
      }
      next[next.length - 1] = round;
      return next;
    });
  }, []);

  const markAgentStopped = useCallback(() => {
    setRounds((current) => {
      if (current.length === 0) return current;
      const last = current[current.length - 1];
      if (last.status !== "running") return current;
      const next = current.slice();
      next[next.length - 1] = { ...last, status: "done" };
      return next;
    });
    setAgentRunning(false);
  }, []);

  const stopAgent = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    markAgentStopped();
  }, [markAgentStopped]);

  const runAgent = useCallback(async (text: string, fresh = false) => {
    const value = text.trim();
    if (!value || agentRunning) return;
    if (fresh) {
      setRounds([]);
      historyRef.current = [];
    }
    setAgentOpen(true);
    setAgentRunning(true);
    setError(null);
    setHighlight(null);
    setQuery("");
    setFollowUp("");
    setRounds((current) => [...current, {
      question: value, status: "running", error: null, plan: null,
      steps: [], answer: null, usage: null,
    }]);
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      await api.agentQuery({
        question: value,
        sourceId: libraryId.trim() || undefined,
        history: historyRef.current.slice(-3),
      }, (event) => {
        applyEvent(event);
        if (event.type === "answer") {
          const body = event.answer.map(([, paragraph]) => paragraph).join(" ").slice(0, 400);
          historyRef.current = [...historyRef.current, { question: value, answer: body }].slice(-3);
        }
      }, controller.signal);
    } catch (err) {
      if (!controller.signal.aborted) {
        applyEvent({
          type: "error",
          message: err instanceof Error ? err.message : String(err),
        });
      }
    } finally {
      if (abortRef.current === controller) abortRef.current = null;
      markAgentStopped();
    }
  }, [agentRunning, applyEvent, libraryId, markAgentStopped]);

  const citeTo = useCallback((round: number, n: number) => {
    setHighlight({ round, n });
    window.requestAnimationFrame(() => {
      document
        .querySelector(`[data-cite="${round}-${n}"]`)
        ?.scrollIntoView?.({ behavior: "smooth", block: "center" });
    });
  }, []);

  const loadMore = useCallback(async () => {
    if (!applied || !submitted || loadingMore) return;
    setLoadingMore(true);
    setError(null);
    try {
      const data = await api.search(submitted, {
        limit: applied.limit,
        offset: items.length,
        sourceId: applied.sourceId || undefined,
      });
      const known = new Set(items.map(itemKey));
      const fresh = data.items.filter((item) => !known.has(itemKey(item)));
      setItems((current) => [...current, ...fresh]);
      setResult((current) => (current ? { ...current, stale: current.stale || data.stale } : data));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoadingMore(false);
    }
  }, [applied, submitted, items, loadingMore]);

  const copyEvidence = useCallback(async () => {
    if (!result || items.length === 0) return;
    const text = evidenceText(submitted, items);
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
    } catch {
      window.alert(text);
    }
  }, [result, items, submitted]);

  const visible = useMemo(
    () => (showWeak ? items : items.filter((item) => !item.weak)),
    [items, showWeak],
  );
  const hiddenWeak = items.length - visible.length;
  const canLoadMore = Boolean(result && items.length < result.total);
  const freshnessNotes = freshness
    ? [
      freshness.stale_files ? `${freshness.stale_files} 个文件已改动待重新索引` : "",
      freshness.pending_jobs ? `${freshness.pending_jobs} 个解析任务待处理` : "",
      freshness.failed_jobs ? `${freshness.failed_jobs} 个任务失败` : "",
    ].filter(Boolean)
    : [];

  const groups = useMemo(() => {
    if (!groupFamilies) {
      return visible.map((item) => ({ key: itemKey(item), primary: item, members: [item] }));
    }
    const map = new Map<string, { key: string; primary: SearchItem; members: SearchItem[] }>();
    for (const item of visible) {
      const key = item.family_id ?? itemKey(item);
      const existing = map.get(key);
      if (existing) {
        existing.members.push(item);
      } else {
        map.set(key, { key, primary: item, members: [item] });
      }
    }
    return [...map.values()];
  }, [visible, groupFamilies]);

  return (
    <div className="view search-workbench">
      <header className="view-head view-head-stack">
        <div>
          <p className="eyebrow">检索工作台</p>
          <h1>检索</h1>
        </div>
      </header>

      <section className="panel search-panel">
        <form
          className="search-form"
          onSubmit={(event) => {
            event.preventDefault();
            void runSearch(query);
          }}
        >
          <div className="search-input-row">
            <Icon name="search" size={18} />
            <input
              ref={inputRef}
              type="search"
              className="search-input"
              aria-label="检索词"
              placeholder="搜索文件名、正文或语义…"
              value={query}
              onChange={(event) => setQuery(event.target.value)}
            />
            <button className="primary" type="submit" disabled={loading || !query.trim()}>
              {loading ? "检索中…" : "检索"}
            </button>
            <button
              className="ghost"
              type="button"
              disabled={agentRunning || !query.trim()}
              onClick={() => void runAgent(query, true)}
              title="拆解问题并跨文件检索，生成带引用的回答"
            >
              {agentRunning ? "回答中…" : "智能回答"}
            </button>
          </div>

          <div className="search-filters">
            <label>
              知识库
              <select
                aria-label="知识库"
                value={libraryId}
                onChange={(event) => setLibraryId(event.target.value)}
              >
                <option value="">全部知识库</option>
                {libraries.map((library) => (
                  <option key={library.library_id} value={library.library_id}>
                    {library.name}（{library.file_count} 个文件）
                  </option>
                ))}
              </select>
            </label>
          </div>
        </form>
      </section>

      {freshness?.stale && (
        <div className="alert warn">
          索引未完全同步：{freshnessNotes.join("，")}。当前结果可能缺少最新内容。
        </div>
      )}

      <Toast text={error} tone="error" />

      {agentOpen && (
        <section className="view-section agent-section" aria-label="智能回答">
          {rounds.map((round, index) => (
            <AgentRoundView
              key={`${index}-${round.question}`}
              round={round}
              index={index}
              highlighted={highlight?.round === index ? highlight.n : null}
              onCite={citeTo}
              onPreview={setPreviewTarget}
            />
          ))}

          {agentRunning && (
            <div className="agent-running">
              <span className="muted small-text">正在检索并阅读文件…</span>
              <button className="ghost small" type="button" onClick={stopAgent}>
                停止
              </button>
            </div>
          )}

          <form
            className="agent-followup"
            onSubmit={(event) => {
              event.preventDefault();
              void runAgent(followUp);
            }}
          >
            <input
              aria-label="追问"
              placeholder="继续追问，例如「那 B 方案的风险呢？」"
              value={followUp}
              onChange={(event) => setFollowUp(event.target.value)}
              disabled={agentRunning}
            />
            <button
              className="ghost"
              type="submit"
              disabled={agentRunning || !followUp.trim()}
            >
              追问
            </button>
          </form>
        </section>
      )}

      {result && (
        <section className="view-section" aria-label="检索结果">
          <div className="search-meta">
            <span>
              「{submitted}」共 {result.total} 条 · 强相关 {result.strong} 条 ·
              正文命中 {result.content_hits} 段
            </span>
            <span className="chip subtle">
              {result.vector_used ? "全文 + 语义" : "仅全文"}
            </span>
            {result.vector_model && <span className="chip subtle">{result.vector_model}</span>}
            {result.truncated && <span className="chip warn">候选已截断</span>}
            {result.rewritten && <span className="chip subtle">改写：{result.rewritten}</span>}
            {hiddenWeak > 0 && (
              <button
                className="chip subtle"
                type="button"
                onClick={() => setShowWeak(true)}
              >
                显示 {hiddenWeak} 条弱相关
              </button>
            )}
            {showWeak && (
              <button
                className="chip subtle"
                type="button"
                onClick={() => setShowWeak(false)}
              >
                收起弱相关
              </button>
            )}
            {groupFamilies && groups.length < visible.length && (
              <span className="chip subtle">
                归并为 {groups.length} 个文档家族
              </span>
            )}
            <button
              className="ghost small icon-label"
              type="button"
              disabled={items.length === 0}
              onClick={() => void copyEvidence()}
            >
              <Icon name="copy" size={14} />
              {copied ? "已复制" : "复制结构化证据"}
            </button>
          </div>

          {result.vector_error && <div className="alert warn">语义检索不可用：{result.vector_error}</div>}
          {result.stale && (
            <div className="alert warn">
              部分结果对应的文件在索引后已更新或暂不可用，引用前请打开原文件确认。
            </div>
          )}

          {visible.length === 0 ? (
            <div className="empty">
              <div className="empty-title">
                {result.total === 0 ? "没有找到匹配内容" : "全部是弱相关结果"}
              </div>
              <p>
                {result.total === 0
                  ? "换个说法，或切换到其他知识库再试一次。"
                  : "这些结果与问题的相关度较低，暂时没有更贴合的段落。"}
              </p>
            </div>
          ) : (
            <ol className="search-results">
              {groups.map((group) => {
                const item = group.primary;
                const range = rangeLabel(item);
                return (
                  <li
                    key={group.key}
                    className={`search-result${item.weak ? " weak" : ""}`}
                  >
                    <div className="search-result-head">
                      <span className="search-result-name">{item.name}</span>
                      <span className="chip subtle">{MATCH_LABEL[item.match]}</span>
                      {range && <span className="chip subtle">{range}</span>}
                      {item.weak && <span className="chip warn">弱相关</span>}
                      {item.stale && (
                        <span
                          className="chip warn"
                          title="文件在索引后已更新或暂不可用，建议重新索引"
                        >
                          索引可能过期
                        </span>
                      )}
                      {item.semantic && <span className="chip accent">语义</span>}
                      {item.version_label && (
                        <span className="chip subtle">{item.version_label}</span>
                      )}
                      {(item.family_size ?? 1) > 1 && (
                        <span className="chip subtle">
                          同族 {item.family_size} 个版本
                          {group.members.length > 1 ? ` · 命中 ${group.members.length} 段` : ""}
                        </span>
                      )}
                      <span className="search-result-actions">
                        <span className="muted small-text">
                          {item.source_label}
                          {item.mtime ? ` · ${formatTime(item.mtime)}` : ""}
                        </span>
                        <button
                          className="ghost small icon-label"
                          type="button"
                          onClick={() => setPreviewTarget({
                            name: item.name,
                            locationId: item.location_id,
                            path: item.path,
                            ext: (item.ext || "").toLowerCase(),
                          })}
                        >
                          预览
                        </button>
                        <button
                          className="ghost small icon-label"
                          type="button"
                          onClick={() => void openFile(item.path)}
                        >
                          <Icon name="arrow-up-right" size={14} />
                          打开
                        </button>
                      </span>
                    </div>
                    {item.snippet && <p className="search-snippet">{item.snippet}</p>}
                    <div className="search-result-path">{item.rel_path || item.path}</div>
                    {group.members.length > 1 && (
                      <ul className="search-result-members">
                        {group.members.slice(1).map((member) => (
                          <li key={itemKey(member)}>
                            <button
                              className="link-button"
                              type="button"
                              onClick={() => void openFile(member.path)}
                            >
                              {member.name}
                            </button>
                            <span className="muted small-text">
                              {rangeLabel(member) ?? ""}
                            </span>
                          </li>
                        ))}
                      </ul>
                    )}
                    {item.family_versions && item.family_versions.length > 1 && (
                      <div className="search-result-family">
                        关联版本：
                        {item.family_versions
                          .slice(0, 6)
                          .map((version) => (
                            <button
                              key={`${version.asset_id}-${version.version_label}`}
                              className="link-button"
                              type="button"
                              disabled={!version.path}
                              onClick={() => version.path && void openFile(version.path)}
                            >
                              {version.name ?? version.path ?? "—"}
                              {version.version_label ? ` · ${version.version_label}` : ""}
                            </button>
                          ))}
                        {item.family_versions.length > 6
                          ? ` 等 ${item.family_versions.length} 个`
                          : ""}
                      </div>
                    )}
                  </li>
                );
              })}
            </ol>
          )}

          {canLoadMore && (
            <div className="search-more">
              <button
                className="ghost"
                type="button"
                disabled={loadingMore}
                onClick={() => void loadMore()}
              >
                {loadingMore ? "加载中…" : `加载更多（已显示 ${items.length} / ${result.total}）`}
              </button>
            </div>
          )}
        </section>
      )}

      {previewTarget && (
        <DocumentPreviewModal
          target={previewTarget}
          onClose={() => setPreviewTarget(null)}
        />
      )}
    </div>
  );
}
