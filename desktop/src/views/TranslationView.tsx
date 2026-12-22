import { useEffect, useRef, useState } from "react";
import { api, formatSize } from "../api";
import type {
  TranslateEngineStatus,
  TranslateModelStatus,
  TranslatePair,
  TranslationSettings,
} from "../api";
import { chunkText } from "../chunkText";
import DocumentSourcePicker from "./DocumentSourcePicker";
import Toast from "./Toast";

const PAIR_LABEL: Record<TranslatePair, string> = {
  "zh-en": "中 → 英",
  "en-zh": "英 → 中",
};

const STATE_LABEL: Record<TranslateModelStatus["state"], string> = {
  missing: "未下载",
  downloading: "下载中",
  ready: "已就绪",
  error: "下载失败",
};

export default function TranslationView({
  ready = true,
  visible = true,
  onBack,
}: {
  onBack?: () => void;
  ready?: boolean;
  /** 页面当前是否显示；隐藏时不轮询下载进度，回来时继续。 */
  visible?: boolean;
}) {
  const [settings, setSettings] = useState<TranslationSettings>({
    backend: "mt",
    direction: "auto",
  });
  const [engine, setEngine] = useState<TranslateEngineStatus | null>(null);
  const [models, setModels] = useState<Record<TranslatePair, TranslateModelStatus> | null>(null);
  const [sourceText, setSourceText] = useState("");
  const [sourceTitle, setSourceTitle] = useState("");
  const [translated, setTranslated] = useState("");
  const [progress, setProgress] = useState<{ done: number; total: number } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [notice, setNotice] = useState<string | null>(null);
  const abortRef = useRef<AbortController | null>(null);

  const notify = (text: string, tone: "info" | "error" = "info") => {
    if (tone === "error") {
      setError(text);
      return;
    }
    setError(null);
    setNotice(text);
  };

  const loadModels = async () => {
    try {
      setModels(await api.translateModels());
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  useEffect(() => {
    if (!ready) return;
    let alive = true;
    void api.translationSettings().then((data) => {
      if (alive) setSettings(data);
    }).catch((err) => {
      if (alive) setError(err instanceof Error ? err.message : String(err));
    });
    void api.translateEngine().then((data) => {
      if (alive) setEngine(data);
    }).catch((err) => {
      if (alive) setError(err instanceof Error ? err.message : String(err));
    });
    void loadModels();
    return () => {
      alive = false;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ready]);

  useEffect(() => {
    if (!visible || !models) return undefined;
    const downloading = Object.values(models).some((item) => item.state === "downloading");
    if (!downloading) return undefined;
    const timer = window.setInterval(() => void loadModels(), 1500);
    return () => window.clearInterval(timer);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [models, visible]);

  const saveSettings = async (payload: Partial<TranslationSettings>) => {
    try {
      const data = await api.saveTranslationSettings(payload);
      setSettings(data);
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    }
  };

  const download = async (pair: TranslatePair) => {
    if (engine && !engine.available) {
      notify(engine.message || "当前安装包未内置本地翻译引擎", "error");
      return;
    }
    try {
      const status = await api.downloadTranslateModel(pair);
      setModels((current) => (current ? { ...current, [pair]: status } : current));
      notify(`已开始下载${PAIR_LABEL[pair]}模型`);
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    }
  };

  const removeModel = async (pair: TranslatePair) => {
    try {
      const status = await api.deleteTranslateModel(pair);
      setModels((current) => (current ? { ...current, [pair]: status } : current));
      notify(`已删除${PAIR_LABEL[pair]}模型`);
    } catch (err) {
      notify(err instanceof Error ? err.message : String(err), "error");
    }
  };

  const runTranslate = async () => {
    if (!sourceText.trim()) {
      notify("请先粘贴文本或从知识库载入正文", "error");
      return;
    }
    const chunks = chunkText(sourceText);
    const controller = new AbortController();
    abortRef.current = controller;
    setBusy(true);
    setProgress({ done: 0, total: chunks.length });
    setTranslated("");
    setError(null);
    try {
      const outputs: string[] = [];
      for (let index = 0; index < chunks.length; index += 1) {
        const result = await api.translate(
          { text: chunks[index], direction: settings.direction, backend: settings.backend },
          controller.signal,
        );
        outputs.push(result.text);
        setProgress({ done: index + 1, total: chunks.length });
        setTranslated(outputs.join(""));
      }
      notify(`翻译完成（${chunks.length} 段）`);
    } catch (err) {
      if (controller.signal.aborted) {
        notify("已停止翻译");
      } else {
        setError(err instanceof Error ? err.message : String(err));
      }
    } finally {
      setBusy(false);
      abortRef.current = null;
    }
  };

  const stop = () => {
    abortRef.current?.abort();
  };

  const copy = async () => {
    if (!translated) return;
    try {
      await navigator.clipboard.writeText(translated);
      notify("译文已复制");
    } catch {
      notify("复制失败，请手动选择文本复制", "error");
    }
  };

  const percent = progress && progress.total > 0
    ? Math.round((progress.done / progress.total) * 100)
    : 0;
  const mtAvailable = engine?.available !== false;
  const mtBlocked = !mtAvailable && settings.backend === "mt";

  return (
    <div className="view translation-view">
      <header className="view-head">
        <div>
          {onBack && <button className="ghost small" onClick={onBack}>← 返回检索</button>}
          <p className="eyebrow">本地翻译</p>
          <h1>翻译</h1>
        </div>
      </header>

      <Toast text={error || notice} tone={error ? "error" : "info"} />

      <section className="panel" aria-label="翻译设置">
        <div className="panel-head">
          <h2>翻译设置</h2>
          <span className="muted small-text">
            {mtAvailable
              ? "内置小模型离线运行；也可在设置里配置本地 / 云端生成模型后切换为高质量后端。"
              : "当前安装包未内置本地离线小模型；配置本地 / 云端生成模型后可使用高质量翻译后端。"}
          </span>
        </div>
        {engine && !engine.available && (
          <div className="alert warn" role="status">
            {engine.message || "当前安装包未内置本地翻译引擎（ctranslate2 / sentencepiece）。"}
          </div>
        )}
        <div className="settings-grid">
          <label>
            翻译方向
            <select
              value={settings.direction}
              onChange={(event) => {
                const direction = event.target.value as TranslationSettings["direction"];
                setSettings((current) => ({ ...current, direction }));
                void saveSettings({ direction });
              }}
            >
              <option value="auto">自动判断</option>
              <option value="zh-en">中文 → 英文</option>
              <option value="en-zh">英文 → 中文</option>
            </select>
          </label>
          <label>
            翻译后端
            <select
              value={settings.backend}
              onChange={(event) => {
                const backend = event.target.value as TranslationSettings["backend"];
                setSettings((current) => ({ ...current, backend }));
                void saveSettings({ backend });
              }}
            >
              <option value="mt" disabled={!mtAvailable}>
                内置小模型（离线）{!mtAvailable ? " · 当前版本未内置" : ""}
              </option>
              <option value="llm">已配置的生成模型</option>
            </select>
          </label>
        </div>

        <div className="model-grid">
          {(Object.keys(PAIR_LABEL) as TranslatePair[]).map((pair) => {
            const status = models?.[pair];
            const unavailable = !mtAvailable;
            return (
              <div className="model-card" key={pair}>
                <div className="model-card-head">
                  <strong>{PAIR_LABEL[pair]}</strong>
                  <span className={`chip ${unavailable ? "warn" : status?.state === "ready" ? "ok" : status?.state === "error" ? "warn" : ""}`}>
                    {unavailable ? "组件缺失" : status ? STATE_LABEL[status.state] : "读取中…"}
                  </span>
                </div>
                <div className="muted small-text">
                  {unavailable
                    ? "当前安装包未内置本地翻译引擎"
                    : status?.state === "downloading"
                      ? `${Math.round((status.progress || 0) * 100)}%`
                      : status?.bytes
                        ? formatSize(status.bytes)
                        : "首次使用需下载模型（约 100–300MB）"}
                </div>
                {status?.error && <div className="alert error">{status.error}</div>}
                <div className="panel-actions">
                  {status?.state === "ready" ? (
                    <button className="ghost small" onClick={() => void removeModel(pair)}>
                      删除模型
                    </button>
                  ) : unavailable ? (
                    <span className="muted small-text">仅完整版支持离线小模型</span>
                  ) : status?.state === "downloading" ? (
                    <span className="muted small-text">下载中，请稍候…</span>
                  ) : (
                    <button className="primary small" onClick={() => void download(pair)}>
                      下载模型
                    </button>
                  )}
                </div>
              </div>
            );
          })}
        </div>
      </section>

      <section className="panel" aria-label="待翻译内容">
        <div className="panel-head">
          <h2>待翻译内容</h2>
        </div>
        <DocumentSourcePicker
          ready={ready && visible}
          text={sourceText}
          title={sourceTitle}
          placeholder="粘贴要翻译的 Markdown 文本，或从知识库载入正文…"
          onChange={(next) => {
            setSourceText(next.text);
            setSourceTitle(next.title);
          }}
        />
        <div className="panel-actions">
          <button className="primary" onClick={() => void runTranslate()} disabled={busy || mtBlocked}>
            {busy ? "翻译中…" : "开始翻译"}
          </button>
          {busy && (
            <button className="ghost small" onClick={stop}>停止</button>
          )}
          {mtBlocked && (
            <span className="muted small-text">请切换为「已配置的生成模型」</span>
          )}
          {progress && (
            <span className="muted small-text">
              第 {progress.done} / {progress.total} 段 · {percent}%
            </span>
          )}
        </div>
        {progress && (
          <div className="progress-bar" role="progressbar" aria-valuenow={percent}>
            <span style={{ width: `${percent}%` }} />
          </div>
        )}
      </section>

      {translated && (
        <section className="panel" aria-label="译文">
          <div className="panel-head">
            <h2>译文</h2>
            <span className="muted small-text">{translated.length.toLocaleString()} 字</span>
          </div>
          <pre className="translation-output">{translated}</pre>
          <div className="panel-actions">
            <button className="primary small" onClick={() => void copy()}>复制译文</button>
          </div>
        </section>
      )}
    </div>
  );
}
