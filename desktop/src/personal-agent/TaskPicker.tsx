import { useEffect, useRef, useState } from "react";
import Icon from "../Icon";
import type { SavedTaskSummary } from "./types";

interface TaskPickerProps {
  open: boolean;
  onClose: () => void;
  tasks: SavedTaskSummary[];
  total: number;
  loading: boolean;
  error: string;
  query: string;
  onQueryChange: (q: string) => void;
  activeTaskId: string | null;
  onSelect: (taskId: string) => void;
  onLoadMore: () => void;
  onRetry: () => void;
}

export default function TaskPicker({
  open,
  onClose,
  tasks,
  total,
  loading,
  error,
  query,
  onQueryChange,
  activeTaskId,
  onSelect,
  onLoadMore,
  onRetry,
}: TaskPickerProps) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [localQ, setLocalQ] = useState(query);

  useEffect(() => {
    setLocalQ(query);
  }, [query]);

  useEffect(() => {
    if (!open) return;
    inputRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        e.stopPropagation();
        onClose();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onClose]);

  if (!open) return null;

  return (
    <div className="pa-drawer-backdrop" onClick={onClose}>
      <section
        className="pa-drawer"
        role="dialog"
        aria-label="我的任务列表"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="pa-row">
          <h3>我的任务（{total}）</h3>
          <button type="button" className="ghost small" onClick={onClose}>关闭</button>
        </div>

        <form
          className="pa-search-bar"
          onSubmit={(e) => {
            e.preventDefault();
            onQueryChange(localQ);
          }}
        >
          <input
            ref={inputRef}
            type="search"
            aria-label="按目标搜索任务"
            placeholder="搜索任务目标…"
            value={localQ}
            onChange={(e) => {
              const v = e.target.value;
              setLocalQ(v);
              onQueryChange(v);
            }}
          />
          {localQ && (
            <button
              type="button"
              className="ghost small"
              onClick={() => {
                setLocalQ("");
                onQueryChange("");
              }}
            >
              清空
            </button>
          )}
        </form>

        {error && (
          <div role="alert" className="pa-row">
            <span>{error}</span>
            <button type="button" className="ghost small" onClick={onRetry}>重试</button>
          </div>
        )}

        {!error && loading && tasks.length === 0 && (
          <p role="status">正在加载任务列表…</p>
        )}

        {!loading && !error && tasks.length === 0 && (
          <p className="pa-muted">
            {query ? "未找到匹配目标的任务。" : "暂无已保存任务。写下目标和进度后点击「保存进度」即可保留。"}
          </p>
        )}

        <ul className="pa-task-list">
          {tasks.map((item) => {
            const current = item.task_id === activeTaskId;
            return (
              <li key={item.task_id} className={`pa-task-item${current ? " active" : ""}`}>
                <button
                  type="button"
                  className="pa-task-select"
                  onClick={() => {
                    onSelect(item.task_id);
                    onClose();
                  }}
                >
                  <div className="pa-row">
                    <strong>{item.goal}</strong>
                    <span className="pa-badge">第 {item.revision} 次</span>
                  </div>
                  <div className="pa-task-meta">
                    <span>{item.source_label}</span>
                    <span>·</span>
                    <span>{item.ref_count} 条依据</span>
                    <span>·</span>
                    <span>{item.updated_at.slice(0, 16).replace("T", " ")}</span>
                  </div>
                  {item.next_step_summary && (
                    <div className="pa-task-next">下一步：{item.next_step_summary}</div>
                  )}
                </button>
              </li>
            );
          })}
        </ul>

        {tasks.length < total && (
          <div className="pa-row">
            <button
              type="button"
              className="ghost small"
              disabled={loading}
              onClick={onLoadMore}
            >
              <Icon name="refresh" size={14} />
              {loading ? "加载中…" : `加载更多（还有 ${total - tasks.length} 项）`}
            </button>
          </div>
        )}
      </section>
    </div>
  );
}
