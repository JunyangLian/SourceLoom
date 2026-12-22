import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  health: vi.fn(),
  stats: vi.fn(),
  sources: vi.fn(),
  search: vi.fn(),
  freshness: vi.fn(),
  activity: vi.fn(),
  thumbnail: vi.fn(),
  discardPending: vi.fn(),
  addSource: vi.fn(),
  scan: vi.fn(),
  ocr: vi.fn(),
  setState: vi.fn(),
  removeSource: vi.fn(),
  knowledgePage: vi.fn(),
  knowledgePack: vi.fn(),
  intelligence: vi.fn(),
  answerSettings: vi.fn(),
  saveAnswerSettings: vi.fn(),
  saveIngestSettings: vi.fn(),
  ingestSettings: vi.fn(),
  pickFiles: vi.fn(),
  embeddingSettings: vi.fn(),
  saveEmbeddingSettings: vi.fn(),
  querySettings: vi.fn(),
  saveQuerySettings: vi.fn(),
  ocrSettings: vi.fn(),
  saveOcrSettings: vi.fn(),
  storageInfo: vi.fn(),
  setStorageLocation: vi.fn(),
  events: vi.fn(),
  jobs: vi.fn(),
  maintenance: vi.fn(),
  retryJob: vi.fn(),
  externalClients: vi.fn(),
  inventoryFileTypes: vi.fn(),
  inventoryFiles: vi.fn(),
  inventoryFacets: vi.fn(),
  selectFiles: vi.fn(),
  ingestRecords: vi.fn(),
  versionCandidates: vi.fn(),
  versionCandidate: vi.fn(),
  versionAction: vi.fn(),
  assetVersions: vi.fn(),
  versionText: vi.fn(),
  spriteCollect: vi.fn(),
  spriteRecent: vi.fn(),
  sourceParseResults: vi.fn(),
  documentText: vi.fn(),
  updatesOverview: vi.fn(),
  checkUpdates: vi.fn(),
  rebuildFamilies: vi.fn(),
  documentFamilies: vi.fn(),
  documentFamily: vi.fn(),
  documentFamilyMembers: vi.fn(),
  familyMembersByAsset: vi.fn(),
  familyDiff: vi.fn(),
  projects: vi.fn(),
  project: vi.fn(),
  createProject: vi.fn(),
  updateProject: vi.fn(),
  deleteProject: vi.fn(),
  projectAssets: vi.fn(),
  projectKnowledge: vi.fn(),
  addProjectSource: vi.fn(),
  removeProjectSource: vi.fn(),
  addProjectAssets: vi.fn(),
  duplicates: vi.fn(),
  decideDuplicates: vi.fn(),
  libraries: vi.fn(),
  createLibrary: vi.fn(),
  renameLibrary: vi.fn(),
  deleteLibrary: vi.fn(),
  addLibraryFiles: vi.fn(),
  importLibraryLocations: vi.fn(),
  removeLibraryFiles: vi.fn(),
  libraryUpdates: vi.fn(),
  libraryUpdateDetail: vi.fn(),
  checkLibraryUpdates: vi.fn(),
  libraryUpdateAction: vi.fn(),
  documentSourceBlob: vi.fn(),
  documentFacsimile: vi.fn(),
  startDocumentFacsimile: vi.fn(),
  documentFacsimilePage: vi.fn(),
  translationSettings: vi.fn(),
  saveTranslationSettings: vi.fn(),
  translateEngine: vi.fn(),
  translateModels: vi.fn(),
  downloadTranslateModel: vi.fn(),
  deleteTranslateModel: vi.fn(),
  translate: vi.fn(),
}));

vi.mock("./api", () => ({
  api: mocks,
  formatTime: (value: string | null) => value ?? "—",
  formatSize: (value: number) => `${value} B`,
}));

vi.mock("./tauri", () => ({
  isTauri: () => false,
  openFile: vi.fn(),
  pickDirectory: vi.fn(),
  pickFiles: mocks.pickFiles,
}));

import App from "./App";

const STATS = {
  files: { available: 4, missing: 0, offline: 0, stale: 1 },
  by_ext: [{ ext: "md", count: 4 }],
  sources: [
    {
      source_id: "src_1",
      label: "资料",
      root_uri: "D:\\资料",
      state: "active",
      health: "ok",
      last_scan_at: "2026-11-22T10:00:00+08:00",
      available: 4,
      stale: 1,
    },
  ],
  coverage: {
    directory_level: "L0",
    directory_indexed: 4,
    content_level: "L1",
    content_indexed: 2,
    content_pending: 0,
    content_empty: 0,
    content_failed: 0,
    content_unsupported: 0,
    low_quality: 0,
    ocr_indexed: 0,
    ocr_empty: 0,
    ocr_failed: 0,
    ocr_pending: 0,
    mixed_pdf: 0,
    ocr_policy: "rapidocr",
    ocr_available: true,
    ocr_engine: "rapidocr",
    ocr_languages: ["zh-Hans-CN"],
    ocr_message: null,
  },
  maintenance: {
    jobs: {},
    chunks: 10,
    artifacts: 4,
    db_bytes: 2048,
    running: {
      running: false,
      kind: null,
      source_id: null,
      started_at: null,
      message: null,
    },
    budget: { date: "2026-11-22", l1_used: 1, l1_limit: 500, l2_used: 0, l2_limit: 200 },
    vectors: 0,
    embedding: {
      provider: "none",
      base_url: "",
      model: "",
      allow_cloud: false,
      top_k: 6,
      has_key: false,
    },
  },
};

const UPDATES = {
  auto_parse: true,
  paused: false,
  profile: "balanced" as const,
  watcher_running: true,
  watch_enabled: true,
  last_sync_at: "2026-11-22T10:00:00+08:00",
  summary: {
    pending_l1: 2,
    pending_l2: 1,
    parsed_24h: 5,
    failed: 0,
    sources: 2,
    awaiting_policy: 0,
  },
  recent: [
    {
      name: "报告.md",
      path: "D:\\资料\\报告.md",
      source_id: "src_1",
      source_label: "资料",
      stage: "L1",
      state: "ok",
      quality: "good",
      chars: 12,
      created_at: "2026-11-22T10:00:00+08:00",
    },
  ],
  failures: [],
  generated_at: "2026-11-22T10:01:00+08:00",
};

const GLOBAL_PROJECT = {
  project_id: "prj_global",
  name: "全局项目",
  description: "数据页录入的文件夹自动归入全局项目",
  status: "active",
  kind: "global",
  retrieval_policy: "global",
  privacy_policy: "external_allowed",
  created_at: "2026-11-22T10:00:00+08:00",
  updated_at: "2026-11-22T10:00:00+08:00",
  stats: {
    assets: 0, primary: 0, linked: 0, excluded: 0, usable: 0, parsed: 0,
    embedded: 0, failed: 0, pending: 0, sources: 0, last_updated: null,
  },
  sources: [],
  source_count: 0,
  primary_count: 0,
  linked_count: 0,
  excluded_count: 0,
};

