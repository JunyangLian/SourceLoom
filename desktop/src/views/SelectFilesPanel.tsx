import { useCallback, useEffect, useMemo, useState } from "react";
import { api, formatSize, formatTime } from "../api";
import type { InventoryFacets, InventoryFile } from "../api";
import Icon from "../Icon";

const STATUS_LABEL: Record<InventoryFile["status"], string> = {
  discovered: "已发现",
  queued: "等待解析",
  ingested: "已入库",
  failed: "解析失败",
};

export default function SelectFilesPanel({
  sourceId,
  sourceLabel,
}: {
  sourceId: string;
  sourceLabel: string;
}) {
  const [facets, setFacets] = useState<InventoryFacets | null>(null);
  const [files, setFiles] = useState<InventoryFile[]>([]);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [currentSelected, setCurrentSelected] = useState<Set<string>>(new Set());
  const [query, setQuery] = useState("");
  const [ext, setExt] = useState("");
  const [dir, setDir] = useState("");
  const [onlyPending, setOnlyPending] = useState(false);
  const [loading, setLoading] = useState(false);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [listing, meta] = await Promise.all([
        api.inventoryFiles(sourceId, {
          q: query.trim() || undefined,
          ext: ext || undefined,
          subdir: dir || undefined,
          limit: 400,
        }),
        api.inventoryFacets(sourceId),
      ]);
      setFiles(listing.items);
      setFacets(meta);
      const selected = new Set(listing.items.filter((item) => item.selected)
        .map((item) => item.location_id));
      setChecked(selected);
      setCurrentSelected(selected);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, [dir, ext, query, sourceId]);

  useEffect(() => {
    void load();
  }, [load]);

  const visible = useMemo(
    () => (onlyPending ? files.filter((item) => !item.selected) : files),
    [files, onlyPending],
  );

  const pendingCount = facets?.summary.discovered ?? 0;
  const selectedCount = facets?.summary.selected ?? 0;

  const toggle = (locationId: string) => {
    setChecked((current) => {
      const next = new Set(current);
      if (next.has(locationId)) next.delete(locationId);
      else next.add(locationId);
      return next;
    });
    setNote(null);
  };

  const toggleAll = (value: boolean) => {
    setChecked((current) => {
      const next = new Set(current);
      for (const item of visible) {
        if (value) next.add(item.location_id);
        else next.delete(item.location_id);
      }
      return next;
    });
    setNote(null);
  };

  const changed = useMemo(() => {
    const toAdd = [...checked].filter((id) => !currentSelected.has(id));
    const toRemove = [...currentSelected].filter((id) => !checked.has(id));
    return { toAdd, toRemove };
  }, [checked, currentSelected]);

  const apply = async () => {
    if (!changed.toAdd.length && !changed.toRemove.length) {
      setNote("选择没有变化。");
      return;
    }
    setSaving(true);
    setError(null);
    setNote(null);
    try {
      if (changed.toAdd.length) {
        await api.selectFiles(sourceId, changed.toAdd, true);
      }
      if (changed.toRemove.length) {
        await api.selectFiles(sourceId, changed.toRemove, false);
      }
      setNote(
        `已更新「${sourceLabel}」：加入 ${changed.toAdd.length} 个、移出 ` +
        `${changed.toRemove.length} 个；只有勾选的文件会进入知识库。`,
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  return (
    <section className="panel inventory-panel">
      <div className="inventory-panel-head">
        <h3>按文件选择入库</h3>
        <span className="muted small-text">
          已发现 {facets?.summary.total ?? 0} · 已选 {selectedCount} · 待选 {pendingCount}
        </span>
      </div>
      <p className="muted small-text" style={{ marginTop: 0 }}>
        先轻量盘点，只有勾选的文件才会提取正文 / OCR / 建索引；未勾选文件仍保留在列表里。
      </p>

      <div className="inventory-file-filters">
        <input
          value={query}
          onChange={(event) => setQuery(event.target.value)}
          placeholder="按文件名或路径筛选"
          aria-label="筛选文件"
        />
        <select value={ext} onChange={(event) => setExt(event.target.value)} aria-label="按类型筛选">
          <option value="">全部类型</option>
          {(facets?.exts ?? []).map((item) => (
            <option key={item.ext} value={item.ext === "none" ? "" : item.ext}>
              {item.ext === "none" ? "无扩展名" : `.${item.ext}`} ({item.count})
            </option>
          ))}
        </select>
        <select value={dir} onChange={(event) => setDir(event.target.value)} aria-label="按子目录筛选">
          <option value="">全部目录</option>
          {(facets?.dirs ?? []).filter((item) => item.dir).map((item) => (
            <option key={item.dir} value={item.dir}>{item.dir} ({item.count})</option>
          ))}
        </select>
        <label className="inventory-pending-toggle">
          <input
            type="checkbox"
            checked={onlyPending}
            onChange={(event) => setOnlyPending(event.target.checked)}
          />
          只看未选
        </label>
        <button className="ghost small" disabled={loading} onClick={() => void load()}>
          {loading ? "读取中…" : "刷新"}
        </button>
      </div>

      {error && <div className="alert error">{error}</div>}

      <div className="inventory-bulk">
        <button className="ghost small" onClick={() => toggleAll(true)}>勾选当前列表</button>
        <button className="ghost small" onClick={() => toggleAll(false)}>取消当前列表</button>
        <span className="muted small-text">{visible.length} 个文件</span>
      </div>

      <div className="inventory-file-list">
        {visible.length === 0 && (
          <p className="muted small-text" style={{ padding: "12px 4px" }}>
            没有符合条件的文件。
          </p>
        )}
        {visible.map((item) => (
          <label key={item.location_id} className={`inventory-file${item.selected ? " selected" : ""}`}>
            <input
              type="checkbox"
              checked={checked.has(item.location_id)}
              onChange={() => toggle(item.location_id)}
            />
            <span className="inventory-file-main">
              <span className="inventory-file-name" title={item.path}>{item.name}</span>
              <span className="inventory-file-path" title={item.path}>{item.rel_path || item.path}</span>
            </span>
            <span className={`inventory-file-status ${item.status}`}>
              {STATUS_LABEL[item.status]}
            </span>
            <span className="inventory-file-meta">
              {formatSize(item.size)} · {formatTime(item.mtime)}
            </span>
          </label>
        ))}
      </div>

      <div className="inventory-actions">
        <span className="muted small-text">
          变更会立即保存；重扫、后台监听和重启后仍然有效。
        </span>
        <button
          className="primary small icon-label"
          disabled={saving || (!changed.toAdd.length && !changed.toRemove.length)}
          onClick={() => void apply()}
        >
          <Icon name="library" size={15} />
          {saving
            ? "保存中…"
            : changed.toAdd.length && !changed.toRemove.length
              ? `加入知识库（${changed.toAdd.length}）`
              : changed.toRemove.length && !changed.toAdd.length
                ? `移出知识库（${changed.toRemove.length}）`
                : changed.toAdd.length + changed.toRemove.length > 0
                  ? `更新选择（${changed.toAdd.length + changed.toRemove.length}）`
                  : "加入知识库"}
        </button>
      </div>
      {note && <div className="notice">{note}</div>}
    </section>
  );
}
