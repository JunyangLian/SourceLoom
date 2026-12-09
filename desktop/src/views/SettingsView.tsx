import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, formatSize } from "../api";
import { openFile, pickDirectory } from "../tauri";
import type {
  AnswerSettings,
  EmbeddingSettings,
  IngestSettings,
  IntelligenceStatus,
  OcrSettings,
  StorageInfo,
} from "../api";
import Toast from "./Toast";

const MODE_LABELS: Record<string, string> = {
  none: "软件本身（无生成式模型）",
  local: "软件 + 本地模型",
  external: "软件 + 外部大模型",
};

const OCR_POLICY_LABEL: Record<string, string> = {
  rapidocr: "PP-OCRv6 small（精度优先）",
  windows: "Windows OCR",
};

const INGEST_PROFILES: { key: IngestSettings["profile"]; label: string }[] = [
  { key: "quiet", label: "安静" },
  { key: "balanced", label: "平衡" },
  { key: "fast", label: "快速" },
];

export default function SettingsView({ ready }: { ready: boolean }) {
  const [answer, setAnswer] = useState<AnswerSettings | null>(null);
  const [intelligence, setIntelligence] = useState<IntelligenceStatus | null>(null);
  const [ocr, setOcr] = useState<OcrSettings | null>(null);
  const [ingest, setIngest] = useState<IngestSettings | null>(null);
  const [embedding, setEmbedding] = useState<EmbeddingSettings | null>(null);
  const [storage, setStorage] = useState<StorageInfo | null>(null);
  const [moving, setMoving] = useState(false);

  const [saving, setSaving] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const load = useCallback(async () => {
    const results = await Promise.allSettled([
      api.answerSettings(),
      api.intelligence(),
      api.ocrSettings(),
      api.ingestSettings(),
      api.embeddingSettings(),
      api.storageInfo(),
    ]);
    if (results[0].status === "fulfilled") {
      setAnswer({ ...results[0].value, api_key: "" });
    }
    if (results[1].status === "fulfilled") setIntelligence(results[1].value);
    if (results[2].status === "fulfilled") setOcr(results[2].value);
    if (results[3].status === "fulfilled") setIngest(results[3].value);
    if (results[4].status === "fulfilled") {
      setEmbedding({ ...results[4].value, api_key: "" });
    }
    if (results[5].status === "fulfilled") setStorage(results[5].value);
    const failed = results.find((item) => item.status === "rejected");
    if (failed && failed.status === "rejected") {
      setError(failed.reason instanceof Error ? failed.reason.message : String(failed.reason));
    }
  }, []);

  useEffect(() => {
    if (!ready) return undefined;
    void load();
    return undefined;
  }, [load, ready]);

  const saveAnswer = async (event: FormEvent) => {
    event.preventDefault();
    if (!answer) return;
    setSaving("answer");
    setError(null);
    setNote(null);
    try {
      const saved = await api.saveAnswerSettings({
        provider: answer.provider,
        base_url: answer.base_url,
        model: answer.model,
        allow_cloud: answer.allow_cloud,
        ...(answer.api_key ? { api_key: answer.api_key } : {}),
      });
      setAnswer({ ...saved, api_key: "" });
      setIntelligence(await api.intelligence());
      setNote("大模型设置已保存。");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(null);
    }
  };

  const saveEmbedding = async (event: FormEvent) => {
    event.preventDefault();
    if (!embedding) return;
    setSaving("embedding");
    setError(null);
    setNote(null);
    try {
      const saved = await api.saveEmbeddingSettings({
        provider: embedding.provider,
        base_url: embedding.base_url,
        model: embedding.model,
        allow_cloud: embedding.allow_cloud,
        top_k: embedding.top_k,
        ...(embedding.api_key ? { api_key: embedding.api_key } : {}),
      });
      setEmbedding({ ...saved, api_key: "" });
      setNote("向量设置已保存；对之后的索引任务生效。");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(null);
    }
  };

  const saveOcr = async () => {
    if (!ocr) return;
    setSaving("ocr");
    setError(null);
    setNote(null);
    try {
      const saved = await api.saveOcrSettings({ policy: ocr.policy });
      setOcr(saved);
      setNote("OCR 策略已保存；对之后的深度解析生效。");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(null);
    }
  };

  const toggleAuto = async () => {
    if (!ingest) return;
    const next = !ingest.auto_parse;
    setSaving("ingest");
    setError(null);
    setNote(null);
    try {
      const saved = await api.saveIngestSettings({
        auto_parse: next,
        ...(next ? { paused: false } : {}),
      });
      setIngest(saved);
      if (next) await api.checkUpdates();
      setNote(next ? "已开启持续自动解析。" : "已关闭持续自动解析；已放入知识库的文件仍会按需解析。");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(null);
    }
  };

  const saveProfile = async (profile: IngestSettings["profile"]) => {
    setSaving("profile");
    setError(null);
    setNote(null);
    try {
      const saved = await api.saveIngestSettings({ profile });
      setIngest(saved);
      setNote("资源模式已保存；只影响处理速度，不会重复解析。");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(null);
    }
  };

  const resume = async () => {
    setSaving("ingest");
    setError(null);
    try {
      const saved = await api.saveIngestSettings({ paused: false });
      setIngest(saved);
      await api.checkUpdates();
      setNote("已恢复自动解析。");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(null);
    }
  };

  // 更改数据目录：复制现有数据到新位置，写指针，重启后生效。
  const changeStorage = async () => {
    if (!storage) return;
    if (storage.source === "env") {
      setError("当前数据目录由环境变量 SHIYUAN_HOME 指定，去掉该变量后才能修改。");
      return;
    }
    const picked = await pickDirectory("选择数据存储位置");
    if (!picked) return;
    const confirmed = window.confirm(
      `当前数据约 ${formatSize(storage.size_bytes)}，将复制到：\n${picked}\n\n` +
      "包括数据库、收件箱与知识库副本；历史备份和其它文件留在原目录。重启拾源后生效。是否继续？",
    );
    if (!confirmed) return;
    setMoving(true);
    setError(null);
    setNote(null);
    try {
      const result = await api.setStorageLocation(picked);
      setStorage({ ...result });
      setNote(`数据已复制到「${result.data_dir}」，请重启拾源后使用新位置。`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setMoving(false);
    }
  };

  const answerNeedsEndpoint = answer && answer.provider !== "extractive";
  const embeddingNeedsEndpoint = embedding && embedding.provider !== "none";

  return (
    <div className="view">
      <header className="view-head view-head-stack">
        <div>
          <p className="eyebrow">解析 · 模型 · 索引</p>
          <h1>设置</h1>
          <p className="sub">
            OCR、生成模型、自动解析节奏与向量索引都在这里；所有内容默认在本机处理。
          </p>
        </div>
      </header>

      <Toast text={error || note} tone={error ? "error" : "info"} />

      <section className="panel" aria-label="数据存储位置">
        <div className="panel-head">
          <h2>数据存储</h2>
          <span className="muted small-text">
            {storage
              ? storage.source === "custom"
                ? "自定义位置"
                : storage.source === "env"
                  ? "开发环境变量指定"
                  : storage.packaged
                    ? "默认在安装目录的 data 文件夹"
                    : "默认位置（开发模式）"
              : "读取中…"}
          </span>
        </div>
        {storage ? (
          <>
            <div className="settings-grid">
              <label>
                当前数据目录
                <input type="text" readOnly value={storage.data_dir} title={storage.data_dir} />
              </label>
              <label>
                默认位置
                <input type="text" readOnly value={storage.default_dir} title={storage.default_dir} />
              </label>
            </div>
            <p className="muted small-text">
              收件箱、知识库文件副本与访问令牌保存在这里（当前约 {formatSize(storage.size_bytes)}）；
              数据库与向量索引由内嵌 pg0 提供（无需单独安装 PostgreSQL）。更改位置只复制文件副本，原目录保留不删，重启拾源后生效。
            </p>
            <div className="panel-actions">
              <button
                className="ghost small"
                disabled={moving || storage.source === "env"}
                onClick={() => void changeStorage()}
              >
                {moving ? "正在复制数据…" : "更改位置…"}
              </button>
              <button
                className="ghost small"
                onClick={() => void openFile(storage.data_dir)}
              >
                打开数据目录
              </button>
            </div>
          </>
        ) : (
          <p className="muted small-text">正在读取数据目录…</p>
        )}
      </section>

      <section className="panel" aria-label="智能增强设置">
        <div className="panel-head">
          <h2>智能增强（大模型）</h2>
          <span className="muted small-text">
            {intelligence ? MODE_LABELS[intelligence.mode] ?? intelligence.mode : "读取中…"}
          </span>
        </div>
        {answer ? (
          <form className="settings-grid" onSubmit={saveAnswer}>
            <label>
              运行模式
              <select
                value={answer.provider}
                onChange={(event) =>
                  setAnswer({ ...answer, provider: event.target.value as AnswerSettings["provider"] })
                }
              >
                <option value="extractive">软件本身（默认）</option>
                <option value="ollama">软件 + 本地模型</option>
                <option value="openai">软件 + 外部大模型</option>
              </select>
            </label>
            {answerNeedsEndpoint ? (
              <>
                <label>
                  模型
                  <input
                    type="text"
                    value={answer.model}
                    onChange={(event) => setAnswer({ ...answer, model: event.target.value })}
                  />
                </label>
                <label>
                  服务地址
                  <input
                    type="text"
                    value={answer.base_url}
                    placeholder={answer.provider === "ollama"
                      ? "http://127.0.0.1:11434"
                      : "https://api.openai.com/v1"}
                    onChange={(event) => setAnswer({ ...answer, base_url: event.target.value })}
                  />
                </label>
                <label>
                  API Key
                  <input
                    type="password"
                    value={answer.api_key ?? ""}
                    placeholder={answer.has_key ? "已保存（留空不修改）" : "仅本地加密保存"}
                    onChange={(event) => setAnswer({ ...answer, api_key: event.target.value })}
                  />
                </label>
                {answer.provider === "openai" ? (
                  <label className="checkbox-line">
                    <input
                      type="checkbox"
                      checked={answer.allow_cloud}
                      onChange={(event) =>
                        setAnswer({ ...answer, allow_cloud: event.target.checked })
                      }
                    />
                    允许把必要证据发送给外部模型
                  </label>
                ) : null}
              </>
            ) : null}
            <div className="panel-actions">
              <button className="primary" type="submit" disabled={saving === "answer"}>
                {saving === "answer" ? "保存中…" : "保存"}
              </button>
            </div>
          </form>
        ) : (
          <p className="muted small-text">正在读取大模型设置…</p>
        )}
      </section>

      <section className="panel" aria-label="OCR 设置">
        <div className="panel-head">
          <h2>OCR 引擎</h2>
          <span className="muted small-text">扫描件与图片按此策略识别</span>
        </div>
        {ocr ? (
          <>
            <div className="settings-grid">
              <label>
                识别引擎
                <select
                  value={ocr.policy}
                  disabled={saving === "ocr"}
                  onChange={(event) =>
                    setOcr({ ...ocr, policy: event.target.value as OcrSettings["policy"] })
                  }
                >
                  <option value="rapidocr">{OCR_POLICY_LABEL.rapidocr}</option>
                  <option value="windows">{OCR_POLICY_LABEL.windows}</option>
                </select>
              </label>
            </div>
            <div className="panel-actions">
              <button
                className="ghost small"
                aria-label="保存 OCR 策略"
                disabled={saving === "ocr"}
                onClick={() => void saveOcr()}
              >
                {saving === "ocr" ? "保存中…" : "保存"}
              </button>
              <span className="muted small-text">
                {ocr.engines.length
                  ? ocr.engines
                      .map((item) => `${item.label}：${item.available ? "可用" : "不可用"}`)
                      .join(" · ")
                  : "正在读取 OCR 引擎状态…"}
              </span>
            </div>
          </>
        ) : (
          <p className="muted small-text">正在读取 OCR 设置…</p>
        )}
      </section>

      <section className="panel" aria-label="自动解析设置">
        <div className="panel-head">
          <h2>持续自动解析与节奏</h2>
          <span className={`chip ${ingest?.auto_parse && !ingest?.paused ? "ok" : "warn"}`}>
            {ingest?.paused
              ? "自动解析已暂停"
              : ingest?.auto_parse
                ? "自动解析已开启"
                : "自动解析已关闭"}
          </span>
        </div>
        {ingest ? (
          <>
            <div className="update-control-main">
              <p className="muted small-text">
                开启后，放入知识库的文件自动完成深度解析；原文件未变化的条目直接跳过。
              </p>
              <button
                role="switch"
                aria-checked={ingest.auto_parse && !ingest.paused}
                aria-label="持续自动解析"
                className={`switch${ingest.auto_parse && !ingest.paused ? " on" : ""}`}
                disabled={saving === "ingest"}
                onClick={() => void toggleAuto()}
              >
                <span className="switch-knob" />
              </button>
            </div>
            {ingest.paused && (
              <div className="panel-actions">
                <button className="ghost small" disabled={saving === "ingest"} onClick={() => void resume()}>
                  恢复解析
                </button>
              </div>
            )}
            <div className="settings-grid">
              <label>
                资源模式
                <select
                  value={ingest.profile}
                  disabled={saving === "profile"}
                  onChange={(event) =>
                    void saveProfile(event.target.value as IngestSettings["profile"])
                  }
                >
                  {INGEST_PROFILES.map((profile) => (
                    <option key={profile.key} value={profile.key}>
                      {profile.label}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </>
        ) : (
          <p className="muted small-text">正在读取解析设置…</p>
        )}
      </section>

      <section className="panel" aria-label="向量设置">
        <div className="panel-head">
          <h2>嵌入与向量</h2>
          <span className="muted small-text">用于语义检索召回</span>
        </div>
        {embedding ? (
          <form className="settings-grid" onSubmit={saveEmbedding}>
            <label>
              向量来源
              <select
                value={embedding.provider}
                onChange={(event) =>
                  setEmbedding({
                    ...embedding,
                    provider: event.target.value as EmbeddingSettings["provider"],
                  })
                }
              >
                <option value="none">不启用（仅关键词与初解析）</option>
                <option value="ollama">本地模型</option>
                <option value="openai">外部模型</option>
              </select>
            </label>
            {embeddingNeedsEndpoint ? (
              <>
                <label>
                  模型
                  <input
                    type="text"
                    value={embedding.model}
                    onChange={(event) => setEmbedding({ ...embedding, model: event.target.value })}
                  />
                </label>
                <label>
                  服务地址
                  <input
                    type="text"
                    value={embedding.base_url}
                    placeholder={embedding.provider === "ollama"
                      ? "http://127.0.0.1:11434"
                      : "https://api.openai.com/v1"}
                    onChange={(event) => setEmbedding({ ...embedding, base_url: event.target.value })}
                  />
                </label>
                <label>
                  API Key
                  <input
                    type="password"
                    value={embedding.api_key ?? ""}
                    placeholder={embedding.has_key ? "已保存（留空不修改）" : "仅本地加密保存"}
                    onChange={(event) => setEmbedding({ ...embedding, api_key: event.target.value })}
                  />
                </label>
                <label>
                  召回条数
                  <input
                    type="number"
                    min={1}
                    max={50}
                    value={embedding.top_k}
                    onChange={(event) =>
                      setEmbedding({ ...embedding, top_k: Number(event.target.value) || 1 })
                    }
                  />
                </label>
                {embedding.provider === "openai" ? (
                  <label className="checkbox-line">
                    <input
                      type="checkbox"
                      checked={embedding.allow_cloud}
                      onChange={(event) =>
                        setEmbedding({ ...embedding, allow_cloud: event.target.checked })
                      }
                    />
                    允许把文本片段发送给外部向量服务
                  </label>
                ) : null}
              </>
            ) : null}
            {embedding.last_error ? (
              <div className="alert error">{embedding.last_error}</div>
            ) : null}
            <div className="panel-actions">
              <button className="primary" type="submit" disabled={saving === "embedding"}>
                {saving === "embedding" ? "保存中…" : "保存"}
              </button>
            </div>
          </form>
        ) : (
          <p className="muted small-text">正在读取向量设置…</p>
        )}
      </section>
    </div>
  );
}
