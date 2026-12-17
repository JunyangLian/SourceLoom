import { fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { draftKey, emptyDraft } from "./brief";
import Workspace from "./Workspace";

const apiMocks = vi.hoisted(() => ({
  libraries: vi.fn(),
  request: vi.fn(),
}));

vi.mock("../api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api")>();
  return {
    ...actual,
    request: apiMocks.request,
    api: { ...actual.api, libraries: apiMocks.libraries },
  };
});

function makeRef(n: number) {
  return {
    source_id: "docs",
    location_id: "file" + n,
    asset_id: "asset" + n,
    version_id: "ver" + n,
    chunk_id: "part" + n,
    start: 0,
    end: 7,
    normalization: "ws-v1" as const,
    quote_hash: String(n).repeat(64).slice(0, 64),
  };
}

const packet = {
  scope: { source_id: "docs", source_label: "采购" },
  goal: "比较采购方案",
  hard_constraints: ["验收标准"],
  evidence: [1, 2].map((n) => ({
    n,
    name: "方案" + n + ".pdf",
    ext: "pdf",
    location_id: "file" + n,
    asset_id: "asset" + n,
    source_id: "docs",
    path: "D:/secret/" + n,
    version_id: "ver" + n,
    chunk_id: "part" + n,
    topics: ["验收标准"],
    page: n,
    sheet: null,
    snippet: "验收标准摘录" + n,
    pending_update: n === 1,
    ref: makeRef(n),
    anchor_issue: null,
  })),
  missing_evidence: [
    { topic: "交付时间", reason: "no_match" },
    { topic: "质保", reason: "budget" },
  ],
  coverage: [],
  stale_warnings: [],
  budget: { max_chars: 4000, used_chars: 14 },
  meta: { mode: "deterministic_only", model_calls: 0, retry_query: null, notice: "" },
  checked_at: "2026-12-16T10:00:00+08:00",
};

function edit(name: string, value: string) {
  fireEvent.change(screen.getByLabelText(name), { target: { value } });
}

function setupDefaultRequests(candImpl: () => Promise<unknown> = () => Promise.resolve(packet)) {
  apiMocks.request.mockImplementation((path: string, init?: RequestInit) => {
    if (path.startsWith("/api/personal-agent/tasks")) {
      return Promise.resolve({ items: [], total: 0, limit: 20, offset: 0 });
    }
    if (path === "/api/personal-agent/candidates") {
      return candImpl();
    }
    if (path === "/api/personal-agent/review") {
      const parsed = JSON.parse(String(init?.body || "{}"));
      const refs = parsed.references || [];
      return Promise.resolve({
        checked_at: "2026-12-16T10:01:00+08:00",
        source_label: "采购",
        scope_issue: null,
        items: refs.map((r: ReturnType<typeof makeRef>) => {
          const isOne = r.chunk_id === "part1";
          return {
            ref: r,
            name: isOne ? "方案1.pdf" : "方案2.pdf",
            current_name: isOne ? "方案1.pdf" : "方案2.pdf",
            ext: "pdf",
            path: "D:/secret/" + (isOne ? "1" : "2"),
            state: isOne ? "pending" : "current",
            reason: isOne ? "pending_update" : null,
            saved_version_id: r.version_id,
            current_version_id: r.version_id,
            page: isOne ? 1 : 2,
            sheet: null,
            snippet: isOne ? "验收标准摘录1" : "验收标准摘录2",
            saved_excerpt_available: true,
            saved_snippet: isOne ? "验收标准摘录1" : "验收标准摘录2",
            current_preview: null,
          };
        }),
      });
    }
    return Promise.resolve({});
  });
}

beforeEach(() => {
  localStorage.clear();
  apiMocks.libraries.mockReset().mockResolvedValue({ items: [{ library_id: "docs", name: "采购" }] });
  apiMocks.request.mockReset();
  setupDefaultRequests();
});

