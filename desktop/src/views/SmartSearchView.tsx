import { useEffect, useRef, useState } from "react";
import { api, type KnowledgeLibrary, type SmartCondition, type SmartHit, type SmartResult, type SmartSearchTiming, type SmartSession } from "../api";
import { isAnswerModelReady } from "../modelConfig";
import Icon from "../Icon";
import { openFile } from "../tauri";
import DocumentPreviewModal, { type PreviewTarget } from "./DocumentPreviewModal";
import "./SmartSearchView.css";

export interface SmartSearchPerfEntry {
  action: "query" | "open" | "remove";
  label: string;
  submitMs: number;
  fetchStartMs: number;
  responseMs: number;
  firstPaintMs?: number;
  hasItems: boolean;
  interpretation?: string;
  serverTiming?: SmartSearchTiming;
}

declare global {
  interface Window {
    __shiyuanSmartSearchTimings?: SmartSearchPerfEntry[];
  }
}

const examples = [
  "找同时研究数字经济和碳排放，并且使用双重差分法的论文",
  "查找有关项目预算的文件，最好包含验收标准，排除草稿",
  "找提到样本量或实验组的 PDF",
];
const labels = { full: "完全匹配", partial: "部分匹配", related: "相关线索" };
const levels = ["full", "partial", "related"] as const;

type Passage = SmartHit["evidence"][number];

function passages(evidence: Passage[]) {
  const groups: { anchor: Passage; items: Passage[] }[] = [];
  for (const e of evidence) {
    const group = groups.find((g) => g.anchor.chunk_id === e.chunk_id &&
      (g.anchor.snippet.includes(e.snippet) || e.snippet.includes(g.anchor.snippet)));
    if (!group) groups.push({ anchor: e, items: [e] });
    else {
      if (e.snippet.length > group.anchor.snippet.length) group.anchor = e;
      group.items.push(e);
    }
  }
  return groups;
}

function excerpt(text: string, items: Passage[]) {
  const spans = items.map(({ match }) => ({ start: text.indexOf(match), length: match.length }))
    .sort((a, b) => a.start - b.start || b.length - a.length);
  const pieces = [];
  let end = 0;
  for (const span of spans) {
    if (span.start < end) continue;
    pieces.push(text.slice(end, span.start));
    end = span.start + span.length;
    pieces.push(<mark key={span.start}>{text.slice(span.start, end)}</mark>);
  }
  return <>{pieces}{text.slice(end)}</>;
}

function FileCard({ file, conditions, preview }: {
  file: SmartHit; conditions: SmartCondition[]; preview: (target: PreviewTarget) => void;
}) {
  const target = { locationId: file.location_id, name: file.name, path: file.path, ext: file.ext };
  return (
    <article className="smart-file">
      <header>
        <span className="smart-ext">{file.ext.toUpperCase()}</span>
        <strong title={file.path}>{file.name}</strong>
        <button className="ghost small" onClick={() => preview({ ...target, focus: file.evidence[0] })}>预览原文</button>
        <button className="ghost small" onClick={() => void openFile(file.path)}>打开文件</button>
      </header>
      {file.missing.length > 0 && <div className="smart-unknown">
        未确认 · {file.missing.map((i) => conditions[i].label).join("、")}
      </div>}
      {passages(file.evidence).map(({ anchor: e, items }) => (
        <button type="button" key={e.index} className="smart-passage"
          onClick={() => preview({ ...target, focus: e })}>
          <span>{items.map((p) => conditions[p.index].label +
            (p.conflict ? `（${p.conflict_reason || "状态冲突，非正式版本"}）`
              : p.hint ? "（模型扩展词，仅作线索）"
              : file.missing.includes(p.index) ? "（只找到提及）" : "")).join(" · ")}
            <small>{e.page ? "第 " + e.page + " 页" : e.sheet || "正文第 " + (e.offset + 1) + " 字附近"}</small>
          </span>
          <p>{excerpt(e.snippet, items)}</p>
        </button>
      ))}
      {!file.evidence.length && <p className="smart-muted">仅匹配文件属性或名称，暂无可定位的正文。</p>}
      {file.clipped && <p className="smart-unknown">长文档仅核对了部分片段。</p>}
      <footer title={file.path}>{file.path}</footer>
    </article>
  );
}

