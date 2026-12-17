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

function makeRef(id: string, assetId = `ast_${id}`, version = "ver_1", chunkId = `chk_${id}`) {
  return {
    source_id: "src_A",
    location_id: `loc_${assetId}`,
    asset_id: assetId,
    version_id: version,
    chunk_id: chunkId,
    start: 0,
    end: 20,
    normalization: "ws-v1" as const,
    quote_hash: (id + "a".repeat(64)).slice(0, 64),
  };
}

function makeProcurementTask(id: string, goal: string, refsOverride?: Array<{ id: string; name: string; snippet: string }>) {
  const items = refsOverride ?? [
    { id: "a", name: "方案甲.md", snippet: "每套设备含税总价 78 万元，签约后 25 个工作日到货。" },
    { id: "b", name: "方案乙.md", snippet: "每套设备含税总价 79 万元，签约后 18 个自然日到货。" },
    { id: "s", name: "乙方补充说明.md", snippet: "交货承诺修订为签约后 18 个工作日内到货。" },
  ];
  const refList = items.map((it) => ({
    ...makeRef(it.id, `ast_${it.id}`, "ver_1", `chk_${it.id}`),
    name: it.name,
    page: 1,
    sheet: null,
  }));
  return {
    task: {
      task_id: id,
      source_id: "src_A",
      source_label: "采购资料库",
      revision: 1,
      created_at: "2026-12-16T09:00:00+08:00",
      updated_at: "2026-12-16T09:00:00+08:00",
    },
    checkpoint: {
      task_id: id,
      revision: 1,
      goal,
      hard_constraints: ["含税总价", "签约后到货"],
      progress: "已选定甲乙方案",
      next_step: "确认硬约束并做选择",
      evidence_refs: refList,
      saved_at: "2026-12-16T09:00:00+08:00",
    },
    review: {
      checked_at: "2026-12-16T10:00:00+08:00",
      source_label: "采购资料库",
      scope_issue: null,
      items: items.map((it, idx) => ({
        ref: refList[idx],
        name: it.name,
        current_name: it.name,
        ext: "md",
        path: `D:/proc/${it.name}`,
        state: "current" as const,
        reason: null,
        saved_version_id: "ver_1",
        current_version_id: "ver_1",
        page: 1,
        sheet: null,
        snippet: it.snippet,
        saved_excerpt_available: true,
        saved_snippet: it.snippet,
        current_preview: null,
      })),
    },
  };
}

