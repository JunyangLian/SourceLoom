import { useEffect, useMemo, useState, type ReactNode } from "react";
import { api, formatTime } from "../api";
import type {
  RedactionMappingItem,
  RedactionResult,
  RedactionSession,
  RedactionSettings,
  RedactionTerm,
} from "../api";
import DocumentSourcePicker from "./DocumentSourcePicker";
import Toast from "./Toast";

const DETECTORS: { key: string; label: string }[] = [
  { key: "id_card", label: "身份证" },
  { key: "phone", label: "手机号" },
  { key: "email", label: "邮箱" },
  { key: "bank_card", label: "银行卡" },
  { key: "uscc", label: "统一社会信用代码" },
  { key: "passport", label: "护照" },
  { key: "plate", label: "车牌" },
  { key: "name", label: "姓名" },
];

const NAME_MODES = [
  { value: "standard", label: "标准（标签 + 称谓 + 人名词性）" },
  { value: "conservative", label: "保守（只认标签与称谓）" },
  { value: "manual", label: "仅词库（不猜人名）" },
];

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function highlightPlaceholders(
  text: string,
  style: "bracket" | "plain",
  labels: string[],
) {
  if (style === "plain" && labels.length === 0) return [text];
  const pattern = style === "bracket"
    ? /【[^【】\n]{1,24}】/g
    : new RegExp(`(?:${labels.map(escapeRegExp).join("|")})\\d+`, "g");
  const nodes: ReactNode[] = [];
  let last = 0;
  let index = 0;
  for (const match of text.matchAll(pattern)) {
    const start = match.index ?? 0;
    if (start > last) nodes.push(text.slice(last, start));
    nodes.push(
      <mark className="redaction-mark" key={`mark-${index}`}>{match[0]}</mark>,
    );
    last = start + match[0].length;
    index += 1;
  }
  if (last < text.length) nodes.push(text.slice(last));
  return nodes;
}

function splitTermLines(value: string): { term: string; label: string }[] {
  const items: { term: string; label: string }[] = [];
  for (const raw of value.split(/\r?\n/)) {
    const line = raw.trim();
    if (!line) continue;
    const parts = line.split(/[,，\t]/).map((part) => part.trim()).filter(Boolean);
    if (parts.length < 2) continue;
    items.push({ term: parts[0], label: parts[1] });
  }
  return items;
}

function RestoreBox({
  sessionId,
  onNotify,
}: {
  sessionId: string;
  onNotify: (text: string, tone?: "info" | "error") => void;
}) {
  const [input, setInput] = useState("");
  const [output, setOutput] = useState<string | null>(null);
  const [unknown, setUnknown] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);

  const restore = async () => {
    if (!input.trim()) return;
    setBusy(true);
    try {
      const data = await api.restoreRedaction(sessionId, input);
      setOutput(data.restored_text);
      setUnknown(data.unknown_placeholders);
      onNotify(`已还原 ${data.replaced} 处占位符`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : String(err), "error");
    } finally {
      setBusy(false);
    }
  };

  const copy = async () => {
    if (!output) return;
    try {
      await navigator.clipboard.writeText(output);
      onNotify("还原结果已复制");
    } catch {
      onNotify("复制失败，请手动选择文本复制", "error");
    }
  };

  return (
    <div className="restore-box">
      <label className="restore-label">
        粘贴 Agent 的回复
        <textarea
          className="source-text"
          rows={6}
          value={input}
          onChange={(event) => setInput(event.target.value)}
          placeholder="把 Agent 的回复整段粘贴到这里，占位符会被替换回原文…"
        />
      </label>
      <div className="panel-actions">
        <button className="primary small" onClick={() => void restore()} disabled={busy || !input.trim()}>
          {busy ? "还原中…" : "一键还原"}
        </button>
        <button className="ghost small" onClick={() => void copy()} disabled={!output}>
          复制还原结果
        </button>
      </div>
      {unknown.length > 0 && (
        <div className="alert warn">
          有 {unknown.length} 个占位符不在本次映射里，已原样保留：{unknown.join("、")}
        </div>
      )}
      {output !== null && <pre className="redaction-output">{output}</pre>}
    </div>
  );
}

