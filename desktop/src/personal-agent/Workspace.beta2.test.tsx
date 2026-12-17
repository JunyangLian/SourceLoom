import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api";
import { draftKey, emptyDraft, taskDraftKey } from "./brief";
import Workspace from "./Workspace";

const mocks = vi.hoisted(() => ({
  libraries: vi.fn(),
  request: vi.fn(),
}));

vi.mock("../api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api")>();
  return {
    ...actual,
    request: mocks.request,
    api: { ...actual.api, libraries: mocks.libraries },
  };
});

function makeRef(id: string, version = "ver_1") {
  return {
    source_id: "src_A",
    location_id: `loc_${id}`,
    asset_id: `ast_${id}`,
    version_id: version,
    chunk_id: `chk_${id}`,
    start: 0,
    end: 10,
    normalization: "ws-v1" as const,
    quote_hash: "a".repeat(64),
  };
}

const taskOneSummary = {
  task_id: "pa_t1",
  source_id: "src_A",
  source_label: "项目资料",
  revision: 1,
  goal: "比较项目验收要求",
  next_step_summary: "向项目负责人确认交付日期。",
  has_progress: true,
  ref_count: 1,
  created_at: "2026-12-16T09:00:00+08:00",
  updated_at: "2026-12-16T09:00:00+08:00",
  saved_at: "2026-12-16T09:00:00+08:00",
};

const taskTwoSummary = {
  ...taskOneSummary,
  task_id: "pa_t2",
  goal: "第二个科研任务",
  next_step_summary: "整理实验数据。",
};

function makeDetail(id: string, goal: string, state: "current" | "changed" | "unavailable" = "current") {
  const ref = makeRef(id, "ver_1");
  return {
    task: {
      task_id: id,
      source_id: "src_A",
      source_label: state === "unavailable" ? "原知识库已移除" : "项目资料",
      revision: 1,
      created_at: "2026-12-16T09:00:00+08:00",
      updated_at: "2026-12-16T09:00:00+08:00",
    },
    checkpoint: {
      task_id: id,
      revision: 1,
      goal,
      hard_constraints: ["连续运行"],
      progress: `进度-${goal}`,
      next_step: `下一步-${goal}`,
      evidence_refs: [{ ...ref, name: "设备采购合同.md", page: 1, sheet: null }],
      saved_at: "2026-12-16T09:00:00+08:00",
    },
    review: {
      checked_at: "2026-12-16T10:00:00+08:00",
      source_label: state === "unavailable" ? "原知识库已移除" : "项目资料",
      scope_issue: state === "unavailable" ? { code: "source_removed", message: "原知识库已移除" } : null,
      items: [
        {
          ref: { ...ref, name: "设备采购合同.md", page: 1, sheet: null },
          name: "设备采购合同.md",
          current_name: state === "unavailable" ? null : "设备采购合同.md",
          ext: state === "unavailable" ? null : "md",
          path: state === "current" ? "D:/A/设备采购合同.md" : null,
          state,
          reason: state === "changed" ? "version_changed" : state === "unavailable" ? "source_removed" : null,
          saved_version_id: "ver_1",
          current_version_id: state === "changed" ? "ver_2" : state === "current" ? "ver_1" : null,
          page: 1,
          sheet: null,
          snippet: state === "current" ? "连续运行 72 小时" : null,
          saved_excerpt_available: state !== "unavailable",
          saved_snippet: state === "unavailable" ? null : "连续运行 72 小时",
          current_preview: state === "changed"
            ? { location_id: "loc_" + id, name: "设备采购合同.md", ext: "md", path: "D:/A/设备采购合同.md", page: null, sheet: null }
            : null,
        },
      ],
    },
  };
}

beforeEach(() => {
  localStorage.clear();
  mocks.libraries.mockReset().mockResolvedValue({ items: [{ library_id: "src_A", name: "项目资料" }] });
  mocks.request.mockReset();
  Object.defineProperty(navigator, "clipboard", {
    configurable: true,
    value: { writeText: vi.fn().mockResolvedValue(undefined) },
  });
});

