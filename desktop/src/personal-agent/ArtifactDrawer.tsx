import { useState } from "react";
import { ApiError, paApi } from "./api";
import type { ArtifactExportResult, ArtifactFormat } from "./types";

interface ArtifactDrawerProps {
  conversationId: string;
  messageId: string;
  onClose: () => void;
}

const FORMATS: Array<{ key: ArtifactFormat; label: string; hint: string }> = [
  { key: "comparison_md", label: "对比矩阵 Markdown", hint: "可复制到笔记或汇报文档" },
  { key: "comparison_xlsx", label: "对比矩阵 Excel", hint: "带冻结首行、列宽与状态配色" },
  { key: "timeline_md", label: "决策演进时间线", hint: "按时间梳理引用与待补依据" },
  { key: "brief_html", label: "自包含核查简报 HTML", hint: "零外链、可直接双击打开或转发" },
];

function decodeBase64(base64: string): Uint8Array {
  const binary = atob(base64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

export default function ArtifactDrawer({ conversationId, messageId, onClose }: ArtifactDrawerProps) {
  const [format, setFormat] = useState<ArtifactFormat>("comparison_md");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [result, setResult] = useState<ArtifactExportResult | null>(null);

  async function handleGenerate(target: ArtifactFormat = format) {
    setFormat(target);
    setLoading(true);
    setError(null);
    try {
      const exported = await paApi.exportArtifact(conversationId, messageId, target);
      setResult(exported);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "导出成品失败，请重试。");
    } finally {
      setLoading(false);
    }
  }

  function handleSave() {
    if (!result) return;
    try {
      const blob = result.encoding === "base64"
        ? new Blob([decodeBase64(result.content_base64 || "").buffer as ArrayBuffer], { type: result.media_type })
        : new Blob([result.content_text || ""], { type: result.media_type });
      const url = URL.createObjectURL(blob);
      const link = document.createElement("a");
      link.href = url;
      link.download = result.filename;
      link.click();
      URL.revokeObjectURL(url);
    } catch {
      setError("保存文件失败，请先复制预览内容。");
    }
  }

  const activeMeta = FORMATS.find((f) => f.key === format);

  return (
    <div className="pa-artifact-backdrop" role="presentation" onClick={onClose}>
      <aside
        className="pa-artifact-drawer"
        role="dialog"
        aria-modal="true"
        aria-label="导出成品"
        onClick={(event) => event.stopPropagation()}
      >
        <header className="pa-row">
          <div>
            <h3>导出成品</h3>
            <small className="muted">{activeMeta?.hint}</small>
          </div>
          <button type="button" className="ghost small" onClick={onClose}>关闭</button>
        </header>

        <div className="pa-artifact-formats" role="tablist" aria-label="成品格式">
          {FORMATS.map((item) => (
            <button
              key={item.key}
              type="button"
              role="tab"
              aria-selected={format === item.key}
              className={format === item.key ? "ghost small is-active" : "ghost small"}
              onClick={() => setFormat(item.key)}
            >
              {item.label}
            </button>
          ))}
        </div>

        <div className="pa-actions">
          <button
            type="button"
            className="primary small"
            disabled={loading}
            onClick={() => void handleGenerate(format)}
          >
            {loading ? "生成中…" : "生成预览"}
          </button>
          <button
            type="button"
            className="ghost small"
            disabled={!result || loading}
            onClick={handleSave}
          >
            保存文件
          </button>
        </div>

        {error && <div className="alert error">{error}</div>}

        {result && (
          <div className="pa-artifact-preview" aria-label="成品预览">
            <div className="pa-row">
              <strong>{result.filename}</strong>
              <small className="muted">
                引用 {result.summary.citations} 条 · 缺口 {result.summary.gaps} 条
              </small>
            </div>
            {result.encoding === "base64" ? (
              <p className="muted small-text">
                已生成 Excel 工作簿（含“对比矩阵”与“生成摘要”工作表），点击“保存文件”导出。
              </p>
            ) : (
              <pre>{result.content_text}</pre>
            )}
          </div>
        )}
      </aside>
    </div>
  );
}
