import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { api, formatSize, formatTime } from "../api";
import type { InventoryFile, KnowledgeLibrary } from "../api";
import { pickFiles } from "../tauri";
import Icon from "../Icon";
import ConfirmDialog from "./ConfirmDialog";
import DocumentPreviewModal, { type PreviewTarget } from "./DocumentPreviewModal";
import DuplicateReviewPanel from "./DuplicateReviewPanel";
import LibraryUpdatesPanel from "./LibraryUpdatesPanel";
import Toast from "./Toast";

const STATUS_LABEL: Record<InventoryFile["status"], string> = {
  discovered: "待选",
  queued: "解析中",
  ingested: "已入库",
  failed: "失败",
};

interface Row extends InventoryFile {
  source_label: string;
}

export default function LibraryView({
  ready = true,
  visible = true,
}: {
  ready?: boolean;
  /** 页面当前是否显示；隐藏时不轮询，回来时静默刷新。 */
  visible?: boolean;
}) {
  const [libraries, setLibraries] = useState<KnowledgeLibrary[]>([]);
  const [active, setActive] = useState<KnowledgeLibrary | null>(null);
  const [rows, setRows] = useState<Row[]>([]);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [filesLoading, setFilesLoading] = useState(false);
  const [adding, setAdding] = useState(false);
  const [removing, setRemoving] = useState<string | null>(null);
  const [confirmRemove, setConfirmRemove] = useState<Row | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [preview, setPreview] = useState<{ name: string; text: string } | null>(null);
  const [previewTarget, setPreviewTarget] = useState<PreviewTarget | null>(null);
  const [previewHint, setPreviewHint] = useState<string | null>(null);
  const [loadingPreview, setLoadingPreview] = useState<string | null>(null);
  const [showCreate, setShowCreate] = useState(false);
  const [newName, setNewName] = useState("");
  const [creating, setCreating] = useState(false);
  const [tab, setTab] = useState<"files" | "updates" | "duplicates">("files");
  const [updateCount, setUpdateCount] = useState(0);
  const [duplicateCount, setDuplicateCount] = useState(0);
  const [retrying, setRetrying] = useState<string | null>(null);

  const notify = (text: string, tone: "info" | "error" = "info") => {
    if (tone === "error") {
      setError(text);
      return;
    }
    setError(null);
    setNotice(text);
  };

  const loadLibraries = useCallback(async (silent = false) => {
    if (!silent) setLoading(true);
    setError(null);
    try {
      const data = await api.libraries();
      setLibraries(data.items);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  const entered = useRef(false);

  // 首次进入显示加载态；之后每次回到本页只静默刷新库列表，不闪「读取中」。
  useEffect(() => {
    if (!ready || !visible) return;
    const first = !entered.current;
    entered.current = true;
    void loadLibraries(!first);
  }, [ready, visible, loadLibraries]);

  const loadFiles = useCallback(async (library: KnowledgeLibrary) => {
    setFilesLoading(true);
    setError(null);
    try {
      const data = await api.inventoryFiles(library.library_id, {
        selected: "1",
        limit: 500,
      });
      setRows(data.items
        .filter((item) => item.status !== "discovered")
        .map((item) => ({ ...item, source_label: library.name }))
        .sort((left, right) =>
          (right.first_seen_at ?? right.mtime ?? "").localeCompare(
            left.first_seen_at ?? left.mtime ?? "",
          )));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setFilesLoading(false);
    }
  }, []);

  // 打开某个知识库后每 5 秒刷新文件状态；页面隐藏时不轮询，回来时立即刷新一次。
  useEffect(() => {
    if (!active || !ready || !visible) return undefined;
    void loadFiles(active);
    const timer = window.setInterval(() => void loadFiles(active), 5000);
    return () => window.clearInterval(timer);
  }, [active, ready, visible, loadFiles]);

  const refreshAll = async () => {
    if (!active) return;
    await loadFiles(active);
    await loadLibraries();
  };

  const openLibrary = (library: KnowledgeLibrary) => {
    setActive(library);
    setRows([]);
    setQuery("");
    setNotice(null);
    setError(null);
    setTab("files");
    setUpdateCount(library.update_count ?? 0);
    setDuplicateCount(0);
  };

  const back = () => {
    setActive(null);
    setRows([]);
    setPreview(null);
    void loadLibraries();
  };

  const createLibrary = async () => {
    if (!newName.trim()) return;
    setCreating(true);
    setError(null);
    setNotice(null);
    try {
      const created = await api.createLibrary(newName.trim());
      setNewName("");
      setShowCreate(false);
      await loadLibraries();
      openLibrary(created);
      setNotice("知识库已创建，可以添加文件了。");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setCreating(false);
    }
  };

  const renameLibrary = async (library: KnowledgeLibrary) => {
    const next = window.prompt("新的知识库名称", library.name)?.trim();
    if (!next || next === library.name) return;
    setError(null);
    try {
      await api.renameLibrary(library.library_id, next);
      await loadLibraries();
      if (active?.library_id === library.library_id) {
        setActive({ ...library, name: next });
      }
      setNotice("名称已更新。");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const deleteLibrary = async (library: KnowledgeLibrary) => {
    const confirmed = window.confirm(
      `删除知识库「${library.name}」？\n\n` +
      `其中 ${library.file_count} 个文件和全部索引会被删除，原始文件（如果还有）不受影响。`,
    );
    if (!confirmed) return;
    setError(null);
    try {
      await api.deleteLibrary(library.library_id);
      if (active?.library_id === library.library_id) setActive(null);
      await loadLibraries();
      setNotice("知识库已删除。");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const addFiles = async () => {
    if (!active) return;
    const picked = await pickFiles();
    if (!picked.length) return;
    setAdding(true);
    setError(null);
    setNotice(null);
    try {
      const result = await api.addLibraryFiles(active.library_id, picked);
      const failed = result.items.filter((item) => item.status === "failed");
      setNotice(
        result.collected
          ? `已保存并放入 ${result.collected} 个文件，正在自动深度解析。`
          : failed[0]?.message || "没有可放入的文件。",
      );
      if (!result.collected && failed.length) setError(failed[0].message);
      await loadFiles(active);
      await loadLibraries();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setAdding(false);
    }
  };

  const removeFile = async () => {
    if (!active || !confirmRemove) return;
    const row = confirmRemove;
    setRemoving(row.location_id);
    setError(null);
    try {
      await api.removeLibraryFiles(active.library_id, [row.location_id]);
      setConfirmRemove(null);
      await loadFiles(active);
      await loadLibraries();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setRemoving(null);
    }
  };

  const retryFile = async (row: Row) => {
    if (!active || !row.job_id) return;
    setRetrying(row.location_id);
    setError(null);
    setNotice(null);
    try {
      const result = await api.retryJob(row.job_id);
      notify(result.state === "ok" ? "已重新解析成功。" : "已重试，仍未解析成功。",
             result.state === "ok" ? "info" : "error");
      await loadFiles(active);
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    } finally {
      setRetrying(null);
    }
  };

  const open = async (row: Row) => {
    if (row.status !== "ingested") {
      setPreview({
        name: row.name,
        text: row.status === "failed"
          ? "该文件解析失败，暂无正文。可在文件列表里点「重试」，或检查原文件是否损坏。"
          : "该文件还在解析中，稍后再打开就会显示正文。",
      });
      return;
    }
    setLoadingPreview(row.location_id);
    try {
      const data = await api.documentText(row.location_id, 40_000);
      setPreview({ name: row.name, text: data.text || "没有可预览的正文。" });
    } catch (err) {
      setPreview({
        name: row.name,
        text: err instanceof Error ? err.message : String(err),
      });
    } finally {
      setLoadingPreview(null);
    }
  };

  const filtered = useMemo(() => {
    const needle = query.trim().toLowerCase();
    if (!needle) return rows;
    return rows.filter((item) =>
      item.name.toLowerCase().includes(needle)
      || item.path.toLowerCase().includes(needle));
  }, [query, rows]);

  const openSplitPreview = (item: Row) => {
    setPreviewTarget({
      name: item.name,
      locationId: item.location_id,
      path: item.path,
      ext: (item.ext || "").toLowerCase(),
    });
    setPreviewHint(
      item.status === "ingested"
        ? null
        : item.status === "failed"
          ? item.message || "该文件解析失败，可在文件列表里点「重试」。"
          : "该文件还在解析中，稍后再预览就会显示提取的正文。",
    );
  };

  if (active) {
    const ingested = rows.filter((item) => item.status === "ingested").length;
    const parsing = rows.filter((item) => item.status === "queued").length;
    const failed = rows.filter((item) => item.status === "failed").length;
    return (
      <div className="view">
        <header className="view-head">
          <div>
            <button className="ghost small" onClick={back}>← 返回知识库</button>
            <h1 style={{ marginTop: 12 }}>{active.name}</h1>
            <p className="sub">
              {active.kind === "legacy"
                ? "历史文件夹资料：只读展示已入库文件，不再支持往原目录放入新文件。"
                : "文件复制保存在拾源数据目录；放入后自动深度解析，可随时打开或移出。"}
            </p>
          </div>
          <div className="sprite-footer-actions">
            <button className="ghost small" disabled={filesLoading} onClick={() => void loadFiles(active)}>
              {filesLoading ? "读取中…" : "刷新"}
            </button>
            {active.can_add && (
              <button
                className="primary icon-label"
                disabled={adding}
                onClick={() => void addFiles()}
              >
                <Icon name="plus" size={16} />
                {adding ? "正在放入…" : "添加文件"}
              </button>
            )}
          </div>
        </header>

        <div className="section-toolbar">
          <span className="muted small-text">
            共 {rows.length} 个文件 · 已入库 {ingested} · 解析中 {parsing} · 失败 {failed}
          </span>
        </div>

        <Toast text={error || notice} tone={error ? "error" : "info"} />

        <div className="section-tabs" role="tablist" aria-label="知识库视图">
          <button
            type="button"
            role="tab"
            aria-selected={tab === "files"}
            className={`section-tab${tab === "files" ? " active" : ""}`}
            onClick={() => setTab("files")}
          >
            文件
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "updates"}
            className={`section-tab${tab === "updates" ? " active" : ""}`}
            onClick={() => setTab("updates")}
          >
            文件更新
            {updateCount > 0 && <span className="tab-badge">{updateCount}</span>}
          </button>
          <button
            type="button"
            role="tab"
            aria-selected={tab === "duplicates"}
            className={`section-tab${tab === "duplicates" ? " active" : ""}`}
            onClick={() => setTab("duplicates")}
          >
            疑似重复
            {duplicateCount > 0 && <span className="tab-badge">{duplicateCount}</span>}
          </button>
        </div>

        {tab === "files" && (
          <>
        <div className="inventory-file-filters">
          <input
            value={query}
            onChange={(event) => setQuery(event.target.value)}
            placeholder="按文件名或路径筛选"
            aria-label="筛选知识库文件"
          />
        </div>

        {filtered.length === 0 && !filesLoading ? (
          error ? (
            <div className="empty">
              <div className="empty-title">读取知识库失败</div>
              <p>{error}</p>
              <button className="ghost small" onClick={() => void loadFiles(active)}>
                重试
              </button>
            </div>
          ) : (
            <div className="empty">
              <div className="empty-title">这个知识库还是空的</div>
              <p>
                点「添加文件」选择文档，或把图片、PDF、文档拖到桌面小精灵上；
                放入后会自动解析并进入检索。
              </p>
            </div>
          )
        ) : (
          <div className="inventory-file-list">
            {filtered.map((item) => (
              <div
                key={item.location_id}
                className={`inventory-file${item.status === "ingested" ? " selected" : ""}`}
              >
                <span className="inventory-file-main">
                  <span className="inventory-file-name" title={item.path}>{item.name}</span>
                  <span className="inventory-file-path" title={item.path}>
                    {item.rel_path || item.path}
                  </span>
                </span>
                <span className={`inventory-file-status ${item.status}`}>
                  {STATUS_LABEL[item.status]}
                </span>
                <span className="inventory-file-meta">
                  {formatSize(item.size)} · {formatTime(item.first_seen_at ?? item.mtime)}
                </span>
                {item.status === "failed" && item.message && (
                  <span className="inventory-file-failure" title={item.message}>
                    {item.message}
                  </span>
                )}
                {item.status === "failed" && item.job_id && (
                  <button
                    className="ghost small"
                    disabled={retrying === item.location_id}
                    onClick={() => void retryFile(item)}
                  >
                    {retrying === item.location_id ? "重试中…" : "重试"}
                  </button>
                )}
                <button
                  className="ghost small"
                  title="按页查看版面与正文"
                  onClick={() => openSplitPreview(item)}
                >
                  预览
                </button>
                <button
                  className="ghost small"
                  title="查看提取出的纯文本"
                  disabled={loadingPreview === item.location_id}
                  onClick={() => void open(item)}
                >
                  {loadingPreview === item.location_id ? "读取中…" : "正文"}
                </button>
                <button
                  className="ghost small danger"
                  disabled={removing === item.location_id}
                  onClick={() => setConfirmRemove(item)}
                >
                  {removing === item.location_id ? "移出中…" : "移出"}
                </button>
              </div>
            ))}
          </div>
        )}
          </>
        )}

        {tab === "updates" && (
          <LibraryUpdatesPanel
            libraryId={active.library_id}
            ready={ready}
            visible={visible}
            onNotify={notify}
            onCount={setUpdateCount}
            onChanged={() => void refreshAll()}
          />
        )}

        {tab === "duplicates" && (
          <DuplicateReviewPanel
            sourceId={active.library_id}
            ready={ready}
            onNotify={notify}
            onCount={setDuplicateCount}
            onChanged={() => void refreshAll()}
          />
        )}

        {preview && (
          <div
            className="version-history"
            role="dialog"
            aria-label={`${preview.name} 的正文预览`}
          >
            <div className="inventory-panel-head">
              <h4>{preview.name}</h4>
              <button className="ghost small" onClick={() => setPreview(null)}>关闭</button>
            </div>
            <pre className="version-history-text">{preview.text.slice(0, 8000)}</pre>
          </div>
        )}

        {previewTarget && (
          <DocumentPreviewModal
            target={previewTarget}
            extractedHint={previewHint}
            onClose={() => {
              setPreviewTarget(null);
              setPreviewHint(null);
            }}
          />
        )}

        {confirmRemove && (
          <ConfirmDialog
            title={`从「${active.name}」移出文件`}
            name={confirmRemove.name}
            path={confirmRemove.path}
            description={active.kind === "legacy"
              ? "该文件会从知识库与检索中删除索引记录；原目录里的文件不受影响。"
              : "该文件会从知识库与检索中彻底删除，拾源保存的副本也会一并删除；"
                + "你的原始文件不受影响，也不会退回收件箱。"}
            confirmLabel="移出"
            busyLabel="移出中…"
            busy={removing === confirmRemove.location_id}
            onCancel={() => {
              if (!removing) setConfirmRemove(null);
            }}
            onConfirm={() => void removeFile()}
          />
        )}
      </div>
    );
  }

  return (
    <div className="view">
      <header className="view-head view-head-stack">
        <div>
          <p className="eyebrow">多个知识库 · 各自收集与解析</p>
          <h1>知识库</h1>
          <p className="sub">
            按主题新建多个知识库，把文件分别放进去；每个知识库独立解析，
            检索时可只选某个知识库，文件会复制保存到拾源数据目录。
          </p>
        </div>
      </header>

      <div className="section-toolbar">
        <span className="muted small-text">共 {libraries.length} 个知识库</span>
        <button
          className="primary icon-label"
          onClick={() => {
            setNewName("");
            setShowCreate(true);
          }}
        >
          <Icon name="plus" size={16} />
          新建知识库
        </button>
      </div>

      {showCreate && (
        <div
          className="family-modal-backdrop"
          role="presentation"
          onClick={() => setShowCreate(false)}
        >
          <div
            className="family-modal create-modal"
            role="dialog"
            aria-modal="true"
            aria-label="新建知识库"
            onClick={(event) => event.stopPropagation()}
            onKeyDown={(event) => {
              if (event.key === "Escape") setShowCreate(false);
            }}
          >
            <div className="family-modal-head">
              <div>
                <h3>新建知识库</h3>
                <p className="muted small-text">给这个知识库起一个容易辨认的名称。</p>
              </div>
            </div>
            <form
              className="create-modal-body"
              onSubmit={(event) => {
                event.preventDefault();
                void createLibrary();
              }}
            >
              <label>
                知识库名称
                <input
                  value={newName}
                  autoFocus
                  maxLength={30}
                  placeholder="例如：黄斑蓝子鱼研究"
                  aria-label="知识库名称"
                  onChange={(event) => setNewName(event.target.value)}
                />
              </label>
              <div className="create-modal-actions">
                <button
                  className="ghost small"
                  type="button"
                  onClick={() => setShowCreate(false)}
                >
                  取消
                </button>
                <button
                  className="primary small"
                  type="submit"
                  disabled={creating || !newName.trim()}
                >
                  {creating ? "创建中…" : "创建"}
                </button>
              </div>
            </form>
          </div>
        </div>
      )}

      <Toast text={error || notice} tone={error ? "error" : "info"} />

      {libraries.length === 0 && !loading ? (
        error ? (
          <div className="empty">
            <div className="empty-title">读取知识库失败</div>
            <p>{error}</p>
            <button className="ghost small" onClick={() => void loadLibraries()}>
              重试
            </button>
          </div>
        ) : (
          <div className="empty">
            <div className="empty-title">还没有知识库</div>
            <p>先新建一个知识库，再把文件放进去；不同主题的资料互不干扰。</p>
          </div>
        )
      ) : (
        <ul className="source-list">
          {libraries.map((library) => (
            <li key={library.library_id} className="source-card">
              <div className="source-main">
                <div className="source-title">
                  <span className="source-label">{library.name}</span>
                  {library.is_default && <span className="chip subtle">默认</span>}
                  {library.kind === "legacy" && <span className="chip warn">历史资料</span>}
                  {library.kind === "library" && <span className="chip ok">知识库</span>}
                </div>
                <div className="source-path" title={library.path}>{library.path}</div>
                <div className="source-stats">
                  <span>{library.file_count} 个文件</span>
                  <span>{library.char_count} 字</span>
                  <span>更新于 {formatTime(library.updated_at)}</span>
                </div>
              </div>
              <div className="source-actions">
                <button className="primary small" onClick={() => openLibrary(library)}>
                  打开
                </button>
                {library.can_delete && (
                  <button className="ghost small" onClick={() => void renameLibrary(library)}>
                    重命名
                  </button>
                )}
                {library.can_delete && (
                  <button className="ghost small danger" onClick={() => void deleteLibrary(library)}>
                    删除
                  </button>
                )}
              </div>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
