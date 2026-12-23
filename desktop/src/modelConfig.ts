import type { AnswerSettings } from "./api";

const LOCAL_HOSTS = new Set(["127.0.0.1", "localhost", "::1", "[::1]"]);
const LAN_V4 = [
  /^10\.\d{1,3}\.\d{1,3}\.\d{1,3}$/,
  /^192\.168\.\d{1,3}\.\d{1,3}$/,
  /^172\.(1[6-9]|2\d|3[01])\.\d{1,3}\.\d{1,3}$/,
];

/** 判断填写的模型服务地址是否为本机回环地址（如本地 Ollama / vLLM / LM Studio）。 */
export function isLocalModelUrl(rawUrl: string, allowLan = false): boolean {
  const trimmed = rawUrl.trim();
  if (!trimmed) return false;
  const candidate = /^https?:\/\//i.test(trimmed) ? trimmed : `http://${trimmed}`;
  try {
    const parsed = new URL(candidate);
    const host = parsed.hostname.toLowerCase();
    if (LOCAL_HOSTS.has(host)) return true;
    if (!allowLan) return false;
    return LAN_V4.some((pattern) => pattern.test(host));
  } catch {
    return false;
  }
}

/** 规范化模型服务地址：自动补齐协议头并去除末尾斜杠。 */
export function normalizeModelBaseUrl(rawUrl: string): string {
  const trimmed = rawUrl.trim();
  if (!trimmed) return "";
  const withScheme = /^https?:\/\//i.test(trimmed)
    ? trimmed
    : `${isLocalModelUrl(trimmed) ? "http" : "https"}://${trimmed}`;
  return withScheme.replace(/\/+$/, "");
}

/** 判断当前是否已配置好可用的大模型（供检索页「智能回答」前置检查）。 */
export function isAnswerModelReady(settings: AnswerSettings): boolean {
  if (settings.provider === "extractive") return false;
  if (!settings.model.trim()) return false;
  const effectiveUrl =
    settings.base_url.trim() || (settings.provider === "ollama" ? "http://127.0.0.1:11434" : "");
  if (!effectiveUrl) return false;
  if (isLocalModelUrl(effectiveUrl)) return true;
  return Boolean(settings.has_key && settings.allow_cloud);
}
