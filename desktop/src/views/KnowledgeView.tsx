import { FormEvent, useCallback, useEffect, useState } from "react";
import { api } from "../api";
import type { AnswerSettings, IntelligenceStatus, KnowledgePage, KnowledgePack } from "../api";

const MODE_LABELS: Record<string, string> = {
  none: "软件本身（无生成式模型）",
  local: "软件 + 本地模型",
  external: "软件 + 外部大模型",
};

function itemText(item: Record<string, unknown>): string {
  for (const key of ["statement", "text", "label", "name", "title"]) {
    const value = item[key];
    if (typeof value === "string" && value.trim()) return value;
  }
  if (typeof item.status === "string") {
    return `${item.status} · ${String(item.count ?? "")}`;
  }
  return "";
}

export default function KnowledgeView({ embedded = false }: { embedded?: boolean }) {
  const [page, setPage] = useState<KnowledgePage | null>(null);
  const [pack, setPack] = useState<KnowledgePack | null>(null);
  const [query, setQuery] = useState("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [pageError, setPageError] = useState<string | null>(null);
  const [settings, setSettings] = useState<AnswerSettings | null>(null);
  const [intelligence, setIntelligence] = useState<IntelligenceStatus | null>(null);
  const [saveState, setSaveState] = useState<string | null>(null);

  const loadPage = useCallback(async () => {
    setPageError(null);
    try {
      setPage(await api.knowledgePage());
    } catch (err) {
      setPageError(err instanceof Error ? err.message : String(err));
    }
  }, []);

  useEffect(() => {
    void loadPage();
  }, [loadPage]);

  useEffect(() => {
    void (async () => {
      try {
        const [current, status] = await Promise.all([
          api.answerSettings(),
          api.intelligence(),
        ]);
        setSettings(current);
        setIntelligence(status);
      } catch {
        /* 设置读取失败不阻塞知识页 */
      }
    })();
  }, []);

  const saveSettings = async (event: FormEvent) => {
    event.preventDefault();
    if (!settings) return;
    setSaveState("保存中…");
    try {
      const saved = await api.saveAnswerSettings({
        provider: settings.provider,
        base_url: settings.base_url,
        model: settings.model,
        allow_cloud: settings.allow_cloud,
        ...(settings.api_key ? { api_key: settings.api_key } : {}),
      });
      setSettings({ ...saved, api_key: "" });
      setIntelligence(await api.intelligence());
      setSaveState("已保存");
    } catch (err) {
      setSaveState(err instanceof Error ? err.message : String(err));
    }
  };

  const submit = async (event: FormEvent) => {
    event.preventDefault();
    const text = query.trim();
    if (!text) return;
    setLoading(true);
    setError(null);
    try {
      setPack(await api.knowledgePack(text));
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="view">
      {!embedded && (
        <header className="view-head view-head-stack">
          <h1>知识库</h1>
          <p className="muted">
            浏览确定性知识页，或按问题取回知识包；每条结论都带可回溯的原子知识与原文证据。
          </p>
        </header>
      )}

      {settings ? (
        <section className="panel" aria-label="智能增强设置">
          <div className="panel-head">
            <h2>智能增强</h2>
            <span className="muted small-text">
              {intelligence ? MODE_LABELS[intelligence.mode] ?? intelligence.mode : "读取中…"}
            </span>
          </div>
          <form className="settings-grid" onSubmit={saveSettings}>
            <label>
              运行模式
              <select
                value={settings.provider}
                onChange={(event) =>
                  setSettings({ ...settings, provider: event.target.value as AnswerSettings["provider"] })
                }
              >
                <option value="extractive">软件本身（默认）</option>
                <option value="ollama">软件 + 本地模型</option>
                <option value="openai">软件 + 外部大模型</option>
              </select>
            </label>
            {settings.provider !== "extractive" ? (
              <>
                <label>
                  模型
                  <input
                    type="text"
                    value={settings.model}
                    onChange={(event) => setSettings({ ...settings, model: event.target.value })}
                  />
                </label>
                <label>
                  服务地址
                  <input
                    type="text"
                    value={settings.base_url}
                    placeholder={settings.provider === "ollama"
                      ? "http://127.0.0.1:11434"
                      : "https://api.openai.com/v1"}
                    onChange={(event) => setSettings({ ...settings, base_url: event.target.value })}
                  />
                </label>
                <label>
                  API Key
                  <input
                    type="password"
                    value={settings.api_key ?? ""}
                    placeholder={settings.has_key ? "已保存（留空不修改）" : "仅本地加密保存"}
                    onChange={(event) => setSettings({ ...settings, api_key: event.target.value })}
                  />
                </label>
                {settings.provider === "openai" ? (
                  <label className="checkbox-line">
                    <input
                      type="checkbox"
                      checked={settings.allow_cloud}
                      onChange={(event) =>
                        setSettings({ ...settings, allow_cloud: event.target.checked })
                      }
                    />
                    允许把必要证据发送给外部模型
                  </label>
                ) : null}
              </>
            ) : null}
            <div className="panel-actions">
              <button className="primary" type="submit">保存</button>
              {saveState ? <span className="muted small-text">{saveState}</span> : null}
            </div>
          </form>
          {intelligence ? (
            <p className="muted small-text">
              知识抽取：{intelligence.allowed_tasks.knowledge_extraction ? "允许" : "未启用"} ·
              项目策略：{intelligence.health.policy}
            </p>
          ) : null}
        </section>
      ) : null}

      <section className="panel">
        <div className="panel-head">
          <h2>知识包查询</h2>
          <span className="muted small-text">事实与原文分离，空结果不补造</span>
        </div>
        <form className="search-filters" onSubmit={submit}>
          <input
            type="text"
            value={query}
            placeholder="例如：质控后保留多少个样本"
            onChange={(event) => setQuery(event.target.value)}
            aria-label="知识包查询"
          />
          <button className="primary" type="submit" disabled={loading || !query.trim()}>
            {loading ? "查询中…" : "查询"}
          </button>
        </form>
        {error ? <div className="empty">{error}</div> : null}
        {pack ? (
          <div className="knowledge-pack">
            <p className="muted small-text">
              事实 {pack.facts.length} 条 · 原文陈述 {pack.source_statements.length} 条 ·
              证据 {pack.evidence.length} 条
            </p>
            {pack.facts.length === 0 ? (
              <div className="empty">没有可用的正式知识；这不代表库中没有相关原文。</div>
            ) : (
              <ul>
                {pack.facts.map((fact) => (
                  <li key={fact.atom_id}>
                    <div>{fact.statement}</div>
                    <span className="muted small-text">
                      {fact.knowledge_type} · {fact.verification_level}
                      {fact.unit ? ` · ${fact.unit}` : ""}
                    </span>
                  </li>
                ))}
              </ul>
            )}
            {pack.source_statements.length > 0 ? (
              <>
                <h3>原文陈述</h3>
                <ul>
                  {pack.source_statements.map((item, index) => (
                    <li key={`${item.atom_id}-${index}`}>{item.quote}</li>
                  ))}
                </ul>
              </>
            ) : null}
            {pack.evidence.length > 0 ? (
              <>
                <h3>原文证据</h3>
                <ul>
                  {pack.evidence.map((item, index) => (
                    <li key={`${item.name ?? "ev"}-${index}`}>
                      {item.name ?? item.path ?? "证据"}
                      {item.snippet ? `：${item.snippet.slice(0, 160)}` : ""}
                    </li>
                  ))}
                </ul>
              </>
            ) : null}
          </div>
        ) : null}
      </section>

      <section className="view-section" aria-label="知识页">
        <h2>知识页</h2>
        {pageError ? <div className="empty">{pageError}</div> : null}
        {page?.sections.map((section) => (
          <section className="panel" key={section.id}>
            <div className="panel-head">
              <h2>{section.title}</h2>
              <span className="muted small-text">{section.items.length} 条</span>
            </div>
            {section.items.length === 0 ? (
              <div className="empty">暂无内容</div>
            ) : (
              <ul>
                {section.items.slice(0, 50).map((item, index) => (
                  <li key={index}>{itemText(item)}</li>
                ))}
              </ul>
            )}
          </section>
        ))}
        {!page && !pageError ? <div className="empty">正在读取知识页…</div> : null}
      </section>
    </div>
  );
}
