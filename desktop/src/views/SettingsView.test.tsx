import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import SettingsView from "./SettingsView";

const mocks = vi.hoisted(() => ({
  answerSettings: vi.fn(),
  intelligence: vi.fn(),
  ingestSettings: vi.fn(),
  storageInfo: vi.fn(),
  privacySettings: vi.fn(),
  appUpdateSettings: vi.fn(),
  appUpdateDownloadStatus: vi.fn(),
  saveAnswerSettings: vi.fn(),
  savePrivacySettings: vi.fn(),
}));

vi.mock("../api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      answerSettings: mocks.answerSettings,
      intelligence: mocks.intelligence,
      ingestSettings: mocks.ingestSettings,
      storageInfo: mocks.storageInfo,
      privacySettings: mocks.privacySettings,
      appUpdateSettings: mocks.appUpdateSettings,
      appUpdateDownloadStatus: mocks.appUpdateDownloadStatus,
      saveAnswerSettings: mocks.saveAnswerSettings,
      savePrivacySettings: mocks.savePrivacySettings,
    },
  };
});

vi.mock("../tauri", () => ({
  installDownloadedUpdate: vi.fn(),
  openFile: vi.fn(),
  pickDirectory: vi.fn(),
}));

beforeEach(() => {
  mocks.answerSettings.mockReset().mockResolvedValue({
    provider: "openai",
    base_url: "https://api.example.com/v1",
    model: "demo-model",
    api_key: "",
    has_key: true,
    allow_cloud: true,
    top_k: 6,
    reasoning_effort: "low",
    max_tokens: 1600,
    fast_enabled: false,
    fast_provider: "openai",
    fast_base_url: "",
    fast_model: "",
    fast_api_key: "",
    has_fast_key: false,
    local_fallback_enabled: false,
    local_fallback_base_url: "",
    local_fallback_model: "",
    allow_lan_local: false,
  });
  mocks.intelligence.mockReset().mockResolvedValue({
    mode: "external",
    capabilities: {},
    health: { configured: true, has_key: true, model: "demo-model" },
    embedded: {},
    allowed_tasks: {},
  });
  mocks.ingestSettings.mockReset().mockResolvedValue({
    profile: "balanced",
    auto_parse: false,
    paused: false,
    concurrency: 1,
    updated_at: "2026-12-23T10:00:00+08:00",
  });
  mocks.storageInfo.mockReset().mockResolvedValue({
    data_root: "demo",
    free_bytes: 1,
    total_bytes: 2,
    app_bytes: 1,
    data_bytes: 1,
  });
  mocks.privacySettings.mockReset().mockResolvedValue({
    cloud_redaction_enabled: false,
    cloud_redaction_preset: "strict_pii",
  });
  mocks.appUpdateSettings.mockReset().mockResolvedValue(null);
  mocks.appUpdateDownloadStatus.mockReset().mockResolvedValue(null);
  mocks.saveAnswerSettings.mockReset().mockImplementation(async (payload: Record<string, unknown>) => ({
    provider: payload.provider,
    base_url: payload.base_url,
    model: payload.model,
    api_key: "",
    has_key: true,
    allow_cloud: payload.allow_cloud,
    top_k: 6,
    reasoning_effort: "low",
    max_tokens: 1600,
    fast_enabled: Boolean(payload.fast_enabled),
    fast_provider: payload.fast_provider,
    fast_base_url: payload.fast_base_url,
    fast_model: payload.fast_model,
    fast_api_key: "",
    has_fast_key: Boolean(payload.fast_api_key),
    local_fallback_enabled: Boolean(payload.local_fallback_enabled),
    local_fallback_base_url: payload.local_fallback_base_url,
    local_fallback_model: payload.local_fallback_model,
    allow_lan_local: Boolean(payload.allow_lan_local),
  }));
  mocks.savePrivacySettings.mockReset().mockImplementation(async (payload: Record<string, unknown>) => payload);
});

describe("SettingsView 云端脱敏预设", () => {
  it("开启云端脱敏后展示 preset 下拉并随保存提交", async () => {
    render(<SettingsView ready />);
    const checkbox = await screen.findByLabelText(/发往外部模型前自动脱敏敏感信息/);
    expect(screen.queryByLabelText("云端脱敏预设")).toBeNull();

    fireEvent.click(checkbox);
    const preset = await screen.findByLabelText("云端脱敏预设");
    expect((preset as HTMLSelectElement).value).toBe("strict_pii");
    fireEvent.change(preset, { target: { value: "full_entity" } });

    fireEvent.click(screen.getByRole("button", { name: "保存" }));
    await waitFor(() => expect(mocks.savePrivacySettings).toHaveBeenCalledTimes(1));
    expect(mocks.savePrivacySettings).toHaveBeenCalledWith({
      cloud_redaction_enabled: true,
      cloud_redaction_preset: "full_entity",
    });
  });

  it("刷新回显已保存的 full_entity 预设", async () => {
    mocks.privacySettings.mockResolvedValue({
      cloud_redaction_enabled: true,
      cloud_redaction_preset: "full_entity",
    });
    render(<SettingsView ready />);
    const preset = await screen.findByLabelText("云端脱敏预设");
    expect((preset as HTMLSelectElement).value).toBe("full_entity");
  });
});
