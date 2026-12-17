import { act, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api";
import type { ResumeResponse } from "./types";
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

function makeRef(id: string, sourceId = "src_a", versionId = "ver_1") {
  return {
    source_id: sourceId,
    location_id: `loc_${id}`,
    asset_id: `ast_${id}`,
    version_id: versionId,
    chunk_id: `chk_${id}`,
    start: 0,
    end: 18,
    normalization: "ws-v1" as const,
    quote_hash: "b".repeat(64),
  };
}

function makeResumeReady(overrides: Partial<ResumeResponse> = {}): ResumeResponse {
  const refFound = makeRef("notes");
  return {
    status: "ready",
    mode: "local",
    reason: "仅使用本地任务记忆与规则检索整理",
    original_message: "信任研究做到哪了？把下一步需要看的材料找出来",
    scope: { source_id: "src_a", source_label: "甲库", scope_issue: null },
    candidates: [],
    candidate_total: 0,
    candidate_offset: 0,
    has_more_candidates: false,
    task: {
      task_id: "pa_trust",
      source_id: "src_a",
      source_label: "甲库",
      revision: 2,
      saved_at: "2026-12-16T10:00:00+08:00",
      updated_at: "2026-12-16T10:00:00+08:00",
    },
    checkpoint: {
      goal: "信任研究",
      hard_constraints: ["样本排除标准"],
      progress: "已修订假设",
      has_progress: true,
      next_step: "查找样本排除标准",
      has_next_step: true,
      saved_at: "2026-12-16T10:00:00+08:00",
      draft_notice: "基于上次保存，未包含当前草稿",
    },
    history: [],
    decisions: [],
    decisions_total: 0,
    evidence: [
      {
        id: "E1",
        origin: "found",
        origin_label: "这次找到",
        name: "组会意见.md",
        ext: "md",
        page: 1,
        sheet: null,
        snippet: "样本排除标准：剔除失访与重复填答样本。",
        state: "current",
        state_label: "版本未变",
        matched_queries: ["样本排除标准"],
        model_selected: false,
        ref: refFound,
      },
    ],
    evidence_changes: [],
    gaps: [],
    suggestion: {
      source: "local",
      action: "围绕“查找样本排除标准”，优先核对本次新找到的同库材料《组会意见.md》。",
      basis: "依据：E1；同步参考任务下一步（查找样本排除标准）",
      evidence_ids: ["E1"],
      insufficient_evidence: false,
    },
    checked_at: "2026-12-16T11:00:00+08:00",
    stats: {
      elapsed_ms: 42,
      retrieval_calls: 1,
      model_calls: 0,
      queries_tried: ["样本排除标准"],
      found_new_count: 1,
      saved_ref_count: 1,
      current_evidence_count: 1,
      changed_ref_count: 0,
    },
    ...overrides,
  };
}

beforeEach(() => {
  localStorage.clear();
  mocks.libraries.mockReset().mockResolvedValue({
    items: [
      { library_id: "src_a", name: "甲库" },
      { library_id: "src_b", name: "乙库" },
    ],
  });
  mocks.request.mockReset();
});

describe("Personal Agent Beta 5.0 ResumePanel", () => {
  it("输入区独立于滚动内容，切换手动区保留输入，中文选词和换行不会误发", async () => {
    const queries: string[] = [];
    mocks.request.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path === "/api/personal-agent/resume") {
        const { message } = JSON.parse(String(init?.body));
        queries.push(message);
        return makeResumeReady({ original_message: message });
      }
      return { items: [], total: 0 };
    });
    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "单轮续接" }));
    const input = screen.getByLabelText("接着上次做输入框") as HTMLTextAreaElement;
    expect(input.closest(".pa-scroll")).toBeNull();
    expect(screen.getByRole("region", { name: "接着上次做" })).toBeTruthy();
    fireEvent.change(input, { target: { value: "信任研究" } });
    fireEvent.keyDown(input, { key: "Enter", isComposing: true });
    fireEvent.keyDown(input, { key: "Enter", shiftKey: true });
    expect(queries).toEqual([]);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    expect(screen.getByLabelText("接着上次做输入框")).toBe(input);
    expect(input.value).toBe("信任研究");
    fireEvent.change(input, { target: { value: "信任研究\n做到哪了？" } });
    fireEvent.keyDown(input, { key: "Enter" });
    await screen.findByText("已修订假设");
    expect(queries).toEqual(["信任研究\n做到哪了？"]);
    expect(input.value).toBe("");
    expect(screen.getByRole("button", { name: "手动工作区" })).toBeTruthy();
  });

  it("一句话直接恢复任务，按顺序展示三段且区分已记录进度与建议", async () => {
    mocks.request.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/personal-agent/tasks")) {
        return { items: [], total: 0, limit: 20, offset: 0 };
      }
      if (path === "/api/personal-agent/resume") {
        return makeResumeReady();
      }
      return {};
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "单轮续接" }));
    const input = screen.getByLabelText("接着上次做输入框");
    fireEvent.change(input, { target: { value: "信任研究做到哪了？把下一步需要看的材料找出来" } });
    fireEvent.click(screen.getByRole("button", { name: /开始整理/ }));

    await screen.findByText("已修订假设");
    expect(screen.getByText("查找样本排除标准")).toBeTruthy();
    expect(screen.getByText(/基于上次保存，未包含当前草稿/)).toBeTruthy();
    expect(screen.getByText("本地建议（未写入任务）")).toBeTruthy();
    expect(screen.getByText("这次找到")).toBeTruthy();
    expect(screen.getByText("组会意见.md")).toBeTruthy();
    // 没有决定记录时不展开决定区块
    expect(screen.queryByLabelText("相关历史决定")).toBeNull();
  });

  it("存在多个近似任务时仅问一次，选中后保留原问题直接得出结果", async () => {
    const resumeCalls: Array<Record<string, unknown>> = [];
    mocks.request.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.startsWith("/api/personal-agent/tasks")) {
        return { items: [], total: 0, limit: 20, offset: 0 };
      }
      if (path === "/api/personal-agent/resume") {
        const body = JSON.parse(String(init?.body || "{}")) as Record<string, unknown>;
        resumeCalls.push(body);
        if (!body.task_id) {
          return {
            ...makeResumeReady(),
            status: "choose_task",
            reason: "找到 2 个名称相近的任务，请选择一个",
            original_message: "上周那个研究进展怎么样",
            candidates: [
              {
                task_id: "pa_1",
                goal: "社区信任研究（一组）",
                source_id: "src_a",
                source_label: "甲库",
                saved_at: "2026-12-16T09:00:00+08:00",
                revision: 1,
              },
              {
                task_id: "pa_2",
                goal: "社区信任研究（二组）",
                source_id: "src_a",
                source_label: "甲库",
                saved_at: "2026-12-16T09:30:00+08:00",
                revision: 2,
              },
            ],
            candidate_total: 2,
            task: null,
            checkpoint: null,
            evidence: [],
            suggestion: null,
          };
        }
        return makeResumeReady({
          original_message: String(body.message),
          checkpoint: {
            goal: "社区信任研究（二组）",
            hard_constraints: [],
            progress: "已完成一轮筛选",
            has_progress: true,
            next_step: "核对二组问卷",
            has_next_step: true,
            saved_at: "2026-12-16T09:30:00+08:00",
            draft_notice: "基于上次保存，未包含当前草稿",
          },
        });
      }
      return {};
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "单轮续接" }));
    fireEvent.change(screen.getByLabelText("接着上次做输入框"), {
      target: { value: "上周那个研究进展怎么样" },
    });
    fireEvent.click(screen.getByRole("button", { name: /开始整理/ }));

    await screen.findByText(/已保留原问题：上周那个研究进展怎么样/);
    fireEvent.click(screen.getByText("社区信任研究（二组）"));

    await screen.findByText("已完成一轮筛选");
    expect(resumeCalls).toHaveLength(2);
    expect(resumeCalls[1]).toMatchObject({
      message: "上周那个研究进展怎么样",
      task_id: "pa_2",
      base_revision: 2,
    });
  });

  it("仅浏览手动任务不自动锁定；点击原文前必须实时复核并拦截已撤出材料 (R10)", async () => {
    const resumeCalls: Array<Record<string, unknown>> = [];
    mocks.request.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.startsWith("/api/personal-agent/tasks?")) {
        return {
          items: [
            {
              task_id: "pa_other",
              source_id: "src_a",
              source_label: "甲库",
              revision: 1,
              goal: "手动打开的无关任务",
              next_step_summary: "",
              has_progress: true,
              ref_count: 0,
              created_at: "2026-12-16T09:00:00+08:00",
              updated_at: "2026-12-16T09:00:00+08:00",
              saved_at: "2026-12-16T09:00:00+08:00",
            },
          ],
          total: 1,
          limit: 20,
          offset: 0,
        };
      }
      if (path === "/api/personal-agent/tasks/pa_other") {
        return {
          task: {
            task_id: "pa_other",
            source_id: "src_a",
            source_label: "甲库",
            revision: 1,
            created_at: "2026-12-16T09:00:00+08:00",
            updated_at: "2026-12-16T09:00:00+08:00",
          },
          checkpoint: {
            task_id: "pa_other",
            revision: 1,
            goal: "手动打开的无关任务",
            hard_constraints: [],
            progress: "普通浏览",
            next_step: "",
            evidence_refs: [],
            saved_at: "2026-12-16T09:00:00+08:00",
          },
          review: { checked_at: "2026-12-16T09:00:00+08:00", source_label: "甲库", scope_issue: null, items: [] },
        };
      }
      if (path === "/api/personal-agent/resume") {
        const body = JSON.parse(String(init?.body || "{}")) as Record<string, unknown>;
        resumeCalls.push(body);
        return makeResumeReady();
      }
      if (path === "/api/personal-agent/review") {
        // 模拟返回后该文件已在知识库取消入库（unselected）
        const body = JSON.parse(String(init?.body || "{}")) as { references: ReturnType<typeof makeRef>[] };
        return {
          checked_at: "2026-12-16T11:01:00+08:00",
          source_label: "甲库",
          scope_issue: null,
          stale_revision: false,
          items: [
            {
              ref: body.references[0],
              name: "组会意见.md",
              current_name: null,
              ext: null,
              path: null,
              state: "unavailable",
              reason: "unselected",
              saved_version_id: "ver_1",
              current_version_id: null,
              page: 1,
              sheet: null,
              snippet: null,
              saved_excerpt_available: false,
              saved_snippet: null,
              current_preview: null,
            },
          ],
        };
      }
      return {};
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    // 先在手动工作区点击「继续」浏览 pa_other
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByDisplayValue("手动打开的无关任务");

    // 切到单轮续接并在输入框提问：不得携带 task_id="pa_other"
    fireEvent.click(screen.getByRole("button", { name: "单轮续接" }));
    fireEvent.change(screen.getByLabelText("接着上次做输入框"), {
      target: { value: "信任研究做到哪了" },
    });
    fireEvent.click(screen.getByRole("button", { name: /开始整理/ }));
    await screen.findByText("组会意见.md");
    expect(resumeCalls[0].task_id).toBeNull();

    // 点击「查看原文」触发实时复核 -> 已撤出，必须拦截打开预览弹窗、移入变化区并撤销旧建议
    fireEvent.click(screen.getByRole("button", { name: "查看原文" }));
    await screen.findByText(/已拦截打开旧正文/);
    expect(screen.queryByRole("dialog")).toBeNull();
    expect(screen.getByText("已撤出或不可用")).toBeTruthy();
    expect(screen.queryByText(/优先核对本次新找到的同库材料/)).toBeNull();
    expect(screen.getByText("已暂停旧建议")).toBeTruthy();
    expect(screen.queryByText(/依据：E1/)).toBeNull();
  });

  it("X6 补充：部分撤出后仍有效材料可继续预览；版本过期或范围失效同样暂停旧建议并保留输入与草稿", async () => {
    const refNotes = makeRef("notes");
    const refDraft = makeRef("draft");
    let mode: "partial_revoke" | "stale" = "partial_revoke";

    mocks.request.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.startsWith("/api/personal-agent/tasks")) {
        return { items: [], total: 0, limit: 20, offset: 0 };
      }
      if (path === "/api/personal-agent/resume") {
        return makeResumeReady({
          evidence: [
            {
              id: "E1",
              origin: "saved",
              origin_label: "上次使用",
              name: "研究草稿.md",
              ext: "md",
              page: 1,
              sheet: null,
              snippet: "初版信任研究问卷草稿。",
              state: "current",
              state_label: "版本未变",
              matched_queries: [],
              model_selected: false,
              ref: refDraft,
            },
            {
              id: "E2",
              origin: "found",
              origin_label: "这次找到",
              name: "组会意见.md",
              ext: "md",
              page: 1,
              sheet: null,
              snippet: "样本排除标准：剔除失访样本。",
              state: "current",
              state_label: "版本未变",
              matched_queries: ["样本排除标准"],
              model_selected: false,
              ref: refNotes,
            },
          ],
          suggestion: {
            source: "local",
            action: "围绕“查找样本排除标准”，优先核对本次新找到的同库材料《组会意见.md》。",
            basis: "依据：E2；同步参考任务下一步（查找样本排除标准）",
            evidence_ids: ["E2"],
            insufficient_evidence: false,
          },
        });
      }
      if (path === "/api/personal-agent/review") {
        const body = JSON.parse(String(init?.body || "{}")) as { references: ReturnType<typeof makeRef>[] };
        const reqRef = body.references[0];
        if (mode === "stale") {
          return {
            checked_at: "2026-12-16T11:05:00+08:00",
            source_label: "甲库",
            scope_issue: null,
            stale_revision: true,
            current_revision: 3,
            items: [],
          };
        }
        if (reqRef.location_id === "loc_notes") {
          return {
            checked_at: "2026-12-16T11:02:00+08:00",
            source_label: "甲库",
            scope_issue: null,
            stale_revision: false,
            items: [
              {
                ref: reqRef,
                name: "组会意见.md",
                current_name: null,
                ext: null,
                path: null,
                state: "unavailable",
                reason: "unselected",
                saved_version_id: "ver_1",
                current_version_id: null,
                page: 1,
                sheet: null,
                snippet: null,
                saved_excerpt_available: false,
                saved_snippet: null,
                current_preview: null,
              },
            ],
          };
        }
        return {
          checked_at: "2026-12-16T11:03:00+08:00",
          source_label: "甲库",
          scope_issue: null,
          stale_revision: false,
          items: [
            {
              ref: reqRef,
              name: "研究草稿.md",
              current_name: "研究草稿.md",
              ext: "txt",
              path: "D:/safe/研究草稿.txt",
              state: "current",
              reason: null,
              saved_version_id: "ver_1",
              current_version_id: "ver_1",
              page: 1,
              sheet: null,
              snippet: "初版信任研究问卷草稿。",
              saved_excerpt_available: true,
              saved_snippet: "初版信任研究问卷草稿。",
              current_preview: null,
            },
          ],
        };
      }
      return {};
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    // 写入未保存草稿，验证后续撤出/过期均不得破坏手动工作区草稿与用户输入
    fireEvent.change(screen.getByLabelText("任务目标"), { target: { value: "保留中的本地任务草稿" } });
    fireEvent.click(screen.getByRole("button", { name: "单轮续接" }));
    fireEvent.change(screen.getByLabelText("接着上次做输入框"), {
      target: { value: "信任研究做到哪了" },
    });
    fireEvent.click(screen.getByRole("button", { name: /开始整理/ }));

    await screen.findByText("组会意见.md");
    fireEvent.change(screen.getByLabelText("接着上次做输入框"), { target: { value: "下一条未发送的问题" } });
    const previewBtns = screen.getAllByRole("button", { name: "查看原文" });
    expect(previewBtns).toHaveLength(2);

    // 点击 E2（已撤出）-> 拦截弹窗并撤销指向 E2 的旧建议
    fireEvent.click(previewBtns[1]);
    await screen.findByText("已暂停旧建议");
    expect(screen.queryByText(/优先核对本次新找到的同库材料/)).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();

    // 另一份未变的 E1《研究草稿.md》依然可点击正常打开预览弹窗
    fireEvent.click(screen.getByRole("button", { name: "查看原文" }));
    await screen.findByRole("dialog", { name: "研究草稿.md 的预览" });
    fireEvent.click(screen.getByRole("button", { name: "关闭" }));

    // 切换为 stale_revision 再点击 E1 -> 暂停结果与建议，并保留输入与草稿
    mode = "stale";
    fireEvent.click(screen.getByRole("button", { name: "查看原文" }));
    await screen.findByText(/任务已在其他窗口更新至新版本，旧整理结果与建议已暂停/);
    expect((screen.getByLabelText("接着上次做输入框") as HTMLTextAreaElement).value).toBe("下一条未发送的问题");
    expect(screen.getByDisplayValue("保留中的本地任务草稿")).toBeTruthy();
  });

  it("X7：模型建议只复述已撤出材料中的事实而未写编号时，预览核验拦截仍应暂停旧建议并保留未失效材料可预览", async () => {
    const refNotes = makeRef("notes");
    const refDraft = makeRef("draft");
    mocks.request.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.startsWith("/api/personal-agent/tasks")) {
        return { items: [], total: 0, limit: 20, offset: 0 };
      }
      if (path === "/api/personal-agent/resume") {
        return makeResumeReady({
          mode: "assisted",
          gaps: ["尚需确认作答时间小于30秒的样本数量。"],
          evidence: [
            {
              id: "E1",
              origin: "saved",
              origin_label: "上次使用",
              name: "研究草稿.md",
              ext: "md",
              page: 1,
              sheet: null,
              snippet: "初版信任研究问卷草稿。",
              state: "current",
              state_label: "版本未变",
              matched_queries: [],
              model_selected: true,
              ref: refDraft,
            },
            {
              id: "E2",
              origin: "found",
              origin_label: "这次找到",
              name: "组会意见.md",
              ext: "md",
              page: 1,
              sheet: null,
              snippet: "样本排除标准：剔除作答时间小于30秒的样本。",
              state: "current",
              state_label: "版本未变",
              matched_queries: ["样本排除标准"],
              model_selected: false,
              ref: refNotes,
            },
          ],
          suggestion: {
            source: "model",
            action: "在问卷分析前补全剔除作答时间小于30秒样本的规则。",
            basis: "依据：E1《研究草稿.md》",
            evidence_ids: ["E1"],
            insufficient_evidence: false,
          },
        });
      }
      if (path === "/api/personal-agent/review") {
        const body = JSON.parse(String(init?.body || "{}")) as { references: ReturnType<typeof makeRef>[] };
        const reqRef = body.references[0];
        if (reqRef.location_id === "loc_notes") {
          return {
            checked_at: "2026-12-17T11:10:00+08:00",
            source_label: "甲库",
            scope_issue: null,
            stale_revision: false,
            items: [
              {
                ref: reqRef,
                name: "组会意见.md",
                current_name: null,
                ext: null,
                path: null,
                state: "unavailable",
                reason: "unselected",
                saved_version_id: "ver_1",
                current_version_id: null,
                page: 1,
                sheet: null,
                snippet: null,
                saved_excerpt_available: false,
                saved_snippet: null,
                current_preview: null,
              },
            ],
          };
        }
        return {
          checked_at: "2026-12-17T11:10:05+08:00",
          source_label: "甲库",
          scope_issue: null,
          stale_revision: false,
          items: [
            {
              ref: reqRef,
              name: "研究草稿.md",
              current_name: "研究草稿.md",
              ext: "md",
              path: "D:/safe/研究草稿.md",
              state: "current",
              reason: null,
              saved_version_id: "ver_1",
              current_version_id: "ver_1",
              page: 1,
              sheet: null,
              snippet: "初版信任研究问卷草稿。",
              saved_excerpt_available: true,
              saved_snippet: "初版信任研究问卷草稿。",
              current_preview: null,
            },
          ],
        };
      }
      return {};
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "单轮续接" }));
    fireEvent.change(screen.getByLabelText("接着上次做输入框"), { target: { value: "信任研究" } });
    fireEvent.click(screen.getByRole("button", { name: /开始整理/ }));

    await screen.findByText("组会意见.md");
    expect(screen.getByText(/尚需确认作答时间小于30秒/)).toBeTruthy();
    const previewBtns = screen.getAllByRole("button", { name: "查看原文" });
    fireEvent.click(previewBtns[1]);

    await screen.findByText("已暂停旧建议");
    expect(screen.queryByText(/小于30秒/)).toBeNull();
    expect(screen.queryByRole("dialog")).toBeNull();

    // 另一份有效材料 E1 依然可以正常预览
    fireEvent.click(screen.getByRole("button", { name: "查看原文" }));
    await screen.findByRole("dialog", { name: "研究草稿.md 的预览" });
  });

  it("取消整理后丢弃迟到响应；继续原任务保护未保存草稿 (R10/R12)", async () => {
    let resolveDelayed: ((value: unknown) => void) | null = null;
    let callCount = 0;
    mocks.request.mockImplementation((path: string) => {
      if (path.startsWith("/api/personal-agent/tasks")) {
        return Promise.resolve({ items: [], total: 0, limit: 20, offset: 0 });
      }
      if (path === "/api/personal-agent/resume") {
        callCount += 1;
        if (callCount === 1) {
          return new Promise((resolve) => {
            resolveDelayed = resolve;
          });
        }
        return Promise.resolve(makeResumeReady());
      }
      return Promise.resolve({});
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    // 先在手动工作区产生未保存草稿
    fireEvent.change(screen.getByLabelText("任务目标"), { target: { value: "我尚未保存的本地草稿" } });

    // 切到单轮续接，发起第一次请求后立刻取消，迟到响应必须被丢弃
    fireEvent.click(screen.getByRole("button", { name: "单轮续接" }));
    fireEvent.change(screen.getByLabelText("接着上次做输入框"), { target: { value: "信任研究" } });
    fireEvent.click(screen.getByRole("button", { name: /开始整理/ }));
    await screen.findByText(/正在整理任务记录/);
    fireEvent.click(screen.getByRole("button", { name: "取消整理" }));

    await act(async () => {
      resolveDelayed?.(makeResumeReady());
      await Promise.resolve();
    });
    expect(screen.queryByLabelText("续接整理结果")).toBeNull();

    // 再次发起正常整理并点击「继续原任务」 -> 必须触发未保存草稿确认，不覆盖草稿
    fireEvent.click(screen.getByRole("button", { name: /开始整理/ }));
    await screen.findByRole("button", { name: "继续原任务" });
    fireEvent.click(screen.getByRole("button", { name: "继续原任务" }));
    await screen.findByText(/当前内容有未保存修改/);
    expect(screen.getByDisplayValue("我尚未保存的本地草稿")).toBeTruthy();
  });

  it("无任务时给出手工与新建入口且不编造历史，服务端 409 错误清晰提示", async () => {
    let step = 0;
    mocks.request.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/personal-agent/tasks")) {
        return { items: [], total: 0, limit: 20, offset: 0 };
      }
      if (path === "/api/personal-agent/resume") {
        step += 1;
        if (step === 1) {
          return {
            ...makeResumeReady(),
            status: "no_task",
            reason: "目前还没有已保存的任务记录",
            task: null,
            checkpoint: null,
            evidence: [],
            suggestion: null,
          };
        }
        throw new ApiError(409, "任务已在其他窗口更新至新版本，请刷新后重试。", {
          code: "revision_conflict",
          current_revision: 5,
        });
      }
      return {};
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "单轮续接" }));
    fireEvent.change(screen.getByLabelText("接着上次做输入框"), { target: { value: "上次做到哪" } });
    fireEvent.click(screen.getByRole("button", { name: /开始整理/ }));

    await screen.findByText("目前还没有已保存的任务记录");
    expect(screen.getByRole("button", { name: "打开手动工作区" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "新建任务" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: /开始整理/ }));
    await waitFor(() => {
      expect(screen.getByText(/任务已在其他窗口更新至新版本/)).toBeTruthy();
    });
  });
});
