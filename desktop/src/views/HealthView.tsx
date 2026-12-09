import { useCallback, useEffect, useState } from "react";
import { api, formatTime } from "../api";
import type { MaintenanceInfo, UpdateOverview } from "../api";
import Icon from "../Icon";
import Toast from "./Toast";

export default function HealthView({ embedded = false, ready = true }: {
  embedded?: boolean;
  ready?: boolean;
}) {
  const [overview, setOverview] = useState<UpdateOverview | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);
  const [checking, setChecking] = useState(false);
  const [rebuilding, setRebuilding] = useState(false);
  const [retrying, setRetrying] = useState<string | null>(null);
  const [knowledge, setKnowledge] = useState<MaintenanceInfo["knowledge"] | null>(null);
  const [generating, setGenerating] = useState(false);
  const [derived, setDerived] = useState<{
    entities_stale: boolean;
    topics_stale: boolean;
    entities_built: boolean;
    topics_built: boolean;
  } | null>(null);
  const [organizing, setOrganizing] = useState(false);

  const load = useCallback(async () => {
    try {
      const data = await api.updatesOverview();
      setOverview(data);
      setError(null);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
    api
      .stats()
      .then((data) => {
        setKnowledge(data.maintenance.knowledge);
        setDerived(data.derived);
      })
      .catch(() => {
        setKnowledge(null);
        setDerived(null);
      });
  }, []);

  useEffect(() => {
    if (!ready) return undefined;
    void load();
    const timer = window.setInterval(load, 5000);
    return () => window.clearInterval(timer);
  }, [load, ready]);

  const auto = overview?.auto_parse ?? true;
  const paused = overview?.paused ?? false;
  const watcher = overview?.watch_enabled
    ? overview.watcher_running
      ? "监听运行中"
      : "监听未启动"
    : "实时监听已关闭";
  const summary = overview?.summary;

  const checkNow = async () => {
    setChecking(true);
    setError(null);
    setNote(null);
    try {
      const result = await api.checkUpdates();
      setNote(
        result.started.length
          ? `已开始检查 ${result.started.length} 个数据源。`
          : "没有可检查的数据源。",
      );
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setChecking(false);
    }
  };

  const rebuildFamilies = async () => {
    setRebuilding(true);
    setError(null);
    setNote(null);
    try {
      const result = await api.rebuildFamilies();
      setNote(
        result.state === "running"
          ? "已开始重建文档家族，完成后检索会自动按推荐版本归并。"
          : "文档家族正在重建中，请稍后再试。",
      );
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setRebuilding(false);
    }
  };

  const generateKnowledge = async () => {
    setGenerating(true);
    setError(null);
    setNote(null);
    try {
      await api.maintenance("knowledge");
      setNote("已开始生成衍生知识；随预算逐批完成，生成后自动参与检索。");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setGenerating(false);
    }
  };

  const organizeIndexes = async () => {
    setOrganizing(true);
    setError(null);
    setNote(null);
    try {
      await api.maintenance("organize");
      setNote("已开始重建实体与主题索引；完成后脏标记会自动清除。");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setOrganizing(false);
    }
  };

  const resume = async () => {
    try {
      await api.saveIngestSettings({ paused: false });
      await api.checkUpdates();
      setNote("已恢复自动解析。");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const retry = async (jobId: string) => {
    setRetrying(jobId);
    setError(null);
    try {
      await api.retryJob(jobId);
      setNote("已提交重试。");
      await load();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setRetrying(null);
    }
  };

  return (
    <div className="view">
      {embedded ? (
        <div className="section-toolbar">
          <span className="muted small-text">
            同步状态 · 解析队列 · 索引进度 · 失败重试
          </span>
          <div className="chip-row">
            <span className={`chip ${auto && !paused ? "ok" : "warn"}`}>
              {paused ? "自动解析已暂停" : auto ? "自动解析已开启" : "自动解析已关闭"}
            </span>
            <button
              className="ghost small"
              disabled={rebuilding}
              onClick={() => void rebuildFamilies()}
            >
              {rebuilding ? "提交中…" : "重建文档家族"}
            </button>
            <button className="ghost small icon-label" disabled={checking} onClick={() => void checkNow()}>
              <Icon name="refresh" size={14} />
              {checking ? "检查中…" : "立即检查"}
            </button>
          </div>
        </div>
      ) : (
        <header className="view-head">
          <div>
            <p className="eyebrow">持续更新</p>
            <h1>更新</h1>
            <p className="sub">
              监听授权目录，只解析新增或修改后的文件；已解析且未变化的文件不会重复处理。
            </p>
          </div>
          <div className="chip-row">
            <span className={`chip ${auto && !paused ? "ok" : "warn"}`}>
              {paused ? "自动解析已暂停" : auto ? "自动解析已开启" : "自动解析已关闭"}
            </span>
            <button
              className="ghost small"
              disabled={rebuilding}
              onClick={() => void rebuildFamilies()}
            >
              {rebuilding ? "提交中…" : "重建文档家族"}
            </button>
            <button className="ghost small icon-label" disabled={checking} onClick={() => void checkNow()}>
              <Icon name="refresh" size={14} />
              {checking ? "检查中…" : "立即检查"}
            </button>
          </div>
        </header>
      )}

      <Toast text={error || note} tone={error ? "error" : "info"} />
      {loading && !overview && <div className="notice">正在读取更新状态…</div>}

      <section className="panel update-control">
        <div className="update-control-main">
          <div>
            <h2>持续自动解析</h2>
            <p className="muted small-text">
              放入知识库的文件会自动完成初解析与深度解析；原文件未变化的条目直接跳过。
              开关与资源模式在「设置」里调整。
            </p>
          </div>
          <span className={`chip ${auto && !paused ? "ok" : "warn"}`}>
            {paused ? "自动解析已暂停" : auto ? "自动解析已开启" : "自动解析已关闭"}
          </span>
        </div>

        <div className="update-status-line">
          <span>{watcher}</span>
          <span>最近同步 {formatTime(overview?.last_sync_at ?? null)}</span>
          <span>数据源 {summary?.sources ?? 0} 个</span>
          {paused && (
            <button className="ghost small" onClick={() => void resume()}>
              恢复解析
            </button>
          )}
        </div>
      </section>

      <div className="inventory-summary">
        <div>
          <span>待初解析</span>
          <strong>{summary?.pending_l1 ?? 0}</strong>
        </div>
        <div>
          <span>待深度解析</span>
          <strong>{summary?.pending_l2 ?? 0}</strong>
        </div>
        <div>
          <span>24 小时已解析</span>
          <strong>{summary?.parsed_24h ?? 0}</strong>
        </div>
        <div>
          <span>失败记录</span>
          <strong>{summary?.failed ?? 0}</strong>
        </div>
      </div>

      <section className="panel update-control">
        <div className="update-control-main">
          <div>
            <h2>衍生知识（摘要 · 实体 · FAQ）</h2>
            <p className="muted small-text">
              解析完成后，已配置的生成模型会持续产出文档/家族摘要、实体关系与常用问答，
              用于回答跨片段与整体性问题；生成失败自动回退本地检索。
              今日额度 {knowledge?.budget.knowledge_used ?? 0} / {knowledge?.budget.knowledge_limit ?? "—"}。
            </p>
          </div>
          <button
            className="ghost small"
            disabled={generating}
            onClick={() => void generateKnowledge()}
          >
            {generating ? "提交中…" : "生成衍生知识"}
          </button>
        </div>
        <div className="inventory-summary">
          <div>
            <span>摘要</span>
            <strong>{knowledge?.summaries ?? 0}</strong>
          </div>
          <div>
            <span>实体</span>
            <strong>{knowledge?.entities ?? 0}</strong>
          </div>
          <div>
            <span>关系</span>
            <strong>{knowledge?.relations ?? 0}</strong>
          </div>
          <div>
            <span>问答</span>
            <strong>{knowledge?.questions ?? 0}</strong>
          </div>
          <div>
            <span>待生成</span>
            <strong>{knowledge?.pending ?? 0}</strong>
          </div>
          <div>
            <span>生成失败</span>
            <strong>{knowledge?.failed ?? 0}</strong>
          </div>
        </div>
      </section>

      <section className="panel update-control">
        <div className="update-control-main">
          <div>
            <h2>实体与主题索引</h2>
            <p className="muted small-text">
              正文变化后实体/主题索引会标记为落后；重建期间不会与扫描并发写库。
              {derived
                ? derived.entities_stale || derived.topics_stale
                  ? " 当前有索引落后，建议重建。"
                  : " 当前索引与正文一致。"
                : ""}
            </p>
          </div>
          <button
            className="ghost small"
            disabled={organizing}
            onClick={() => void organizeIndexes()}
          >
            {organizing ? "提交中…" : "重建实体与主题"}
          </button>
        </div>
        <div className="inventory-summary">
          <div>
            <span>实体索引</span>
            <strong>
              {derived
                ? derived.entities_stale
                  ? "待重建"
                  : derived.entities_built
                    ? "已就绪"
                    : "未构建"
                : "—"}
            </strong>
          </div>
          <div>
            <span>主题索引</span>
            <strong>
              {derived
                ? derived.topics_stale
                  ? "待重建"
                  : derived.topics_built
                    ? "已就绪"
                    : "未构建"
                : "—"}
            </strong>
          </div>
        </div>
      </section>

      {summary && summary.awaiting_policy > 0 && (
        <div className="notice">
          有 {summary.awaiting_policy} 个数据源尚未确认盘点策略；确认后才会进入自动解析。
        </div>
      )}

      <section className="panel inventory-panel">
        <div className="inventory-panel-head">
          <h3>最近解析活动</h3>
          <span className="muted small-text">只显示新增或修改后文件的处理记录</span>
        </div>
        {overview && overview.recent.length === 0 ? (
          <p className="muted">还没有解析记录。新增或修改文件后会自动出现在这里。</p>
        ) : (
          <ul className="update-list">
            {overview?.recent.map((item, index) => (
              <li
                key={`${item.path}-${item.stage}-${item.created_at}-${index}`}
                className="update-item"
              >
                <div className="update-item-main">
                  <div className="update-item-title">
                    <span className="update-item-name">{item.name ?? "—"}</span>
                    <span className="chip subtle">
                      {item.stage === "L2" ? "OCR" : "正文"}
                    </span>
                    <span className="chip">{item.source_label}</span>
                  </div>
                  <div className="update-item-meta">
                    {item.state === "ok" ? `${item.chars} 字` : item.state}
                    {" · "}
                    {formatTime(item.created_at)}
                  </div>
                </div>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="panel inventory-panel">
        <div className="inventory-panel-head">
          <h3>最近失败</h3>
          <span className="muted small-text">
            失败文件不会反复重试；可以从「知识库」移出后重新添加。
          </span>
        </div>
        {overview && overview.failures.length === 0 ? (
          <p className="muted">没有失败记录。</p>
        ) : (
          <ul className="update-list">
            {overview?.failures.map((item) => (
              <li key={item.job_id} className="update-item">
                <div className="update-item-main">
                  <div className="update-item-title">
                    <span className="update-item-name">{item.name ?? "—"}</span>
                    <span className="chip warn">
                      {item.stage === "l2" ? "OCR" : "正文"}
                    </span>
                    <span className="chip">{item.source_label}</span>
                  </div>
                  <div className="update-item-error">{item.error ?? "解析失败"}</div>
                  <div className="update-item-meta">
                    尝试 {item.attempts} 次 · {formatTime(item.updated_at)}
                  </div>
                </div>
                <button
                  className="ghost small"
                  disabled={retrying === item.job_id}
                  onClick={() => void retry(item.job_id)}
                >
                  {retrying === item.job_id ? "重试中…" : "重试"}
                </button>
              </li>
            ))}
          </ul>
        )}
      </section>

      <div className="notice">
        放入的文件会复制保存到拾源数据目录；解析结果只写入应用目录。关闭自动解析后，可到「设置」重新开启。
      </div>
    </div>
  );
}
