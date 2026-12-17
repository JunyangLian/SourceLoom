import { useEffect } from "react";
import type { SavedCheckpoint } from "./types";

interface HistoryProps {
  open: boolean;
  onClose: () => void;
  items: SavedCheckpoint[];
  total: number;
  loading: boolean;
  error: string;
  onLoadMore: () => void;
  onRetry: () => void;
}

export default function History({
  open,
  onClose,
  items,
  total,
  loading,
  error,
  onLoadMore,
  onRetry,
}: HistoryProps) {
  useEffect(() => {
    if (!open) return;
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
        aria-label="保存历史记录"
        onClick={(e) => e.stopPropagation()}
      >
        <div className="pa-row">
          <h3>保存历史（{total} 次）</h3>
          <button type="button" className="ghost small" onClick={onClose}>关闭</button>
        </div>
        <p className="pa-muted">
          历史检查点只读保存。若原文件后续被移除或改版，无法保证恢复已被清除的历史正文。
        </p>

        {error && (
          <div role="alert" className="pa-row">
            <span>{error}</span>
            <button type="button" className="ghost small" onClick={onRetry}>重试</button>
          </div>
        )}

        {loading && items.length === 0 && <p role="status">正在读取历史记录…</p>}

        <ul className="pa-history-list">
          {items.map((cp) => (
            <li key={cp.revision} className="pa-history-item">
              <div className="pa-row">
                <strong>第 {cp.revision} 次保存 · {cp.goal}</strong>
                <small>{cp.saved_at.slice(0, 19).replace("T", " ")}</small>
              </div>
              {cp.progress && <p>进度：{cp.progress}</p>}
              {cp.next_step && <p>下一步：{cp.next_step}</p>}
              {!!cp.evidence_refs.length && (
                <ul className="pa-history-refs">
                  {cp.evidence_refs.map((ref, idx) => (
                    <li key={`${ref.chunk_id}-${ref.start}-${idx}`}>
                      {ref.name || ref.location_id} · 版本 {ref.version_id} · 片段 {ref.chunk_id}
                      {ref.page ? ` · 第 ${ref.page} 页` : ""}
                      {ref.sheet ? ` · ${ref.sheet}` : ""}
                    </li>
                  ))}
                </ul>
              )}
              {!cp.evidence_refs.length && <small className="pa-muted">本次未附引用</small>}
            </li>
          ))}
        </ul>

        {items.length < total && (
          <button type="button" className="ghost small" disabled={loading} onClick={onLoadMore}>
            {loading ? "加载中…" : `加载更多历史（还有 ${total - items.length} 条）`}
          </button>
        )}
      </section>
    </div>
  );
}