export default function SmartSearchView({ active, ready, seed, onSettings }: {
  onSettings?: () => void;
  active: boolean; ready: boolean; seed?: { text: string; sourceId: string };
}) {
  const [model, setModel] = useState<string | null>(null);
  const [sessions, setSessions] = useState<SmartSession[]>([]);
  const [libraries, setLibraries] = useState<KnowledgeLibrary[]>([]);
  const [source, setSource] = useState("");
  const [text, setText] = useState("");
  const [filter, setFilter] = useState("");
  const [collapsed, setCollapsed] = useState(false);
  const [result, setResult] = useState<SmartResult>();
  const [deleting, setDeleting] = useState<SmartSession>();
  const [busy, setBusy] = useState(false);
  const [stageNote, setStageNote] = useState("");
  const [error, setError] = useState("");
  const [preview, setPreview] = useState<PreviewTarget | null>(null);
  const [limit, setLimit] = useState(15);
  const sequence = useRef(0);
  const abortRef = useRef<AbortController | null>(null);
  const modelHintTimer = useRef<number | null>(null);
  const pendingPerf = useRef<SmartSearchPerfEntry | null>(null);
  const [fetching, setFetching] = useState(true);
  const [lastPerfJson, setLastPerfJson] = useState("");
  const input = useRef<HTMLTextAreaElement>(null);
  const results = useRef<HTMLDivElement>(null);
  const turn = result?.turns.at(-1);
  const conditions = turn?.conditions ?? [];
  const onlyRequired = conditions.filter((c) =>
    !(c.kind.startsWith("exclude") || c.kind === "avoid_method" || c.kind === "prefer"));

  useEffect(() => {
    if (!active || !ready) return;
    let alive = true;
    setFetching(true);
    api.answerSettings().then((settings) => {
      if (alive) setModel(isAnswerModelReady(settings) ? settings.model : "");
    }).catch(() => { if (alive) setModel(null); });
    Promise.all([api.libraries(), api.smartSessions()]).then(([libs, history]) => {
      if (!alive) return;
      setLibraries(libs.items);
      setSessions(history.items);
    }).catch((err) => { if (alive) setError(String(err)); })
      .finally(() => { if (alive) setFetching(false); });
    return () => { alive = false; };
  }, [ready, active]);

  function clearStageTimers() {
    if (modelHintTimer.current !== null) {
      window.clearTimeout(modelHintTimer.current);
      modelHintTimer.current = null;
    }
  }

  function cancelInFlight() {
    clearStageTimers();
    abortRef.current?.abort();
    abortRef.current = null;
  }

  function start(value = "", sourceId = "") {
    sequence.current++;
    cancelInFlight();
    setResult(undefined); setError(""); setStageNote(""); setDeleting(undefined); setPreview(null);
    setText(value); setSource(sourceId); setBusy(false); setFilter("");
    requestAnimationFrame(() => input.current?.focus());
  }
  useEffect(() => { if (seed) start(seed.text, seed.sourceId); }, [seed]);
  useEffect(() => () => { cancelInFlight(); }, []);

  useEffect(() => {
    const perf = pendingPerf.current;
    if (!perf || !result) return;
    pendingPerf.current = null;
    requestAnimationFrame(() => {
      perf.firstPaintMs = Math.round((performance.now() - perf.submitMs) * 10) / 10;
      const entry = {
        ...perf,
        fetchStartMs: Math.round((perf.fetchStartMs - perf.submitMs) * 10) / 10,
        responseMs: Math.round((perf.responseMs - perf.submitMs) * 10) / 10,
      };
      const buf = (window.__shiyuanSmartSearchTimings ??= []);
      buf.push(entry);
      if (buf.length > 30) buf.splice(0, buf.length - 30);
      setLastPerfJson(JSON.stringify(entry));
    });
  }, [result]);

  async function search(action: { open?: SmartSession; remove?: number } = {}) {
    if (busy || !ready || fetching) return;
    const current = ++sequence.current;
    cancelInFlight();
    const controller = new AbortController();
    abortRef.current = controller;
    const submitMs = performance.now();
    const actionKind: SmartSearchPerfEntry["action"] = action.open
      ? "open"
      : action.remove != null
        ? "remove"
        : "query";
    const actionLabel = action.open?.title ?? (action.remove != null ? `remove:${action.remove}` : text.trim());

    setBusy(true);
    setError("");
    setDeleting(undefined);
    if (actionKind === "query") {
      setStageNote("正在解析条件并核对原文…");
      if (model) {
        modelHintTimer.current = window.setTimeout(() => {
          if (sequence.current === current) {
            setStageNote("正在调用外部模型理解条件，完成后将在本机核对原文…");
          }
        }, 350);
      }
    } else {
      setStageNote("正在本机核对原文…");
    }

    try {
      const fetchStartMs = performance.now();
      const data = action.open
        ? await api.resumeSearch(action.open.session_id, controller.signal)
        : await api.smartSearch({
          source_id: source || undefined,
          session_id: result?.session_id, revision: result?.revision,
          ...(action.remove == null ? { text: text.trim() } : { remove: action.remove }),
        }, controller.signal);
      if (current !== sequence.current || controller.signal.aborted) return;
      const responseMs = performance.now();
      pendingPerf.current = {
        action: actionKind,
        label: actionLabel,
        submitMs,
        fetchStartMs,
        responseMs,
        hasItems: data.items.length > 0,
        interpretation: data.turns.at(-1)?.interpretation,
        serverTiming: data.timing,
      };
      setResult(data); setSource(data.source_id || ""); setText(""); setLimit(15); setFilter("");
      const summary = { session_id: data.session_id, source_id: data.source_id,
        revision: data.revision, title: data.turns[0].text, updated_at: data.updated_at };
      setSessions((old) => [summary, ...old.filter((s) => s.session_id !== summary.session_id)]);
      if (results.current) results.current.scrollTop = 0;
    } catch (err) {
      if (controller.signal.aborted || current !== sequence.current) return;
      setError(String(err));
    } finally {
      clearStageTimers();
      if (current === sequence.current) {
        if (abortRef.current === controller) abortRef.current = null;
        setBusy(false);
        setStageNote("");
      }
    }
  }

  async function removeSession(item: SmartSession) {
    setBusy(true); setError("");
    try {
      await api.deleteSearch(item);
      setSessions((old) => old.filter((s) => s.session_id !== item.session_id));
      if (result?.session_id === item.session_id) start("", source);
      setDeleting(undefined);
    } catch (err) { setError(String(err)); }
    finally { setBusy(false); }
  }

  const list = sessions.filter((s) => s.title.toLowerCase().includes(filter.trim().toLowerCase()));
  const sourceName = libraries.find((lib) => lib.library_id === source)?.name;
  return (
    <div className={"smart-search" + (collapsed ? " folded" : "")}>
      {!collapsed && <aside aria-label="检索会话" className="smart-side">
        <button className="smart-new" disabled={busy} onClick={() => start("", sourceName ? source : "")}>
          <Icon name="plus" size={17} />新建检索
        </button>
        <input aria-label="搜索检索历史" placeholder="搜索历史…" value={filter}
          onChange={(e) => setFilter(e.target.value)} />
        <h3>历史检索</h3>
        <div className="smart-history">
          {!list.length && <p className="smart-muted">{filter ? "没有匹配的记录" : "检索后会在此保存"}</p>}
          {list.map((s) => <div key={s.session_id} className={s.session_id === result?.session_id ? "chosen" : ""}>
            <button title={s.title} disabled={busy || fetching} onClick={() => void search({ open: s })}>
              <strong>{s.title}</strong>
              <span>{s.updated_at.slice(5, 10)} · {s.revision} 轮</span>
            </button>
            <button disabled={busy || fetching} aria-label={"删除检索 " + s.title} title="删除检索"
              onClick={() => setDeleting(s)}>×</button>
          </div>)}
        </div>
        {deleting && <div className="smart-confirm">
          删除这条检索历史？文件不受影响。
          <div><button className="ghost small" disabled={busy} onClick={() => setDeleting(undefined)}>取消</button>
            <button className="ghost small" disabled={busy} onClick={() => void removeSession(deleting)}>确认删除</button>
          </div>
        </div>}
      </aside>}
      <section className="smart-main">
        <header className="smart-top">
          <button className="ghost small" aria-label={collapsed ? "展开历史" : "收起历史"}
            onClick={() => setCollapsed(!collapsed)}><Icon name={collapsed ? "chevron-right" : "chevron-left"} size={16} /></button>
          <h1>智能检索</h1>
          {collapsed && <button disabled={busy} className="ghost small" onClick={() => start("", source)}>新建检索</button>}
          <select aria-label="智能检索范围" disabled={busy} value={source}
            onChange={(e) => start(result ? "" : text, e.target.value)}>
            <option value="">全部知识库</option>
            {source && !sourceName && <option value={source}>原知识库</option>}
            {libraries.map((lib) => <option key={lib.library_id} value={lib.library_id}>{lib.name}</option>)}
          </select>
        </header>
        <div className="smart-results" ref={results} data-search-key={result ? `${result.session_id}:${result.revision}` : ""} data-perf-last={lastPerfJson}>
          {!result && <div className="smart-intro">
            <div className="smart-star"><Icon name="spark" size={26} /></div>
            <h2>想找什么样的文件？</h2>
            <p>把条件一起写下来，查看同一份文件里对应的原文。</p>
            {examples.map((value) => <button key={value} onClick={() => { setText(value); input.current?.focus(); }}>
              <Icon name="search" size={16} /><span>{value}</span><Icon name="arrow-up-right" size={15} />
            </button>)}
          </div>}
          {result && <>
            <h2 className="smart-question">{result.turns[0].text}</h2>
            {result.turns.length > 1 && <details className="smart-turns">
              <summary>第 {result.revision} 轮 · {result.turns.at(-1)?.text}</summary>
              <ol>{result.turns.map((t, i) => <li key={i}>{t.text}</li>)}</ol>
            </details>}
            <div className="smart-tags">
              {conditions.map((c, i) => {
                const removable = onlyRequired.length > 1 || onlyRequired[0] !== c;
                return <button key={i} disabled={busy || !removable}
                  title={c.hints?.length ? "扩展线索 · " + c.hints.join("、") : undefined}
                  className={c.kind === "prefer" ? "smart-prefer" : undefined}
                  aria-label={removable ? "移除条件 " + c.label : c.label} onClick={() => void search({ remove: i })}>
                  {c.label}{removable && <span>×</span>}
                </button>;
              })}
            </div>
            <p className={turn?.interpretation && /已用本地解析|上限/.test(turn.interpretation) ? "smart-fallback-note" : "smart-muted"}>
              {turn?.interpretation && <span>{turn.interpretation} · </span>}
              核对了 {result.checked} 份文件 · 命中 {result.items.length} 份
              {result.limited && " · 仅核对候选文件"}
            </p>
            {conditions.some((c) => c.kind.startsWith("exclude") || c.kind === "avoid_method") &&
              <p className="smart-muted">排除仅依据可检索内容。没有提及某种方法，无法证明未使用。</p>}
            {result.items.length === 0 && <p>没有找到符合条件的文件。可移除一个条件，或更换知识库。</p>}
            {levels.map((level) => {
              const files = result.items.filter((f) => f.level === level);
              if (!files.length) return null;
              return <details className={"smart-level " + level} key={level + result.revision + result.session_id}
                open={level === "full" || files[0] === result.items[0]}>
                <summary>{labels[level]} · {files.length}</summary>
                {files.slice(0, limit).map((f) => <FileCard key={f.location_id} file={f} conditions={conditions} preview={setPreview} />)}
                {files.length > limit && <button className="ghost small" onClick={() => setLimit(limit + 15)}>显示更多</button>}
              </details>;
            })}
          </>}
        </div>
        <footer className="smart-bottom">
          {error && <p role="alert">{error}</p>}
          {stageNote && busy && <p role="status" className="smart-stage">{stageNote}</p>}
          {!ready && <p role="status">正在等待本地核心连接…</p>}
          <form onSubmit={(e) => { e.preventDefault(); if (text.trim()) void search(); }}>
            <textarea aria-label="智能检索条件" autoFocus ref={input} value={text} maxLength={400}
              disabled={busy} rows={2} onChange={(e) => setText(e.target.value)}
              placeholder={result ? "追加筛选条件，例如「只保留使用中国地级市数据的」" : "描述主题、方法、时间或格式…"}
              onKeyDown={(e) => {
                if (e.key === "Enter" && !e.shiftKey && !e.nativeEvent.isComposing) {
                  e.preventDefault(); if (text.trim()) void search();
                }
              }} />
            <div><span className="smart-model">
              {model ? model + " · 本机核对原文" : model === "" ? "本地解析" : "本机核对原文"}
              {model === "" && onSettings &&
                <button type="button" className="ghost small" onClick={onSettings}>配置大模型</button>}
            </span>
              <span className="smart-actions">
                {busy && <button type="button" className="ghost small" onClick={() => {
                  sequence.current++;
                  cancelInFlight();
                  setBusy(false);
                  setStageNote("");
                }}>取消</button>}
                <button className="primary small" disabled={!ready || fetching || busy || !text.trim()}>
                  {busy ? "检索中…" : result ? "继续筛选" : "开始检索"}<Icon name="send" size={15} />
                </button>
              </span></div>
          </form>
        </footer>
      </section>
      {preview && <DocumentPreviewModal target={preview} onClose={() => setPreview(null)} />}
    </div>
  );
}
