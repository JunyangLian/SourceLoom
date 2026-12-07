import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, formatSize, formatTime } from "../api";
import type { InventoryFile, KnowledgeLibrary, Source } from "../api";
import Icon from "../Icon";
import DocumentPreviewModal, { type PreviewTarget } from "./DocumentPreviewModal";

const STATUS_LABEL: Record<InventoryFile["status"], string> = {
  discovered: "待入库",
  queued: "处理中",
  ingested: "已入库",
  failed: "失败",
};

export default function InboxView() {
  const [source, setSource] = useState<Source | null>(null);
  const [libraries, setLibraries] = useState<KnowledgeLibrary[]>([]);
  const [target, setTarget] = useState("");
  const [files, setFiles] = useState<InventoryFile[]>([]);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [preview, setPreview] = useState<PreviewTarget | null>(null);
  const [previewHint, setPreviewHint] = useState<string | null>(null);
  const [retrying, setRetrying] = useState<string | null>(null);
  const timer = useRef<number | undefined>(undefined);

  const load = useCallback(async () => {
    setError(null);
    try {
      const listed = await api.sources();
      const inbox = listed.items.find((item) => item.kind === "inbox") ?? null;
      setSource(inbox);
      if (!inbox) {
        setFiles([]);
        return;
      }
      const data = await api.inventoryFiles(inbox.source_id, { limit: 400 });
      const items = [...data.items].sort((left, right) =>
        (right.first_seen_at ?? "").localeCompare(left.first_seen_at ?? ""));
      setFiles(items);
      setChecked(new Set(items
        .filter((item) => !item.selected && item.status === "discovered")
        .map((item) => item.location_id)));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  const loadLibraries = useCallback(async () => {
    try {
      const data = await api.libraries();
      const usable = data.items.filter((item) => item.can_add);
      setLibraries(usable);
      setTarget((current) => (
        current && usable.some((item) => item.library_id === current)
          ? current
          : usable.find((item) => item.is_default)?.library_id
            ?? usable[0]?.library_id
            ?? ""
      ));
    } catch {
      /* 知识库列表读取失败时仍可待在收件箱 */
    }
  }, []);

  useEffect(() => {
    void loadLibraries();
  }, [loadLibraries]);

  useEffect(() => {
    void load();
  }, [load]);

  // 有文件处于处理中时轮询刷新状态。
  useEffect(() => {
    window.clearInterval(timer.current);
    const processing = files.some((item) => item.status === "queued");
    if (processing || saving) {
      timer.current = window.setInterval(() => void load(), 2500);
    }
    return () => window.clearInterval(timer.current);
  }, [files, load, saving]);

  const pending = useMemo(
    () => files.filter((item) => item.status === "discovered"),
    [files],
  );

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
    setChecked(value ? new Set(pending.map((item) => item.location_id)) : new Set());
    setNote(null);
  };

  const apply = async () => {
    if (!source || checked.size === 0) return;
    if (!target) {
      setNote("请先选择要加入的知识库。");
      return;
    }
    const chosen = libraries.find((item) => item.library_id === target);
    setSaving(true);
    setError(null);
    setNote(null);
    try {
      if (chosen?.is_default) {
        const result = await api.selectFiles(source.source_id, [...checked], true);
        setNote(result.started
          ? `已加入 ${result.changed} 个文件，正在解析并建立索引。`
          : `已加入 ${result.changed} 个文件。`);
      } else {
        const result = await api.importLibraryLocations(target, [...checked]);
        setNote(
          `已把 ${result.moved} 个文件移入「${result.library_name}」，正在解析并建立索引。`,
        );
      }
      setChecked(new Set());
      await load();
      await loadLibraries();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(false);
    }
  };

  const retry = async (item: InventoryFile) => {
    if (!source) return;
    setRetrying(item.location_id);
    setError(null);
    try {
      await api.selectFiles(source.source_id, [item.location_id], true);
      setNote("已重新提交解析；同一文件仍只有一条入库记录。");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setRetrying(null);
    }
  };

  const openPreview = (item: InventoryFile) => {
    setPreview({
      name: item.name,
      locationId: item.location_id,
      path: item.path,
      ext: (item.ext || "").toLowerCase(),
    });
    setPreviewHint(
      item.status === "ingested"
        ? null
        : item.status === "failed"
          ? item.message || "该文件解析失败，加入知识库后可重试。"
          : "加入知识库并解析完成后，这里会显示提取的正文。",
    );
  };

  const closePreview = () => {
    setPreview(null);
    setPreviewHint(null);
  };

  return (
    <div className="view">
      <header className="view-head view-head-stack">
        <div>
          <p className="eyebrow">拖入资料 · 确认后入库</p>
          <h1>收件箱</h1>
          <p className="sub">
            从桌面拖给小精灵的文件会先保存在本地收件箱；勾选并加入知识库后，
            才会提取正文、按需 OCR 并建立索引。
          </p>
        </div>
      </header>

      {error && <div className="alert error">{error}</div>}
      {note && <div className="notice">{note}</div>}

      {!source && !loading && (
        <div className="empty">
          <div className="empty-title">还没有收件箱</div>
          <p>把图片或资料拖到桌面小精灵上，文件会先出现在这里。</p>
        </div>
      )}

      {source && (
        <>
          <section className="panel inventory-panel">
            <div className="inventory-panel-head">
              <h3>等待处理的资料</h3>
              <span className="muted small-text">
                位置：{source.root_uri}
              </span>
            </div>
            <p className="muted small-text" style={{ marginTop: 0 }}>
              未勾选的文件不会进入解析队列，也不会出现在检索、项目检索或 MCP 知识查询中。
            </p>

            <div className="inventory-bulk">
              <button
                className="ghost small"
                disabled={pending.length === 0}
                onClick={() => toggleAll(true)}
              >
                勾选全部待入库
              </button>
              <button className="ghost small" onClick={() => toggleAll(false)}>
                取消勾选
              </button>
              <button className="ghost small" disabled={loading} onClick={() => void load()}>
                {loading ? "读取中…" : "刷新"}
              </button>
              <span className="muted small-text">{checked.size} 个待加入</span>
            </div>

            {files.length === 0 && !loading ? (
              <p className="muted small-text" style={{ padding: "12px 4px" }}>
                收件箱是空的。把文件拖到桌面小精灵上即可收集。
              </p>
            ) : (
              <div className="inventory-file-list">
                {files.map((item) => {
                  const selectable = !item.selected && item.status === "discovered";
                  return (
                    <div
                      key={item.location_id}
                      className={`inventory-file${item.status === "ingested" ? " selected" : ""}`}
                    >
                      <input
                        type="checkbox"
                        aria-label={`选择 ${item.name}`}
                        checked={checked.has(item.location_id)}
                        disabled={!selectable}
                        onChange={() => toggle(item.location_id)}
                      />
                      <span className="inventory-file-main">
                        <span className="inventory-file-name" title={item.path}>{item.name}</span>
                        <span className="inventory-file-path" title={item.path}>
                          .{item.ext || "无扩展名"} · 收集于 {formatTime(item.first_seen_at)}
                        </span>
                      </span>
                      <span className={`inventory-file-status ${item.status}`}>
                        {STATUS_LABEL[item.status]}
                      </span>
                      <span className="inventory-file-meta">
                        {formatSize(item.size)}
                        {item.status === "failed" && item.message
                          ? ` · ${item.message}`
                          : item.status === "ingested" && item.chars > 0
                            ? ` · ${item.chars} 字`
                            : ""}
                      </span>
                      <button
                        className="ghost small"
                        onClick={() => void openPreview(item)}
                      >
                        预览
                      </button>
                      {item.status === "failed" && (
                        <button
                          className="ghost small"
                          disabled={retrying === item.location_id}
                          onClick={() => void retry(item)}
                        >
                          {retrying === item.location_id ? "重试中…" : "重试"}
                        </button>
                      )}
                    </div>
                  );
                })}
              </div>
            )}

            <div className="inventory-actions">
              <span className="muted small-text">
                收件箱里的副本会移入所选知识库；重复提交不会产生重复记录。
              </span>
              <div className="inbox-target">
                <label>
                  加入
                  <select
                    aria-label="选择知识库"
                    value={target}
                    disabled={saving || libraries.length === 0}
                    onChange={(event) => setTarget(event.target.value)}
                  >
                    {libraries.map((library) => (
                      <option key={library.library_id} value={library.library_id}>
                        {library.name}
                        {library.is_default ? "（默认）" : ""}
                      </option>
                    ))}
                  </select>
                </label>
                <button
                  className="primary small icon-label"
                  disabled={saving || checked.size === 0 || !target}
                  onClick={() => void apply()}
                >
                  <Icon name="library" size={15} />
                  {saving ? "提交中…" : `加入知识库${checked.size ? `（${checked.size}）` : ""}`}
                </button>
              </div>
            </div>
          </section>
        </>
      )}

      {preview && (
        <DocumentPreviewModal
          target={preview}
          extractedHint={previewHint}
          onClose={closePreview}
        />
      )}
    </div>
  );
}
