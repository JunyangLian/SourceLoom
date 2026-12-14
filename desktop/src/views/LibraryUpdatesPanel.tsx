import { useCallback, useEffect, useState } from "react";
import { api, formatSize, formatTime } from "../api";
import type { OriginUpdate, VersionDiff } from "../api";

const STATE_LABEL: Record<string, string> = {
  pending: "来源已更新",
  confirming: "正在解析新版本",
  failed: "新版解析失败",
  resolved: "已处理",
};

interface Props {
  libraryId: string;
  ready?: boolean;
  /** 所在页面当前是否显示；隐藏时不轮询，回来时刷新一次。 */
  visible?: boolean;
  onNotify?: (text: string, tone?: "info" | "error") => void;
  onCount?: (count: number) => void;
  onChanged?: () => void;
}

/**
 * 知识库「文件更新」：来源文件被修改后，在这里决定用新版本、两份都保留或保持旧版。
 * 确认前库内副本不动；点开差异才会只读解析来源文件。
 */
export default function LibraryUpdatesPanel({
  libraryId,
  ready = true,
  visible = true,
  onNotify,
  onCount,
  onChanged,
}: Props) {
  const [items, setItems] = useState<OriginUpdate[]>([]);
  const [active, setActive] = useState<OriginUpdate | null>(null);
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
  const [checking, setChecking] = useState(false);
  const [busy, setBusy] = useState(false);

  const notify = (text: string, tone: "info" | "error" = "info") => {
    onNotify?.(text, tone);
  };

  const load = useCallback(async () => {
    setLoading(true);
    try {
      const result = await api.libraryUpdates(libraryId);
      setItems(result.items);
      onCount?.(result.count);
      setActive((prev) => {
        if (!prev) return prev;
        const fresh = result.items.find((item) => item.candidate_id === prev.candidate_id);
        if (!fresh) return null;
        return { ...prev, ...fresh, diff: prev.diff };
      });
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    } finally {
      setLoading(false);
    }
  }, [libraryId]);

  useEffect(() => {
    if (!ready || !visible) return undefined;
    void load();
    const timer = window.setInterval(() => void load(), 6000);
    return () => window.clearInterval(timer);
  }, [ready, visible, load]);

  const check = async () => {
    setChecking(true);
    try {
      const result = await api.checkLibraryUpdates(libraryId);
      notify(result.changed
        ? `检查完成：${result.changed} 个来源文件有更新。`
        : "检查完成：暂时没有发现来源文件更新。");
      await load();
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    } finally {
      setChecking(false);
    }
  };

  const open = async (item: OriginUpdate) => {
    setBusy(true);
    setHistoryText(null);
    try {
      const detail = await api.libraryUpdateDetail(libraryId, item.candidate_id, true);
      setActive(detail);
      const assetId = detail.right.asset_id || detail.left.asset_id;
      const versions = await api.assetVersions(assetId);
      setHistory(versions.versions);
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    } finally {
      setBusy(false);
    }
  };

  const act = async (action: "adopt" | "keep_both" | "dismiss") => {
    if (!active) return;
    setBusy(true);
    try {
      const result = await api.libraryUpdateAction(
        libraryId, active.candidate_id, action, active.diff?.fingerprint);
      if (action === "adopt") {
        notify(result.state === "resolved"
          ? "已切换到新版本；旧版本仍保留在版本历史里。"
          : result.message || "新版本解析失败，原版本继续可用。",
          result.state === "resolved" ? "info" : "error");
      } else if (action === "keep_both") {
        notify(result.state === "resolved"
          ? "已另存为「更新版」，两份文件都会参与检索。"
          : result.message || "另存失败，原文件未受影响。",
          result.state === "resolved" ? "info" : "error");
      } else {
        notify("已保留旧版，本次更新不再提醒。");
      }
      setActive(null);
      await load();
      onChanged?.();
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    } finally {
      setBusy(false);
    }
  };

  const diff: VersionDiff | undefined = active?.diff;
  const origin = active?.origin ?? null;

  return (
    <section className="panel version-panel" aria-label="文件更新">
      <div className="inventory-panel-head">
        <h3>文件更新</h3>
        <div className="family-list-actions">
          <span className="muted small-text">{items.length} 个待处理</span>
          <button className="ghost small" disabled={checking} onClick={() => void check()}>
            {checking ? "检查中…" : "立即检查"}
          </button>
          <button className="ghost small" disabled={loading} onClick={() => void load()}>
            {loading ? "刷新中…" : "刷新"}
          </button>
        </div>
      </div>
      <p className="muted small-text family-intro">
        放入知识库时会记下文件在你磁盘上的原始位置；源文件被修改后在这里提醒你。
        点「查看差异」才会读取源文件，确认前库内副本不会变化。
      </p>

      {items.length === 0 ? (
        <p className="muted small-text">暂时没有发现来源文件更新。</p>
      ) : (
        <ul className="version-list">
          {items.map((item) => {
            const info = item.origin;
            return (
              <li
                key={item.candidate_id}
                className={`version-row${active?.candidate_id === item.candidate_id ? " active" : ""}`}
              >
                <div className="version-row-main">
                  <div className="version-title">
                    <span className={`chip ${item.state === "failed" ? "warn" : "accent"}`}>
                      {STATE_LABEL[item.state] || item.state}
                    </span>
                    <strong>{info?.name || item.left.name || "来源文件"}</strong>
                  </div>
                  <div className="version-meta">
                    <span title={info?.path || ""}>来源：{info?.path || "未记录"}</span>
                    <span>
                      库内版本 {formatTime(item.left.date)} · {formatSize(item.left.size)}
                    </span>
                    {info && (
                      <span>
                        源文件 {formatTime(info.last_change_at)} · {formatSize(info.baseline.size)}
                        {info.state !== "active" && info.state !== "renamed"
                          ? "（暂时不可访问）"
                          : ""}
                      </span>
                    )}
                  </div>
                  {item.error && <p className="muted small-text">{item.error}</p>}
                </div>
                <button className="ghost small" disabled={busy} onClick={() => void open(item)}>
                  查看差异
                </button>
              </li>
            );
          })}
        </ul>
      )}

      {active && (
        <div className="version-detail">
          <div className="version-detail-head">
            <div>
              <h4>与来源文件对比</h4>
              <p className="muted small-text">
                左侧是知识库当前使用的版本，右侧是磁盘上检测到的来源文件。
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
              <span className="version-side-label">来源文件</span>
              <strong>{origin?.name || active.right.name}</strong>
              <span className="muted small-text">{origin?.path}</span>
              <span className="muted small-text">
                {formatTime(origin?.last_change_at ?? active.right.date)}
                {" · "}{formatSize(origin?.baseline.size ?? active.right.size)}
                {origin && origin.state !== "active" && origin.state !== "renamed"
                  ? " · 暂时不可访问"
                  : ""}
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
              {(diff.added ?? []).slice(0, 3).map((item, index) => (
                <div key={`added-${index}`} className="version-diff-item added">
                  <span>+ 第 {item.page ?? "?"} 页</span>
                  <p>{item.text}</p>
                </div>
              ))}
              {(diff.removed ?? []).slice(0, 3).map((item, index) => (
                <div key={`removed-${index}`} className="version-diff-item removed">
                  <span>- 第 {item.page ?? "?"} 页</span>
                  <p>{item.text}</p>
                </div>
              ))}
              {(diff.modified ?? []).slice(0, 3).map((pair, index) => (
                <div key={`modified-${index}`} className="version-diff-item modified">
                  <span>≈ 相似度 {pair.similarity}</span>
                  <p>{pair.left.text}</p>
                  <p>{pair.right.text}</p>
                </div>
              ))}
            </div>
          ) : (
            <p className="muted small-text">{diff?.reason || "暂时无法读取正文差异。"}</p>
          )}

          <div className="version-actions">
            <button className="ghost small" disabled={busy} onClick={() => void open(active)}>
              重新查看差异
            </button>
            <button className="primary small" disabled={busy || !diff?.fingerprint} onClick={() => void act("adopt")}>
              使用新版本
            </button>
            <button className="ghost small" disabled={busy || !diff?.fingerprint} onClick={() => void act("keep_both")}>
              两份都保留
            </button>
            <button className="ghost small" disabled={busy} onClick={() => void act("dismiss")}>
              保持旧版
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