function makeEvalResponse(opts: {
  taskId?: string;
  revision?: number;
  bDeliveryStatus?: "needs_verify" | "pass";
  aPriceMultiCandidate?: boolean;
  constraintIds?: string[];
}) {
  const c1Id = opts.constraintIds?.[0] ?? "c1";
  const c2Id = opts.constraintIds?.[1] ?? "c2";
  const bPass = opts.bDeliveryStatus === "pass";
  const aPriceNeeds = !!opts.aPriceMultiCandidate;
  const baseEval = {
    rule_version: "beta4.v1",
    recommended_option: null,
    summary_text: bPass
      ? "方案甲存在不满足 1 项（签约后到货）、满足 1 项（含税总价）；方案乙符合已列条件。"
      : "方案甲存在不满足 1 项（签约后到货）、满足 1 项（含税总价）；方案乙存在待核实 1 项（签约后到货）、满足 1 项（含税总价）。",
    both_passed: false,
    comparison_note: null,
    option_summaries: [
      {
        option_id: "A",
        label: "方案甲",
        pass_count: aPriceNeeds ? 0 : 1,
        fail_count: 1,
        needs_verify_count: aPriceNeeds ? 1 : 0,
        all_passed: false,
        overall_status: "has_fail",
        overall_label: "存在不满足项",
        ordered_summary: aPriceNeeds
          ? "不满足 1 项（签约后到货）；待核实 1 项（含税总价）"
          : "不满足 1 项（签约后到货）；满足 1 项（含税总价）",
      },
      {
        option_id: "B",
        label: "方案乙",
        pass_count: bPass ? 2 : 1,
        fail_count: 0,
        needs_verify_count: bPass ? 0 : 1,
        all_passed: bPass,
        overall_status: bPass ? "all_passed" : "has_gaps",
        overall_label: bPass ? "符合已列条件" : "尚有待核实项",
        ordered_summary: bPass ? "满足 2 项（含税总价、签约后到货）" : "待核实 1 项（签约后到货）；满足 1 项（含税总价）",
      },
    ],
    cells: [
      {
        option_id: "A",
        constraint_id: c1Id,
        status: aPriceNeeds ? "needs_verify" : "pass",
        status_label: aPriceNeeds ? "待核实" : "满足",
        reason_code: aPriceNeeds ? "needs_selection" : "interval_satisfied",
        reason: aPriceNeeds ? "同一摘录中出现多个同类数值，请点选目标值。" : "78 万元 符合硬约束「≤ 80 万元」。",
        next_question: aPriceNeeds ? "请点选具体金额" : null,
        display_value: aPriceNeeds ? "待核实" : "78 万元",
        extracted: null,
        selected_span: null,
        candidates: aPriceNeeds
          ? [
              { quote: "60 万元", start: 4, end: 9, value: "60", range_high: null, unit: "万元", unit_family: "currency_cny", operator: "==", negated: false },
              { quote: "85 万元", start: 15, end: 20, value: "85", range_high: null, unit: "万元", unit_family: "currency_cny", operator: "==", negated: false },
            ]
          : [],
        citation: {
          ref: makeRef("a", "ast_a", "ver_1", "chk_a"),
          name: "方案甲.md",
          version_id: "ver_1",
          page: 1,
          sheet: null,
          snippet: aPriceNeeds ? "设备费 60 万元，含税总价 85 万元。" : "每套设备含税总价 78 万元，签约后 25 个工作日到货。",
          relation_mode: "same_metric",
          confirmed: true,
        },
      },
      {
        option_id: "A",
        constraint_id: c2Id,
        status: "fail",
        status_label: "不满足",
        reason_code: "interval_violated",
        reason: "25 个工作日超过上限 ≤ 20 工作日，超出 5 工作日。",
        next_question: null,
        display_value: "25 个工作日",
        extracted: null,
        selected_span: null,
        candidates: [],
        citation: {
          ref: makeRef("a", "ast_a", "ver_1", "chk_a"),
          name: "方案甲.md",
          version_id: "ver_1",
          page: 1,
          sheet: null,
          snippet: "每套设备含税总价 78 万元，签约后 25 个工作日到货。",
          relation_mode: "same_metric",
          confirmed: true,
        },
      },
      {
        option_id: "B",
        constraint_id: c1Id,
        status: "pass",
        status_label: "满足",
        reason_code: "interval_satisfied",
        reason: "79 万元 符合硬约束「≤ 80 万元」。",
        next_question: null,
        display_value: "79 万元",
        extracted: null,
        selected_span: null,
        candidates: [],
        citation: {
          ref: makeRef("b", "ast_b", "ver_1", "chk_b"),
          name: "方案乙.md",
          version_id: "ver_1",
          page: 1,
          sheet: null,
          snippet: "每套设备含税总价 79 万元，签约后 18 个自然日到货。",
          relation_mode: "same_metric",
          confirmed: true,
        },
      },
      {
        option_id: "B",
        constraint_id: c2Id,
        status: bPass ? "pass" : "needs_verify",
        status_label: bPass ? "满足" : "待核实",
        reason_code: bPass ? "interval_satisfied" : "unit_caliber_mismatch",
        reason: bPass
          ? "≤ 18 个工作日 符合硬约束「≤ 20 工作日」。"
          : "口径不同：硬约束使用「工作日」，原文为「自然日」，不自动换算。",
        next_question: bPass ? null : "请确认方案乙按工作日如何承诺到货期。",
        display_value: bPass ? "≤ 18 个工作日" : "待核实 · 自然日",
        extracted: null,
        selected_span: null,
        candidates: [],
        citation: {
          ref: makeRef(bPass ? "s" : "b", bPass ? "ast_s" : "ast_b", "ver_1", bPass ? "chk_s" : "chk_b"),
          name: bPass ? "乙方补充说明.md" : "方案乙.md",
          version_id: "ver_1",
          page: 1,
          sheet: null,
          snippet: bPass ? "交货承诺修订为签约后 18 个工作日内到货。" : "每套设备含税总价 79 万元，签约后 18 个自然日到货。",
          relation_mode: "same_metric",
          confirmed: true,
        },
      },
    ],
    open_questions: bPass ? [] : ["方案乙 · 签约后到货：请确认方案乙按工作日如何承诺到货期。"],
    fingerprint: bPass ? "b".repeat(64) : "a".repeat(64),
  };
  return {
    task_id: opts.taskId ?? "pa_b4_1",
    revision: opts.revision ?? 1,
    checked_at: "2026-12-16T10:15:00+08:00",
    question: "选择设备采购方案",
    options: [
      { option_id: "A", label: "方案甲", qualitative_notes: "" },
      { option_id: "B", label: "方案乙", qualitative_notes: "" },
    ],
    constraints: [
      {
        constraint_id: c1Id, name: "含税总价", kind: "amount", operator: "<=", value: "80",
        range_high: null, unit: "万元", tax_basis: "included", start_event: null, scope_note: null,
        source_mode: "user_defined", source_ref: null, source_span: null, confirmed: true,
      },
      {
        constraint_id: c2Id, name: "签约后到货", kind: "duration", operator: "<=", value: "20",
        range_high: null, unit: "工作日", tax_basis: "unspecified", start_event: "签约后", scope_note: null,
        source_mode: "user_defined", source_ref: null, source_span: null, confirmed: true,
      },
    ],
    bindings: [],
    evaluation: baseEval,
    fingerprint: baseEval.fingerprint,
  };
}

