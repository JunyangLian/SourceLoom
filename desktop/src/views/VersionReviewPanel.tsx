import { useCallback, useEffect, useState } from "react";
import { api, formatSize, formatTime } from "../api";
import type { VersionCandidate } from "../api";

const STATE_LABEL: Record<string, string> = {
  observed: "已发现",
  pending: "待确认",
  preview: "准备预览",
  preview_ready: "可对比",
  confirming: "正在解析新版",
  awaiting_parse: "正在解析新版",
  confirmed: "已确认",
  later: "稍后处理",
  failed: "新版解析失败",
  resolved: "已处理",
};

export default function VersionReviewPanel() {
  const [items, setItems] = useState<VersionCandidate[]>([]);
  const [active, setActive] = useState<VersionCandidate | null>(null);
  const [history, setHistory] = useState<{
    version_id: string;
    date: string;
    size: number;
    is_current: boolean;
    state: string;
    parse_state: string | null;
    chars: number;
  }[]>([]);
  const [historyText, setHistoryText] = useState<{ id: string; text: string } | null>(null);
  const [loading, setLoading] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const result = await api.versionCandidates("active");
      setItems(result.items);
      // 轮询列表项不含 diff；只更新同一候选，避免覆盖当前打开的详情。
      setActive((prev) => {
        if (!prev) return prev;
        const fresh = result.items.find((item) => item.candidate_id === prev.candidate_id);
        if (!fresh) return null;
        return { ...prev, ...fresh, diff: prev.diff };
      });
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => void load(), 6000);
    return () => window.clearInterval(timer);
  }, [load]);

  const open = async (candidate: VersionCandidate) => {
    setError(null);
    setNote(null);
    setBusy(true);
    setHistoryText(null);
    try {
      const detail = await api.versionCandidate(candidate.candidate_id);
      setActive(detail);
      const assetId = detail.right.asset_id || detail.left.asset_id;
      const versions = await api.assetVersions(assetId);
      setHistory(versions.versions);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const act = async (action: "current" | "independent" | "later") => {
    if (!active) return;
    setBusy(true);
    setError(null);
    setNote(null);
    try {
      const result = await api.versionAction(active.candidate_id, action);
      setNote(result.message || (
        result.needs_parse
          ? "已确认，正在解析新版；解析成功后才会切换。"
          : action === "later" ? "已放到稍后处理。" : "已更新当前版。"
      ));
      await load();
      if (action !== "later") await open(active);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setBusy(false);
    }
  };

  const diff = active?.diff;

  return (
    <section className="panel family-panel version-panel">
      <div className="inventory-panel-head">
        <h3>待确认版本</h3>
        <div className="family-list-actions">
          <span className="muted small-text">{items.length} 个待处理</span>
          <button className="ghost small" disabled={loading} onClick={() => void load()}>
            {loading ? "刷新中…" : "刷新"}
          </button>
        </div>
      </div>
      <p className="muted small-text family-intro">
        新发现的文件或覆盖后的新版先进入这里；确认且解析成功后，检索和引用才会切换。
        解析失败时原当前版继续可用。
      </p>

      {error && <div className="alert error">{error}</div>}
      {note && <div className="notice">{note}</div>}

      {items.length === 0 ? (
        <p className="muted small-text">暂时没有待确认的新版。</p>
      ) : (
        <ul className="version-list">
          {items.map((item) => (
            <li key={item.candidate_id} className={`version-row${active?.candidate_id === item.candidate_id ? " active" : ""}`}>
              <div className="version-row-main">
                <div className="version-title">
                  <span className={`chip ${item.kind === "overwrite" ? "warn" : "accent"}`}>
                    {item.kind === "overwrite" ? "同路径覆盖" : "疑似新版"}
                  </span>
                  <strong>{item.right.name || item.left.name}</strong>
                  <span className="muted small-text">{STATE_LABEL[item.state] || item.state}</span>
                </div>
                <div className="version-meta">
                  <span title={item.left.path || ""}>原：{item.left.name} · {formatTime(item.left.date)}</span>
                  <span title={item.right.path || ""}>新：{item.right.name} · {formatTime(item.right.date)}</span>
                  {item.similarity != null && <span>相似度 {item.similarity}</span>}
                </div>
              </div>
              <button className="ghost small" disabled={busy} onClick={() => void open(item)}>
                查看差异
              </button>
            </li>
          ))}
        </ul>
      )}

      {active && (
        <div className="version-detail">
          <div className="version-detail-head">
            <div>
              <h4>{active.kind === "overwrite" ? "覆盖版本对比" : "相似文件对比"}</h4>
              <p className="muted small-text">
                左侧是知识库当前版，右侧是磁盘上发现的新版。
              </p>
            </div>
            <button className="ghost small" onClick={() => setActive(null)}>收起</button>
          </div>

          <div className="version-sides">
            <div>
              <span className="version-side-label">知识库当前版</span>
              <strong>{active.left.name}</strong>
              <span className="muted small-text">{active.left.path}</span>
              <span className="muted small-text">
                {formatTime(active.left.date)} · {formatSize(active.left.size)}
                {active.left.is_current ? " · 检索中" : ""}
              </span>
            </div>
            <div>
              <span className="version-side-label">磁盘上的新版</span>
              <strong>{active.right.name}</strong>
              <span className="muted small-text">{active.right.path}</span>
              <span className="muted small-text">
                {formatTime(active.right.date)} · {formatSize(active.right.size)}
                {active.right.parse_state === "ok" ? " · 已解析" : " · 待解析"}
              </span>
            </div>
          </div>

          {diff?.available ? (
            <div className="version-diff">
              <div className="version-diff-summary">
                <span>新增 {diff.summary?.added ?? 0}</span>
                <span>删除 {diff.summary?.removed ?? 0}</span>
                <span>近似修改 {diff.summary?.modified ?? 0}</span>
                <span>相同 {diff.summary?.shared ?? 0}</span>
              </div>
              {(diff.added ?? []).slice(0, 3).map((item) => (
                <div key={item.chunk_id} className="version-diff-item added">
                  <span>+ 第 {item.page ?? "?"} 页</span>
                  <p>{item.text}</p>
                </div>
              ))}
              {(diff.removed ?? []).slice(0, 3).map((item) => (
                <div key={item.chunk_id} className="version-diff-item removed">
                  <span>- 第 {item.page ?? "?"} 页</span>
                  <p>{item.text}</p>
                </div>
              ))}
              {(diff.modified ?? []).slice(0, 3).map((pair) => (
                <div key={pair.right.chunk_id} className="version-diff-item modified">
                  <span>≈ 相似度 {pair.similarity}</span>
                  <p>{pair.left.text}</p>
                  <p>{pair.right.text}</p>
                </div>
              ))}
            </div>
          ) : (
            <p className="muted small-text">{diff?.reason || "新版还没有可对比的正文。"}</p>
          )}

          <div className="version-actions">
            <button className="primary small" disabled={busy} onClick={() => void act("current")}>
              设为当前版
            </button>
            <button className="ghost small" disabled={busy} onClick={() => void act("independent")}>
              作为独立资料保留
            </button>
            <button className="ghost small" disabled={busy} onClick={() => void act("later")}>
              稍后处理
            </button>
          </div>

          <div className="version-history">
            <div className="inventory-panel-head">
              <h4>历史版本</h4>
              <span className="muted small-text">{history.length} 个版本</span>
            </div>
            {history.map((item) => (
              <div key={item.version_id} className="version-history-row">
                <span>{formatTime(item.date)}</span>
                <span>{formatSize(item.size)}</span>
                <span>{item.is_current ? "当前版" : STATE_LABEL[item.state] || item.state}</span>
                <button
                  className="ghost small"
                  onClick={() => void api.versionText(item.version_id).then((payload) =>
                    setHistoryText({ id: item.version_id, text: payload.text }))}
                >
                  查看内容
                </button>
              </div>
            ))}
            {historyText && (
              <pre className="version-history-text">{historyText.text.slice(0, 4000)}</pre>
            )}
          </div>
        </div>
      )}
    </section>
  );
}
