import { useCallback, useEffect, useMemo, useState } from "react";
import { api, formatSize, formatTime } from "../api";
import type { IngestRecord, InventoryFile, KnowledgeLibrary, Source } from "../api";
import Icon from "../Icon";
import ConfirmDialog from "./ConfirmDialog";
import DocumentPreviewModal, { type PreviewTarget } from "./DocumentPreviewModal";
import Toast from "./Toast";
import { FilePager, useFilePage } from "./FilePager";

function Thumbnail({ item }: { item: InventoryFile }) {
  const [url, setUrl] = useState("");
  useEffect(() => {
    let alive = true;
    let src = "";
    if (/^(png|jpeg|jpg|gif|webp|bmp|tiff?)$/i.test(item.ext)) {
      void api.thumbnail(item.location_id).then((image) => {
        if (alive) {
          src = URL.createObjectURL(image);
          setUrl(src);
        }
      }).catch(() => undefined);
    }
    return () => {
      alive = false;
      if (src) URL.revokeObjectURL(src);
    };
  }, [item.location_id, item.ext]);
  return url ? <img src={url} alt={item.name} /> : <span>{item.ext.toUpperCase() || "文件"}</span>;
}

const STATUS_LABEL: Record<InventoryFile["status"], string> = {
  discovered: "待入库",
  queued: "处理中",
  ingested: "已入库",
  failed: "失败",
};

