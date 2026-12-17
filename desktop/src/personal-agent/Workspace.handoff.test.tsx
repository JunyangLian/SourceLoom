import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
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

describe("Beta 2.1 · 交接稿最终核验", () => {
  async function start(states: ("current" | "pending" | "changed" | "missing")[]) {
    const current = makeDetail("pa_t1", taskOneSummary.goal);
    let count = 0;
    mocks.request.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/personal-agent/tasks?")) {
        return { items: [taskOneSummary], total: 1, limit: 20, offset: 0 };
      }
      if (path === "/api/personal-agent/tasks/pa_t1") return current;
      if (path === "/api/personal-agent/review") {
        const state = states[count++] ?? "changed";
        const original = current.review.items[0];
        const item = state === "pending" ? { ...original, state, reason: "pending_update" } :
          state === "changed" ? makeDetail("pa_t1", taskOneSummary.goal, "changed").review.items[0] : original;
        return { ...current.review, task_id: "pa_t1", current_revision: 1, stale_revision: false,
          checked_at: "2026-12-16T10:0" + (count + 3) + ":00+08:00", items: state === "missing" ? [] : [item] };
      }
      throw new Error("Unexpected call " + path);
    });
    const view = render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByDisplayValue(taskOneSummary.goal);
    const click = async (name: RegExp) => {
      const button = await screen.findByRole("button", { name });
      await act(async () => { fireEvent.click(button); });
    };
    return { view, click, reviews: () => count, writes: vi.mocked(navigator.clipboard.writeText) };
  }

  it("PA17 本地核心中断后不自动复制上次的原文", async () => {
    const { view, click, writes } = await start([]);
    view.rerender(<Workspace active ready={false} />);
    await click(/复制 Markdown/);
    expect(writes).not.toHaveBeenCalled();
  });

  it("PA18 预览后 current 变 pending，暂停并提示，不能静默删减复制", async () => {
    const { click, writes, reviews } = await start(["current", "pending"]);
    await click(/预览交接稿/);
    expect((screen.getByLabelText("交接稿正文") as HTMLTextAreaElement).value).toContain("连续运行 72 小时");
    await click(/复制 Markdown/);
    expect(reviews()).toBe(2);
    expect(writes).not.toHaveBeenCalled();
  });

  it("PA19 复制结果使用刚刚返回的核验时间", async () => {
    const { click, writes } = await start(["current"]);
    await click(/复制 Markdown/);
    expect(writes).toHaveBeenCalledTimes(1);
    expect(writes.mock.calls[0][0]).toContain("2026-12-16T10:04:00+08:00");
  });

  it("PA20 响应缺项时不能复用旧的 current 正文", async () => {
    const { click, writes } = await start(["missing"]);
    await click(/复制 Markdown/);
    expect(writes).not.toHaveBeenCalled();
  });

  it("PA21 用户确认时重新核验，第二次有变化继续阻止复制", async () => {
    const { click, writes, reviews } = await start(["changed", "current"]);
    await click(/复制 Markdown/);
    expect(writes).not.toHaveBeenCalled();
    await click(/确认复制当前交接稿/);
    expect(reviews()).toBe(2);
    expect(writes).not.toHaveBeenCalled();
  });

  it("PA20 补充 响应重复、多出项或 quote_hash 不匹配均拒收缓存正文", async () => {
    const current = makeDetail("pa_t1", taskOneSummary.goal);
    let mode: "duplicate" | "extra" | "wrong_hash" = "duplicate";
    mocks.request.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/personal-agent/tasks?")) {
        return { items: [taskOneSummary], total: 1, limit: 20, offset: 0 };
      }
      if (path === "/api/personal-agent/tasks/pa_t1") return current;
      if (path === "/api/personal-agent/review") {
        const orig = current.review.items[0];
        if (mode === "duplicate") {
          return { ...current.review, items: [orig, orig] };
        }
        if (mode === "extra") {
          const other = { ...orig, ref: makeRef("other", "ver_1") };
          return { ...current.review, items: [orig, other] };
        }
        return {
          ...current.review,
          items: [{ ...orig, ref: { ...orig.ref, quote_hash: "f".repeat(64) } }],
        };
      }
      throw new Error("Unexpected call " + path);
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByDisplayValue(taskOneSummary.goal);

    for (const m of ["duplicate", "extra", "wrong_hash"] as const) {
      mode = m;
      await act(async () => {
        fireEvent.click(screen.getByRole("button", { name: /复制 Markdown/ }));
      });
      expect(navigator.clipboard.writeText).not.toHaveBeenCalled();
      expect((screen.getByLabelText("交接稿正文") as HTMLTextAreaElement).value).not.toContain("连续运行 72 小时");
    }
  });

  it("PA22 初次 changed 后再次复核仍相同，确认后只写入待复核与合格原文", async () => {
    const ref1 = { ...makeRef("c1", "ver_1"), chunk_id: "chk_contract" };
    const ref2 = { ...makeRef("c2", "ver_1"), chunk_id: "chk_plan" };
    const detail = {
      ...makeDetail("pa_t1", taskOneSummary.goal),
      checkpoint: {
        ...makeDetail("pa_t1", taskOneSummary.goal).checkpoint,
        evidence_refs: [
          { ...ref1, name: "设备采购合同.md", page: 1, sheet: null },
          { ...ref2, name: "项目执行方案.md", page: 2, sheet: null },
        ],
      },
      review: {
        checked_at: "2026-12-16T10:00:00+08:00",
        source_label: "项目资料",
        scope_issue: null,
        items: [
          {
            ...makeDetail("pa_t1", taskOneSummary.goal).review.items[0],
            ref: { ...ref1, name: "设备采购合同.md", page: 1, sheet: null },
            name: "设备采购合同.md",
            current_name: "设备采购合同.md",
            snippet: "连续运行 72 小时",
            saved_snippet: "连续运行 72 小时",
          },
          {
            ...makeDetail("pa_t1", taskOneSummary.goal).review.items[0],
            ref: { ...ref2, name: "项目执行方案.md", page: 2, sheet: null },
            name: "项目执行方案.md",
            current_name: "项目执行方案.md",
            page: 2,
            snippet: "交付清单包括验收报告",
            saved_snippet: "交付清单包括验收报告",
          },
        ],
      },
    };
    let count = 0;
    mocks.request.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/personal-agent/tasks?")) {
        return { items: [{ ...taskOneSummary, ref_count: 2 }], total: 1, limit: 20, offset: 0 };
      }
      if (path === "/api/personal-agent/tasks/pa_t1") return detail;
      if (path === "/api/personal-agent/review") {
        count += 1;
        return {
          ...detail.review,
          task_id: "pa_t1",
          current_revision: 1,
          stale_revision: false,
          checked_at: `2026-12-16T10:0${count + 3}:00+08:00`,
          items: [
            {
              ...detail.review.items[0],
              state: "changed",
              reason: "version_changed",
              current_version_id: "ver_2",
              snippet: null,
              path: null,
            },
            detail.review.items[1],
          ],
        };
      }
      throw new Error("Unexpected call " + path);
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByDisplayValue(taskOneSummary.goal);

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /复制 Markdown/ }));
    });
    expect(navigator.clipboard.writeText).not.toHaveBeenCalled();

    await act(async () => {
      fireEvent.click(await screen.findByRole("button", { name: /确认复制当前交接稿/ }));
    });
    expect(count).toBe(2);
    expect(navigator.clipboard.writeText).toHaveBeenCalledTimes(1);
    const copied = vi.mocked(navigator.clipboard.writeText).mock.calls[0][0];
    expect(copied).toContain("2026-12-16T10:05:00+08:00");
    expect(copied).toContain("交付清单包括验收报告");
    expect(copied).toContain("## 待复核");
    expect(copied).not.toContain("连续运行 72 小时");
  });

  it("PA23 同 chunk 不同区间倒序返回，身份、页码、正文与顺序不串位", async () => {
    const refA = { ...makeRef("same", "ver_1"), chunk_id: "chk_shared", start: 0, end: 12, quote_hash: "1".repeat(64) };
    const refB = { ...makeRef("same", "ver_1"), chunk_id: "chk_shared", start: 30, end: 48, quote_hash: "2".repeat(64) };
    const baseItem = makeDetail("pa_t1", taskOneSummary.goal).review.items[0];
    const itemA = {
      ...baseItem,
      ref: { ...refA, name: "规范.md", page: 1, sheet: null },
      name: "规范.md",
      current_name: "规范.md",
      state: "pending" as const,
      reason: "pending_update",
      page: 1,
      snippet: "第一段旧版条款",
      saved_snippet: "第一段旧版条款",
    };
    const itemB = {
      ...baseItem,
      ref: { ...refB, name: "规范.md", page: 3, sheet: null },
      name: "规范.md",
      current_name: "规范.md",
      state: "current" as const,
      reason: null,
      page: 3,
      snippet: "第二段固定验收指标",
      saved_snippet: "第二段固定验收指标",
    };
    const detail = {
      ...makeDetail("pa_t1", taskOneSummary.goal),
      checkpoint: {
        ...makeDetail("pa_t1", taskOneSummary.goal).checkpoint,
        evidence_refs: [itemA.ref, itemB.ref],
      },
      review: {
        checked_at: "2026-12-16T10:00:00+08:00",
        source_label: "项目资料",
        scope_issue: null,
        items: [itemA, itemB],
      },
    };
    mocks.request.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/personal-agent/tasks?")) {
        return { items: [{ ...taskOneSummary, ref_count: 2 }], total: 1, limit: 20, offset: 0 };
      }
      if (path === "/api/personal-agent/tasks/pa_t1") return detail;
      if (path === "/api/personal-agent/review") {
        // 故意倒序返回
        return {
          ...detail.review,
          checked_at: "2026-12-16T10:06:00+08:00",
          items: [itemB, itemA],
        };
      }
      throw new Error("Unexpected call " + path);
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByText("第一段旧版条款");

    // 勾选第一条 pending（第一段旧版条款）纳入交接
    fireEvent.click(screen.getByLabelText(/本次交接附带此版本/));

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /复制 Markdown/ }));
    });
    expect(navigator.clipboard.writeText).toHaveBeenCalledTimes(1);
    const copied = vi.mocked(navigator.clipboard.writeText).mock.calls[0][0];
    // 顺序必须保留原 [1] 第1页第一段旧版条款，[2] 第3页第二段固定验收指标
    const idx1 = copied.indexOf("第一段旧版条款");
    const idx2 = copied.indexOf("第二段固定验收指标");
    expect(idx1).toBeGreaterThan(-1);
    expect(idx2).toBeGreaterThan(idx1);
    expect(copied).toContain("[1] 规范.md · 第 1 页 · 有更新待确认");
    expect(copied).toContain("[2] 规范.md · 第 3 页");
  });

  it("PA24 任务 A 滞后响应与等待期间改稿均不污染当前状态或误写剪贴板", async () => {
    const taskTwo = { ...taskOneSummary, task_id: "pa_t2", goal: "第二个任务" };
    const detailA = makeDetail("pa_t1", taskOneSummary.goal);
    const detailB = makeDetail("pa_t2", taskTwo.goal);
    let resolveReviewA!: (v: unknown) => void;
    let callIdx = 0;

    mocks.request.mockImplementation((path: string) => {
      if (path.startsWith("/api/personal-agent/tasks?")) {
        return Promise.resolve({ items: [taskOneSummary, taskTwo], total: 2, limit: 20, offset: 0 });
      }
      if (path === "/api/personal-agent/tasks/pa_t1") return Promise.resolve(detailA);
      if (path === "/api/personal-agent/tasks/pa_t2") return Promise.resolve(detailB);
      if (path === "/api/personal-agent/review") {
        callIdx += 1;
        if (callIdx === 1) {
          return new Promise((r) => {
            resolveReviewA = r;
          });
        }
        return Promise.resolve({
          ...detailA.review,
          checked_at: "2026-12-16T10:09:00+08:00",
        });
      }
      throw new Error("Unexpected call " + path);
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByDisplayValue(taskOneSummary.goal);

    // 情况 1：发起 A 的复制核验后未等返回就切到 B
    fireEvent.click(screen.getByRole("button", { name: /复制 Markdown/ }));
    expect(typeof resolveReviewA).toBe("function");

    fireEvent.click(screen.getByRole("button", { name: /我的任务/ }));
    fireEvent.click(await screen.findByText("第二个任务"));
    await screen.findByDisplayValue("第二个任务");

    await act(async () => {
      resolveReviewA({
        ...detailA.review,
        checked_at: "2026-12-16T10:08:00+08:00",
      });
    });
    expect(screen.getByDisplayValue("第二个任务")).toBeTruthy();
    expect(navigator.clipboard.writeText).not.toHaveBeenCalled();

    // 情况 2：在任务 B 发起新核验期间用户修改了当前进度，滞后返回同样不得自动写剪贴板
    callIdx = 0; // 下一次 review 再卡在 promise 中
    fireEvent.click(screen.getByRole("button", { name: /复制 Markdown/ }));
    fireEvent.change(screen.getByLabelText("当前进度"), { target: { value: "等待时刚改的最新进度" } });
    await act(async () => {
      resolveReviewA({
        ...detailB.review,
        checked_at: "2026-12-16T10:10:00+08:00",
      });
    });
    expect(screen.getByDisplayValue("等待时刚改的最新进度")).toBeTruthy();
    expect(navigator.clipboard.writeText).not.toHaveBeenCalled();
  });

  it("PA25 离线纯文字复制、无摘录/路径泄露，剪贴板失败可手动复制", async () => {
    const view = render(<Workspace active ready={false} />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.change(screen.getByLabelText("任务目标"), { target: { value: "纯文字离线任务" } });
    fireEvent.change(screen.getByLabelText("当前进度"), { target: { value: "离线已记录推进事项" } });

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /复制 Markdown/ }));
    });
    expect(navigator.clipboard.writeText).toHaveBeenCalledTimes(1);
    expect(vi.mocked(navigator.clipboard.writeText).mock.calls[0][0]).toContain("离线已记录推进事项");

    // 切到带已选依据的任务，然后断线尝试复制 -> 阻塞后显式选「仅复制个人笔记」且剪贴板异常时弹出文本框
    vi.mocked(navigator.clipboard.writeText).mockClear();
    view.unmount();
    localStorage.clear();

    const { view: view2, click, writes } = await start([]);
    view2.rerender(<Workspace active ready={false} />);
    await click(/复制 Markdown/);
    expect(writes).not.toHaveBeenCalled();

    writes.mockRejectedValueOnce(new Error("clipboard blocked"));
    await click(/仅复制个人笔记/);
    await screen.findByText("请在下方选中文本手动复制");
    const boxText = (screen.getByLabelText("交接稿正文") as HTMLTextAreaElement).value;
    expect(boxText).toContain("进度-比较项目验收要求");
    expect(boxText).not.toContain("连续运行 72 小时");
    expect(boxText).not.toContain("D:/A/");
    expect(boxText).not.toContain("核验时间");
  });

  it("PA26 远端出现更高 revision 时暂停带依据复制并保留本地文字", async () => {
    const current = makeDetail("pa_t1", taskOneSummary.goal);
    mocks.request.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/personal-agent/tasks?")) {
        return { items: [taskOneSummary], total: 1, limit: 20, offset: 0 };
      }
      if (path === "/api/personal-agent/tasks/pa_t1") return current;
      if (path === "/api/personal-agent/review") {
        return {
          ...current.review,
          task_id: "pa_t1",
          current_revision: 3,
          stale_revision: true,
          checked_at: "2026-12-16T10:07:00+08:00",
        };
      }
      throw new Error("Unexpected call " + path);
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByDisplayValue(taskOneSummary.goal);

    fireEvent.change(screen.getByLabelText("当前进度"), { target: { value: "尚未合并的本地笔记" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /复制 Markdown/ }));
    });
    expect(navigator.clipboard.writeText).not.toHaveBeenCalled();
    await screen.findByText(/该任务已在其他窗口更新，已暂停基于旧版本的带依据复制/);
    expect(screen.queryByRole("button", { name: /确认复制当前交接稿/ })).toBeNull();
    expect(screen.getByDisplayValue("尚未合并的本地笔记")).toBeTruthy();
    expect(screen.getByRole("button", { name: "把我的文字另存为新任务" })).toBeTruthy();
  });

  it("PA27 预览后仅有 checked_at 推进时不出现多余确认弹窗，直接用新时间复制", async () => {
    const { click, writes, reviews } = await start(["current", "current"]);
    await click(/预览交接稿/);
    expect((screen.getByLabelText("交接稿正文") as HTMLTextAreaElement).value).toContain("2026-12-16T10:04:00+08:00");

    await click(/复制 Markdown/);
    expect(reviews()).toBe(2);
    expect(writes).toHaveBeenCalledTimes(1);
    const copied = writes.mock.calls[0][0];
    expect(copied).toContain("2026-12-16T10:05:00+08:00");
    expect(copied).toContain("连续运行 72 小时");
    expect(screen.queryByRole("button", { name: /确认复制当前交接稿/ })).toBeNull();
  });

  it("连点复制去重不发重复请求，且切出再切回页签时只读复核不覆盖本地文字", async () => {
    const current = makeDetail("pa_t1", taskOneSummary.goal);
    let resolvePending!: (v: unknown) => void;
    let reviewCount = 0;
    mocks.request.mockImplementation((path: string) => {
      if (path.startsWith("/api/personal-agent/tasks?")) {
        return Promise.resolve({ items: [taskOneSummary], total: 1, limit: 20, offset: 0 });
      }
      if (path === "/api/personal-agent/tasks/pa_t1") return Promise.resolve(current);
      if (path === "/api/personal-agent/review") {
        reviewCount += 1;
        if (reviewCount === 1) {
          return new Promise((r) => {
            resolvePending = r;
          });
        }
        return Promise.resolve({
          ...current.review,
          checked_at: "2026-12-16T10:09:00+08:00",
        });
      }
      throw new Error("Unexpected call " + path);
    });

    const view = render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByDisplayValue(taskOneSummary.goal);

    const copyBtn = screen.getByRole("button", { name: /复制 Markdown/ });
    fireEvent.click(copyBtn);
    fireEvent.click(copyBtn);
    expect(reviewCount).toBe(1);

    await act(async () => {
      resolvePending({
        ...current.review,
        checked_at: "2026-12-16T10:08:00+08:00",
      });
    });
    expect(navigator.clipboard.writeText).toHaveBeenCalledTimes(1);

    // 修改进度后切到其他页签再切回 Personal Agent：触发只读复核但不覆盖本地进度
    fireEvent.change(screen.getByLabelText("当前进度"), { target: { value: "保留我的本地笔记" } });
    view.rerender(<Workspace active={false} ready />);
    view.rerender(<Workspace active ready />);
    await screen.findByDisplayValue("保留我的本地笔记");
    expect(reviewCount).toBe(2);
  });
});