describe("Personal Agent Beta 2", () => {
  it("PA11: 旧草稿首次保存失败时保留，保存成功后清理且不重复创建", async () => {
    localStorage.setItem(draftKey, JSON.stringify({ ...emptyDraft, goal: "旧版遗留任务", source: "src_A" }));
    let saved = false;
    mocks.request.mockImplementation((path: string, init?: RequestInit) => {
      if (path.startsWith("/api/personal-agent/tasks?")) {
        return Promise.resolve({ items: [], total: 0, limit: 20, offset: 0 });
      }
      if (path === "/api/personal-agent/tasks" && init?.method === "POST") {
        if (!saved) return Promise.reject(new Error("network timeout"));
        return Promise.resolve({ task_id: "pa_migrated", revision: 1, updated_at: "2026-12-16T10:00:00+08:00" });
      }
      if (path === "/api/personal-agent/tasks/pa_migrated") {
        return Promise.resolve({ ...makeDetail("pa_migrated", "旧版遗留任务"), checkpoint: { ...makeDetail("pa_migrated", "旧版遗留任务").checkpoint, evidence_refs: [] }, review: { checked_at: "2026-12-16T10:00:00+08:00", source_label: "项目资料", scope_issue: null, items: [] } });
      }
      return Promise.resolve({});
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    await screen.findByText(/已载入此前在本机保留的草稿/);

    fireEvent.click(screen.getByRole("button", { name: /保存进度/ }));
    await screen.findByRole("alert");
    expect(localStorage.getItem(draftKey)).not.toBeNull();
    const firstReqId = JSON.parse(
      String(mocks.request.mock.calls.find(([p, i]) => p === "/api/personal-agent/tasks" && i?.method === "POST")?.[1]?.body),
    ).request_id;

    // 恢复网络后重试，沿用同一个 request_id，且完成后清除旧草稿
    saved = true;
    fireEvent.click(screen.getByRole("button", { name: /保存进度/ }));
    await waitFor(() => expect(localStorage.getItem(draftKey)).toBeNull());
    const postCalls = mocks.request.mock.calls.filter(([p, i]) => p === "/api/personal-agent/tasks" && i?.method === "POST");
    expect(postCalls).toHaveLength(2);
    expect(JSON.parse(String(postCalls[1][1]?.body)).request_id).toBe(firstReqId);
  });

  it("损坏草稿不自动清空，存储写满时仍保留编辑文字与复制通道", async () => {
    localStorage.setItem(draftKey, "{corrupted-json");
    render(<Workspace active ready={false} />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    await screen.findByText(/原草稿无法读取/);
    expect(localStorage.getItem(draftKey)).toBe("{corrupted-json");

    fireEvent.change(screen.getByLabelText("任务目标"), { target: { value: "写满兜底目标" } });
    fireEvent.change(screen.getByLabelText("当前进度"), { target: { value: "关键文字不能丢" } });
    fireEvent.click(screen.getByText("预览交接稿"));
    expect((screen.getByLabelText("交接稿正文") as HTMLTextAreaElement).value).toContain("关键文字不能丢");
  });

  it("未保存切换拦截 + A 晚于 B 乱序响应不覆盖当前任务", async () => {
    let resolveA!: (val: unknown) => void;
    let resolveB!: (val: unknown) => void;
    mocks.request.mockImplementation((path: string) => {
      if (path.startsWith("/api/personal-agent/tasks?")) {
        return Promise.resolve({ items: [taskOneSummary, taskTwoSummary], total: 2, limit: 20, offset: 0 });
      }
      if (path === "/api/personal-agent/tasks/pa_t1") {
        return new Promise((r) => { resolveA = r; });
      }
      if (path === "/api/personal-agent/tasks/pa_t2") {
        return new Promise((r) => { resolveB = r; });
      }
      return Promise.resolve({});
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    await screen.findByText("继续最近任务：");

    // 写一点未保存文字后切换任务，先取消确认，再放弃编辑切换 A，再切到 B
    fireEvent.change(screen.getByLabelText("任务目标"), { target: { value: "草稿未保存" } });
    fireEvent.click(screen.getByRole("button", { name: /我的任务/ }));
    fireEvent.click(await screen.findByText("比较项目验收要求"));
    expect(screen.getByText(/当前内容有未保存修改/)).toBeTruthy();
    fireEvent.click(screen.getByText("放弃本次编辑"));

    // 此时正在请求 A；马上又打开列表切换到 B
    await waitFor(() => expect(typeof resolveA).toBe("function"));
    fireEvent.click(screen.getByRole("button", { name: /我的任务/ }));
    fireEvent.click(await screen.findByText("第二个科研任务"));
    await waitFor(() => expect(typeof resolveB).toBe("function"));

    await act(async () => {
      resolveB(makeDetail("pa_t2", "第二个科研任务"));
    });
    expect(await screen.findByDisplayValue("第二个科研任务")).toBeTruthy();

    // 晚到的 A 响应绝对不能把 B 覆盖成 A
    await act(async () => {
      resolveA(makeDetail("pa_t1", "比较项目验收要求"));
    });
    expect(screen.getByDisplayValue("第二个科研任务")).toBeTruthy();
    expect(screen.queryByDisplayValue("比较项目验收要求")).toBeNull();
  });

  it("409 revision_conflict 保留本地修改，提供查看最新 / 另存新任务 / 复制草稿", async () => {
    mocks.request.mockImplementation((path: string, init?: RequestInit) => {
      if (path.startsWith("/api/personal-agent/tasks?")) {
        return Promise.resolve({ items: [taskOneSummary], total: 1, limit: 20, offset: 0 });
      }
      if (path === "/api/personal-agent/tasks/pa_t1" && (!init?.method || init.method === "GET")) {
        return Promise.resolve(makeDetail("pa_t1", "比较项目验收要求"));
      }
      if (path === "/api/personal-agent/tasks/pa_t1" && init?.method === "PUT") {
        return Promise.reject(
          new ApiError(409, "任务已在其他窗口更新", { code: "revision_conflict", message: "任务已在其他窗口更新", current_revision: 3 }),
        );
      }
      return Promise.resolve({});
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByDisplayValue("比较项目验收要求");

    fireEvent.change(screen.getByLabelText("当前进度"), { target: { value: "本地辛苦写的进展" } });
    fireEvent.click(screen.getByRole("button", { name: /保存进度/ }));

    await screen.findByText(/版本冲突/);
    expect(screen.getByDisplayValue("本地辛苦写的进展")).toBeTruthy();
    expect(screen.getByRole("button", { name: "查看最新记录" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "把我的文字另存为新任务" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "复制本地草稿" })).toBeTruthy();
    expect(localStorage.getItem(taskDraftKey("pa_t1"))).toContain("本地辛苦写的进展");
  });

  it("PA04 + PA14 + 复制失败 + 删除确认：替换旧版并防误发失效摘录", async () => {
    let stage: "changed" | "replaced" = "changed";
    mocks.request.mockImplementation((path: string, init?: RequestInit) => {
      if (path.startsWith("/api/personal-agent/tasks?")) {
        return Promise.resolve({ items: [taskOneSummary], total: 1, limit: 20, offset: 0 });
      }
      if (path === "/api/personal-agent/tasks/pa_t1" && (!init?.method || init.method === "GET")) {
        return Promise.resolve(makeDetail("pa_t1", "比较项目验收要求", stage === "changed" ? "changed" : "current"));
      }
      if (path === "/api/personal-agent/candidates") {
        return Promise.resolve({
          goal: "比较项目验收要求",
          hard_constraints: ["连续运行"],
          scope: { source_id: "src_A", source_label: "项目资料" },
          evidence: [{
            n: 1, name: "设备采购合同.md", ext: "md", location_id: "loc_pa_t1",
            asset_id: "ast_pa_t1", source_id: "src_A", version_id: "ver_2", chunk_id: "chk_new",
            topics: ["连续运行"], page: 1, sheet: null, snippet: "验收标准改为连续运行 96 小时",
            excerpt: "验收标准改为连续运行 96 小时", path: "D:/A/设备采购合同.md",
            pending_update: false, focus_match: true, ref: makeRef("new", "ver_2"), anchor_issue: null,
          }],
          missing_evidence: [],
          coverage: [],
          stale_warnings: [],
          budget: { max_chars: 4000, used_chars: 18 },
          meta: { mode: "deterministic_only", model_calls: 0, retry_query: null, notice: "" },
          checked_at: "2026-12-16T10:02:00+08:00",
        });
      }
      if (path === "/api/personal-agent/review") {
        // PA14：点击复制前发现替换后的新引用也已变为 changed（匹配新 ref 身份）
        return Promise.resolve({
          checked_at: "2026-12-16T10:05:00+08:00",
          source_label: "项目资料",
          scope_issue: null,
          items: [{
            ...makeDetail("pa_t1", "比较项目验收要求", "unavailable").review.items[0],
            ref: { ...makeRef("new", "ver_2"), name: "设备采购合同.md", page: 1, sheet: null },
            saved_version_id: "ver_2",
            state: "changed",
            reason: "version_changed",
            snippet: null,
          }],
        });
      }
      if (path.startsWith("/api/personal-agent/tasks/pa_t1") && init?.method === "DELETE") {
        return Promise.resolve({ deleted: true });
      }
      return Promise.resolve({});
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByText("版本已变");

    // 可展开查看旧出处 72 小时，不影响当前列表；点击查找新版出处并替换
    fireEvent.click(screen.getByText("查看可用的旧出处"));
    expect(screen.getByText("连续运行 72 小时")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /查找新版出处/ }));
    await screen.findByText(/正在为已变更文件查找当前版本的新出处/);
    fireEvent.click(screen.getByRole("button", { name: "用这段替换" }));
    const replacedSnippets = await screen.findAllByText("验收标准改为连续运行 96 小时");
    expect(replacedSnippets.length).toBeGreaterThanOrEqual(1);

    // PA14：点击复制时远端审校返回 changed，暂停复制并刷新预览
    fireEvent.click(screen.getByRole("button", { name: /复制 Markdown/ }));
    await screen.findByText(/引用状态在预览期间发生变化/);
    expect(navigator.clipboard.writeText).not.toHaveBeenCalled();
    const reviewCall = mocks.request.mock.calls.find(([p]) => p === "/api/personal-agent/review");
    const sentRef = JSON.parse(String(reviewCall?.[1]?.body)).references[0];
    expect(Object.keys(sentRef).sort()).toEqual([
      "asset_id",
      "chunk_id",
      "end",
      "location_id",
      "normalization",
      "quote_hash",
      "source_id",
      "start",
      "version_id",
    ]);

    // 剪贴板写入失败时降级到手动选中文本，且可仅复制个人笔记
    (navigator.clipboard.writeText as ReturnType<typeof vi.fn>).mockRejectedValueOnce(new Error("denied"));
    fireEvent.click(screen.getByRole("button", { name: "仅复制个人笔记" }));
    await screen.findByText("请在下方选中文本手动复制");
    expect((screen.getByLabelText("交接稿正文") as HTMLTextAreaElement).value).toContain("进度-比较项目验收要求");

    // 删除确认文案必须明确范围与不影响文件
    fireEvent.click(screen.getByRole("button", { name: "删除任务" }));
    await screen.findByText("将删除此任务及其保存记录。知识库文件不受影响。");
  });
});
