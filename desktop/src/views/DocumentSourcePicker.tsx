import { useEffect, useState } from "react";
import { api } from "../api";
import { FilePager, useFilePage } from "./FilePager";
import type { KnowledgeLibrary } from "../api";

export interface DocumentSource {
  text: string;
  title: string;
  locationId: string | null;
}

interface Props {
  ready?: boolean;
  text: string;
  title: string;
  rows?: number;
  placeholder?: string;
  onChange: (next: DocumentSource) => void;
}

/** 翻译页的输入来源：直接粘贴，或从知识库载入已解析正文。 */
export default function DocumentSourcePicker({
  ready = true,
  text,
  title,
  rows = 10,
  placeholder = "粘贴要处理的 Markdown 文本…",
  onChange,
}: Props) {
  const [mode, setMode] = useState<"paste" | "library">("paste");
  const [libraries, setLibraries] = useState<KnowledgeLibrary[]>([]);
  const [libraryId, setLibraryId] = useState("");
  const page = useFilePage(libraryId, true, ready && mode === "library");
  const files = page.items.filter((item) => item.status === "ingested");
  const [fileId, setFileId] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!ready || mode !== "library") return;
    void api.libraries().then((data) => {
      setLibraries(data.items);
      const first = data.items.find((item) => item.kind === "library") ?? data.items[0];
      setLibraryId((current) => data.items.some((item) => item.library_id === current)
        ? current : first?.library_id ?? "");
    }).catch((err) => setError(err instanceof Error ? err.message : String(err)));
  }, [ready, mode]);

  useEffect(() => {
    setFileId((id) => page.items.some((item) => item.location_id === id && item.status === "ingested")
      ? id : page.items.find((item) => item.status === "ingested")?.location_id ?? "");
  }, [page.items]);

  const loadDocument = async () => {
    if (!fileId) return;
    setLoading(true);
    setError(null);
    try {
      const document = await api.documentText(fileId, 200_000);
      onChange({ text: document.text, title: document.name, locationId: document.location_id });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  const selectedFile = files.find((item) => item.location_id === fileId) ?? null;

  return (
    <div className="source-picker">
      <div className="section-tabs" role="tablist" aria-label="输入来源">
        <button
          type="button"
          role="tab"
          aria-selected={mode === "paste"}
          className={`section-tab${mode === "paste" ? " active" : ""}`}
          onClick={() => setMode("paste")}
        >
          粘贴文本
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={mode === "library"}
          className={`section-tab${mode === "library" ? " active" : ""}`}
          onClick={() => setMode("library")}
        >
          从知识库选择
        </button>
      </div>

      {mode === "paste" ? (
        <textarea
          className="source-text"
          rows={rows}
          value={text}
          onChange={(event) => onChange({ text: event.target.value, title, locationId: null })}
          placeholder={placeholder}
        />
      ) : (
        <div className="source-picker-library">
          <label>
            知识库
            <select value={libraryId} onChange={(event) => { page.filter(""); setLibraryId(event.target.value); }}>
              {libraries.length === 0 && <option value="">暂无知识库</option>}
              {libraries.map((library) => (
                <option key={library.library_id} value={library.library_id}>
                  {library.name}（{library.file_count}）
                </option>
              ))}
            </select>
          </label>
          <input aria-label="筛选可翻译文件" placeholder="搜索文件名或路径" value={page.query}
            onChange={(event) => page.filter(event.target.value)} />
          <FilePager page={page} />
          {page.error && <div className="alert error">{page.error}</div>}
          <label>
            文件
            <select value={fileId} onChange={(event) => setFileId(event.target.value)}>
              {files.length === 0 && <option value="">暂无已解析文件</option>}
              {files.map((file) => (
                <option key={file.location_id} value={file.location_id}>
                  {file.name}
                </option>
              ))}
            </select>
          </label>
          <div className="source-picker-actions">
            <button
              type="button"
              className="ghost small"
              onClick={() => void loadDocument()}
              disabled={!fileId || loading}
            >
              {loading ? "载入中…" : "载入正文"}
            </button>
            <span className="muted small-text">
              {selectedFile
                ? `${selectedFile.chars.toLocaleString()} 字${selectedFile.rel_path ? ` · ${selectedFile.rel_path}` : ""}`
                : "选择知识库里的文件后载入"}
            </span>
          </div>
        </div>
      )}

      {title && (
        <div className="muted small-text">
          当前来源：{title}
          {text ? ` · ${text.length.toLocaleString()} 字` : ""}
        </div>
      )}
      {error && <div className="alert error">{error}</div>}
    </div>
  );
}
