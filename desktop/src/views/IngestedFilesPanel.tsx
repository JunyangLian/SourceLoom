import { useCallback, useEffect, useMemo, useState } from "react";
import { api, formatSize, formatTime } from "../api";
import type { InventoryFile } from "../api";
import Toast from "./Toast";

const STATUS_LABEL: Record<InventoryFile["status"], string> = {
  discovered: "待选",
  queued: "处理中",
  ingested: "已入库",
  failed: "失败",
};

interface Row extends InventoryFile {
  source_label: string;
}

export default function IngestedFilesPanel() {
  const [rows, setRows] = useState<Row[]>([]);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [preview, setPreview] = useState<{ name: string; text: string } | null>(null);
  const [loadingPreview, setLoadingPreview] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const listed = await api.sources();
      const sources = listed.items;
      const results = await Promise.all(sources.map(async (source) => {
        const data = await api.inventoryFiles(source.source_id, {
          selected: "1", limit: 300,
        });
        return data.items.map((item) => ({ ...item, source_label: source.label }));
      }));
      const merged = results.flat()
        .filter((item) => item.status !== "discovered")
        .sort((left, right) => (right.mtime ?? "").localeCompare(left.mtime ?? ""));
      setRows(merged);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return rows;
    return rows.filter((item) =>
      item.name.toLowerCase().includes(needle)
      || item.path.toLowerCase().includes(needle)
      || item.source_label.toLowerCase().includes(needle));
  }, [query, rows]);

  const openPreview = async (item: Row) => {
    if (item.status !== "ingested") {
      setPreview({ name: item.name, text: "该文件还没有完成入库，暂无可预览正文。" });
      return;
    }
    setLoadingPreview(item.location_id);
    try {
      const data = await api.documentText(item.location_id, 20_000);
      setPreview({ name: item.name, text: data.text || "没有可预览的正文。" });
    } catch (err) {
      setPreview({
        name: item.name,
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setLoadingPreview(null);
    }
  };

  return (
    <section className="panel inventory-panel" aria-label="已入库文件">
      <div className="inventory-panel-head">
        <h3>已入库文件</h3>
        <span className="muted small-text">{rows.length} 个已选文件</span>
      </div>
      <div className="inventory-file-filters">
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="按文件名、路径或来源筛选"
          aria-label="筛选已入库文件"
        />
        <button className="ghost small" disabled={loading} onClick={() => void load()}>
          {loading ? "读取中…" : "刷新"}
        </button>
      </div>

      <Toast text={error} tone="error" />

      {!loading && visible.length === 0 ? (
        <p className="muted small-text" style={{ padding: "12px 4px" }}>
          还没有已入库文件。在「文件夹」里盘点并勾选，或从收件箱加入知识库。
        </p>
      ) : (
        <div className="inventory-file-list">
          {visible.map((item) => (
            <div key={item.location_id} className={`inventory-file${item.status === "ingested" ? " selected" : ""}`}>
              <span className="inventory-file-main">
                <span className="inventory-file-name" title={item.path}>{item.name}</span>
                <span className="inventory-file-path" title={item.path}>
                  {item.source_label} · {item.rel_path || item.path}
                </span>
              </span>
              <span className={`inventory-file-status ${item.status}`}>
                {STATUS_LABEL[item.status]}
              </span>
              <span className="inventory-file-meta">
                {formatSize(item.size)} · {formatTime(item.mtime)}
              </span>
              <button
                className="ghost small"
                disabled={loadingPreview === item.location_id}
                onClick={() => void openPreview(item)}
              >
                {loadingPreview === item.location_id ? "读取中…" : "预览"}
              </button>
            </div>
          ))}
        </div>
      )}

      {preview && (
        <div className="version-history">
          <div className="inventory-panel-head">
            <h4>{preview.name}</h4>
            <button className="ghost small" onClick={() => setPreview(null)}>关闭</button>
          </div>
          <pre className="version-history-text">{preview.text.slice(0, 4000)}</pre>
        </div>
      )}
    </section>
  );
}
