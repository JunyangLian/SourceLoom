import { FormEvent, useCallback, useEffect, useState } from "react";
import { api, formatSize } from "../api";
import { isLocalModelUrl, normalizeModelBaseUrl } from "../modelConfig";
import { installDownloadedUpdate, openFile, pickDirectory } from "../tauri";
import type {
  AnswerSettings,
  AppUpdateChannel,
  AppUpdateCheckResult,
  AppUpdateDownloadStatus,
  AppUpdateSettings,
  IngestSettings,
  IntelligenceStatus,
  PrivacySettings,
  StorageInfo,
} from "../api";
import Toast from "./Toast";

const MODE_LABELS: Record<string, string> = {
  none: "软件本身",
  local: "软件本身 + 大模型",
  external: "软件本身 + 大模型",
};

const INGEST_PROFILES: { key: IngestSettings["profile"]; label: string }[] = [
  { key: "quiet", label: "安静" },
  { key: "balanced", label: "平衡" },
  { key: "fast", label: "快速" },
];

export default function SettingsView({ ready }: { ready: boolean }) {
  const [answer, setAnswer] = useState<AnswerSettings | null>(null);
  const [intelligence, setIntelligence] = useState<IntelligenceStatus | null>(null);
  const [ingest, setIngest] = useState<IngestSettings | null>(null);
  const [storage, setStorage] = useState<StorageInfo | null>(null);
  const [moving, setMoving] = useState(false);
  const [privacy, setPrivacy] = useState<PrivacySettings | null>(null);
  const [updateSettings, setUpdateSettings] = useState<AppUpdateSettings | null>(null);
  const [updateCheck, setUpdateCheck] = useState<AppUpdateCheckResult | null>(null);
  const [downloadState, setDownloadState] = useState<AppUpdateDownloadStatus | null>(null);
  const [checkingUpdate, setCheckingUpdate] = useState(false);
  const [installingUpdate, setInstallingUpdate] = useState(false);

  const [saving, setSaving] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [note, setNote] = useState<string | null>(null);

  const load = useCallback(async () => {
    const results = await Promise.allSettled([
      api.answerSettings(),
      api.intelligence(),
      api.ingestSettings(),
      api.storageInfo(),
      typeof api.privacySettings === "function"
        ? api.privacySettings()
        : Promise.resolve(null),
      typeof api.appUpdateSettings === "function"
        ? api.appUpdateSettings()
        : Promise.resolve(null),
      typeof api.appUpdateDownloadStatus === "function"
        ? api.appUpdateDownloadStatus()
        : Promise.resolve(null),
    ]);
    if (results[0].status === "fulfilled") {
      const loaded = results[0].value;
      setAnswer({
        ...loaded,
        provider: loaded.provider === "extractive" ? "extractive" : "openai",
        base_url: loaded.base_url || (loaded.provider === "ollama" ? "http://127.0.0.1:11434" : ""),
        api_key: "",
        fast_enabled: Boolean(loaded.fast_enabled),
        fast_provider: loaded.fast_provider === "ollama" ? "ollama" : "openai",
        fast_base_url: loaded.fast_base_url || "",
        fast_model: loaded.fast_model || "",
        fast_api_key: "",
        local_fallback_enabled: Boolean(loaded.local_fallback_enabled),
        local_fallback_base_url: loaded.local_fallback_base_url || "",
        local_fallback_model: loaded.local_fallback_model || "",
        allow_lan_local: Boolean(loaded.allow_lan_local),
      });
    }
    if (results[1].status === "fulfilled") setIntelligence(results[1].value);
    if (results[2].status === "fulfilled") setIngest(results[2].value);
    if (results[3].status === "fulfilled") setStorage(results[3].value);
    if (results[4].status === "fulfilled" && results[4].value) {
      const loadedPrivacy = results[4].value;
      setPrivacy({
        ...loadedPrivacy,
        cloud_redaction_preset:
          loadedPrivacy.cloud_redaction_preset === "full_entity" ? "full_entity" : "strict_pii",
      });
    }
    if (results[5].status === "fulfilled" && results[5].value) setUpdateSettings(results[5].value);
    if (results[6].status === "fulfilled" && results[6].value) setDownloadState(results[6].value);
    // 兼容精简测试环境：仅核心设置 0..3 失败时报错
    const failed = results.slice(0, 4).find((item) => item.status === "rejected");
    if (failed && failed.status === "rejected") {
      setError(failed.reason instanceof Error ? failed.reason.message : String(failed.reason));
    }
  }, []);

  useEffect(() => {
    if (!downloadState || downloadState.status !== "downloading") return undefined;
    const timer = window.setInterval(() => {
      void api.appUpdateDownloadStatus().then((next) => {
        setDownloadState(next);
        if (next.status === "error" && next.error) {
          setError(next.error);
        } else if (next.status === "verified") {
          setNote(`新版本 v${next.version} 已下载完成${next.sha256_verified ? "并通过 SHA256 校验" : ""}，可点击「备份并安装更新」。`);
        }
      }).catch(() => undefined);
    }, 800);
    return () => window.clearInterval(timer);
  }, [downloadState]);

  useEffect(() => {
    if (!ready) return undefined;
    void load();
    const onSettingsChanged = () => {
      void load();
    };
    window.addEventListener("shiyuan:settings-changed", onSettingsChanged);
    return () => {
      window.removeEventListener("shiyuan:settings-changed", onSettingsChanged);
    };
  }, [load, ready]);

  const saveAnswer = async (event: FormEvent) => {
    event.preventDefault();
    if (!answer) return;
    const useLlm = answer.provider !== "extractive";
    if (useLlm) {
      if (!answer.base_url.trim()) {
        setError("请填写大模型服务地址（例如 https://api.openai.com/v1 或 http://127.0.0.1:11434）。");
        return;
      }
      if (!answer.model.trim()) {
        setError("请填写模型名称。");
        return;
      }
      if (!isLocalModelUrl(answer.base_url) && !(answer.api_key ?? "").trim() && !answer.has_key) {
        setError("远程大模型需要填写 API Key。");
        return;
      }
    }
    setSaving("answer");
    setError(null);
    setNote(null);
    try {
      const normalizedUrl = useLlm ? normalizeModelBaseUrl(answer.base_url) : answer.base_url.trim();
      const saved = await api.saveAnswerSettings({
        provider: useLlm ? "openai" : "extractive",
        base_url: normalizedUrl,
        model: answer.model.trim(),
        allow_cloud: useLlm,
        fast_enabled: Boolean(answer.fast_enabled),
        fast_provider: answer.fast_provider === "ollama" ? "ollama" : "openai",
        fast_base_url: (answer.fast_base_url || "").trim(),
        fast_model: (answer.fast_model || "").trim(),
        local_fallback_enabled: Boolean(answer.local_fallback_enabled),
        local_fallback_base_url: (answer.local_fallback_base_url || "").trim(),
        local_fallback_model: (answer.local_fallback_model || "").trim(),
        allow_lan_local: Boolean(answer.allow_lan_local),
        ...(answer.api_key?.trim() ? { api_key: answer.api_key.trim() } : {}),
        ...(answer.fast_api_key?.trim() ? { fast_api_key: answer.fast_api_key.trim() } : {}),
      });
      setAnswer({
        ...saved,
        provider: saved.provider === "extractive" ? "extractive" : "openai",
        api_key: "",
        fast_api_key: "",
      });
      if (privacy !== null) {
        const savedPrivacy = await api.savePrivacySettings(privacy);
        setPrivacy(savedPrivacy);
      }
      setIntelligence(await api.intelligence());
      setNote("大模型设置已保存。");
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

  // 更改数据存储目录：把既有副本与关联记录迁移到新文件夹。
  const changeStorage = async () => {
    if (!storage) return;
    if (storage.source === "env") {
      setError("当前存储位置由环境变量 SHIYUAN_HOME 指定，去掉该变量后才能修改。");
      return;
    }
    const picked = await pickDirectory("选择新的数据存储文件夹");
    if (!picked) return;
    const confirmed = window.confirm(
      `将把现有数据（约 ${formatSize(storage.size_bytes)}）迁移到：\n${picked}\n\n` +
      "包含收件箱、知识库文件副本、翻译模型与关联记录；迁移完成后重启软件生效。是否继续？",
    );
    if (!confirmed) return;
    setMoving(true);
    setError(null);
    setNote(null);
    try {
      const result = await api.setStorageLocation(picked);
      setStorage({ ...result });
      setNote(`原有数据与记录已迁移至「${result.data_dir}」，重启拾源后完全切换。`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setMoving(false);
    }
  };

  const changeUpdateChannel = async (channel: AppUpdateChannel) => {
    setSaving("update");
    setError(null);
    setNote(null);
    try {
      const saved = await api.saveAppUpdateSettings({ channel });
      setUpdateSettings(saved);
      setNote("更新获取源已切换。");
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setSaving(null);
    }
  };

  const checkUpdate = async () => {
    setCheckingUpdate(true);
    setError(null);
    setNote(null);
    try {
      const result = await api.checkAppUpdate(updateSettings?.channel ?? "auto");
      setUpdateCheck(result);
      setUpdateSettings((prev) =>
        prev
          ? {
              ...prev,
              last_checked_at: result.checked_at,
              last_remote_version: result.latest_version,
              last_source: result.source,
            }
          : prev,
      );
      if (result.has_update) {
        setNote(`发现新版本 v${result.latest_version}（来自 ${result.source_label}）。`);
      } else {
        setNote(`当前已是最新版本 v${result.current_version}（已与 ${result.source_label} 核对）。`);
      }
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    } finally {
      setCheckingUpdate(false);
    }
  };

  const downloadUpdate = async () => {
    if (!updateCheck || !updateCheck.download_url) {
      setError("该版本未提供 Windows 安装包下载链接。");
      return;
    }
    setError(null);
    setNote(null);
    try {
      const status = await api.startAppUpdateDownload({
        download_url: updateCheck.download_url,
        version: updateCheck.latest_version,
        asset_name: updateCheck.asset_name || undefined,
        sha256: updateCheck.sha256,
      });
      setDownloadState(status);
      setNote(`正在下载 v${updateCheck.latest_version} 安装包…`);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
    }
  };

  const backupAndInstall = async () => {
    if (!downloadState?.installer_path) return;
    const confirmed = window.confirm(
      `即将安装拾源 v${downloadState.version ?? ""}：\n\n` +
      "1. 自动锁定当前数据目录指针，并对数据库执行刷盘与升级前备份；\n" +
      "2. 优雅关闭本地核心与数据库服务，然后启动安装向导；\n" +
      "3. 原有文件副本、知识库与设置全部保留不丢失。\n\n是否继续？",
    );
    if (!confirmed) return;
    setInstallingUpdate(true);
    setError(null);
    setNote(null);
    try {
      const prepared = await api.prepareSystemUpdate();
      setNote(`升级前备份已完成（${prepared.backup_kind}），正在关闭核心并启动安装程序…`);
      await installDownloadedUpdate(downloadState.installer_path);
    } catch (err) {
      setError(err instanceof Error ? err.message : String(err));
      setInstallingUpdate(false);
    }
  };

  const answerNeedsEndpoint = answer && answer.provider !== "extractive";

  return (
    <div className="view">
      <header className="view-head view-head-stack">
        <div>
          <p className="eyebrow">更新 · 存储 · 模型 · 解析</p>
          <h1>设置</h1>
        </div>
      </header>

      <Toast text={error || note} tone={error ? "error" : "info"} />

      <section className="panel" aria-label="软件更新">
        <div className="panel-head">
          <h2>软件更新</h2>
          <span className="muted small-text">
            当前版本 v{updateSettings?.current_version || "0.13.0"}
            {updateCheck ? ` · 最新 v${updateCheck.latest_version}（${updateCheck.source_label}）` : ""}
          </span>
        </div>
        <div className="settings-grid">
          <label>
            更新获取渠道
            <select
              value={updateSettings?.channel ?? "auto"}
              disabled={saving === "update" || checkingUpdate}
              onChange={(event) => void changeUpdateChannel(event.target.value as AppUpdateChannel)}
            >
              <option value="auto">自动优选（拾源官网 yangzz.online / GitHub）</option>
              <option value="official">拾源官网（https://yangzz.online/SourceLoom/）</option>
              <option value="github">GitHub（https://github.com/JunyangLian/SourceLoom）</option>
            </select>
          </label>
        </div>
        <p className="muted small-text">
          点击「检查更新」才会连接所选官方源。升级前会自动锁定数据目录指针、执行数据库刷盘与备份，并优雅关闭本地服务后再覆盖安装，旧数据完整保留。
        </p>
        <div className="panel-actions">
          <button
            className="primary"
            disabled={checkingUpdate || downloadState?.status === "downloading" || installingUpdate}
            onClick={() => void checkUpdate()}
          >
            {checkingUpdate ? "正在检查更新…" : "检查更新"}
          </button>
          {updateCheck?.has_update && updateCheck.download_url && downloadState?.status !== "downloading" && (
            <button
              className="ghost small"
              disabled={installingUpdate}
              onClick={() => void downloadUpdate()}
            >
              下载 v{updateCheck.latest_version}
              {updateCheck.size_bytes ? ` (${formatSize(updateCheck.size_bytes)})` : ""}
            </button>
          )}
          {downloadState?.status === "verified" && downloadState.installer_path && (
            <button
              className="primary"
              disabled={installingUpdate}
              onClick={() => void backupAndInstall()}
            >
              {installingUpdate ? "正在备份并准备安装…" : `备份并安装 v${downloadState.version ?? ""}`}
            </button>
          )}
        </div>
        {downloadState?.status === "downloading" && (
          <p className="muted small-text">
            正在下载 v{downloadState.version}：
            {downloadState.total_bytes > 0
              ? ` ${Math.round(downloadState.progress * 100)}%（${formatSize(downloadState.downloaded_bytes)} / ${formatSize(downloadState.total_bytes)}）`
              : ` 已下载 ${formatSize(downloadState.downloaded_bytes)}`}
          </p>
        )}
        {updateCheck?.has_update && updateCheck.notes ? (
          <details className="small-text">
            <summary>查看 v{updateCheck.latest_version} 更新说明</summary>
            <pre style={{ whiteSpace: "pre-wrap", marginTop: "8px" }}>{updateCheck.notes}</pre>
          </details>
        ) : null}
      </section>

      <section className="panel" aria-label="数据存储位置">
        <div className="panel-head">
          <h2>数据存储</h2>
          <span className="muted small-text">
            {storage ? `已占用 ${formatSize(storage.size_bytes)}` : "读取中…"}
          </span>
        </div>
        {storage ? (
          <>
            <div className="settings-grid">
              <label>
                存储位置
                <input type="text" readOnly value={storage.data_dir} title={storage.data_dir} />
              </label>
            </div>
            <p className="muted small-text">
              默认保存在安装目录下的 data 文件夹。更改位置会自动将现有的收件箱、知识库副本及关联记录完整迁移过去。
            </p>
            <div className="panel-actions">
              <button
                className="ghost small"
                disabled={moving || storage.source === "env"}
                onClick={() => void changeStorage()}
              >
                {moving ? "正在迁移原有数据…" : "更改位置…"}
              </button>
              <button
                className="ghost small"
                onClick={() => void openFile(storage.data_dir)}
              >
                打开文件夹
              </button>
            </div>
          </>
        ) : (
          <p className="muted small-text">正在读取存储位置…</p>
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
                value={answer.provider === "extractive" ? "extractive" : "openai"}
                onChange={(event) => {
                  const nextProvider = event.target.value as AnswerSettings["provider"];
                  setAnswer({
                    ...answer,
                    provider: nextProvider,
                    allow_cloud: nextProvider !== "extractive",
                  });
                }}
              >
                <option value="extractive">软件本身</option>
                <option value="openai">软件本身 + 大模型</option>
              </select>
            </label>
            {answerNeedsEndpoint ? (
              <>
                <label>
                  服务地址
                  <input
                    type="text"
                    value={answer.base_url}
                    placeholder="例如 https://api.deepseek.com/v1 或 http://127.0.0.1:11434"
                    onChange={(event) => setAnswer({ ...answer, base_url: event.target.value })}
                  />
                </label>
                <label>
                  模型
                  <input
                    type="text"
                    value={answer.model}
                    placeholder="例如 deepseek-chat、gpt-4o-mini、qwen2.5"
                    onChange={(event) => setAnswer({ ...answer, model: event.target.value })}
                  />
                </label>
                <label>
                  API Key
                  <input
                    type="password"
                    value={answer.api_key ?? ""}
                    placeholder={
                      answer.has_key
                        ? "已保存（留空不修改）"
                        : isLocalModelUrl(answer.base_url)
                          ? "本地模型可留空"
                          : "仅本地加密保存"
                    }
                    onChange={(event) => setAnswer({ ...answer, api_key: event.target.value })}
                  />
                </label>
                {!isLocalModelUrl(answer.base_url) && privacy ? (
                  <>
                    <label className="checkbox-line">
                      <input
                        type="checkbox"
                        checked={privacy.cloud_redaction_enabled}
                        onChange={(event) =>
                          setPrivacy({
                            ...privacy,
                            cloud_redaction_enabled: event.target.checked,
                          })
                        }
                      />
                      发往外部模型前自动脱敏敏感信息（回答返回后本地自动还原）
                    </label>
                    {privacy.cloud_redaction_enabled ? (
                      <label style={{ gridColumn: "1 / -1" }}>
                        云端脱敏预设
                        <select
                          aria-label="云端脱敏预设"
                          value={privacy.cloud_redaction_preset || "strict_pii"}
                          onChange={(event) =>
                            setPrivacy({
                              ...privacy,
                              cloud_redaction_preset: event.target.value,
                            })
                          }
                        >
                          <option value="strict_pii">strict_pii（零语义损，推荐）</option>
                          <option value="full_entity">full_entity（高敏分享档）</option>
                        </select>
                        <small className="muted">
                          strict_pii 仅脱敏证件、手机、邮箱、卡号、密钥与本机路径，不伤公司名/人名/项目名/术语；full_entity 额外脱敏人名与自定义词库。
                        </small>
                      </label>
                    ) : null}
                  </>
                ) : null}
              </>
            ) : null}
            <details className="small-text" style={{ gridColumn: "1 / -1" }}>
              <summary>高级：快速子模型与私有兜底槽位</summary>
              <div className="settings-grid" style={{ marginTop: "8px" }}>
                <label className="checkbox-line">
                  <input
                    type="checkbox"
                    checked={Boolean(answer.fast_enabled)}
                    onChange={(event) => setAnswer({ ...answer, fast_enabled: event.target.checked })}
                  />
                  启用快速子模型（查询改写、摘要与后台巡检，未启用时自动回退主模型）
                </label>
                {answer.fast_enabled ? (
                  <>
                    <label>
                      快速模型服务地址
                      <input
                        type="text"
                        value={answer.fast_base_url || ""}
                        placeholder="例如 https://api.deepseek.com/v1"
                        onChange={(event) => setAnswer({ ...answer, fast_base_url: event.target.value })}
                      />
                    </label>
                    <label>
                      快速模型名称
                      <input
                        type="text"
                        value={answer.fast_model || ""}
                        placeholder="例如 kimi-k3.2-flash"
                        onChange={(event) => setAnswer({ ...answer, fast_model: event.target.value })}
                      />
                    </label>
                    <label>
                      快速模型 API Key
                      <input
                        type="password"
                        value={answer.fast_api_key || ""}
                        placeholder={answer.has_fast_key ? "已保存（留空不修改）" : "仅本地加密保存"}
                        onChange={(event) => setAnswer({ ...answer, fast_api_key: event.target.value })}
                      />
                    </label>
                  </>
                ) : null}
                <label className="checkbox-line">
                  <input
                    type="checkbox"
                    checked={Boolean(answer.local_fallback_enabled)}
                    onChange={(event) =>
                      setAnswer({ ...answer, local_fallback_enabled: event.target.checked })
                    }
                  />
                  启用仅本地/内网私有兜底模型（local_only 项目拦截云端时自动切换）
                </label>
                {answer.local_fallback_enabled ? (
                  <>
                    <label>
                      私有兜底服务地址
                      <input
                        type="text"
                        value={answer.local_fallback_base_url || ""}
                        placeholder="留空使用本机 Ollama 默认地址"
                        onChange={(event) =>
                          setAnswer({ ...answer, local_fallback_base_url: event.target.value })
                        }
                      />
                    </label>
                    <label>
                      私有兜底模型名称
                      <input
                        type="text"
                        value={answer.local_fallback_model || ""}
                        placeholder="例如 qwen2.5:7b"
                        onChange={(event) =>
                          setAnswer({ ...answer, local_fallback_model: event.target.value })
                        }
                      />
                    </label>
                    <label className="checkbox-line">
                      <input
                        type="checkbox"
                        checked={Boolean(answer.allow_lan_local)}
                        onChange={(event) =>
                          setAnswer({ ...answer, allow_lan_local: event.target.checked })
                        }
                      />
                      允许实验室局域网私网地址（10/8、172.16/12、192.168/16）
                    </label>
                  </>
                ) : null}
              </div>
            </details>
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
                开启后，放入知识库的文件自动完成深度解析（扫描件与图片统一使用内置离线 PP-OCRv6 small 识别）；原文件未变化的条目直接跳过。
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
    </div>
  );
}