beforeEach(() => {
  window.localStorage.clear();
  mocks.health.mockResolvedValue({ status: "ok", version: "0.1.0", db: "test.db" });
  mocks.stats.mockResolvedValue(STATS);
  mocks.activity.mockResolvedValue({ pending: 0, updates: 0, recent: [] });
  mocks.sources.mockResolvedValue({ items: [] });
  mocks.inventoryFiles.mockResolvedValue({ items: [], total: 0, limit: 400, offset: 0 });
  mocks.ingestRecords.mockResolvedValue({ items: [] });
  mocks.inventoryFacets.mockResolvedValue({
    exts: [], dirs: [], summary: { total: 0, selected: 0, discovered: 0 },
  });
  mocks.versionCandidates.mockResolvedValue({ items: [], counts: {} });
  mocks.assetVersions.mockResolvedValue({
    asset_id: "", superseded_by: null, path: null, versions: [],
  });
  mocks.versionText.mockResolvedValue({ version_id: "", text: "" });
  mocks.spriteRecent.mockResolvedValue({ items: [], inbox: "" });
  mocks.search.mockResolvedValue({
    query: "",
    total: 0,
    strong: 0,
    items: [],
    index_level: "L1",
    content_hits: 0,
    truncated: false,
    stale: false,
    rewritten: null,
    vector_used: false,
    vector_model: null,
    vector_error: null,
  });
  mocks.freshness.mockResolvedValue({
    stale: false,
    stale_files: 0,
    pending_jobs: 0,
    failed_jobs: 0,
    sources: [],
  });
  mocks.knowledgePage.mockResolvedValue({
    project: null,
    sections: [
      { id: "facts", title: "已知事实", items: [] },
      { id: "sources", title: "资料来源", items: [] },
    ],
  });
  mocks.knowledgePack.mockResolvedValue({
    query: "",
    facts: [],
    source_statements: [],
    evidence: [],
    conflicts: [],
    missing_evidence: [],
    coverage: {},
    budget: { max_facts: 8, max_chars: 6000, used_facts: 0, used_chars: 0 },
  });
  mocks.intelligence.mockResolvedValue({
    mode: "none",
    capabilities: { provider: "none", tasks: {} },
    health: { configured: false, has_key: false, model: null, policy: "external_allowed" },
    allowed_tasks: {},
  });
  mocks.answerSettings.mockResolvedValue({
    provider: "extractive",
    base_url: "",
    model: "",
    allow_cloud: false,
    top_k: 6,
    has_key: false,
  });
  mocks.embeddingSettings.mockResolvedValue({
    provider: "none",
    base_url: "",
    model: "",
    allow_cloud: false,
    top_k: 6,
    has_key: false,
  });
  mocks.querySettings.mockResolvedValue({ custom: [], builtin_groups: 3 });
  mocks.ocrSettings.mockResolvedValue({ policy: "rapidocr", engines: [] });
  mocks.storageInfo.mockResolvedValue({
    data_dir: "D:\\paper_pilot_data\\desktop_smoke",
    default_dir: "D:\\paper_pilot_data\\desktop_smoke",
    source: "default",
    env_home: null,
    pointer: "C:\\Users\\test\\AppData\\Local\\ShiyuanData\\data-location.txt",
    packaged: false,
    size_bytes: 1024,
  });
  mocks.ingestSettings.mockResolvedValue({
    profile: "balanced",
    paused: false,
    auto_parse: true,
    profiles: [
      { key: "quiet", label: "安静" },
      { key: "balanced", label: "平衡" },
      { key: "fast", label: "快速" },
    ],
  });
  mocks.pickFiles.mockResolvedValue([]);
  mocks.duplicates.mockResolvedValue({ items: [], count: 0, threshold: 0.85 });
  mocks.libraries.mockResolvedValue({ items: [], count: 0 });
  mocks.libraryUpdates.mockResolvedValue({ items: [], count: 0 });
  mocks.libraryUpdateDetail.mockResolvedValue({});
  mocks.checkLibraryUpdates.mockResolvedValue({
    checked: 0, changed: 0, created: 0, missing: 0,
  });
  mocks.libraryUpdateAction.mockResolvedValue({ state: "resolved" });
  mocks.removeLibraryFiles.mockResolvedValue({ library_id: "lib_1", removed: 1 });
  mocks.translationSettings.mockResolvedValue({ backend: "mt", direction: "auto" });
  mocks.saveTranslationSettings.mockResolvedValue({ backend: "mt", direction: "auto" });
  mocks.translateEngine.mockResolvedValue({ available: true, message: null });
  mocks.translateModels.mockResolvedValue({
    "zh-en": { pair: "zh-en", state: "ready", progress: 1, bytes: 100, error: null },
    "en-zh": { pair: "en-zh", state: "ready", progress: 1, bytes: 100, error: null },
  });
  mocks.events.mockResolvedValue({ items: [] });
  mocks.jobs.mockResolvedValue({ items: [] });
  mocks.externalClients.mockResolvedValue({ items: [] });
  mocks.updatesOverview.mockResolvedValue(UPDATES);
  mocks.checkUpdates.mockResolvedValue({ started: [] });
  mocks.documentFamilies.mockResolvedValue({ items: [] });
  mocks.projects.mockResolvedValue({ items: [GLOBAL_PROJECT], total: 1 });
  mocks.project.mockResolvedValue(GLOBAL_PROJECT);
  mocks.projectAssets.mockResolvedValue({ items: [], total: 0, limit: 100, offset: 0 });
  mocks.projectKnowledge.mockResolvedValue({
    summaries: [], entities: [], relations: [], questions: [],
  });
  vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
    callback(0);
    return 1;
  });
  vi.stubGlobal("cancelAnimationFrame", () => undefined);
});

afterEach(() => {
  vi.unstubAllGlobals();
});

async function settle() {
  await act(async () => {
    await Promise.resolve();
    await Promise.resolve();
    await Promise.resolve();
  });
}

async function renderApp() {
  const utils = render(<App />);
  await settle();
  return utils;
}

async function openLibraryDetail() {
  mocks.libraries.mockResolvedValue({
    items: [
      {
        library_id: "lib_1",
        name: "研究甲",
        kind: "library",
        path: "D:\\ShiyuanData\\libraries\\lib_1",
        is_default: false,
        can_add: true,
        can_delete: true,
        file_count: 0,
        char_count: 0,
        updated_at: null,
        update_count: 1,
      },
    ],
    count: 1,
  });
  await renderApp();
  fireEvent.click(screen.getByRole("button", { name: /^知识库/ }));
  await settle();
  fireEvent.click(await screen.findByRole("button", { name: "打开" }));
  await settle();
}

