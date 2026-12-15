import { useEffect, useState, type FormEvent } from "react";
import { api, type Project, type TaskContext, type SavedTask, type TaskDecision, type DecisionInput } from "../api";
import TaskDecisions, { decisionText } from "./TaskDecisions";
import type { PreviewTarget } from "./DocumentPreviewModal";
import "./TaskContextPanel.css";

function location(e: TaskContext["evidence"][number]) {
  return [e.name, e.page != null && "第 " + e.page + " 页", e.sheet].filter(Boolean).join(" · ");
}

function packetText(packet: TaskContext, decisions: TaskDecision[]) {
  return [
    "任务目标　" + packet.goal,
    ...packet.hard_constraints.map((t) => "待核对　" + t),
    packet.meta.notice,
    ...decisions.map(decisionText),
    ...packet.missing_evidence.map((m) => (m.reason === "budget" ? "未收录　" : "未找到　") + m.topic),
    ...packet.evidence.map((e) => [
      "[" + e.n + "] " + location(e) + (e.pending_update ? "（有更新待确认）" : ""),
      "版本 " + e.version_id + " · 片段 " + e.chunk_id,
      e.snippet,
    ].join("\n")),
  ].join("\n\n");
}

export default function TaskContextPanel({ libraryId, initialGoal, onPreview }: {
  libraryId: string; initialGoal: string; onPreview: (target: PreviewTarget) => void;
}) {
  const [goal, setGoal] = useState(initialGoal);
  const [terms, setTerms] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [projectId, setProjectId] = useState("");
  const [projectError, setProjectError] = useState(false);
  const [busy, setBusy] = useState(false);
  const [packet, setPacket] = useState<TaskContext | null>(null);
  const [message, setMessage] = useState("");
  const [tasks, setTasks] = useState<SavedTask[]>([]);
  const [saved, setSaved] = useState<SavedTask>();
  const [history, setHistory] = useState<TaskDecision[]>([]);
  const [includeNotes, setIncludeNotes] = useState(false);
  const [confirmDelete, setConfirmDelete] = useState(false);
  const [confirmShare, setConfirmShare] = useState(false);
  const [editing, setEditing] = useState(false);
  const [blocked, setBlocked] = useState("");
  const [loadingTasks, setLoadingTasks] = useState(true);
  const phrases = [...new Set(terms.split(/\r?\n/).map((s) => s.trim()).filter(Boolean))];
  const dirty = !!saved && (goal.trim() !== saved.goal ||
    JSON.stringify(phrases) !== JSON.stringify(saved.hard_constraints));
  const inputs = {
    goal: goal.trim(), hard_constraints: phrases,
    source_id: libraryId || undefined, project_id: projectId || undefined,
    max_chars: saved?.max_chars,
  };
  useEffect(() => {
    let alive = true;
    api.savedTasks(libraryId).then(({ items }) => {
      if (alive) setTasks(items);
    }).catch(() => { if (alive) setMessage("无法读取已保存任务，仍可临时整理资料。"); })
      .finally(() => { if (alive) setLoadingTasks(false); });
    api.projects().then((data) => {
      if (alive) setProjects(data.items.filter((p) => p.kind !== "global"));
    }).catch(() => { if (alive) setProjectError(true); });
    return () => { alive = false; };
  }, [libraryId]);

  function reset() {
    setPacket(null); setMessage(""); setIncludeNotes(false);
    setConfirmDelete(false); setConfirmShare(false);
  }

  function remember(task: SavedTask) {
    setSaved(task);
    setTasks((old) => [task, ...old.filter((t) => t.task_id !== task.task_id)]);
  }

  function clearTask() {
    reset(); setEditing(false); setBlocked(""); setSaved(undefined); setHistory([]); setGoal(""); setTerms(""); setProjectId("");
  }

  async function openTask(id: string) {
    if (!id) { clearTask(); return; }
    setBusy(true); reset();
    try {
      const data = await api.resumeTask(id);
      if (!data.scope_issue && (data.task.source_id ?? "") !== libraryId) throw new Error("任务不属于当前知识库范围");
      setEditing(false); setBlocked(data.scope_issue ?? ""); setSaved(data.task); setHistory(data.decisions); setPacket(data.context);
      setGoal(data.task.goal); setTerms(data.task.hard_constraints.join("\n"));
      setProjectId(data.task.project_id ?? "");
    } catch (err) { setMessage("打开失败。" + String(err)); }
    finally { setBusy(false); }
  }

  function valid() {
    if (phrases.length > 6 || phrases.some((s) => s.length > 100)) {
      setMessage("最多填写 6 条，每条不超过 100 字。");
      return false;
    }
    return !!goal.trim();
  }

  async function collect(event: FormEvent) {
    event.preventDefault();
    if (!valid()) return;
    if (saved && !dirty) return openTask(saved.task_id);
    reset(); setBusy(true);
    try { setPacket(await api.taskContext(inputs)); }
    catch (err) { setMessage("整理失败，请检查范围后重试。" + String(err)); }
    finally { setBusy(false); }
  }

  async function save(enabled: boolean) {
    if (!valid()) return;
    setBusy(true); setMessage("");
    try {
      const task = await api.saveTask({ ...inputs, mcp_enabled: enabled }, saved);
      remember(task); setEditing(false);
      if (!packet) {
        try {
          const data = await api.resumeTask(task.task_id);
          setHistory(data.decisions); setPacket(data.context); setBlocked(data.scope_issue ?? "");
        } catch {
          setMessage("任务已保存，刷新证据可重新获取资料。");
          return;
        }
      }
      setConfirmShare(false); setConfirmDelete(false); setIncludeNotes(false);
      setMessage(enabled ? "已允许 MCP 按任务编号只读获取资料。" : "任务已保存，仅在本机可见。");
    } catch (err) { setMessage("无法保存。" + String(err)); }
    finally { setBusy(false); }
  }

  async function remove() {
    if (!saved) return;
    setBusy(true);
    try {
      await api.deleteTask(saved);
      setTasks((old) => old.filter((t) => t.task_id !== saved.task_id));
      clearTask(); setMessage("已删除任务及决策记录，知识库文件未变。");
    } catch (err) { setMessage(String(err)); }
    finally { setBusy(false); }
  }

  async function record(input: DecisionInput) {
    if (!saved) return false;
    setBusy(true); setMessage("");
    try {
      const task = await api.recordDecision(saved.task_id, input);
      remember(task);
      setIncludeNotes(false);
      try {
        const data = await api.resumeTask(task.task_id);
        setHistory(data.decisions); setPacket(data.context); remember(data.task);
        setMessage("已记录决定及依据。");
      } catch {
        setPacket(null);
        setMessage("决定已保存，重新打开任务可查看。");
      }
      return true;
    } catch (err) { setMessage(String(err)); return false; }
    finally { setBusy(false); }
  }

  async function copy() {
    if (!packet) return;
    try {
      await navigator.clipboard.writeText(packetText(packet, includeNotes && !dirty ? history : []));
      setMessage("已复制任务资料和出处");
    } catch {
      setMessage("无法访问剪贴板，请手动选择文字复制。");
    }
  }

  return (
    <section className="task-context" aria-label="任务资料">
      <header><strong>整理任务资料</strong><span>只查本地原文 · 不调用模型</span></header>
      <div className="task-toolbar">
        <select title={saved?.goal} aria-label="已保存任务" disabled={busy || loadingTasks} value={saved?.task_id ?? ""}
          onChange={(ev) => void openTask(ev.target.value)}>
          <option value="">{loadingTasks ? "正在读取任务…" : "新任务 · 当前范围已保存 " + tasks.length + " 个"}</option>
          {tasks.map((task) => <option key={task.task_id} value={task.task_id}>
            {task.goal}{task.mcp_enabled && " · 已共享"}
          </option>)}
        </select>
        {saved && <button type="button" className="ghost small" disabled={busy} onClick={clearTask}>新建任务</button>}
      </div>
      {blocked && <div className="task-gap">{blocked}。仅显示历史记录，已停用检索与共享。</div>}
      <form onSubmit={collect}>
        {saved && !editing && <div className="task-tags">
            {projectId && <span>{projects.find((p) => p.project_id === projectId)?.name || "已绑定项目"}</span>}
            {saved.hard_constraints.map((term) => <span key={term}>{term}</span>)}
        </div>}
        {(!saved || editing) && <>
        <label>任务目标
          <input value={goal} maxLength={500} disabled={busy || !!blocked} placeholder="例如，复盘检索实验"
            onChange={(event) => { reset(); setGoal(event.target.value); }} />
        </label>
        {(projects.length > 0 || projectId) && <label>限定项目
          <select value={projectId} disabled={busy || !!saved || !!blocked}
            onChange={(event) => { reset(); setProjectId(event.target.value); }}>
            <option value="">不限项目，沿用上方知识库范围</option>
            {projectId && !projects.some((p) => p.project_id === projectId) &&
              <option value={projectId}>已绑定项目</option>}
            {projects.map((p) => <option key={p.project_id} value={p.project_id}>{p.name}</option>)}
          </select>
        </label>}
        {projectError && !projectId && <span>未能加载项目列表，当前仅按上方知识库筛选。</span>}
        <label>待核对的关键词（可选）
          <textarea rows={2} value={terms} disabled={busy || !!blocked} placeholder="每行一个原文短语，例如「样本量」「失败原因」，最多 6 条"
            onChange={(event) => { reset(); setTerms(event.target.value); }} />
        </label>
        </>}
        <div className="task-actions">
          <button type="submit" disabled={busy || !!blocked || !goal.trim()} className="primary small">
            {saved && !dirty ? "刷新证据" : "收集证据"}
          </button>
          {(!saved || dirty) && <button type="button" className="ghost small" disabled={busy || loadingTasks || !goal.trim()}
            onClick={() => void save(false)}>{saved ? "保存修改" : "保存任务"}</button>}
          {dirty && saved && <button type="button" className="ghost small" disabled={busy}
            onClick={() => void openTask(saved.task_id)}>放弃修改</button>}
          {saved && !dirty && <>
            {!blocked && <button type="button" className="ghost small" disabled={busy}
              onClick={() => setEditing(!editing)}>{editing ? "收起编辑" : "编辑任务"}</button>}
            <button type="button" className="ghost small" disabled={busy || !!blocked}
              onClick={() => { setConfirmDelete(false); if (saved.mcp_enabled) void save(false); else setConfirmShare(true); }}>
              {saved.mcp_enabled ? "关闭共享" : "共享给 MCP"}
            </button>
            <button type="button" className="ghost small" disabled={busy}
              onClick={() => { setConfirmShare(false); setConfirmDelete(true); }}>删除任务</button>
          </>}
        </div>
      </form>
      {dirty && <span>修改尚未保存。{saved?.mcp_enabled && "保存修改会关闭原有共享。"}</span>}
      {saved?.mcp_enabled && !dirty && !blocked && <div className="task-share">
        <span>只读 MCP · get_task_context</span>
        <code>{JSON.stringify({ task_id: saved.task_id })}</code>
        <button className="ghost small" disabled={busy} onClick={async () => {
          try {
            await navigator.clipboard.writeText(JSON.stringify({ task_id: saved.task_id }));
            setMessage("已复制 MCP 参数");
          } catch { setMessage("请手动复制任务编号。"); }
        }}>复制 MCP 参数</button>
      </div>}
      {confirmShare && !dirty && <div className="task-gap">
        持有任务编号且有相应权限的 MCP 客户端可以读取目标、关键词及当前证据。决策笔记不共享。
        <div className="task-actions">
          <button className="primary small" disabled={busy} onClick={() => void save(true)}>确认共享</button>
          <button className="ghost small" onClick={() => setConfirmShare(false)}>取消</button>
        </div>
      </div>}
      {confirmDelete && <div className="task-gap">
        删除任务会同时删除该任务的全部决策记录，不会删除知识库文件。
        <div className="task-actions">
          <button className="ghost small" disabled={busy} onClick={() => void remove()}>确认删除任务</button>
          <button className="ghost small" onClick={() => setConfirmDelete(false)}>取消</button>
        </div>
      </div>}
      {busy && <span role="status">正在处理…</span>}
      {message && <div role="status">{message}</div>}
      {(packet || blocked) && saved && !dirty && <TaskDecisions key={saved.task_id} saved={saved} history={history}
        busy={busy} packet={packet} onRecord={record} />}
      {packet && <>
        <header>
          <strong>{packet.evidence.length} 段原文 · {new Set(packet.evidence.map((e) => e.asset_id)).size} 份资料</strong>
          <button type="button" className="ghost small" onClick={copy}>复制任务资料</button>
        </header>
        {history.length > 0 && !dirty && <label className="task-check">
          <input type="checkbox" checked={includeNotes} onChange={(e) => setIncludeNotes(e.target.checked)} />
          复制时附带我的决策记录
        </label>}
        <span>{packet.meta.notice}</span>
        {!!packet.coverage?.length && <details className="task-coverage">
          <summary>按任务目标和关键词核对出处</summary>
          {packet.coverage.map((c) => <p key={c.topic}>
            {c.topic} · {c.documents} 份资料 · {c.references.map((n) => "[" + n + "]").join(" ") || "暂无片段"}
          </p>)}
        </details>}
        {packet.meta.retry_query && <span>已用精简目标补查 · {packet.meta.retry_query}</span>}
        {packet.missing_evidence.map((m) => <div className="task-gap" key={m.topic}>
          {m.reason === "budget" ? "受篇幅限制未收录" : "未找到可用片段"} · {m.topic}
        </div>)}
        {packet.evidence.map((e) => <article key={e.n}>
          <header>
            <strong>[{e.n}] {location(e)} {e.pending_update && " · 有更新待确认"}</strong>
            <button type="button" className="ghost small" onClick={() => onPreview({
              name: e.name, locationId: e.location_id, path: e.path, ext: e.ext.toLowerCase(),
            })}>查看原文</button>
          </header>
          <p>{e.snippet}</p>
          {e.topics.some((t) => t !== packet.goal) &&
            <span>匹配 · {e.topics.filter((t) => t !== packet.goal).join("、")}</span>}
        </article>)}
      </>}
    </section>
  );
}
