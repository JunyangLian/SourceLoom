import { useEffect, useState } from "react";
import { rememberLocation } from "../activity";
import { api } from "../api";
import { chunkText } from "../chunkText";
import { openFile } from "../tauri";
import DocumentFacsimile from "./DocumentFacsimile";

const IMAGE_EXTS = new Set([
  "png", "jpg", "jpeg", "gif", "webp", "bmp", "svg", "ico", "avif",
]);
// 支持「版式译文」的图片（与核心 ocr.IMAGE_EXTS 一致）：文字由 OCR 识别。
const FACSIMILE_IMAGE_EXTS = new Set(["png", "jpg", "jpeg", "bmp", "tif", "tiff", "webp"]);
const AUDIO_EXTS = new Set(["mp3", "wav", "ogg", "oga", "m4a", "aac", "flac"]);
const VIDEO_EXTS = new Set(["mp4", "webm", "m4v", "ogv"]);
// 这些 Office 格式由本地核心转成安全 HTML 预览。
const OFFICE_EXTS = new Set([
  "docx", "docm", "xlsx", "xlsm", "xltx", "pptx", "pptm", "ppsx",
]);
const TEXT_EXTS = new Set([
  "md", "markdown", "txt", "log", "csv", "tsv", "json", "jsonc", "yaml",
  "yml", "toml", "html", "htm", "xml", "css", "scss", "less", "py", "pyi",
  "js", "jsx", "ts", "tsx", "vue", "svelte", "sql", "graphql", "gql",
  "ini", "cfg", "conf", "properties", "gradle", "rst", "tex", "bib",
  "sh", "bash", "zsh", "bat", "cmd", "ps1", "psm1",
  "java", "c", "cc", "cpp", "cxx", "h", "hpp", "go", "rs", "rb", "php",
  "swift", "kt", "kts", "scala", "r", "lua", "pl", "diff", "patch", "env",
]);
// 旧版二进制 Office / WPS 格式无法在浏览器里直接渲染。
const LEGACY_OFFICE_EXTS = new Set([
  "doc", "xls", "ppt", "wps", "et", "dps", "odt", "ods", "odp",
]);

export interface PreviewTarget {
  focus?: {
    page: number | null;
    sheet: string | null;
    snippet: string;
    match: string;
    asset_id?: string;
    version_id?: string;
    start?: number;
    end?: number;
    quote?: string;
  };
  name: string;
  locationId: string;
  path: string;
  ext: string;
}

function normalizeQuote(quote: string) {
  return (quote || "").replace(/\s+/g, " ").trim();
}

/** 按空白归一化后的引用定位原文起止位置，兼容摘录与正文换行差异。 */
function locateQuote(text: string, quote: string): { start: number; end: number } | null {
  const needle = normalizeQuote(quote);
  if (!text || !needle) return null;
  let norm = "";
  const map: number[] = [];
  let prevSpace = false;
  for (let index = 0; index < text.length; index += 1) {
    const ch = text[index];
    if (/\s/.test(ch)) {
      if (!prevSpace) {
        norm += " ";
        map.push(index);
        prevSpace = true;
      }
    } else {
      norm += ch;
      map.push(index);
      prevSpace = false;
    }
  }
  const idx = norm.indexOf(needle);
  if (idx < 0) return null;
  return { start: map[idx], end: map[idx + needle.length - 1] + 1 };
}

function renderHighlightedText(text: string, quote: string) {
  const range = locateQuote(text, quote);
  if (!range) return text;
  return (
    <>
      {text.slice(0, range.start)}
      <mark className="pa-preview-highlight">{text.slice(range.start, range.end)}</mark>
      {text.slice(range.end)}
    </>
  );
}

/** 预览头部只展示文件名，避免把本机绝对路径暴露到页面文本中。 */
function displayPath(path: string) {
  const trimmed = (path || "").trim();
  if (!trimmed) return "";
  if (/^[a-zA-Z]:[\\/]|^\\\\|^\//.test(trimmed)) {
    return trimmed.split(/[\\/]+/).filter(Boolean).pop() || "";
  }
  return trimmed;
}