export default function RedactionView({
  ready = true,
  onTranslate,
}: {
  ready?: boolean;
  onTranslate?: (text: string, title: string) => void;
}) {
  const [tab, setTab] = useState<"redact" | "terms" | "restore">("redact");
  const [settings, setSettings] = useState<RedactionSettings | null>(null);
  const [terms, setTerms] = useState<RedactionTerm[]>([]);
  const [sessions, setSessions] = useState<RedactionSession[]>([]);
  const [sourceText, setSourceText] = useState("");
  const [sourceTitle, setSourceTitle] = useState("");
  const [result, setResult] = useState<RedactionResult | null>(null);
  const [promptDraft, setPromptDraft] = useState("");
  const [showMapping, setShowMapping] = useState(false);
  const [redacting, setRedacting] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const [newTerm, setNewTerm] = useState("");
  const [newLabel, setNewLabel] = useState("公司");
  const [newCase, setNewCase] = useState(false);
  const [importText, setImportText] = useState("");
  const [busyTerm, setBusyTerm] = useState(false);
  const [restoreSession, setRestoreSession] = useState<string>("");

  const notify = (text: string, tone: "info" | "error" = "info") => {
    if (tone === "error") {
      setError(text);
      return;
    }
    setError(null);
    setNotice(text);
  };

  const loadSessions = async () => {
    try {
      const data = await api.redactionSessions(50);
      setSessions(data.items);
      if (!restoreSession && data.items.length > 0) {
        setRestoreSession(data.items[0].session_id);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  useEffect(() => {
    if (!ready) return;
    let alive = true;
    void api.redactionSettings().then((data) => {
      if (alive) setSettings(data);
    }).catch((err) => {
      if (alive) setError(err instanceof Error ? err.message : String(err));
    });
    void api.redactionTerms().then((data) => {
      if (alive) setTerms(data.items);
    }).catch((err) => {
      if (alive) setError(err instanceof Error ? err.message : String(err));
    });
    void loadSessions();
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready]);

  const patchSettings = async (payload: Record<string, unknown>) => {
    try {
      const data = await api.saveRedactionSettings(payload);
      setSettings(data);
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    }
  };

  const runRedact = async () => {
    if (!sourceText.trim()) {
      notify("请先粘贴文本或从知识库载入正文", "error");
      return;
    }
    setRedacting(true);
    setError(null);
    try {
      const data = await api.redact({
        text: sourceText,
        title: sourceTitle || undefined,
      });
      setResult(data);
      setPromptDraft(data.prompt);
      setShowMapping(false);
      notify(data.total > 0 ? `已脱敏 ${data.total} 处` : "没有检测到需要脱敏的内容");
      void loadSessions();
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setRedacting(false);
    }
  };

  const copy = async (value: string, label: string) => {
    if (!value) return;
    try {
      await navigator.clipboard.writeText(value);
      notify(`${label}已复制`);
    } catch {
      notify("复制失败，请手动选择文本复制", "error");
    }
  };

  const addTerm = async () => {
    if (!newTerm.trim()) return;
    setBusyTerm(true);
    try {
      const data = await api.addRedactionTerms([{
        term: newTerm.trim(),
        label: newLabel.trim() || "公司",
        case_sensitive: newCase,
      }]);
      setNewTerm("");
      const list = await api.redactionTerms();
      setTerms(list.items);
      notify(data.count > 0 ? "词条已添加" : "词条已存在，未重复添加");
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    } finally {
      setBusyTerm(false);
    }
  };

  const importTerms = async () => {
    const items = splitTermLines(importText);
    if (items.length === 0) {
      notify("每行格式：词条,类型（如：华为技术有限公司,公司）", "error");
      return;
    }
    setBusyTerm(true);
    try {
      const data = await api.addRedactionTerms(items);
      setImportText("");
      const list = await api.redactionTerms();
      setTerms(list.items);
      notify(`已导入 ${data.count} 条词条`);
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    } finally {
      setBusyTerm(false);
    }
  };

  const toggleTerm = async (term: RedactionTerm) => {
    try {
      const updated = await api.updateRedactionTerm(term.term_id, { enabled: !term.enabled });
      setTerms((items) => items.map((item) => (
        item.term_id === updated.term_id ? updated : item
      )));
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    }
  };

  const removeTerm = async (term: RedactionTerm) => {
    try {
      await api.deleteRedactionTerm(term.term_id);
      setTerms((items) => items.filter((item) => item.term_id !== term.term_id));
      notify("词条已删除");
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    }
  };

  const removeSession = async (session: RedactionSession) => {
    try {
      await api.deleteRedactionSession(session.session_id);
      setSessions((items) => items.filter((item) => item.session_id !== session.session_id));
      if (restoreSession === session.session_id) setRestoreSession("");
      if (result?.session_id === session.session_id) setResult(null);
      notify("记录已删除");
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    }
  };

  const labels = useMemo(
    () => Array.from(new Set((result?.mapping ?? []).map((item: RedactionMappingItem) => item.type))),
    [result],
  );

  return (
    <div className="view redaction-view">
      <header className="view-head">
        <div>
          <p className="eyebrow">文档脱敏</p>
          <h1>脱敏</h1>
          <p className="sub">
            把文档里的姓名、证件、公司名等替换成占位符再交给 Agent；回复贴回来即可一键还原。
          </p>
        </div>
      </header>

      <Toast text={error || notice} tone={error ? "error" : "info"} />

      <div className="section-tabs" role="tablist" aria-label="脱敏视图">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "redact"}
          className={`section-tab${tab === "redact" ? " active" : ""}`}
          onClick={() => setTab("redact")}
        >
          脱敏
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "terms"}
          className={`section-tab${tab === "terms" ? " active" : ""}`}
          onClick={() => setTab("terms")}
        >
          词库
          {terms.length > 0 && <span className="tab-badge">{terms.length}</span>}
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "restore"}
          className={`section-tab${tab === "restore" ? " active" : ""}`}
          onClick={() => {
            setTab("restore");
            void loadSessions();
          }}
        >
          还原
          {sessions.length > 0 && <span className="tab-badge">{sessions.length}</span>}
        </button>
      </div>

      {tab === "redact" && (
        <>
          <section className="panel" aria-label="脱敏设置">
            <div className="panel-head">
              <h2>识别范围</h2>
              <span className="muted small-text">
                证件号会做校验位校验，校验不过不替换，减少误报。
              </span>
            </div>
            <div className="detector-grid">
              {DETECTORS.map((item) => (
                <label className="checkbox-line" key={item.key}>
                  <input
                    type="checkbox"
                    checked={settings?.detectors?.[item.key] ?? true}
                    onChange={(event) => {
                      if (!settings) return;
                      void patchSettings({
                        detectors: { ...settings.detectors, [item.key]: event.target.checked },
                      });
                    }}
                  />
                  {item.label}
                </label>
              ))}
            </div>
            <div className="settings-grid">
              <label>
                姓名识别
                <select
                  value={settings?.name_mode ?? "standard"}
                  onChange={(event) => void patchSettings({ name_mode: event.target.value })}
                >
                  {NAME_MODES.map((item) => (
                    <option key={item.value} value={item.value}>{item.label}</option>
                  ))}
                </select>
              </label>
              <label>
                占位符格式
                <select
                  value={settings?.placeholder_style ?? "bracket"}
                  onChange={(event) => void patchSettings({ placeholder_style: event.target.value })}
                >
                  <option value="bracket">【姓名1】（推荐，Agent 更不易改写）</option>
                  <option value="plain">姓名1（纯文本）</option>
                </select>
              </label>
            </div>
          </section>

          <section className="panel" aria-label="待脱敏内容">
            <div className="panel-head">
              <h2>待处理内容</h2>
            </div>
            <DocumentSourcePicker
              ready={ready}
              text={sourceText}
              title={sourceTitle}
              onChange={(next) => {
                setSourceText(next.text);
                setSourceTitle(next.title);
              }}
            />
            <div className="panel-actions">
              <button className="primary" onClick={() => void runRedact()} disabled={redacting}>
                {redacting ? "脱敏中…" : "开始脱敏"}
              </button>
              {sourceText && (
                <span className="muted small-text">{sourceText.length.toLocaleString()} 字</span>
              )}
            </div>
          </section>

          {result && (
            <section className="panel" aria-label="脱敏结果">
              <div className="panel-head">
                <h2>脱敏结果</h2>
                <span className="muted small-text">
                  {result.title} · {formatTime(result.created_at)}
                </span>
              </div>
              <div className="redaction-stats">
                {result.stats.length === 0 && <span className="muted">没有检测到敏感信息</span>}
                {result.stats.map((item) => (
                  <span className="chip accent" key={item.type}>{item.type} · {item.count}</span>
                ))}
              </div>
              {result.warnings.map((item) => (
                <div className="alert warn" key={item}>{item}</div>
              ))}
              <pre className="redaction-output">
                {highlightPlaceholders(result.redacted_text, result.style, labels)}
              </pre>
              <div className="panel-actions">
                <button className="primary small"
                  onClick={() => void copy(result.redacted_text, "脱敏文本")}>
                  复制脱敏文本
                </button>
                <button className="ghost small"
                  onClick={() => void copy(promptDraft, "提示词")}>
                  复制 Agent 提示词
                </button>
                {onTranslate && (
                  <button className="ghost small"
                    onClick={() => onTranslate(result.redacted_text, `${result.title}（脱敏）`)}>
                    翻译此结果
                  </button>
                )}
                <button className="ghost small"
                  onClick={() => setShowMapping((value) => !value)}>
                  {showMapping ? "收起映射表" : `查看映射表（${result.mapping.length}）`}
                </button>
              </div>

              <label className="restore-label">
                Agent 提示词（可编辑后复制）
                <textarea
                  className="source-text"
                  rows={9}
                  value={promptDraft}
                  onChange={(event) => setPromptDraft(event.target.value)}
                />
              </label>

              {showMapping && (
                <div className="mapping-block">
                  <div className="alert warn">
                    映射表包含真实信息，只保存在本机数据库。请勿把映射表发给 Agent。
                  </div>
                  <table className="mapping-table">
                    <thead>
                      <tr><th>占位符</th><th>原文</th><th>次数</th></tr>
                    </thead>
                    <tbody>
                      {result.mapping.map((item) => (
                        <tr key={item.placeholder}>
                          <td><code>{item.placeholder}</code></td>
                          <td>{item.value}</td>
                          <td>{item.count}</td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}

              <RestoreBox key={result.session_id} sessionId={result.session_id} onNotify={notify} />
            </section>
          )}
        </>
      )}

      {tab === "terms" && (
        <>
          <section className="panel" aria-label="添加词条">
            <div className="panel-head">
              <h2>维护词库</h2>
              <span className="muted small-text">
                公司名、缩写、项目名等规则难以识别的词条。纯英文默认不区分大小写并按词边界匹配。
              </span>
            </div>
            <div className="settings-grid">
              <label>
                词条
                <input
                  value={newTerm}
                  onChange={(event) => setNewTerm(event.target.value)}
                  placeholder="如：华为技术有限公司"
                  maxLength={100}
                />
              </label>
              <label>
                类型（占位符名称）
                <input
                  value={newLabel}
                  onChange={(event) => setNewLabel(event.target.value)}
                  placeholder="公司"
                  maxLength={8}
                />
              </label>
              <label className="checkbox-line">
                <input
                  type="checkbox"
                  checked={newCase}
                  onChange={(event) => setNewCase(event.target.checked)}
                />
                区分大小写
              </label>
            </div>
            <div className="panel-actions">
              <button className="primary small" onClick={() => void addTerm()}
                disabled={busyTerm || !newTerm.trim()}>
                添加词条
              </button>
            </div>
            <label className="restore-label">
              批量导入（每行「词条,类型」）
              <textarea
                className="source-text"
                rows={4}
                value={importText}
                onChange={(event) => setImportText(event.target.value)}
                placeholder={"华为技术有限公司,公司\nHW,公司\n星河项目,项目"}
              />
            </label>
            <div className="panel-actions">
              <button className="ghost small" onClick={() => void importTerms()}
                disabled={busyTerm || !importText.trim()}>
                导入
              </button>
            </div>
          </section>

          <section className="panel" aria-label="词库列表">
            <div className="panel-head">
              <h2>词库列表（{terms.length}）</h2>
            </div>
            {terms.length === 0 ? (
              <p className="muted">还没有自定义词条。</p>
            ) : (
              <table className="mapping-table">
                <thead>
                  <tr><th>词条</th><th>类型</th><th>匹配</th><th>操作</th></tr>
                </thead>
                <tbody>
                  {terms.map((term) => (
                    <tr key={term.term_id}>
                      <td>{term.term}</td>
                      <td><span className="chip">{term.label}</span></td>
                      <td>{term.case_sensitive ? "区分大小写" : "忽略大小写"}</td>
                      <td className="mapping-actions">
                        <button className="ghost small" onClick={() => void toggleTerm(term)}>
                          {term.enabled ? "停用" : "启用"}
                        </button>
                        <button className="ghost small danger" onClick={() => void removeTerm(term)}>
                          删除
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
        </>
      )}

      {tab === "restore" && (
        <>
          <section className="panel" aria-label="历史脱敏记录">
            <div className="panel-head">
              <h2>历史记录</h2>
              <span className="muted small-text">映射表只保存在本机，删除记录后无法还原。</span>
            </div>
            {sessions.length === 0 ? (
              <p className="muted">还没有脱敏记录。</p>
            ) : (
              <table className="mapping-table">
                <thead>
                  <tr><th>标题</th><th>占位符</th><th>时间</th><th>操作</th></tr>
                </thead>
                <tbody>
                  {sessions.map((session) => (
                    <tr key={session.session_id}>
                      <td>{session.title}</td>
                      <td>{session.item_count}</td>
                      <td>{formatTime(session.created_at)}</td>
                      <td className="mapping-actions">
                        <button className="ghost small"
                          onClick={() => setRestoreSession(session.session_id)}>
                          {restoreSession === session.session_id ? "已选择" : "选择"}
                        </button>
                        <button className="ghost small danger"
                          onClick={() => void removeSession(session)}>
                          删除
                        </button>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>

          {restoreSession && (
            <section className="panel" aria-label="还原">
              <div className="panel-head">
                <h2>还原 Agent 回复</h2>
              </div>
              <RestoreBox sessionId={restoreSession} onNotify={notify} />
            </section>
          )}
        </>
      )}
    </div>
  );
}