describe("Personal Agent Beta", () => {
  it("用户主动核对，交接稿只包含选中原文、出处及缺口", async () => {
    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    await within(screen.getByLabelText("资料范围")).findByRole("option", { name: "采购" });
    edit("任务目标", "比较采购方案");
    edit("核对关键词", "验收标准\n交付时间\n质保\n验收标准");
    edit("资料范围", "docs");
    expect(
      apiMocks.request.mock.calls.filter(([p]) => p === "/api/personal-agent/candidates"),
    ).toHaveLength(0);

    fireEvent.click(screen.getByText("查找依据"));
    fireEvent.click(await screen.findByLabelText(/方案1\.pdf/));

    const candCall = apiMocks.request.mock.calls.find(([p]) => p === "/api/personal-agent/candidates");
    expect(JSON.parse(String(candCall?.[1]?.body))).toMatchObject({
      goal: "比较采购方案",
      source_id: "docs",
      hard_constraints: ["验收标准", "交付时间", "质保"],
    });

    edit("下一步", "确认日期");
    // pending 引用默认不附带，用户显式勾选后附带并带版本提醒
    fireEvent.click(screen.getByText("预览交接稿"));
    const beforeConfirm = (await screen.findByLabelText("交接稿正文") as HTMLTextAreaElement).value;
    expect(beforeConfirm).toContain("待复核");
    expect(beforeConfirm).not.toContain("验收标准摘录1");

    fireEvent.click(screen.getByLabelText(/本次交接附带此版本/));
    const afterConfirm = (screen.getByLabelText("交接稿正文") as HTMLTextAreaElement).value;
    for (const part of [
      "采购",
      "确认日期",
      "有更新待确认",
      "第 1 页",
      "ver1",
      "part1",
      "验收标准摘录1",
      "交付时间 · 本次未找到",
      "质保 · 受篇幅限制未收录",
    ]) {
      expect(afterConfirm).toContain(part);
    }
    expect(afterConfirm).not.toContain("验收标准摘录2");
    expect(afterConfirm).not.toContain("D:/secret");
    expect(JSON.stringify(localStorage)).not.toContain("摘录");

    edit("资料范围", "");
    expect(screen.queryByLabelText("交接稿正文")).toBeNull();
    expect(screen.queryByText(/方案1\.pdf/)).toBeNull();
  });

  it("重启恢复文字，原范围不可用时不扩大检索；新任务只清自己的草稿", async () => {
    localStorage.setItem("original", "keep");
    localStorage.setItem(draftKey, JSON.stringify({ ...emptyDraft, source: "gone", goal: "旧任务" }));
    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    await within(screen.getByLabelText("资料范围")).findByText("采购");
    expect(screen.getByDisplayValue("旧任务")).toBeTruthy();

    fireEvent.click(screen.getByText("查找依据"));
    expect(
      apiMocks.request.mock.calls.filter(([p]) => p === "/api/personal-agent/candidates"),
    ).toHaveLength(0);

    fireEvent.click(screen.getByText("新任务"));
    fireEvent.click(screen.getByText("放弃本次编辑"));
    expect(localStorage.getItem(draftKey)).toBeNull();
    expect(localStorage.getItem("original")).toBe("keep");
  });

  it("离线可记进度，拒绝错误范围，核对失败可重试", async () => {
    setupDefaultRequests(() => Promise.reject(new Error("boom")));
    const view = render(<Workspace active ready={false} />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    edit("任务目标", "预算");
    edit("当前进度", "已对账");
    expect(apiMocks.libraries).not.toHaveBeenCalled();

    view.rerender(<Workspace active ready />);
    fireEvent.click(screen.getByText("查找依据"));
    await screen.findByRole("alert");
    expect(screen.queryByText(/方案1\.pdf/)).toBeNull();

    // 全部知识库状态下若返回其他库的 scope（source_id: "docs"）必须拒收并提示范围不符
    setupDefaultRequests(() => Promise.resolve(packet));
    fireEvent.click(screen.getByText("查找依据"));
    await screen.findByRole("alert");
    expect(screen.queryByText(/方案1\.pdf/)).toBeNull();

    // 返回一致的全局范围后核对成功，且之前写的文字仍在
    setupDefaultRequests(() => Promise.resolve({ ...packet, scope: { source_id: null, source_label: "全部知识库" } }));
    fireEvent.click(screen.getByText("查找依据"));
    await screen.findByText("重新核对");
    expect(screen.getByDisplayValue("已对账")).toBeTruthy();
    await waitFor(() =>
      expect(
        apiMocks.request.mock.calls.filter(([p]) => p === "/api/personal-agent/candidates").length,
      ).toBe(3),
    );
  });
});