describe("Beta 4 · 方案对比与决策历史", () => {
  const writeText = vi.fn();

  beforeEach(() => {
    localStorage.clear();
    mocks.libraries.mockReset();
    mocks.request.mockReset();
    writeText.mockReset();
    writeText.mockResolvedValue(undefined);
    Object.defineProperty(navigator, "clipboard", {
      value: { writeText },
      configurable: true,
    });
    mocks.libraries.mockResolvedValue({
      items: [{ library_id: "src_A", name: "采购资料库", state: "active", files: 3 }],
    });
  });

  it("DA01 + DA02 + DA09 + DA10：首轮甲失败乙待核实且无默认选中；多候选重选；硬选失败甲给出提醒并如实保存", async () => {
    const taskDetail = makeProcurementTask("pa_b4_1", "选择设备采购方案");
    let currentEvalCount = 0;
    let savedList: unknown[] = [];

    mocks.request.mockImplementation(async (url: string, opts?: RequestInit) => {
      if (url.startsWith("/api/personal-agent/tasks?")) {
        return {
          items: [
            {
              task_id: "pa_b4_1",
              source_id: "src_A",
              source_label: "采购资料库",
              revision: 1,
              goal: "选择设备采购方案",
              next_step_summary: "确认硬约束",
              has_progress: true,
              ref_count: 3,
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
      if (url === "/api/personal-agent/tasks/pa_b4_1") return taskDetail;
      if (url.startsWith("/api/personal-agent/tasks/pa_b4_1/decisions")) {
        return { task_id: "pa_b4_1", current_revision: 1, items: savedList, total: savedList.length, limit: 20, offset: 0 };
      }
      if (url === "/api/personal-agent/decisions/evaluate") {
        currentEvalCount += 1;
        const body = JSON.parse(String(opts?.body || "{}"));
        for (const b of body.bindings || []) {
          expect(Object.keys(b.ref).sort()).toEqual([
            "asset_id", "chunk_id", "end", "location_id", "normalization", "quote_hash", "source_id", "start", "version_id",
          ]);
        }
        const cids = (body.constraints || []).map((c: { constraint_id: string }) => c.constraint_id);
        const aBinding = (body.bindings || []).find((b: { option_id: string; constraint_id: string }) => b.option_id === "A" && b.constraint_id === cids[0]);
        if (aBinding && !aBinding.confirmed) {
          const base = makeEvalResponse({ bDeliveryStatus: "needs_verify", aPriceMultiCandidate: true, constraintIds: cids });
          base.evaluation.cells[0].status = "needs_verify";
          base.evaluation.cells[0].status_label = "待核实";
          base.evaluation.cells[0].reason_code = "binding_unconfirmed";
          base.evaluation.cells[0].display_value = "已选材料，待确认用途";
          base.evaluation.cells[0].reason = "已选材料，待确认用途；尚未勾选确认用于本约束。";
          return base;
        }
        const hasChosenSpan = (body.bindings || []).some((b: { span?: unknown }) => !!b.span);
        if (currentEvalCount === 1 || (!hasChosenSpan && currentEvalCount === 2)) {
          return makeEvalResponse({ bDeliveryStatus: "needs_verify", aPriceMultiCandidate: true, constraintIds: cids });
        }
        const hasSupp = (body.bindings || []).some((b: { ref: { chunk_id: string }; confirmed?: boolean }) => b.ref?.chunk_id === "chk_s" && b.confirmed);
        return makeEvalResponse({ bDeliveryStatus: hasSupp ? "pass" : "needs_verify", aPriceMultiCandidate: false, constraintIds: cids });
      }
      if (url === "/api/personal-agent/decisions") {
        const body = JSON.parse(String(opts?.body || "{}"));
        for (const b of body.bindings || []) {
          expect(Object.keys(b.ref).sort()).toEqual([
            "asset_id", "chunk_id", "end", "location_id", "normalization", "quote_hash", "source_id", "start", "version_id",
          ]);
        }
        savedList = [
          {
            decision_id: "pad_1",
            task_id: "pa_b4_1",
            task_revision: 1,
            rule_version: "beta4.1.v1",
            fingerprint: body.fingerprint,
            created_at: "2026-12-16T10:20:00+08:00",
            recorded: {
              question: body.question,
              options: body.options,
              constraints: body.constraints,
              bindings: body.bindings,
              evaluation: makeEvalResponse({ bDeliveryStatus: "needs_verify" }).evaluation,
              choice: body.choice,
              rationale: body.rationale,
              next_step: body.next_step,
            },
            current_evidence_status: {
              checked_at: "2026-12-16T10:20:00+08:00",
              needs_review: false,
              stale_task_revision: false,
              scope_issue: null,
              summary: "所依赖全部依据当前版本未变",
              affected_items: [],
              items: [],
            },
          },
        ];
        return { decision_id: "pad_1", task_id: "pa_b4_1", task_revision: 1, choice: body.choice, created_at: "2026-12-16T10:20:00+08:00" };
      }
      throw new Error(`未预期请求: ${url}`);
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByText(/方案甲\.md/);

    fireEvent.click(screen.getByRole("button", { name: "比较方案" }));
    await screen.findByRole("region", { name: "硬约束对照矩阵" });

    // 显式填入采购示例并手动勾选确认约束，再计算首轮
    fireEvent.click(screen.getByRole("button", { name: "填入采购示例（待确认）" }));
    fireEvent.click(screen.getByLabelText("确认约束-c1"));
    fireEvent.click(screen.getByLabelText("确认约束-c2"));
    const calcBtn = screen.getByRole("button", { name: "计算满足情况" });
    await act(async () => {
      fireEvent.click(calcBtn);
    });

    // 验证无自动选中任何方案（DA01）
    const choiceBtns = screen.getByRole("group", { name: "我的最终选择" }).querySelectorAll("button");
    choiceBtns.forEach((b) => expect(b.getAttribute("aria-pressed")).toBe("false"));
    expect(screen.getByText(/不满足 · 25 个工作日/)).toBeTruthy();
    expect(screen.getByText(/待核实 · 自然日/)).toBeTruthy();

    // DA09：为方案甲第一条打开证据选择器，点选候选数值 "85 万元" 后需手动确认才进入满足计算
    const pickButtons = screen.getAllByRole("button", { name: "选择依据" });
    fireEvent.click(pickButtons[0]);
    const selectBox = screen.getByLabelText("为 方案甲 含税总价 选择原文依据");
    const aRef = makeRef("a", "ast_a", "ver_1", "chk_a");
    await act(async () => {
      fireEvent.change(selectBox, {
        target: {
          value: `${aRef.source_id}|${aRef.location_id}|${aRef.asset_id}|${aRef.version_id}|${aRef.chunk_id}|${aRef.start}|${aRef.end}|${aRef.normalization}|${aRef.quote_hash}`,
        },
      });
    });
    const confirmBindCheck = screen.getByLabelText("已核对对象与口径，确认用于本约束") as HTMLInputElement;
    expect(confirmBindCheck.checked).toBe(false);
    const candBtn = await screen.findByRole("button", { name: "85 万元" });
    await act(async () => {
      fireEvent.click(candBtn);
    });
    expect(confirmBindCheck.checked).toBe(false);
    await act(async () => {
      fireEvent.click(confirmBindCheck);
    });
    expect(screen.getByText(/满足 · 78 万元/)).toBeTruthy();

    // DA10：选择存在不满足项的方案甲，页面给出警告提示，填写理由后保存
    fireEvent.click(screen.getByRole("button", { name: "方案甲" }));
    expect(screen.getByText(/注意：当前所选「方案甲」仍存在不满足项/)).toBeTruthy();
    fireEvent.change(screen.getByLabelText("决策理由"), { target: { value: "报价低，协调加急排产" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "保存我的决定" }));
    });
    await screen.findByText(/当时的决定：方案甲/);

    // DA02：给方案乙第 2 条约束绑定乙方补充说明并手动勾选确认后，乙变为符合已列条件
    fireEvent.click(screen.getByRole("button", { name: "完成选择" }));
    const pickBtns2 = screen.getAllByRole("button", { name: "选择依据" });
    fireEvent.click(pickBtns2[pickBtns2.length - 1]);
    const bSelect = screen.getByLabelText(/为 方案乙 .* 选择原文依据/);
    const supRef = makeRef("s", "ast_s", "ver_1", "chk_s");
    const supKey = `${supRef.source_id}|${supRef.location_id}|${supRef.asset_id}|${supRef.version_id}|${supRef.chunk_id}|${supRef.start}|${supRef.end}|${supRef.normalization}|${supRef.quote_hash}`;
    await act(async () => {
      fireEvent.change(bSelect, { target: { value: supKey } });
    });
    await act(async () => {
      fireEvent.click(screen.getByLabelText("已核对对象与口径，确认用于本约束"));
    });
    expect(screen.getByText(/方案乙.*符合已列条件/)).toBeTruthy();
  });

  it("DA11 + DA15：依据换版后历史决定标记待复核并暂停带推荐复制，保留「仅复制个人笔记」与零证据暂缓", async () => {
    const taskDetail = makeProcurementTask("pa_b4_2", "低风险采购决策");
    let staleMode = false;

    const historyItem = (needsReview: boolean) => ({
      decision_id: "pad_2",
      task_id: "pa_b4_2",
      task_revision: 1,
      rule_version: "beta4.v1",
      fingerprint: "f".repeat(64),
      created_at: "2026-12-16T10:30:00+08:00",
      recorded: {
        question: "低风险采购决策",
        options: [
          { option_id: "A", label: "方案甲", qualitative_notes: "" },
          { option_id: "B", label: "方案乙", qualitative_notes: "" },
        ],
        constraints: makeEvalResponse({}).constraints,
        bindings: [{ option_id: "B", constraint_id: "c2", ref: makeRef("s", "ast_s", "ver_1", "chk_s"), span: null, relation_mode: "same_metric", confirmed: true }],
        evaluation: makeEvalResponse({ bDeliveryStatus: "pass" }).evaluation,
        choice: "B",
        rationale: "乙全部满足",
        next_step: "准备签约",
      },
      current_evidence_status: {
        checked_at: "2026-12-16T10:35:00+08:00",
        needs_review: needsReview,
        stale_task_revision: false,
        scope_issue: null,
        summary: needsReview ? "依据已变化或不可用（1 处），待复核" : "所依赖全部依据当前版本未变",
        affected_items: needsReview ? [{ name: "乙方补充说明.md", state: "changed", reason: "version_changed", ref: makeRef("s", "ast_s", "ver_1", "chk_s") }] : [],
        items: [],
      },
    });

    mocks.request.mockImplementation(async (url: string, opts?: RequestInit) => {
      if (url.startsWith("/api/personal-agent/tasks?")) {
        return {
          items: [
            {
              task_id: "pa_b4_2",
              source_id: "src_A",
              source_label: "采购资料库",
              revision: 1,
              goal: "低风险采购决策",
              next_step_summary: "准备签约",
              has_progress: true,
              ref_count: 3,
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
      if (url === "/api/personal-agent/tasks/pa_b4_2") return taskDetail;
      if (url.startsWith("/api/personal-agent/tasks/pa_b4_2/decisions")) {
        return { task_id: "pa_b4_2", current_revision: 1, items: [historyItem(staleMode)], total: 1, limit: 20, offset: 0 };
      }
      if (url === "/api/personal-agent/decisions/evaluate") {
        return makeEvalResponse({ taskId: "pa_b4_2", bDeliveryStatus: "pass" });
      }
      if (url === "/api/personal-agent/decisions") {
        const body = JSON.parse(String(opts?.body || "{}"));
        for (const b of body.bindings || []) {
          expect(Object.keys(b.ref).sort()).toEqual([
            "asset_id", "chunk_id", "end", "location_id", "normalization", "quote_hash", "source_id", "start", "version_id",
          ]);
        }
        return { decision_id: "pad_3", task_id: "pa_b4_2", task_revision: 1, choice: body.choice, created_at: "2026-12-16T10:36:00+08:00" };
      }
      if (url === "/api/personal-agent/review") {
        return {
          checked_at: "2026-12-16T10:40:00+08:00",
          source_label: "采购资料库",
          scope_issue: null,
          stale_revision: false,
          current_revision: 1,
          items: taskDetail.review.items,
        };
      }
      throw new Error(`未预期请求: ${url}`);
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByText(/方案甲\.md/);

    fireEvent.click(screen.getByRole("button", { name: "比较方案" }));
    const attachBtn = await screen.findByRole("button", { name: "附入交接稿" });
    fireEvent.click(attachBtn);

    // 预览包含方案取舍记录
    await act(async () => {
      fireEvent.click(screen.getAllByRole("button", { name: "预览交接稿" })[0]);
    });
    const textarea = screen.getByLabelText("交接稿正文") as HTMLTextAreaElement;
    expect(textarea.value).toContain("## 方案取舍记录（已由用户确认）");
    expect(textarea.value).toContain("最终选择 · 方案乙");

    // 模拟补充说明在库内变化：复制触发 listDecisions 重核 -> 移除旧推荐并暂停复制 -> 仅复制个人笔记仍可用
    staleMode = true;
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "复制 Markdown" }));
    });
    expect(screen.getByText(/引用状态在预览期间发生变化/)).toBeTruthy();
    expect((screen.getByLabelText("交接稿正文") as HTMLTextAreaElement).value).not.toContain("## 方案取舍记录（已由用户确认）");

    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "仅复制个人笔记" }));
    });
    expect(writeText).toHaveBeenCalledTimes(1);
    expect(writeText.mock.calls[0][0]).toContain("本次仅复制个人笔记与核对清单");

    // DA15：填入未确认约束或填写条件后在零绑定状态下选择暂缓决定并保存
    fireEvent.click(screen.getByRole("button", { name: "填入采购示例（待确认）" }));
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "计算满足情况" }));
    });
    fireEvent.click(screen.getByRole("button", { name: "暂缓决定" }));
    fireEvent.change(screen.getByLabelText("决策理由"), { target: { value: "等待补充资料" } });
    await act(async () => {
      fireEvent.click(screen.getByRole("button", { name: "保存我的决定" }));
    });
    expect(screen.getByText(/已记录用户选择「暂缓决定」/)).toBeTruthy();
  });

  it("DA12：切换任务时丢弃晚到的旧任务评估响应，不覆盖新任务界面", async () => {
    const taskA = makeProcurementTask("pa_a", "任务 A 决策");
    const taskB = makeProcurementTask("pa_b", "任务 B 决策");
    let resolveDelayedEval!: (val: unknown) => void;
    const delayedEval = new Promise((res) => {
      resolveDelayedEval = res;
    });

    mocks.request.mockImplementation(async (url: string) => {
      if (url.startsWith("/api/personal-agent/tasks?")) {
        return {
          items: [
            { task_id: "pa_a", source_id: "src_A", source_label: "采购资料库", revision: 1, goal: "任务 A 决策", next_step_summary: "", has_progress: false, ref_count: 3, created_at: "2026-12-16T09:00:00Z", updated_at: "2026-12-16T09:00:00Z", saved_at: "2026-12-16T09:00:00Z" },
            { task_id: "pa_b", source_id: "src_A", source_label: "采购资料库", revision: 1, goal: "任务 B 决策", next_step_summary: "", has_progress: false, ref_count: 3, created_at: "2026-12-16T09:00:00Z", updated_at: "2026-12-16T09:00:00Z", saved_at: "2026-12-16T09:00:00Z" },
          ],
          total: 2,
          limit: 20,
          offset: 0,
        };
      }
      if (url === "/api/personal-agent/tasks/pa_a") return taskA;
      if (url === "/api/personal-agent/tasks/pa_b") return taskB;
      if (url.includes("/decisions?")) return { task_id: "pa_x", current_revision: 1, items: [], total: 0, limit: 20, offset: 0 };
      if (url === "/api/personal-agent/decisions/evaluate") return delayedEval;
      throw new Error(`未预期请求: ${url}`);
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByText(/方案甲\.md/);
    fireEvent.click(screen.getByRole("button", { name: "比较方案" }));
    fireEvent.click(screen.getByRole("button", { name: "计算满足情况" }));

    // 打开任务列表切换到任务 B，之后旧任务 A 的评估才迟到返回
    fireEvent.click(screen.getByRole("button", { name: /我的任务/ }));
    fireEvent.click(await screen.findByRole("button", { name: /任务 B 决策/ }));
    await screen.findByDisplayValue("任务 B 决策");

    await act(async () => {
      resolveDelayedEval(makeEvalResponse({ taskId: "pa_a", bDeliveryStatus: "pass" }));
      await Promise.resolve();
    });

    // 任务 B 上不得出现任务 A 的迟到汇总结果
    expect(screen.queryByText(/系统按规则计算汇总/)).toBeNull();
  });

  it("Beta 4.1：无预填80万；预算不自动勾关系；换数/改阈值撤销确认；改理由不撤销；旧草稿与历史无正文", async () => {
    const task1 = makeProcurementTask("pa_41_1", "采购预算核对", [
      { id: "a", name: "方案甲.md", snippet: "每套设备含税总价 78 万元，签约后 18 个工作日内到货。" },
      { id: "b", name: "方案乙.md", snippet: "每套设备含税总价 79 万元，签约后 19 个工作日内到货。" },
    ]);
    const task2 = makeProcurementTask("pa_41_2", "另一台设备对比");

    // 预写入一条缺少 draft_version 的旧版草稿，验证加载后强制撤销确认
    localStorage.setItem(
      "sourceloom.personal-agent.decision.task.pa_41_2",
      JSON.stringify({
        task_id: "pa_41_2",
        base_revision: 1,
        question: "另一台设备对比",
        options: [
          { option_id: "A", label: "方案甲", qualitative_notes: "" },
          { option_id: "B", label: "方案乙", qualitative_notes: "" },
        ],
        constraints: [
          {
            constraint_id: "c1",
            name: "采购预算",
            kind: "amount",
            operator: "<=",
            value: "80",
            range_high: null,
            unit: "万元",
            tax_basis: "included",
            start_event: null,
            scope_note: null,
            source_mode: "user_defined",
            source_ref: null,
            source_span: null,
            confirmed: true,
          },
        ],
        bindings: [],
        choice: null,
        rationale: "",
        next_step: "",
      }),
    );

    const noSnippetHistory = {
      decision_id: "pad_hist_41",
      task_id: "pa_41_1",
      task_revision: 1,
      rule_version: "beta4.1.v1",
      fingerprint: "c".repeat(64),
      created_at: "2026-12-16T11:00:00+08:00",
      recorded: {
        question: "采购预算核对",
        options: [
          { option_id: "A", label: "方案甲", qualitative_notes: "" },
          { option_id: "B", label: "方案乙", qualitative_notes: "" },
        ],
        constraints: [makeEvalResponse({}).constraints[0]],
        bindings: [],
        evaluation: {
          ...makeEvalResponse({ bDeliveryStatus: "pass" }).evaluation,
          cells: [
            {
              ...makeEvalResponse({}).evaluation.cells[0],
              citation: {
                ref: makeRef("a", "ast_a", "ver_1", "chk_a"),
                name: "方案甲.md",
                version_id: "ver_1",
                page: 1,
                sheet: null,
                relation_mode: "same_metric",
                confirmed: true,
              },
            },
          ],
        },
        choice: "A",
        rationale: "历史选择甲",
        next_step: "",
      },
      current_evidence_status: {
        checked_at: "2026-12-16T11:05:00+08:00",
        needs_review: true,
        stale_task_revision: false,
        scope_issue: null,
        summary: "依据已变化或不可用（1 处），待复核",
        affected_items: [{ name: "方案甲.md", state: "unavailable", reason: "unselected", ref: makeRef("a", "ast_a", "ver_1", "chk_a") }],
        items: [],
      },
    };

    const evalBodies: Array<{ constraints: Array<{ confirmed?: boolean }>; bindings: Array<{ confirmed?: boolean; relation_mode?: string }> }> = [];

    mocks.request.mockImplementation(async (url: string, opts?: RequestInit) => {
      if (url.startsWith("/api/personal-agent/tasks?")) {
        return {
          items: [
            { task_id: "pa_41_1", source_id: "src_A", source_label: "采购资料库", revision: 1, goal: "采购预算核对", next_step_summary: "", has_progress: false, ref_count: 2, created_at: "2026-12-16T09:00:00Z", updated_at: "2026-12-16T09:00:00Z", saved_at: "2026-12-16T09:00:00Z" },
            { task_id: "pa_41_2", source_id: "src_A", source_label: "采购资料库", revision: 1, goal: "另一台设备对比", next_step_summary: "", has_progress: false, ref_count: 3, created_at: "2026-12-16T09:00:00Z", updated_at: "2026-12-16T09:00:00Z", saved_at: "2026-12-16T09:00:00Z" },
          ],
          total: 2,
          limit: 20,
          offset: 0,
        };
      }
      if (url === "/api/personal-agent/tasks/pa_41_1") return task1;
      if (url === "/api/personal-agent/tasks/pa_41_2") return task2;
      if (url.startsWith("/api/personal-agent/tasks/pa_41_1/decisions")) {
        return { task_id: "pa_41_1", current_revision: 1, items: [noSnippetHistory], total: 1, limit: 20, offset: 0 };
      }
      if (url.startsWith("/api/personal-agent/tasks/pa_41_2/decisions")) {
        return { task_id: "pa_41_2", current_revision: 1, items: [], total: 0, limit: 20, offset: 0 };
      }
      if (url === "/api/personal-agent/decisions/evaluate") {
        const b = JSON.parse(String(opts?.body || "{}"));
        evalBodies.push(b);
        return makeEvalResponse({ taskId: b.task_id, bDeliveryStatus: "pass", constraintIds: b.constraints.map((c: { constraint_id: string }) => c.constraint_id) });
      }
      throw new Error(`未预期请求: ${url}`);
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "手动工作区" }));
    fireEvent.click(await screen.findByRole("button", { name: "继续" }));
    await screen.findByText(/方案甲\.md/);

    fireEvent.click(screen.getByRole("button", { name: "比较方案" }));
    await screen.findByRole("region", { name: "硬约束对照矩阵" });

    // 1. 初始不得预填 80 万元或自动勾选确认
    const nameInput = screen.getByLabelText("约束名称-c1") as HTMLInputElement;
    const valInput = screen.getByLabelText("约束阈值-c1") as HTMLInputElement;
    const confConstraint = screen.getByLabelText("确认约束-c1") as HTMLInputElement;
    expect(nameInput.value).toBe("");
    expect(valInput.value).toBe("");
    expect(confConstraint.checked).toBe(false);

    // 历史卡片分栏显示当时的决定与出处标识，且不含任何旧摘录文本
    expect(screen.getByText(/当时的决定：方案甲（第 1 版 .* 规则 beta4\.1\.v1）/)).toBeTruthy();
    expect(screen.getByText(/方案甲\.md · 版本 ver_1/)).toBeTruthy();
    expect(screen.getByText(/不回显旧摘录正文/)).toBeTruthy();

    // 2. 输入“采购预算” <= 80 后选材料，验证不自动勾选 quote_against_budget 且不自动确认
    fireEvent.change(nameInput, { target: { value: "采购预算" } });
    fireEvent.change(valInput, { target: { value: "80" } });
    fireEvent.click(confConstraint);
    expect(confConstraint.checked).toBe(true);

    const pickButtons = screen.getAllByRole("button", { name: "选择依据" });
    fireEvent.click(pickButtons[0]);
    const aRef = makeRef("a", "ast_a", "ver_1", "chk_a");
    const aKey = `${aRef.source_id}|${aRef.location_id}|${aRef.asset_id}|${aRef.version_id}|${aRef.chunk_id}|${aRef.start}|${aRef.end}|${aRef.normalization}|${aRef.quote_hash}`;
    await act(async () => {
      fireEvent.change(screen.getByLabelText("为 方案甲 采购预算 选择原文依据"), { target: { value: aKey } });
    });
    const relCheck = screen.getByLabelText(/确认以「方案报价对照预算上限」关系核验/) as HTMLInputElement;
    const bindCheck = screen.getByLabelText("已核对对象与口径，确认用于本约束") as HTMLInputElement;
    expect(relCheck.checked).toBe(false);
    expect(bindCheck.checked).toBe(false);
    expect(screen.getAllByText(/已选材料，待确认用途/).length).toBeGreaterThanOrEqual(1);

    // 3. 勾选确认 -> 改变理由不得撤销确认 -> 改动约束阈值必须撤销确认
    await act(async () => {
      fireEvent.click(bindCheck);
    });
    expect(bindCheck.checked).toBe(true);
    fireEvent.change(screen.getByLabelText("决策理由"), { target: { value: "补充人工理由" } });
    expect((screen.getByLabelText("已核对对象与口径，确认用于本约束") as HTMLInputElement).checked).toBe(true);
    expect((screen.getByLabelText("确认约束-c1") as HTMLInputElement).checked).toBe(true);

    fireEvent.change(valInput, { target: { value: "75" } });
    expect((screen.getByLabelText("已核对对象与口径，确认用于本约束") as HTMLInputElement).checked).toBe(false);
    expect((screen.getByLabelText("确认约束-c1") as HTMLInputElement).checked).toBe(false);

    // 4. 切换到 task2（含旧版草稿），验证旧版草稿自动取消确认并提示重新确认，且不跨任务复用确认
    fireEvent.click(screen.getByRole("button", { name: /我的任务/ }));
    fireEvent.click(await screen.findByRole("button", { name: /另一台设备对比/ }));
    await screen.findByDisplayValue("另一台设备对比");
    expect(screen.getByText(/检测到旧版草稿缺少确认记录，已取消自动勾选/)).toBeTruthy();
    expect((screen.getByLabelText("确认约束-c1") as HTMLInputElement).checked).toBe(false);
  });
});