/** 左右分栏的文件预览内容，弹窗和贴屏窗口共用。 */
export function DocumentPreviewContent({
  target,
  extractedHint = null,
}: {
  target: PreviewTarget;
  extractedHint?: string | null;
}) {
  const ext = (target.ext || "").toLowerCase();
  const [sourceMode, setSourceMode] = useState<
    "loading" | "image" | "pdf" | "text" | "audio" | "video" | "office"
    | "unsupported" | "error"
  >("loading");
  const [sourceUrl, setSourceUrl] = useState<string | null>(null);
  const [sourceText, setSourceText] = useState("");
  const [sourceError, setSourceError] = useState<string | null>(null);
  const [officeHtml, setOfficeHtml] = useState("");
  const [extractedText, setExtractedText] = useState("");
  const [extractedError, setExtractedError] = useState<string | null>(null);
  const [extracting, setExtracting] = useState(false);
  const [pane, setPane] = useState<"original" | "translated">("original");
  const [translatedText, setTranslatedText] = useState("");
  const [translating, setTranslating] = useState(false);
  const [translateProgress, setTranslateProgress] = useState<
    { done: number; total: number } | null
  >(null);
  const [translateError, setTranslateError] = useState<string | null>(null);
  // PDF 预览右侧的视图：纯文字提取结果，或保留原版式的整篇译文
  const [layoutView, setLayoutView] = useState(false);

  useEffect(() => {
    let alive = true;
    rememberLocation(target.locationId);
    setSourceMode("loading");
    setSourceUrl(null);
    setSourceText("");
    setSourceError(null);
    setOfficeHtml("");
    setExtractedText("");
    setExtractedError(null);
    setPane("original");
    setTranslatedText("");
    setTranslating(false);
    setTranslateProgress(null);
    setTranslateError(null);
    setLayoutView(false);

    if (OFFICE_EXTS.has(ext)) {
      setSourceMode("office");
      api.documentPreview(target.locationId)
        .then((data) => {
          if (alive) setOfficeHtml(data.html || "");
        })
        .catch((err) => {
          if (!alive) return;
          setSourceMode("error");
          setSourceError(err instanceof Error ? err.message : String(err));
        });
    } else {
      api.documentSourceBlob(target.locationId)
        .then(async (blob) => {
          if (!alive) return;
          if (IMAGE_EXTS.has(ext)) {
            setSourceMode("image");
            setSourceUrl(URL.createObjectURL(blob));
          } else if (ext === "pdf") {
            setSourceMode("pdf");
            setSourceUrl(URL.createObjectURL(blob));
          } else if (AUDIO_EXTS.has(ext)) {
            setSourceMode("audio");
            setSourceUrl(URL.createObjectURL(blob));
          } else if (VIDEO_EXTS.has(ext)) {
            setSourceMode("video");
            setSourceUrl(URL.createObjectURL(blob));
          } else if (TEXT_EXTS.has(ext)) {
            setSourceMode("text");
            const text = await blob.text();
            if (alive) setSourceText(text.slice(0, 20_000));
          } else {
            setSourceMode("unsupported");
          }
        })
        .catch((err) => {
          if (!alive) return;
          setSourceMode("error");
          setSourceError(err instanceof Error ? err.message : String(err));
        });
    }

    if (extractedHint) {
      setExtractedError(extractedHint);
      setExtracting(false);
    } else {
      setExtracting(true);
      api.documentText(target.locationId, 20_000)
        .then((data) => {
          if (alive) setExtractedText(data.text || "");
        })
        .catch((err) => {
          if (alive) setExtractedError(err instanceof Error ? err.message : String(err));
        })
        .finally(() => {
          if (alive) setExtracting(false);
        });
    }

    return () => {
      alive = false;
    };
  }, [target.locationId, target.ext, extractedHint]);

  useEffect(() => () => {
    if (sourceUrl) URL.revokeObjectURL(sourceUrl);
  }, [sourceUrl]);

  const translateExtracted = async () => {
    if (!extractedText.trim() || translating) return;
    const chunks = chunkText(extractedText);
    setTranslating(true);
    setTranslateError(null);
    setTranslatedText("");
    setTranslateProgress({ done: 0, total: chunks.length });
    setPane("translated");
    try {
      const outputs: string[] = [];
      for (let index = 0; index < chunks.length; index += 1) {
        const result = await api.translate({ text: chunks[index], direction: "en-zh" });
        outputs.push(result.text);
        setTranslatedText(outputs.join(""));
        setTranslateProgress({ done: index + 1, total: chunks.length });
      }
    } catch (err) {
      setTranslateError(err instanceof Error ? err.message : String(err));
    } finally {
      setTranslating(false);
      setTranslateProgress(null);
    }
  };

  const translatePercent = translateProgress && translateProgress.total > 0
    ? Math.round((translateProgress.done / translateProgress.total) * 100)
    : 0;

  return (
    <div className={`preview-split${layoutView ? " facsimile-mode" : ""}`}>
      <section className={`preview-pane${layoutView ? " facsimile-hidden" : ""}`}>
        <header>源文件</header>
        <div className="preview-pane-body">
          {sourceMode === "loading" && (
            <p className="muted small-text">正在读取源文件…</p>
          )}
          {sourceMode === "error" && <div className="alert error">{sourceError}</div>}
          {sourceMode === "image" && sourceUrl && (
            <img src={sourceUrl} alt={target.name} />
          )}
          {sourceMode === "pdf" && sourceUrl && (
            <iframe src={target.focus?.page ? sourceUrl + "#page=" + target.focus.page : sourceUrl} title="PDF 预览" />
          )}
          {sourceMode === "audio" && sourceUrl && (
            <audio controls src={sourceUrl}>
              当前环境不支持播放这个音频。
            </audio>
          )}
          {sourceMode === "video" && sourceUrl && (
            <video controls src={sourceUrl}>
              当前环境不支持播放这个视频。
            </video>
          )}
          {sourceMode === "office" && (
            officeHtml ? (
              <div
                className="office-preview"
                // 内容由本地核心生成，所有文档文本已转义。
                dangerouslySetInnerHTML={{ __html: officeHtml }}
              />
            ) : (
              <p className="muted small-text">正在生成预览…</p>
            )
          )}
          {sourceMode === "text" && <pre>{sourceText}</pre>}
          {sourceMode === "unsupported" && (
            <p className="muted small-text">
              {LEGACY_OFFICE_EXTS.has(ext)
                ? "旧版 Office / WPS 格式无法直接预览，可以点「打开原文件」，或另存为 docx / xlsx / pptx 后再试。"
                : "这种格式无法直接预览，可以点右上角「打开原文件」查看。"}
            </p>
          )}
        </div>
      </section>

      <section className={`preview-pane${layoutView ? " facsimile-wide" : ""}`}>
        <header className="preview-pane-head">
          <span>{layoutView ? "版式还原译文（左原文 · 右译文）" : "提取正文（Markdown）"}</span>
          <div className="preview-pane-actions">
            {(ext === "pdf" || FACSIMILE_IMAGE_EXTS.has(ext)) && (
              <div className="preview-view-switch" role="tablist" aria-label="右侧预览视图">
                <button role="tab" aria-selected={!layoutView}
                  className={layoutView ? "" : "active"}
                  onClick={() => setLayoutView(false)}>
                  提取正文
                </button>
                <button role="tab" aria-selected={layoutView}
                  className={layoutView ? "active" : ""}
                  onClick={() => setLayoutView(true)}>
                  版式译文
                </button>
              </div>
            )}
            {!layoutView && translatedText && !translating && (
              <button
                className="ghost small"
                onClick={() => setPane(pane === "original" ? "translated" : "original")}
              >
                {pane === "original" ? "查看中文译文" : "查看原文"}
              </button>
            )}
            {!layoutView && (
              <button
                className="ghost small"
                onClick={() => void translateExtracted()}
                disabled={translating || extracting || !extractedText.trim()
                  || Boolean(extractedError)}
                title="把提取正文翻译成中文（只翻译当前预览范围）"
              >
                {translating && translateProgress
                  ? `翻译中 ${translateProgress.done}/${translateProgress.total}`
                  : "翻译为中文"}
              </button>
            )}
          </div>
        </header>
        <div className="preview-pane-body">
          {target.focus && !layoutView && <div className="smart-preview">
            <strong>命中原文{target.focus.page ? " · 第 " + target.focus.page + " 页" : ""}
              {target.focus.sheet ? " · " + target.focus.sheet : ""}</strong>
            <p>{target.focus.snippet}</p>
          </div>}
          {!layoutView && target.focus && extractedText && (() => {
            const quote = target.focus.quote || target.focus.snippet || "";
            return quote && !locateQuote(extractedText, quote) ? (
              <p className="muted small-text pa-highlight-missing">原文已变更或移出，无法精确高亮</p>
            ) : null;
          })()}
          {layoutView ? (
            <DocumentFacsimile locationId={target.locationId} />
          ) : extracting ? (
            <p className="muted small-text">正在读取提取结果…</p>
          ) : extractedError ? (
            <p className="muted small-text">{extractedError}</p>
          ) : (
            <div className="preview-translate-wrap">
              {translateError && <div className="alert error">{translateError}</div>}
              {translating && translateProgress && (
                <div className="progress-bar" role="progressbar"
                  aria-valuenow={translatePercent}>
                  <span style={{ width: `${translatePercent}%` }} />
                </div>
              )}
              <pre>
                {pane === "translated"
                  ? (translatedText
                    || (translating ? "正在翻译…" : (translateError ? "" : "还没有译文。")))
                  : (extractedText
                    ? renderHighlightedText(
                        extractedText,
                        target.focus?.quote || target.focus?.snippet || "",
                      )
                    : "没有可预览的正文。")}
              </pre>
            </div>
          )}
        </div>
      </section>
    </div>
  );
}

export default function DocumentPreviewModal({
  target,
  extractedHint = null,
  onClose,
}: {
  target: PreviewTarget;
  /** 不会显示提取正文时的说明；为空表示读取解析结果。 */
  extractedHint?: string | null;
  onClose: () => void;
}) {
  useEffect(() => {
    const onKey = (event: KeyboardEvent) => {
      if (event.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [onClose]);

  return (
    <div className="family-modal-backdrop" role="presentation" onClick={onClose}>
      <div
        className="family-modal source-preview-modal"
        role="dialog"
        aria-modal="true"
        aria-label={`${target.name} 的预览`}
        onClick={(event) => event.stopPropagation()}
      >
        <div className="family-modal-head">
          <div>
            <h3>{target.name}</h3>
            <p className="muted small-text">{displayPath(target.path)}</p>
          </div>
          <div className="preview-head-actions">
            <button className="ghost small" onClick={() => void openFile(target.path)}>
              打开原文件
            </button>
            <button className="ghost small" onClick={onClose}>
              关闭
            </button>
          </div>
        </div>

        <DocumentPreviewContent target={target} extractedHint={extractedHint} />
      </div>
    </div>
  );
}