export default function InboxView({
  ready = true,
  visible = true,
}: {
  ready?: boolean;
  /** 页面当前是否显示；隐藏时不轮询，回来时静默刷新。 */
  visible?: boolean;
}) {
  const [source, setSource] = useState<Source | null>(null);
  const [libraries, setLibraries] = useState<KnowledgeLibrary[]>([]);
  const [target, setTarget] = useState("");
  const page = useFilePage(source?.source_id ?? "", false, ready && visible);
  const files = page.items;
  const [grid, setGrid] = useState(false);
  const [discard, setDiscard] = useState<InventoryFile | null>(null);
  const [records, setRecords] = useState<IngestRecord[]>([]);
  const [checked, setChecked] = useState<Set<string>>(new Set());
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [preview, setPreview] = useState<PreviewTarget | null>(null);
  const [previewHint, setPreviewHint] = useState<string | null>(null);
  const [retrying, setRetrying] = useState<string | null>(null);
  const [removingRecord, setRemovingRecord] = useState<string | null>(null);
  const [confirmRecord, setConfirmRecord] = useState<IngestRecord | null>(null);
  const load = useCallback(async () => {
    setError(null);
    try {
      const [listed, history] = await Promise.all([api.sources(), api.ingestRecords(30)]);
      setSource(listed.items.find((item) => item.kind === "inbox") ?? null);
      setRecords(history.items);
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
    if (!ready || !visible) return;
    void loadLibraries();
    void load();
  }, [ready, visible, load, loadLibraries]);

  useEffect(() => {
    if (!ready || !visible || (source && !records.some((item) => item.status === "processing"))) return;
    const timer = window.setInterval(() => void load(), 3000);
    return () => window.clearInterval(timer);
  }, [visible, ready, source, records, load]);

  const refresh = async () => {
    await Promise.all([load(), loadLibraries(), page.load()]);
    window.dispatchEvent(new Event("shiyuan:activity"));
  };

  const discardFile = async () => {
    if (!discard) return;
    setSaving(true);
    try {
      const result = await api.discardPending([discard.location_id]);
      setChecked((current) => {
        const next = new Set(current);
        next.delete(discard.location_id);
        return next;
      });
      setNote(result.files_failed ? "记录已移除，磁盘上的副本清理失败。" : "已丢弃收件箱副本。");
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setDiscard(null);
      setSaving(false);
    }
  };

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
    setChecked((current) => value
      ? new Set([...current, ...pending.map((item) => item.location_id)])
      : new Set());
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
          `已把 ${result.moved} 个文件移入「${result.library_name}」，正在解析并建立索引。`
          + (result.skipped ? "另有 " + result.skipped + " 份已处理或不可用。" : ""),
        );
      }
      setChecked(new Set());
      await refresh();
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
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setRetrying(null);
    }
  };

  const removeRecord = async () => {
    if (!confirmRecord) return;
    const { library_id: libraryId, location_id: locationId } = confirmRecord;
    if (!libraryId || !locationId) return;
    const record = confirmRecord;
    setRemovingRecord(record.record_id);
    setError(null);
    try {
      await api.removeLibraryFiles(libraryId, [locationId]);
      setConfirmRecord(null);
      await refresh();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setRemovingRecord(null);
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
      item.status === "ingested" || item.chars > 0
        ? null
        : item.status === "failed"
          ? item.message || "该文件解析失败，加入知识库后可重试。"
          : "正在提取正文，稍后刷新即可预览；加入知识库后会进入检索。",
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
          <p className="eyebrow">拖入资料 · 立即解析 · 确认后入库</p>
          <h1>收件箱</h1>
        </div>
      </header>

      <Toast text={error || note} tone={error ? "error" : "info"} />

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
                {page.total} 个待处理
              </span>
            </div>
            <p className="muted small-text" style={{ marginTop: 0 }}>
              可先预览，再勾选要加入知识库的资料。待处理文件不参与检索。
            </p>

            <div className="inventory-bulk">
              <button
                className="ghost small"
                disabled={pending.length === 0}
                onClick={() => toggleAll(true)}
              >
                勾选本页
              </button>
              <button className="ghost small" onClick={() => toggleAll(false)}>
                取消勾选
              </button>
              <button className="ghost small" disabled={loading} onClick={() => void refresh()}>
                {loading ? "读取中…" : "刷新"}
              </button>
              <button className="ghost small" aria-pressed={grid} onClick={() => setGrid(!grid)}>
                {grid ? "列表" : "缩略图"}
              </button>
              <span className="muted small-text">已选 {checked.size} 个</span>
            </div>

            <FilePager page={page} />
            {page.error && <div className="alert error">{page.error}</div>}
            {files.length === 0 && !loading && !page.loading && !page.error ? (
              error ? (
                <div className="empty">
                  <div className="empty-title">读取收件箱失败</div>
                  <p>{error}</p>
                  <button className="ghost small" onClick={() => void refresh()}>
                    重试
                  </button>
                </div>
              ) : (
                <p className="muted small-text" style={{ padding: "12px 4px" }}>
                  收件箱是空的。把文件拖到桌面小精灵上即可收集。
                </p>
              )
            ) : (
              <div key={page.offset} className={grid ? "inventory-file-list inbox-grid" : "inventory-file-list"}>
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
                        disabled={!selectable || saving}
                        onChange={() => toggle(item.location_id)}
                      />
                      {grid && (
                        <button className="inbox-thumbnail" onClick={() => openPreview(item)}
                          aria-label={"查看 " + item.name}>
                          <Thumbnail item={item} />
                        </button>
                      )}
                      <span className="inventory-file-main">
                        <span className="inventory-file-name" title={item.path}>{item.name}</span>
                        <span className="inventory-file-path" title={item.path}>
                          .{item.ext || "无扩展名"} · 收集于 {formatTime(item.first_seen_at)}
                        </span>
                      </span>
                      <span className={`inventory-file-status ${item.status}`}>
                        {item.status === "discovered" && item.chars > 0
                          ? "已解析 · 待入库"
                          : STATUS_LABEL[item.status]}
                      </span>
                      <span className="inventory-file-meta">
                        {formatSize(item.size)}
                        {item.status === "failed" && item.message
                          ? ` · ${item.message}`
                          : item.chars > 0
                            ? ` · ${item.chars} 字`
                            : ""}
                      </span>
                      <button
                        className="ghost small"
                        onClick={() => void openPreview(item)}
                      >
                        预览
                      </button>
                      <button className="ghost small danger" disabled={saving}
                        onClick={() => setDiscard(item)}>丢弃</button>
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
                {libraries.find((item) => item.library_id === target)?.is_default
                  ? "加入后即可在默认知识库中检索。"
                  : "收件箱里的副本会移入所选知识库；重复提交不会产生重复记录。"}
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

          {records.length > 0 && (
            <section className="panel inventory-panel">
              <div className="inventory-panel-head">
                <h3>入库记录</h3>
                <span className="muted small-text">
                  最近 {records.length} 条 · 成功/失败以解析结果为准
                </span>
              </div>
              <div className="inventory-file-list">
                {records.map((record) => (
                  <div key={record.record_id} className="inventory-file">
                    <span
                      className={`inventory-file-status ${
                        record.status === "success"
                          ? "ingested"
                          : record.status === "failed"
                            ? "failed"
                            : "queued"
                      }`}
                    >
                      {record.status === "success"
                        ? "入库成功"
                        : record.status === "failed"
                          ? "入库失败"
                          : "处理中"}
                    </span>
                    <span className="inventory-file-main">
                      <span className="inventory-file-name" title={record.path ?? record.name}>
                        {record.name}
                      </span>
                      <span className="inventory-file-path">
                        {record.library_name || "默认知识库"}
                        {record.message ? ` · ${record.message}` : ""}
                      </span>
                    </span>
                    <span className="inventory-file-meta">
                      {record.chars > 0 ? `${record.chars} 字 · ` : ""}
                      入库于 {formatTime(record.created_at)}
                    </span>
                    {record.library_id && record.location_id && (
                      <button
                        className="ghost small danger"
                        disabled={removingRecord === record.record_id}
                        onClick={() => setConfirmRecord(record)}
                      >
                        {removingRecord === record.record_id ? "移出中…" : "移出"}
                      </button>
                    )}
                  </div>
                ))}
              </div>
            </section>
          )}
        </>
      )}

      {preview && (
        <DocumentPreviewModal
          target={preview}
          extractedHint={previewHint}
          onClose={closePreview}
        />
      )}

      {discard && (
        <ConfirmDialog title="丢弃这份资料？" name={discard.name}
          description="将删除拾源保存的副本和预览。由剪贴板创建的内容可能只有这一份。"
          confirmLabel="丢弃" busyLabel="丢弃中…" busy={saving}
          onCancel={() => setDiscard(null)} onConfirm={() => void discardFile()} />
      )}

      {confirmRecord && (
        <ConfirmDialog
          title={`从「${confirmRecord.library_name || "知识库"}」移出文件`}
          name={confirmRecord.name}
          path={confirmRecord.path}
          description={"文件会从知识库与检索中彻底删除，拾源保存的副本也会一并删除；"
            + "原始文件不受影响，也不会退回收件箱。"}
          confirmLabel="移出"
          busyLabel="移出中…"
          busy={removingRecord === confirmRecord.record_id}
          onCancel={() => {
            if (!removingRecord) setConfirmRecord(null);
          }}
          onConfirm={() => void removeRecord()}
        />
      )}
    </div>
  );
}
