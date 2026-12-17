import { act, fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { sliceCodePoints } from "./Comparison";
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

function makeRef(id: string, assetId = `ast_${id}`, version = "ver_1", chunkId = `chk_${id}`) {
  return {
    source_id: "src_A",
    location_id: `loc_${assetId}`,
    asset_id: assetId,
    version_id: version,
    chunk_id: chunkId,
    start: 0,
    end: 18,
    normalization: "ws-v1" as const,
    quote_hash: (id + "a".repeat(64)).slice(0, 64),
  };
}

function makeTaskDetail(
  id: string,
  goal: string,
  {
    sameAsset = false,
    leftState = "current" as "current" | "changed" | "pending" | "unavailable",
    secondVersion = "ver_1",
  } = {},
) {
  const refL = makeRef("left", "ast_1", "ver_1", "chk_1");
  const refR = makeRef("right", sameAsset ? "ast_1" : "ast_2", sameAsset ? "ver_1" : secondVersion, "chk_2");
  return {
    task: {
      task_id: id,
      source_id: "src_A",
      source_label: "项目资料",
      revision: 1,
      created_at: "2026-12-16T09:00:00+08:00",
      updated_at: "2026-12-16T09:00:00+08:00",
    },
    checkpoint: {
      task_id: id,
      revision: 1,
      goal,
      hard_constraints: ["连续运行时间"],
      progress: `进度-${goal}`,
      next_step: `下一步-${goal}`,
      evidence_refs: [
        { ...refL, name: "设备采购合同.md", page: 2, sheet: null },
        { ...refR, name: sameAsset ? "设备采购合同.md" : "项目执行方案.md", page: 4, sheet: null },
      ],
      saved_at: "2026-12-16T09:00:00+08:00",
    },
    review: {
      checked_at: "2026-12-16T10:00:00+08:00",
      source_label: "项目资料",
      scope_issue: null,
      items: [
        {
          ref: { ...refL, name: "设备采购合同.md", page: 2, sheet: null },
          name: "设备采购合同.md",
          current_name: "设备采购合同.md",
          ext: "md",
          path: leftState === "current" ? "D:/A/合同.md" : null,
          state: leftState,
          reason: leftState === "changed" ? "version_changed" : leftState === "pending" ? "pending_update" : null,
          saved_version_id: "ver_1",
          current_version_id: leftState === "changed" ? "ver_2" : "ver_1",
          page: 2,
          sheet: null,
          snippet: leftState === "changed" ? null : "2025 年二期验收阶段，设备 A 至少连续运行 72 小时",
          saved_excerpt_available: true,
          saved_snippet: "2025 年二期验收阶段，设备 A 至少连续运行 72 小时",
          current_preview: null,
        },
        {
          ref: { ...refR, name: sameAsset ? "设备采购合同.md" : "项目执行方案.md", page: 4, sheet: null },
          name: sameAsset ? "设备采购合同.md" : "项目执行方案.md",
          current_name: sameAsset ? "设备采购合同.md" : "项目执行方案.md",
          ext: "md",
          path: sameAsset ? "D:/A/合同.md" : "D:/A/方案.md",
          state: "current" as const,
          reason: null,
          saved_version_id: refR.version_id,
          current_version_id: refR.version_id,
          page: 4,
          sheet: null,
          snippet: "2025 年二期验收阶段，设备 A 至少连续运行 96 小时",
          saved_excerpt_available: true,
          saved_snippet: "2025 年二期验收阶段，设备 A 至少连续运行 96 小时",
          current_preview: null,
        },
      ],
    },
  };
}

function makeCompareResult(detail: ReturnType<typeof makeTaskDetail>, status: "numeric_different" | "needs_selection" = "numeric_different") {
  const [lItem, rItem] = detail.review.items;
  return {
    task_id: detail.task.task_id,
    revision: detail.task.revision,
    focus: "连续运行时间",
    checked_at: "2026-12-16T10:02:00+08:00",
    span_base: "normalized_snippet" as const,
    same_source: lItem.ref.asset_id === rItem.ref.asset_id,
    left: {
      ref: lItem.ref,
      source_id: "src_A",
      asset_id: lItem.ref.asset_id,
      version_id: "ver_1",
      name: lItem.name,
      page: lItem.page,
      sheet: null,
      snippet: lItem.snippet || "",
      entity: { value: "设备A", quote: "设备 A", start: 13, end: 17 },
      metric: { value: "连续运行", quote: "连续运行", start: 20, end: 24 },
      time_scope: null,
      sample_scope: null,
      version_relation: null,
      qualifiers: {},
      value: status === "needs_selection" ? null : "72",
      range_high: null,
      unit: status === "needs_selection" ? null : "小时",
      unit_family: status === "needs_selection" ? null : "duration_exact",
      operator: status === "needs_selection" ? null : ">=",
      negated: false,
      requirement_display: status === "needs_selection" ? null : "≥ 72 小时",
      selected_span: status === "needs_selection" ? null : { value: "至少连续运行 72 小时", quote: "至少连续运行 72 小时", start: 18, end: 30 },
      candidates: [
        { quote: "72 小时", start: 25, end: 30, value: "72", range_high: null, unit: "小时", unit_family: "duration_exact", operator: ">=", negated: false },
        { quote: "48 小时", start: 35, end: 40, value: "48", range_high: null, unit: "小时", unit_family: "duration_exact", operator: ">=", negated: false },
      ],
    },
    right: {
      ref: rItem.ref,
      source_id: "src_A",
      asset_id: rItem.ref.asset_id,
      version_id: "ver_1",
      name: rItem.name,
      page: rItem.page,
      sheet: null,
      snippet: rItem.snippet || "",
      entity: { value: "设备A", quote: "设备 A", start: 13, end: 17 },
      metric: { value: "连续运行", quote: "连续运行", start: 20, end: 24 },
      time_scope: null,
      sample_scope: null,
      version_relation: null,
      qualifiers: {},
      value: "96",
      range_high: null,
      unit: "小时",
      unit_family: "duration_exact",
      operator: ">=",
      negated: false,
      requirement_display: "≥ 96 小时",
      selected_span: { value: "至少连续运行 96 小时", quote: "至少连续运行 96 小时", start: 18, end: 30 },
      candidates: [
        { quote: "96 小时", start: 25, end: 30, value: "96", range_high: null, unit: "小时", unit_family: "duration_exact", operator: ">=", negated: false },
      ],
    },
    assessment: {
      status,
      status_label: status === "needs_selection" ? "需要选择" : "数值或门槛不同",
      summary: status === "needs_selection"
        ? "左侧摘录包含多个数值候选，请先点选对应数字再生成对照。"
        : "门槛不同，满足较高门槛可同时满足这两条数值要求",
      observations: ["左侧至少 72 小时，右侧至少 96 小时。"],
      uncertainties: ["两份资料是否适用于同一验收阶段仍待核对。"],
      technical_notes: ["0 次模型调用"],
      needs_selection_sides: status === "needs_selection" ? ["left"] : [],
      fingerprint: "fp_" + detail.task.task_id + "_" + status,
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

describe("Beta 3 · 两份原文对照", () => {
  it("支持按 Unicode 码点安全切分四字节 Emoji 文本", () => {
    const sample = "🧪载荷至少 1.5 千克";
    const [before, mid, after] = sliceCodePoints(sample, 1, 10);
    expect(before).toBe("🧪");
    expect(mid).toBe("载荷至少 1.5 ");
    expect(after).toBe("千克");
  });

  it("BC08 + 同源标记 + 未提取字段展示 + 加入交接预览", async () => {
    const detail = makeTaskDetail("pa_cmp", "比较连续运行要求", { sameAsset: true });
    let phase: "need" | "resolved" = "need";
    mocks.request.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/personal-agent/tasks?")) {
        return { items: [{ task_id: "pa_cmp", source_id: "src_A", source_label: "项目资料", revision: 1, goal: "比较连续运行要求", next_step_summary: "", has_progress: true, ref_count: 2, created_at: "2026-12-16", updated_at: "2026-12-16", saved_at: "2026-12-16" }], total: 1, limit: 20, offset: 0 };
      }
      if (path === "/api/personal-agent/tasks/pa_cmp") return detail;
      if (path === "/api/personal-agent/compare") {
        const res = makeCompareResult(detail, phase === "need" ? "needs_selection" : "numeric_different");
        phase = "resolved";
        return res;
      }
      if (path === "/api/personal-agent/review") {
        return { ...detail.review, task_id: "pa_cmp", current_revision: 1, stale_revision: false, checked_at: "2026-12-16T10:05:00+08:00" };
      }
      throw new Error("Unexpected " + path);
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByDisplayValue("比较连续运行要求");

    fireEvent.click(screen.getByRole("button", { name: "对照两段原文" }));
    await screen.findByText("同源文档不同位置");

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "生成对照" }));
    });
    // BC08 多候选消歧：点选目标数字后重新生成对照
    await screen.findByText(/该段含多个数值，请点选目标值/);
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "72 小时" }));
    });

    await screen.findByText("门槛不同，满足较高门槛可同时满足这两条数值要求");
    expect(screen.getAllByText("未提取").length).toBeGreaterThanOrEqual(2);
    expect(screen.getByRole("button", { name: "查看左侧原文" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "查看右侧原文" })).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "加入交接预览" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: /复制 Markdown/ }));
    });
    expect(navigator.clipboard.writeText).toHaveBeenCalledTimes(1);
    const md = vi.mocked(navigator.clipboard.writeText).mock.calls[0][0];
    expect(md).toContain("## 两份原文对照（系统整理，待人工复核）");
    expect(md).toContain("门槛不同，满足较高门槛可同时满足这两条数值要求");
  });

  it("依据待复核或未保存时解释原因且禁止生成对照", async () => {
    const detailChanged = makeTaskDetail("pa_c2", "已有变更任务", { leftState: "changed" });
    mocks.request.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/personal-agent/tasks?")) {
        return { items: [{ task_id: "pa_c2", source_id: "src_A", source_label: "项目资料", revision: 1, goal: "已有变更任务", next_step_summary: "", has_progress: true, ref_count: 2, created_at: "2026-12-16", updated_at: "2026-12-16", saved_at: "2026-12-16" }], total: 1, limit: 20, offset: 0 };
      }
      if (path === "/api/personal-agent/tasks/pa_c2") return detailChanged;
      throw new Error("Unexpected " + path);
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByDisplayValue("已有变更任务");

    fireEvent.click(screen.getByRole("button", { name: "对照两段原文" }));
    await screen.findByText(/尚待复核或已变化/);
    expect(screen.queryByRole("button", { name: "生成对照" })).toBeNull();
  });

  it("BC11 换版后旧对照失效、阻止复制并允许仅复制个人笔记", async () => {
    const detail = makeTaskDetail("pa_bc11", "对照后换版");
    let invalid = false;
    mocks.request.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/personal-agent/tasks?")) {
        return { items: [{ task_id: "pa_bc11", source_id: "src_A", source_label: "项目资料", revision: 1, goal: "对照后换版", next_step_summary: "", has_progress: true, ref_count: 2, created_at: "2026-12-16", updated_at: "2026-12-16", saved_at: "2026-12-16" }], total: 1, limit: 20, offset: 0 };
      }
      if (path === "/api/personal-agent/tasks/pa_bc11") return detail;
      if (path === "/api/personal-agent/compare") return makeCompareResult(detail);
      if (path === "/api/personal-agent/review") {
        if (!invalid) {
          return { ...detail.review, task_id: "pa_bc11", current_revision: 1, stale_revision: false, checked_at: "2026-12-16T10:03:00+08:00" };
        }
        return {
          ...detail.review,
          task_id: "pa_bc11",
          current_revision: 1,
          stale_revision: false,
          checked_at: "2026-12-16T10:04:00+08:00",
          items: [
            { ...detail.review.items[0], state: "changed", reason: "version_changed", current_version_id: "ver_2", snippet: null, path: null },
            detail.review.items[1],
          ],
        };
      }
      throw new Error("Unexpected " + path);
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByDisplayValue("对照后换版");

    fireEvent.click(screen.getByRole("button", { name: "对照两段原文" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "生成对照" }));
    });
    await screen.findByText("门槛不同，满足较高门槛可同时满足这两条数值要求");

    // 换版后点击「复制带出处的对照」：必须阻断写入并清除旧对照
    invalid = true;
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "复制带出处的对照" }));
    });
    expect(navigator.clipboard.writeText).not.toHaveBeenCalled();
    expect(screen.queryByText("门槛不同，满足较高门槛可同时满足这两条数值要求")).toBeNull();
    await screen.findByText(/所对照的原文依据已发生变化，旧对照结论已清除并暂停复制/);

    // 仍允许降级「仅复制个人笔记」，且不含旧对照或旧正文
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "仅复制个人笔记" }));
    });
    expect(navigator.clipboard.writeText).toHaveBeenCalledTimes(1);
    const notesOnly = vi.mocked(navigator.clipboard.writeText).mock.calls[0][0];
    expect(notesOnly).toContain("进度-对照后换版");
    expect(notesOnly).not.toContain("两份原文对照");
    expect(notesOnly).not.toContain("72 小时");
  });

  it("BC12 任务 A 的对照响应迟到时，切换至任务 B 后不得覆盖 B 状态", async () => {
    const detailA = makeTaskDetail("pa_a", "任务甲");
    const detailB = makeTaskDetail("pa_b", "任务乙");
    let resolveCompareA!: (v: unknown) => void;

    mocks.request.mockImplementation((path: string) => {
      if (path.startsWith("/api/personal-agent/tasks?")) {
        return Promise.resolve({
          items: [
            { task_id: "pa_a", source_id: "src_A", source_label: "项目资料", revision: 1, goal: "任务甲", next_step_summary: "", has_progress: true, ref_count: 2, created_at: "2026-12-16", updated_at: "2026-12-16", saved_at: "2026-12-16" },
            { task_id: "pa_b", source_id: "src_A", source_label: "项目资料", revision: 1, goal: "任务乙", next_step_summary: "", has_progress: true, ref_count: 2, created_at: "2026-12-16", updated_at: "2026-12-16", saved_at: "2026-12-16" },
          ],
          total: 2,
          limit: 20,
          offset: 0,
        });
      }
      if (path === "/api/personal-agent/tasks/pa_a") return Promise.resolve(detailA);
      if (path === "/api/personal-agent/tasks/pa_b") return Promise.resolve(detailB);
      if (path === "/api/personal-agent/compare") {
        return new Promise((r) => {
          resolveCompareA = r;
        });
      }
      return Promise.resolve({});
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByDisplayValue("任务甲");

    fireEvent.click(screen.getByRole("button", { name: "对照两段原文" }));
    fireEvent.click(screen.getByRole("button", { name: "生成对照" }));
    expect(typeof resolveCompareA).toBe("function");

    fireEvent.click(screen.getByRole("button", { name: /我的任务/ }));
    fireEvent.click(await screen.findByText("任务乙"));
    await screen.findByDisplayValue("任务乙");

    await act(async () => {
      resolveCompareA(makeCompareResult(detailA));
    });
    expect(screen.getByDisplayValue("任务乙")).toBeTruthy();
    expect(screen.queryByText("门槛不同，满足较高门槛可同时满足这两条数值要求")).toBeNull();
  });

  it("D19 选中多期数值后同步重绑年份与指标，并在预览/切换候选时联动更新交接稿", async () => {
    const detail = makeTaskDetail("pa_d19", "核对 2025 年连续运行时间");
    detail.review.items[0].snippet = "2024 年设备 A 连续运行 48 小时；2025 年设备 A 连续运行 72 小时。";
    detail.review.items[1].snippet = "2025 年设备 A 连续运行 72 小时。";

    const [lItem, rItem] = detail.review.items;
    const baseSide = makeCompareResult(detail);
    const makeD19Response = (selected?: { start: number; end: number }) => {
      const snip = lItem.snippet!;
      const s48 = snip.indexOf("48 小时");
      const s72 = snip.indexOf("72 小时");
      const cands = [
        { quote: "48 小时", start: s48, end: s48 + 5, value: "48", range_high: null, unit: "小时", unit_family: "duration_exact", operator: "==", negated: false },
        { quote: "72 小时", start: s72, end: s72 + 5, value: "72", range_high: null, unit: "小时", unit_family: "duration_exact", operator: "==", negated: false },
      ];
      if (!selected) {
        return {
          ...baseSide,
          left: { ...baseSide.left, snippet: snip, entity: null, metric: null, time_scope: null, value: null, unit: null, operator: null, requirement_display: null, selected_span: null, candidates: cands },
          right: { ...baseSide.right, snippet: rItem.snippet!, time_scope: { value: "2025年", quote: "2025 年", start: 0, end: 6 }, requirement_display: "72 小时", value: "72", operator: "==", candidates: [{ quote: "72 小时", start: 16, end: 21, value: "72", range_high: null, unit: "小时", unit_family: "duration_exact", operator: "==", negated: false }] },
          assessment: {
            status: "needs_selection",
            status_label: "需要选择",
            reason_code: "needs_selection",
            summary: "左侧摘录包含多个数值，请先点选要核对的数值，系统再绑定对应上下文进行比较。",
            observations: ["同一片段内出现多个数值。"],
            uncertainties: ["需选择目标值。"],
            technical_notes: [],
            needs_selection_sides: ["left"],
            next_action: "请在上方点击要比较的具体数值。",
            fingerprint: "fp_need",
          },
        };
      }
      const is72 = selected.start === s72;
      const yearQuote = is72 ? "2025 年" : "2024 年";
      const yIdx = snip.indexOf(yearQuote);
      return {
        ...baseSide,
        left: {
          ...baseSide.left,
          snippet: snip,
          entity: { value: "设备A", quote: "设备 A", start: snip.indexOf("设备 A", yIdx), end: snip.indexOf("设备 A", yIdx) + 4 },
          metric: { value: "连续运行", quote: "连续运行", start: snip.indexOf("连续运行", yIdx), end: snip.indexOf("连续运行", yIdx) + 4 },
          time_scope: { value: yearQuote.replace(/\s+/g, ""), quote: yearQuote, start: yIdx, end: yIdx + yearQuote.length },
          value: is72 ? "72" : "48",
          unit: "小时",
          operator: "==",
          requirement_display: is72 ? "72 小时" : "48 小时",
          selected_span: { value: is72 ? "72 小时" : "48 小时", quote: is72 ? "72 小时" : "48 小时", start: selected.start, end: selected.end },
          candidates: cands,
        },
        right: {
          ...baseSide.right,
          snippet: rItem.snippet!,
          time_scope: { value: "2025年", quote: "2025 年", start: 0, end: 6 },
          requirement_display: "72 小时",
          value: "72",
          operator: "==",
          candidates: [{ quote: "72 小时", start: 16, end: 21, value: "72", range_high: null, unit: "小时", unit_family: "duration_exact", operator: "==", negated: false }],
        },
        assessment: {
          status: is72 ? "numeric_consistent" : "scope_different",
          status_label: is72 ? "数值一致" : "范围不同",
          reason_code: is72 ? "equivalent_value" : "period_mismatch",
          summary: is72 ? "同一指标「连续运行」在 2025 年一致。" : "适用期不同：2024 年 vs 2025 年。",
          observations: [is72 ? "两侧均绑定 2025 年且为 72 小时。" : "左侧绑定 2024 年，右侧绑定 2025 年。"],
          uncertainties: ["仅反映所选摘录。"],
          technical_notes: [],
          needs_selection_sides: [],
          fingerprint: is72 ? "fp_72" : "fp_48",
        },
      };
    };

    mocks.request.mockImplementation(async (path: string, init?: RequestInit) => {
      if (path.startsWith("/api/personal-agent/tasks?")) {
        return { items: [{ task_id: "pa_d19", source_id: "src_A", source_label: "项目资料", revision: 1, goal: "核对 2025 年连续运行时间", next_step_summary: "", has_progress: true, ref_count: 2, created_at: "2026-12-16", updated_at: "2026-12-16", saved_at: "2026-12-16" }], total: 1, limit: 20, offset: 0 };
      }
      if (path === "/api/personal-agent/tasks/pa_d19") return detail;
      if (path === "/api/personal-agent/compare") {
        const body = JSON.parse(String(init?.body || "{}"));
        return makeD19Response(body.left_span ?? undefined);
      }
      if (path === "/api/personal-agent/review") {
        return { ...detail.review, task_id: "pa_d19", current_revision: 1, stale_revision: false, checked_at: "2026-12-16T10:12:00+08:00" };
      }
      throw new Error("Unexpected " + path);
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByDisplayValue("核对 2025 年连续运行时间");

    fireEvent.click(screen.getByRole("button", { name: "对照两段原文" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "生成对照" }));
    });
    await screen.findByText(/请先点选要核对的数值/);
    expect((screen.getByRole("button", { name: "加入交接预览" }) as HTMLButtonElement).disabled).toBe(true);
    expect((screen.getByRole("button", { name: "复制带出处的对照" }) as HTMLButtonElement).disabled).toBe(true);

    // 点选 72 小时后绑定 2025 年并判定数值一致，同时打开交接预览验证
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "72 小时" }));
    });
    await screen.findByText("数值一致");
    fireEvent.click(screen.getByRole("button", { name: "加入交接预览" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "预览交接稿" }));
    });
    const brief1 = (screen.getByLabelText("交接稿正文") as HTMLTextAreaElement).value;
    expect(brief1).toContain("适用期：2025 年");
    expect(brief1).toContain("状态 · 数值一致");

    // 切换点选为 48 小时，适用期与交接预览正文必须同步变成 2024 年 / 范围不同
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "48 小时" }));
    });
    await screen.findByText("范围不同");
    const brief2 = (screen.getByLabelText("交接稿正文") as HTMLTextAreaElement).value;
    expect(brief2).toContain("适用期：2024 年");
    expect(brief2).toContain("状态 · 范围不同");
  });
});