describe("页面整合", () => {
  it("在设置前提供独立的 Personal Agent 入口，保留原导航顺序", async () => {
    const { container } = await renderApp();
    const labels = [...container.querySelectorAll(".nav .nav-label")].map(
      (element) => element.textContent,
    );
    expect(labels).toEqual(["检索", "智能检索", "知识库", "收件箱", "小精灵", "Personal Agent", "设置"]);
    expect(screen.getByRole("button", { name: "Personal Agent（Beta）" })).toBeTruthy();
    expect(screen.queryByLabelText("任务目标")).toBeNull();
  });

  it("知识库可以列出多个知识库并打开文件预览", async () => {
    mocks.libraries.mockResolvedValue({
      items: [
        {
          library_id: "lib_1",
          name: "研究甲",
          kind: "library",
          path: "D:\\ShiyuanData\\libraries\\lib_1",
          is_default: false,
          can_add: true,
          can_delete: true,
          file_count: 1,
          char_count: 18,
          updated_at: "2026-12-05T10:00:00+08:00",
        },
      ],
      count: 1,
    });
    mocks.inventoryFiles.mockResolvedValue({
      items: [
        {
          location_id: "loc_1",
          asset_id: "ast_1",
          name: "报告.md",
          path: "D:\\ShiyuanData\\libraries\\lib_1\\报告.md",
          rel_path: "报告.md",
          ext: "md",
          size: 2048,
          mtime: "2026-11-22T10:00:00+08:00",
          first_seen_at: "2026-11-22T10:00:00+08:00",
          status: "ingested",
          selected: true,
          char_count: 18,
        },
      ],
      total: 1,
      limit: 500,
      offset: 0,
    });
    mocks.documentSourceBlob.mockResolvedValue({
      text: async () => "# 原始报告\n\n样本量 42",
    });
    mocks.documentText.mockResolvedValue({
      location_id: "loc_1",
      name: "报告.md",
      path: "D:\\ShiyuanData\\libraries\\lib_1\\报告.md",
      rel_path: "报告.md",
      ext: "md",
      chars: 18,
      truncated: false,
      text: "# 报告\n\n样本量 42",
    });

    await renderApp();
    fireEvent.click(screen.getByRole("button", { name: /^知识库/ }));
    await settle();

    expect(await screen.findByRole("heading", { name: "知识库" })).toBeTruthy();
    expect(await screen.findByText("研究甲")).toBeTruthy();
    expect(screen.getByRole("button", { name: "新建知识库" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "打开" }));
    await settle();

    expect(await screen.findByRole("heading", { name: "研究甲" })).toBeTruthy();
    expect((await screen.findAllByText("报告.md")).length).toBeGreaterThan(0);

    fireEvent.click(screen.getByRole("button", { name: "预览" }));
    const splitDialog = await screen.findByRole("dialog", { name: "报告.md 的预览" });
    expect(within(splitDialog).getByText("源文件")).toBeTruthy();
    expect(within(splitDialog).getByText("提取正文（Markdown）")).toBeTruthy();
    expect(await within(splitDialog).findByText(/原始报告/)).toBeTruthy();
    expect((await within(splitDialog).findAllByText(/样本量 42/)).length).toBeGreaterThan(0);
    fireEvent.click(within(splitDialog).getByRole("button", { name: "关闭" }));

    fireEvent.click(screen.getByRole("button", { name: "正文" }));
    const dialog = await screen.findByRole("dialog", { name: "报告.md 的正文预览" });
    expect(within(dialog).getByText(/样本量 42/)).toBeTruthy();
  });

  it("预览里可以把英文提取正文翻译成中文", async () => {
    mocks.libraries.mockResolvedValue({
      items: [
        {
          library_id: "lib_1",
          name: "研究甲",
          kind: "library",
          path: "D:\\ShiyuanData\\libraries\\lib_1",
          is_default: false,
          can_add: true,
          can_delete: true,
          file_count: 1,
          char_count: 24,
          updated_at: "2026-12-05T10:00:00+08:00",
        },
      ],
      count: 1,
    });
    mocks.inventoryFiles.mockResolvedValue({
      items: [
        {
          location_id: "loc_1",
          asset_id: "ast_1",
          name: "报告.md",
          path: "D:\\ShiyuanData\\libraries\\lib_1\\报告.md",
          rel_path: "报告.md",
          ext: "md",
          size: 2048,
          mtime: "2026-11-22T10:00:00+08:00",
          first_seen_at: "2026-11-22T10:00:00+08:00",
          status: "ingested",
          selected: true,
          char_count: 24,
        },
      ],
      total: 1,
      limit: 500,
      offset: 0,
    });
    mocks.documentSourceBlob.mockResolvedValue({
      text: async () => "# Report\n\nSample size 42",
    });
    mocks.documentText.mockResolvedValue({
      location_id: "loc_1",
      name: "报告.md",
      path: "D:\\ShiyuanData\\libraries\\lib_1\\报告.md",
      rel_path: "报告.md",
      ext: "md",
      chars: 24,
      truncated: false,
      text: "# Report\n\nSample size 42",
    });
    mocks.translate.mockResolvedValue({
      text: "# 报告\n\n样本量 42。",
      direction: "en-zh",
      backend: "mt",
    });

    await renderApp();
    fireEvent.click(screen.getByRole("button", { name: /^知识库/ }));
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "打开" }));
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "预览" }));

    const dialog = await screen.findByRole("dialog", { name: "报告.md 的预览" });
    expect((await within(dialog).findAllByText(/Sample size 42/)).length)
      .toBeGreaterThan(0);
    fireEvent.click(within(dialog).getByRole("button", { name: "翻译为中文" }));
    await waitFor(() => expect(mocks.translate).toHaveBeenCalledWith({
      text: "# Report\n\nSample size 42",
      direction: "en-zh",
    }));
    expect(await within(dialog).findByText(/样本量 42。/)).toBeTruthy();
  });

  it("PDF 预览可以切换到版式译文并整篇翻译", async () => {
    mocks.libraries.mockResolvedValue({
      items: [
        {
          library_id: "lib_1",
          name: "研究甲",
          kind: "library",
          path: "D:\\ShiyuanData\\libraries\\lib_1",
          is_default: false,
          can_add: true,
          can_delete: true,
          file_count: 1,
          char_count: 24,
          updated_at: "2026-12-05T10:00:00+08:00",
        },
      ],
      count: 1,
    });
    mocks.inventoryFiles.mockResolvedValue({
      items: [
        {
          location_id: "loc_1",
          asset_id: "ast_1",
          name: "论文.pdf",
          path: "D:\\ShiyuanData\\libraries\\lib_1\\论文.pdf",
          rel_path: "论文.pdf",
          ext: "pdf",
          size: 2048,
          mtime: "2026-11-22T10:00:00+08:00",
          first_seen_at: "2026-11-22T10:00:00+08:00",
          status: "ingested",
          selected: true,
          char_count: 24,
        },
      ],
      total: 1,
      limit: 500,
      offset: 0,
    });
    mocks.documentSourceBlob.mockResolvedValue({ text: async () => "" });
    mocks.documentText.mockResolvedValue({
      location_id: "loc_1",
      name: "论文.pdf",
      path: "D:\\ShiyuanData\\libraries\\lib_1\\论文.pdf",
      rel_path: "论文.pdf",
      ext: "pdf",
      chars: 0,
      truncated: false,
      text: "",
    });
    const idle = {
      location_id: "loc_1",
      state: "idle" as const,
      stage: null,
      done: 0,
      total: 0,
      message: null,
      page_count: 9,
      translated_pages: 0,
      model: null,
      pages: [],
    };
    const running = {
      ...idle,
      state: "running" as const,
      stage: "translate" as const,
      total: 20,
    };
    mocks.documentFacsimile.mockResolvedValueOnce(idle).mockResolvedValue(running);
    mocks.startDocumentFacsimile.mockResolvedValue(running);
    // jsdom 没有对象地址接口
    Object.defineProperty(URL, "createObjectURL", {
      configurable: true,
      value: () => "blob:preview",
    });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: () => {} });

    await renderApp();
    fireEvent.click(screen.getByRole("button", { name: /^知识库/ }));
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "打开" }));
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "预览" }));

    const dialog = await screen.findByRole("dialog", { name: "论文.pdf 的预览" });
    fireEvent.click(within(dialog).getByRole("tab", { name: "版式译文" }));
    expect(mocks.documentFacsimile).toHaveBeenCalledWith("loc_1");
    const start = await within(dialog).findByRole("button", { name: "翻译整篇（共 9 页）" });
    fireEvent.click(start);
    await waitFor(() => expect(mocks.startDocumentFacsimile).toHaveBeenCalledWith("loc_1"));
    expect(await within(dialog).findByText("正在翻译 0/20")).toBeTruthy();
  });

  it.each([
    ["图版.png", true],
    ["扫描件.tif", true],
    ["动图.gif", false],
  ])("图片 %s 的预览%s提供版式译文", async (name, supported) => {
    const ext = name.split(".").pop() as string;
    mocks.libraries.mockResolvedValue({
      items: [{
        library_id: "lib_1", name: "研究甲", kind: "library",
        path: "D:\\ShiyuanData\\libraries\\lib_1", is_default: false,
        can_add: true, can_delete: true, file_count: 1, char_count: 0,
        updated_at: "2026-12-05T10:00:00+08:00",
      }],
      count: 1,
    });
    mocks.inventoryFiles.mockResolvedValue({
      items: [{
        location_id: "loc_1", asset_id: "ast_1", name,
        path: `D:\\ShiyuanData\\libraries\\lib_1\\${name}`, rel_path: name, ext,
        size: 2048, mtime: "2026-11-22T10:00:00+08:00",
        first_seen_at: "2026-11-22T10:00:00+08:00", status: "ingested",
        selected: true, char_count: 0,
      }],
      total: 1, limit: 500, offset: 0,
    });
    mocks.documentSourceBlob.mockResolvedValue({ text: async () => "" });
    mocks.documentText.mockResolvedValue({
      location_id: "loc_1", name, path: "", rel_path: name, ext,
      chars: 0, truncated: false, text: "",
    });
    mocks.documentFacsimile.mockResolvedValue({
      location_id: "loc_1", state: "idle", stage: null, done: 0, total: 0,
      message: null, page_count: 1, translated_pages: 0, model: null, pages: [],
    });
    Object.defineProperty(URL, "createObjectURL", { configurable: true, value: () => "blob:preview" });
    Object.defineProperty(URL, "revokeObjectURL", { configurable: true, value: () => {} });

    await renderApp();
    fireEvent.click(screen.getByRole("button", { name: /^知识库/ }));
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "打开" }));
    await settle();
    fireEvent.click(screen.getByRole("button", { name: "预览" }));

    const dialog = await screen.findByRole("dialog", { name: `${name} 的预览` });
    const tab = within(dialog).queryByRole("tab", { name: "版式译文" });
    if (!supported) {
      expect(tab).toBeNull();
      return;
    }
    fireEvent.click(tab as HTMLElement);
    expect(mocks.documentFacsimile).toHaveBeenCalledWith("loc_1");
  });

  it("知识库可以新建并进入新库", async () => {    const created = {
      library_id: "lib_2",
      name: "研究乙",
      kind: "library" as const,
      path: "D:\\ShiyuanData\\libraries\\lib_2",
      is_default: false,
      can_add: true,
      can_delete: true,
      file_count: 0,
      char_count: 0,
      updated_at: null,
    };
    mocks.createLibrary.mockResolvedValue(created);

    await renderApp();
    fireEvent.click(screen.getByRole("button", { name: /^知识库/ }));
    await settle();

    fireEvent.click(await screen.findByRole("button", { name: "新建知识库" }));
    fireEvent.change(screen.getByLabelText("知识库名称"), {
      target: { value: "研究乙" },
    });
    fireEvent.click(screen.getByRole("button", { name: "创建" }));
    await settle();

    expect(mocks.createLibrary).toHaveBeenCalledWith("研究乙");
    expect(await screen.findByRole("heading", { name: "研究乙" })).toBeTruthy();
  });

  it("添加文件会保存到当前知识库并自动开始解析", async () => {
    mocks.libraries.mockResolvedValue({
      items: [
        {
          library_id: "lib_1",
          name: "研究甲",
          kind: "library",
          path: "D:\\ShiyuanData\\libraries\\lib_1",
          is_default: false,
          can_add: true,
          can_delete: true,
          file_count: 0,
          char_count: 0,
          updated_at: null,
        },
      ],
      count: 1,
    });
    mocks.pickFiles.mockResolvedValue(["D:\\扫描件.png"]);
    mocks.addLibraryFiles.mockResolvedValue({
      library_id: "lib_1",
      collected: 1,
      started: true,
      items: [
        {
          name: "扫描件.png",
          source_path: "D:\\扫描件.png",
          path: "D:\\ShiyuanData\\libraries\\lib_1\\扫描件.png",
          status: "collected",
          message: "已保存到知识库",
          location_id: "loc_9",
        },
      ],
    });

    await renderApp();
    fireEvent.click(screen.getByRole("button", { name: /^知识库/ }));
    await settle();
    fireEvent.click(await screen.findByRole("button", { name: "打开" }));
    await settle();

    fireEvent.click(await screen.findByRole("button", { name: "添加文件" }));
    await settle();

    expect(await screen.findByText(/已保存并放入 1 个文件，正在自动深度解析/)).toBeTruthy();
    expect(mocks.addLibraryFiles).toHaveBeenCalledWith(
      "lib_1",
      ["D:\\扫描件.png"],
    );
  });

  it("收件箱可以挑选目标知识库再入库", async () => {
    mocks.sources.mockResolvedValue({
      items: [
        {
          source_id: "src_inbox",
          root_uri: "D:\\inbox",
          label: "拾源收件箱",
          state: "active",
          health: "ok",
          last_scan_at: null,
          l0_completed_at: null,
          l1_completed_at: null,
          l2_completed_at: null,
          full_coverage_at: null,
          excludes: "[]",
          selection_mode: true,
          kind: "inbox",
          stats: { counts: {}, available: 0, stale: 0, missing: 0, offline: 0, last_run: null },
          parse: { total: 0, parsed: 0, failed: 0, empty: 0, pending: 0, locked: 0, unsupported: 0 },
          scanning: false,
        },
      ],
    });
    mocks.libraries.mockResolvedValue({
      items: [
        {
          library_id: "lib_default",
          name: "默认知识库",
          kind: "inbox",
          path: "D:\\inbox",
          is_default: true,
          can_add: true,
          can_delete: false,
          file_count: 0,
          char_count: 0,
          updated_at: null,
        },
        {
          library_id: "lib_1",
          name: "研究甲",
          kind: "library",
          path: "D:\\library\\lib_1",
          is_default: false,
          can_add: true,
          can_delete: true,
          file_count: 0,
          char_count: 0,
          updated_at: null,
        },
      ],
      count: 2,
    });
    mocks.inventoryFiles.mockResolvedValue({
      items: [
        {
          location_id: "loc_1",
          asset_id: "ast_1",
          name: "扫描件.png",
          path: "D:\\inbox\\扫描件.png",
          rel_path: "扫描件.png",
          ext: "png",
          size: 100,
          mtime: null,
          first_seen_at: "2026-12-05T10:00:00+08:00",
          status: "discovered",
          selected: false,
          char_count: 0,
        },
      ],
      total: 1,
      limit: 400,
      offset: 0,
    });
    mocks.importLibraryLocations.mockResolvedValue({
      library_id: "lib_1",
      library_name: "研究甲",
      moved: 1,
      skipped: 0,
      started: true,
    });

    await renderApp();
    fireEvent.click(screen.getByRole("button", { name: /^收件箱/ }));
    await settle();

    const checkbox = await screen.findByRole("checkbox", { name: "选择 扫描件.png" });
    expect((checkbox as HTMLInputElement).checked).toBe(false);
    expect(mocks.inventoryFiles).toHaveBeenCalledWith(expect.any(String),
      expect.objectContaining({ selected: "0", offset: 0 }));
    fireEvent.click(checkbox);
    fireEvent.click(screen.getByRole("button", { name: "刷新" }));
    await settle();
    expect((checkbox as HTMLInputElement).checked).toBe(true);
    fireEvent.click(checkbox);
    fireEvent.click(screen.getByRole("button", { name: "刷新" }));
    await settle();
    expect((checkbox as HTMLInputElement).checked).toBe(false);
    fireEvent.click(checkbox);
    await screen.findByRole("option", { name: "研究甲" });
    fireEvent.change(screen.getByLabelText("选择知识库"), {
      target: { value: "lib_1" },
    });
    const addButton = screen.getByRole("button", { name: /加入知识库/ });
    await waitFor(() => expect((addButton as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(addButton);
    await settle();

    expect(mocks.importLibraryLocations).toHaveBeenCalledWith("lib_1", ["loc_1"]);
    expect(await screen.findByText(/已把 1 个文件移入「研究甲」/)).toBeTruthy();
  });

  it("收件箱预览左侧显示源文件右侧显示提取正文", async () => {
    mocks.sources.mockResolvedValue({
      items: [
        {
          source_id: "src_inbox",
          root_uri: "D:\\inbox",
          label: "拾源收件箱",
          state: "active",
          health: "ok",
          last_scan_at: null,
          l0_completed_at: null,
          l1_completed_at: null,
          l2_completed_at: null,
          full_coverage_at: null,
          excludes: "[]",
          selection_mode: true,
          kind: "inbox",
          stats: { counts: {}, available: 0, stale: 0, missing: 0, offline: 0, last_run: null },
          parse: { total: 0, parsed: 0, failed: 0, empty: 0, pending: 0, locked: 0, unsupported: 0 },
          scanning: false,
        },
      ],
    });
    mocks.inventoryFiles.mockResolvedValue({
      items: [
        {
          location_id: "loc_1",
          asset_id: "ast_1",
          name: "笔记.md",
          path: "D:\\inbox\\笔记.md",
          rel_path: "笔记.md",
          ext: "md",
          size: 100,
          mtime: null,
          first_seen_at: "2026-12-05T10:00:00+08:00",
          status: "discovered",
          selected: false,
          chars: 18,
        },
      ],
      total: 1,
      limit: 400,
      offset: 0,
    });
    mocks.documentSourceBlob.mockResolvedValue({
      text: async () => "# 原始标题\n\n样本量 42",
    });
    mocks.documentText.mockResolvedValue({
      location_id: "loc_1",
      name: "笔记.md",
      path: "D:\\inbox\\笔记.md",
      rel_path: "笔记.md",
      ext: "md",
      chars: 18,
      truncated: false,
      text: "# 提取后\n\n样本量 42",
    });

    await renderApp();
    fireEvent.click(screen.getByRole("button", { name: /^收件箱/ }));
    await settle();

    fireEvent.click(await screen.findByRole("button", { name: "预览" }));
    const dialog = await screen.findByRole("dialog", { name: "笔记.md 的预览" });
    expect(within(dialog).getByText("源文件")).toBeTruthy();
    expect(within(dialog).getByText("提取正文（Markdown）")).toBeTruthy();
    expect(await within(dialog).findByText(/原始标题/)).toBeTruthy();
    expect(await within(dialog).findByText(/提取后/)).toBeTruthy();
  });

  it("收件箱页展示待处理资料入口", async () => {
    await renderApp();
    fireEvent.click(screen.getByRole("button", { name: /^收件箱/ }));
    await settle();

    expect(await screen.findByRole("heading", { name: "收件箱" })).toBeTruthy();
    expect(await screen.findByText(/把图片或资料拖到桌面小精灵上/)).toBeTruthy();
  });

  it("小精灵页提供显示与位置管理", async () => {
    await renderApp();
    fireEvent.click(screen.getByRole("button", { name: /^小精灵/ }));
    await settle();

    expect(await screen.findByRole("heading", { name: "小精灵" })).toBeTruthy();
    expect(await screen.findByText(/浏览器预览模式/)).toBeTruthy();
  });

  it("返回检索后同步新增的知识库", async () => {
    await renderApp();
    fireEvent.click(screen.getByRole("button", { name: /^知识库/ }));
    await settle();
    mocks.libraries.mockResolvedValue({
      items: [{ library_id: "second", name: "新增资料", file_count: 2 }], count: 1,
    });
    fireEvent.click(screen.getByRole("button", { name: /^检索全文/ }));
    expect(await screen.findByRole("option", { name: "新增资料（2 个文件）" })).toBeTruthy();
  });

  it("默认进入检索工作台", async () => {
    await renderApp();

    expect(await screen.findByRole("heading", { name: "检索" })).toBeTruthy();
    expect(await screen.findByPlaceholderText("搜索文件名、正文或语义…")).toBeTruthy();
    expect(screen.getByRole("button", { name: "检索" })).toBeTruthy();
  });

  it("检索工作台提示索引落后", async () => {
    mocks.freshness.mockResolvedValue({
      stale: true,
      stale_files: 3,
      pending_jobs: 2,
      failed_jobs: 1,
      sources: [],
    });

    await renderApp();

    expect(await screen.findByText(/索引未完全同步：3 个文件/)).toBeTruthy();
    expect(screen.getByText(/2 个解析任务待处理/)).toBeTruthy();
    expect(screen.getByText(/1 个任务失败/)).toBeTruthy();
  });

  it("检索工作台展示证据区间与过期标记", async () => {
    mocks.search.mockResolvedValue({
      query: "样本量",
      total: 2,
      strong: 1,
      items: [
        {
          location_id: "loc_1",
          asset_id: "ast_1",
          name: "报告.md",
          path: "D:\\资料\\报告.md",
          directory: "D:\\资料",
          rel_path: "资料/报告.md",
          ext: "md",
          size: 12,
          mtime: "2026-11-22T10:00:00+08:00",
          availability: "AVAILABLE",
          index_level: "L1",
          semantic: false,
          match: "content",
          snippet: "样本量 42",
          page: 3,
          sheet: null,
          bbox: null,
          range: { kind: "page", page: 3 },
          stale: true,
          source_id: "src_1",
          source_label: "资料",
          weak: false,
        },
        {
          location_id: "loc_2",
          asset_id: "ast_2",
          name: "草稿.md",
          path: "D:\\资料\\草稿.md",
          directory: "D:\\资料",
          rel_path: "资料/草稿.md",
          ext: "md",
          size: 8,
          mtime: null,
          availability: "AVAILABLE",
          index_level: "L1",
          semantic: false,
          match: "name",
          snippet: "样本量草稿",
          page: null,
          sheet: null,
          bbox: null,
          range: null,
          stale: false,
          source_id: "src_1",
          source_label: "资料",
          weak: true,
        },
      ],
      index_level: "L1",
      content_hits: 1,
      truncated: false,
      stale: true,
      rewritten: null,
      vector_used: true,
      vector_model: "bge-small",
      vector_error: null,
    });

    await renderApp();
    fireEvent.change(screen.getByPlaceholderText("搜索文件名、正文或语义…"), {
      target: { value: "样本量" },
    });
    fireEvent.click(screen.getByRole("button", { name: "检索" }));
    await settle();

    expect(await screen.findByText("报告.md")).toBeTruthy();
    expect(screen.getByText("第 3 页")).toBeTruthy();
    expect(screen.getByText("索引可能过期")).toBeTruthy();
    expect(screen.getByText(/引用前请打开原文件确认/)).toBeTruthy();
    expect(screen.getByRole("button", { name: /显示 1 条弱相关/ })).toBeTruthy();
    expect(screen.queryByText("草稿.md")).toBeNull();
    expect(mocks.search).toHaveBeenCalledWith("样本量", {
      limit: 50,
      sourceId: undefined,
    });

    mocks.documentSourceBlob.mockResolvedValue({
      text: async () => "# 原始报告\n\n样本量 42",
    });
    mocks.documentText.mockResolvedValue({
      location_id: "loc_1",
      name: "报告.md",
      path: "D:\\资料\\报告.md",
      rel_path: "资料/报告.md",
      ext: "md",
      chars: 12,
      truncated: false,
      text: "样本量 42",
    });
    fireEvent.click(screen.getByRole("button", { name: "预览" }));
    const previewDialog = await screen.findByRole("dialog", { name: "报告.md 的预览" });
    expect(within(previewDialog).getByText("源文件")).toBeTruthy();
    expect(within(previewDialog).getByText("提取正文（Markdown）")).toBeTruthy();
    expect(await within(previewDialog).findByText(/原始报告/)).toBeTruthy();
    fireEvent.click(within(previewDialog).getByRole("button", { name: "关闭" }));
  });

  it("检索工作台支持按知识库过滤与按需加载更多", async () => {
    mocks.libraries.mockResolvedValue({
      items: [
        {
          library_id: "lib_1",
          name: "研究甲",
          kind: "library",
          path: "D:\\library\\lib_1",
          is_default: false,
          can_add: true,
          can_delete: true,
          file_count: 2,
          char_count: 200,
          updated_at: null,
        },
      ],
      count: 1,
    });
    const base = {
      index_level: "L1",
      content_hits: 1,
      truncated: false,
      stale: false,
      rewritten: null,
      vector_used: false,
      vector_model: null,
      vector_error: null,
    };
    const first = {
      location_id: "loc_1",
      asset_id: "ast_1",
      name: "报告一.md",
      path: "D:\\资料\\报告一.md",
      directory: "D:\\资料",
      rel_path: "资料/报告一.md",
      ext: "md",
      size: 12,
      mtime: "2026-11-22T10:00:00+08:00",
      availability: "AVAILABLE",
      index_level: "L1",
      semantic: false,
      match: "content" as const,
      snippet: "第一段证据",
      page: null,
      sheet: null,
      bbox: null,
      range: { kind: "text" as const, startOffset: 10, endOffset: 20 },
      stale: false,
      source_id: "src_1",
      source_label: "资料",
      weak: false,
    };
    const second = {
      ...first,
      location_id: "loc_2",
      asset_id: "ast_2",
      name: "报告二.md",
      path: "D:\\资料\\报告二.md",
      rel_path: "资料/报告二.md",
      snippet: "第二段证据",
    };
    mocks.search
      .mockResolvedValueOnce({ ...base, query: "样本量", total: 2, strong: 2, items: [first] })
      .mockResolvedValueOnce({ ...base, query: "样本量", total: 2, strong: 2, items: [second] });

    await renderApp();
    await screen.findByRole("option", { name: /研究甲/ });
    fireEvent.change(screen.getByLabelText("知识库"), { target: { value: "lib_1" } });
    fireEvent.change(screen.getByPlaceholderText("搜索文件名、正文或语义…"), {
      target: { value: "样本量" },
    });
    fireEvent.click(screen.getByRole("button", { name: "检索" }));
    await settle();

    expect(await screen.findByText("报告一.md")).toBeTruthy();
    expect(screen.getByText("正文 10–20 字")).toBeTruthy();
    expect(mocks.search).toHaveBeenLastCalledWith("样本量", {
      limit: 50,
      sourceId: "lib_1",
    });

    fireEvent.click(await screen.findByRole("button", { name: /加载更多/ }));
    await settle();

    expect(await screen.findByText("报告二.md")).toBeTruthy();
    expect(mocks.search).toHaveBeenLastCalledWith("样本量", {
      limit: 50,
      offset: 1,
      sourceId: "lib_1",
    });
  });

  it("知识库详情展示来源文件更新并可处理", async () => {
    const update = {
      candidate_id: "vc_1",
      kind: "origin_update",
      state: "pending",
      reason: "origin_changed",
      error: null,
      created_at: "2026-12-08T10:00:00+08:00",
      updated_at: "2026-12-08T10:00:00+08:00",
      origin: {
        origin_id: "org_1",
        path: "D:\\资料\\报告.md",
        name: "报告.md",
        state: "active",
        baseline: { size: 1200, mtime: null },
        last_checked_at: null,
        last_change_at: "2026-12-08T09:00:00+08:00",
        last_error: null,
      },
      left: {
        asset_id: "ast_1", location_id: "loc_1", name: "报告.md",
        path: "D:\\库\\报告.md", date: "2026-12-01T10:00:00+08:00", size: 1200,
        version_id: "ver_1", is_current: true, version_state: "confirmed",
        selected: true, parse_state: "ok", chars: 800,
      },
      right: {
        asset_id: "ast_1", location_id: null, name: "报告.md",
        path: null, date: null, size: 1320, version_id: "ver_2",
        is_current: false, version_state: "origin_pending",
        selected: true, parse_state: null, chars: 0,
      },
      has_diff: false,
    };
    mocks.libraryUpdates.mockResolvedValue({ items: [update], count: 1 });
    mocks.libraryUpdateDetail.mockResolvedValue({
      ...update,
      diff: {
        available: true,
        fingerprint: "a".repeat(64),
        summary: { left_chunks: 2, right_chunks: 3, shared: 1, removed: 1, added: 2, modified: 0 },
        added: [{ chunk_id: null, page: 1, text: "新增结论" }],
        removed: [],
        modified: [],
      },
    });

    await openLibraryDetail();
    fireEvent.click(screen.getByRole("tab", { name: /文件更新/ }));
    await settle();

    expect(await screen.findByText("来源已更新")).toBeTruthy();
    expect(await screen.findByText("报告.md")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "查看差异" }));
    await waitFor(() =>
      expect(mocks.libraryUpdateDetail).toHaveBeenCalledWith("lib_1", "vc_1", true),
    );
    const useNew = await screen.findByRole("button", { name: "使用新版本" });
    fireEvent.click(useNew);
    await waitFor(() =>
      expect(mocks.libraryUpdateAction).toHaveBeenCalledWith("lib_1", "vc_1", "adopt", "a".repeat(64)),
    );
  });

  it("知识库可以只保留一份重复文件", async () => {
    mocks.duplicates.mockResolvedValue({
      count: 1,
      threshold: 0.85,
      items: [
        {
          signature: "dup_1",
          similarity: 0.93,
          reason: "similar",
          items: [
            {
              location_id: "loc_1",
              asset_id: "ast_1",
              name: "材料方法.md",
              path: "D:\\库\\材料方法.md",
              ext: "md",
              size: 1200,
              date: "2026-12-05T10:00:00+08:00",
              chars: 800,
              source_label: "研究甲",
              managed: true,
            },
            {
              location_id: "loc_2",
              asset_id: "ast_2",
              name: "材料方法-修订.md",
              path: "D:\\库\\材料方法-修订.md",
              ext: "md",
              size: 1210,
              date: "2026-12-05T11:00:00+08:00",
              chars: 820,
              source_label: "研究甲",
              managed: true,
            },
          ],
        },
      ],
    });
    mocks.decideDuplicates.mockResolvedValue({
      signature: "dup_1",
      decision: "keep_one",
      keep_asset_id: "ast_1",
      removed: 1,
      deleted_files: 1,
    });

    await openLibraryDetail();
    fireEvent.click(screen.getByRole("tab", { name: /疑似重复/ }));
    await settle();

    expect(await screen.findByText("材料方法.md")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "只保留一份" }));
    const dialog = await screen.findByRole("dialog", { name: "只保留一份重复文件" });
    const confirmButton = within(dialog).getByRole("button", { name: "保留这一份" });
    await waitFor(() => expect((confirmButton as HTMLButtonElement).disabled).toBe(false));
    fireEvent.click(confirmButton);
    await waitFor(() =>
      expect(mocks.decideDuplicates).toHaveBeenCalledWith(
        "dup_1", "keep_one", "ast_1", "lib_1"),
    );
  });

  it("知识库可以全部保留重复文件", async () => {
    mocks.duplicates.mockResolvedValue({
      count: 1,
      threshold: 0.85,
      items: [
        {
          signature: "dup_2",
          similarity: 1,
          reason: "identical",
          items: [
            {
              location_id: "loc_3",
              asset_id: "ast_3",
              name: "报告.md",
              path: "D:\\库\\报告.md",
              ext: "md",
              size: 500,
              date: null,
              chars: 300,
              source_label: "研究甲",
              managed: true,
            },
            {
              location_id: "loc_4",
              asset_id: "ast_4",
              name: "报告 (1).md",
              path: "D:\\库\\报告 (1).md",
              ext: "md",
              size: 500,
              date: null,
              chars: 300,
              source_label: "研究甲",
              managed: true,
            },
          ],
        },
      ],
    });

    await openLibraryDetail();
    fireEvent.click(screen.getByRole("tab", { name: /疑似重复/ }));
    await settle();

    expect(await screen.findByText("内容完全相同")).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "全部保留" }));
    await waitFor(() =>
      expect(mocks.decideDuplicates).toHaveBeenCalledWith(
        "dup_2", "keep_all", "ast_3", "lib_1"),
    );
  });

  it("知识库文件列表可以直接重试失败文件", async () => {
    mocks.inventoryFiles.mockResolvedValue({
      items: [
        {
          location_id: "loc_9",
          asset_id: "ast_9",
          name: "坏文档.docx",
          path: "D:\\库\\坏文档.docx",
          rel_path: "坏文档.docx",
          ext: "docx",
          size: 10,
          mtime: null,
          selected: true,
          selected_at: null,
          first_seen_at: null,
          status: "failed",
          version_id: "ver_9",
          version_state: "failed",
          chars: 0,
          message: "解析失败",
          job_id: "job_9",
          job_stage: "l1",
        },
      ],
      total: 1,
      limit: 500,
      offset: 0,
    });
    mocks.retryJob.mockResolvedValue({ job_id: "job_9", state: "failed" });

    await openLibraryDetail();
    expect((await screen.findAllByText("坏文档.docx")).length).toBeGreaterThan(0);
    fireEvent.click(screen.getByRole("button", { name: "重试" }));
    await waitFor(() => expect(mocks.retryJob).toHaveBeenCalledWith("job_9"));
  });

  it("设置页收敛为软件更新、数据存储、大模型与自动解析四项，不再展示 OCR 与向量设置", async () => {
    await renderApp();
    fireEvent.click(screen.getByRole("button", { name: /^设置/ }));
    await settle();

    expect(await screen.findByRole("heading", { name: "设置" })).toBeTruthy();
    expect(await screen.findByText("软件更新")).toBeTruthy();
    expect(await screen.findByText("数据存储")).toBeTruthy();
    expect(await screen.findByText("智能增强（大模型）")).toBeTruthy();
    expect(await screen.findByText("持续自动解析与节奏")).toBeTruthy();
    expect(screen.queryByText("OCR 引擎")).toBeNull();
    expect(screen.queryByText("嵌入与向量")).toBeNull();
  });

  it("设置页可以关闭持续自动解析", async () => {
    await renderApp();
    fireEvent.click(screen.getByRole("button", { name: /^设置/ }));
    await settle();

    fireEvent.click(await screen.findByRole("switch", { name: "持续自动解析" }));
    await waitFor(() =>
      expect(mocks.saveIngestSettings).toHaveBeenCalledWith({ auto_parse: false }),
    );
  });

  it("本地核心未就绪时也可以切换页面", async () => {
    // 健康检查一直挂起（online 仍为 null），导航不应被阻塞。
    mocks.health.mockImplementation(() => new Promise(() => undefined));
    await renderApp();

    fireEvent.click(screen.getByRole("button", { name: /^收件箱/ }));
    expect(screen.getByRole("heading", { name: "收件箱" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "检索" })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: /^检索全文/ }));
    fireEvent.click(screen.getByRole("button", { name: /^翻译/ }));
    expect(screen.getByRole("heading", { name: "翻译" })).toBeTruthy();
    expect(screen.queryByRole("heading", { name: "收件箱" })).toBeNull();
  });

  it("切走再切回设置页不会重新加载，未保存的输入也还在", async () => {
    await renderApp();
    fireEvent.click(screen.getByRole("button", { name: /^设置/ }));
    await settle();
    await screen.findByRole("heading", { name: "设置" });
    await waitFor(() => expect(mocks.answerSettings).toHaveBeenCalledTimes(1));

    const modeSelect = (await screen.findByLabelText("运行模式")) as HTMLSelectElement;
    expect([...modeSelect.options].map((opt) => opt.textContent)).toEqual([
      "软件本身",
      "软件本身 + 大模型",
    ]);

    fireEvent.change(modeSelect, { target: { value: "openai" } });
    fireEvent.change(await screen.findByLabelText("模型"), { target: { value: "qwen2.5" } });

    fireEvent.click(screen.getByRole("button", { name: /^知识库/ }));
    await settle();
    expect(await screen.findByRole("heading", { name: "知识库" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /^设置/ }));
    await settle();

    expect(screen.getByRole("heading", { name: "设置" })).toBeTruthy();
    expect((screen.getByLabelText("运行模式") as HTMLSelectElement).value).toBe("openai");
    expect((screen.getByLabelText("模型") as HTMLInputElement).value).toBe("qwen2.5");
    expect(mocks.answerSettings).toHaveBeenCalledTimes(1);
    expect(mocks.storageInfo).toHaveBeenCalledTimes(1);
  });

  it("未配置大模型时点击智能回答会弹出指引弹窗，可一键前往设置页", async () => {
    await renderApp();
    fireEvent.change(screen.getByPlaceholderText("搜索文件名、正文或语义…"), {
      target: { value: "实验结论是什么" },
    });
    fireEvent.click(screen.getByRole("button", { name: "更多工具" }));
    fireEvent.click(screen.getByRole("button", { name: "智能回答" }));

    const dialog = await screen.findByRole("dialog", { name: "配置大模型" });
    expect(within(dialog).getByLabelText("大模型服务地址")).toBeTruthy();
    fireEvent.click(within(dialog).getByRole("button", { name: "前往设置" }));
    await settle();

    expect(await screen.findByRole("heading", { name: "设置" })).toBeTruthy();
  });

  it("翻译页按段落调用本地翻译并展示译文", async () => {
    mocks.translate.mockResolvedValue({
      text: "Hello world",
      direction: "zh-en",
      backend: "mt",
    });

    await renderApp();
    fireEvent.click(screen.getByRole("button", { name: /^翻译/ }));
    await settle();

    fireEvent.change(
      await screen.findByPlaceholderText(
        "粘贴要翻译的 Markdown 文本，或从知识库载入正文…",
      ),
      { target: { value: "你好世界" } },
    );
    fireEvent.click(screen.getByRole("button", { name: "开始翻译" }));
    await waitFor(() => expect(mocks.translate).toHaveBeenCalled());
    expect(mocks.translate.mock.calls[0][0]).toEqual({
      text: "你好世界",
      direction: "auto",
      backend: "mt",
    });
    expect(await screen.findByText("Hello world")).toBeTruthy();
  });

  it("未打开 Personal Agent 页时不触发 Beta 接口请求或挂载工作区", async () => {
    const fetchSpy = vi.spyOn(globalThis, "fetch");
    await renderApp();
    expect(await screen.findByRole("heading", { name: "检索" })).toBeTruthy();
    expect(screen.queryByRole("region", { name: "Personal Agent 工作区" })).toBeNull();
    const paCalls = fetchSpy.mock.calls.filter(([url]) => String(url).includes("/api/personal-agent"));
    expect(paCalls).toHaveLength(0);
    fetchSpy.mockRestore();
  });
});
