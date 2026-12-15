import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import SmartSearchView from "./SmartSearchView";

const api = vi.hoisted(() => ({
  answerSettings: vi.fn(), smartSessions: vi.fn(), libraries: vi.fn(), smartSearch: vi.fn(),
  resumeSearch: vi.fn(), deleteSearch: vi.fn(),
}));
vi.mock("../api", () => ({ api }));

const conditions = [{ kind: "term", label: "交付" }, { kind: "term", label: "预算" }];
const first = {
  session_id: "ss1", revision: 1, updated_at: "2026-12-14", checked: 4, source_id: "docs",
  turns: [{ text: "交付和预算", conditions }],
  items: [{ name: "验收.md", ext: "md", path: "D:/验收.md", level: "full", location_id: "loc",
    missing: [], evidence: ["交付", "预算"].map((match, index) => ({
      index, snippet: "交付和预算", match, chunk_id: "same", page: 3,
    })) }],
};
beforeEach(() => {
  api.answerSettings.mockResolvedValue({ provider: "extractive" });
  api.smartSessions.mockResolvedValue({ items: [] });
  api.libraries.mockResolvedValue({ items: [{ library_id: "docs", name: "技术文件" }] });
  api.smartSearch.mockReset().mockResolvedValue(first);
  api.resumeSearch.mockResolvedValue(first);
  api.deleteSearch.mockReset().mockResolvedValue({ deleted: true });
});

describe("智能检索", () => {
  it("普通检索带入范围和文字，同段高亮合并，追加筛选不串会话", async () => {
    render(<SmartSearchView ready active seed={{ sourceId: "docs", text: "交付和预算" }} />);
    await screen.findByRole("option", { name: "技术文件" });
    fireEvent.click(screen.getByText("开始检索"));
    expect(await screen.findByText("完全匹配 · 1")).toBeTruthy();
    expect(api.smartSearch).toHaveBeenCalledWith(expect.objectContaining({ text: "交付和预算", source_id: "docs" }), expect.any(AbortSignal));
    expect(screen.getAllByText("第 3 页")).toHaveLength(1);
    expect(document.querySelectorAll(".smart-passage mark")).toHaveLength(2);
    fireEvent.change(screen.getByLabelText("智能检索条件"), { target: { value: "排除草稿" } });
    fireEvent.click(screen.getByText("继续筛选"));
    await waitFor(() => expect(api.smartSearch).toHaveBeenLastCalledWith({
      text: "排除草稿", session_id: "ss1", revision: 1, source_id: "docs",
    }, expect.any(AbortSignal)));
    fireEvent.change(screen.getByLabelText("智能检索范围"), { target: { value: "" } });
    expect(screen.queryByText("验收.md")).toBeNull();
    expect(screen.getByText("开始检索")).toBeTruthy();
  });

  it("配置入口及模型失败后的本地结果仍可用", async () => {
    const open = vi.fn();
    api.smartSearch.mockResolvedValueOnce({ ...first,
      turns: [{ ...first.turns[0], interpretation: "模型调用失败，已用本地解析" }] });
    render(<SmartSearchView ready active seed={{ sourceId: "docs", text: "交付和预算" }} onSettings={open} />);
    fireEvent.click(await screen.findByText("配置大模型"));
    expect(open).toHaveBeenCalledOnce();
    expect(api.smartSearch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("开始检索"));
    expect(await screen.findByText(/模型调用失败/)).toBeTruthy();
    expect(screen.getByText("验收.md")).toBeTruthy();
  });

  it("标记模型线索与偏好，保留唯一必选项", async () => {
    api.answerSettings.mockResolvedValue({ provider: "openai", base_url: "https://model.invalid",
      model: "demo", has_key: true, allow_cloud: true });
    api.smartSearch.mockResolvedValueOnce({ ...first,
      turns: [{ ...first.turns[0], interpretation: "模型解析",
        conditions: [conditions[0], { kind: "prefer", label: "优先 · 预算" }] }],
      items: [{ ...first.items[0], level: "related", missing: [0],
        evidence: [{ ...first.items[0].evidence[0], hint: true }] }] });
    render(<SmartSearchView ready active seed={{ sourceId: "docs", text: "交付，最好有预算" }} />);
    await screen.findByText("demo · 本机核对原文");
    fireEvent.click(screen.getByText("开始检索"));
    expect(await screen.findByText(/模型扩展词/)).toBeTruthy();
    expect(screen.queryByLabelText("移除条件 交付")).toBeNull();
    expect(screen.getByLabelText("移除条件 优先 · 预算")).toBeTruthy();
  });

  it("打开历史、移除条件和确认删除", async () => {
    api.smartSessions.mockResolvedValue({ items: [{ ...first, title: "历史标题" }] });
    render(<SmartSearchView ready active />);
    fireEvent.click(await screen.findByText("历史标题"));
    fireEvent.click(await screen.findByLabelText("移除条件 交付"));
    await waitFor(() => expect(api.smartSearch).toHaveBeenCalledWith({
      remove: 0, session_id: "ss1", revision: 1, source_id: "docs",
    }, expect.any(AbortSignal)));
    fireEvent.click(screen.getByLabelText("删除检索 交付和预算"));
    expect(api.deleteSearch).not.toHaveBeenCalled();
    fireEvent.click(screen.getByText("确认删除"));
    await screen.findByText("想找什么样的文件？");
    expect(api.deleteSearch).toHaveBeenCalledOnce();
  });

  it("语言排除与语言偏好可移除，校验回退不伪装成模型解析", async () => {
    api.answerSettings.mockResolvedValue({
      provider: "openai", base_url: "https://model.invalid",
      model: "demo", has_key: true, allow_cloud: true,
    });
    api.smartSearch.mockResolvedValueOnce({
      ...first,
      turns: [{
        text: "交付，排除英文，最好中文",
        interpretation: "模型返回的条件未通过校验，已用本地解析",
        conditions: [
          conditions[0],
          { kind: "exclude_language", label: "排除语言 · 英文" },
          { kind: "prefer", mode: "language", label: "优先语言 · 中文" },
        ],
      }],
    });
    render(<SmartSearchView ready active seed={{ sourceId: "docs", text: "交付，排除英文，最好中文" }} />);
    await screen.findByText("demo · 本机核对原文");
    fireEvent.click(screen.getByText("开始检索"));
    expect(await screen.findByText(/模型返回的条件未通过校验，已用本地解析/)).toBeTruthy();
    expect(screen.queryByText(/^模型解析$/)).toBeNull();
    expect(screen.queryByLabelText("移除条件 交付")).toBeNull();
    expect(screen.getByLabelText("移除条件 排除语言 · 英文")).toBeTruthy();
    expect(screen.getByLabelText("移除条件 优先语言 · 中文")).toBeTruthy();
  });

  it("状态冲突草稿仅显示在部分匹配并标明冲突原因", async () => {
    api.smartSearch.mockResolvedValueOnce({
      ...first,
      turns: [{
        text: "找正式采购合同",
        interpretation: "本地解析",
        conditions: [{ kind: "term", label: "正式采购合同" }],
      }],
      items: [{
        name: "contract_draft.md", ext: "md", path: "D:/contract_draft.md",
        level: "partial", location_id: "loc-d", missing: [0],
        evidence: [{
          index: 0, chunk_id: "c1", page: null, sheet: null, offset: 0,
          snippet: "# 正式采购合同（草稿）", match: "草稿",
          conflict: true, conflict_reason: "标题标明为“草稿”，非正式版本",
        }],
      }],
    });
    render(<SmartSearchView ready active seed={{ sourceId: "docs", text: "找正式采购合同" }} />);
    await screen.findByRole("option", { name: "技术文件" });
    fireEvent.click(screen.getByText("开始检索"));
    expect(await screen.findByText("部分匹配 · 1")).toBeTruthy();
    expect(screen.queryByText(/完全匹配/)).toBeNull();
    expect(screen.getByText("未确认 · 正式采购合同")).toBeTruthy();
    expect(screen.getByText(/标题标明为“草稿”，非正式版本/)).toBeTruthy();
  });

  it("显示阶段等待提示，取消请求不覆盖当前视图", async () => {
    api.answerSettings.mockResolvedValue({
      provider: "openai", base_url: "https://model.invalid",
      model: "demo", has_key: true, allow_cloud: true,
    });
    let capturedSignal: AbortSignal | undefined;
    let rejectReq: ((err: unknown) => void) | undefined;
    api.smartSearch.mockImplementationOnce((_input: unknown, sig?: AbortSignal) => new Promise((_res, rej) => {
      capturedSignal = sig;
      rejectReq = rej;
    }));
    render(<SmartSearchView ready active seed={{ sourceId: "docs", text: "延迟退休对劳动参与率影响的断点回归" }} />);
    await screen.findByText("demo · 本机核对原文");
    fireEvent.click(screen.getByText("开始检索"));
    expect(await screen.findByText("正在解析条件并核对原文…")).toBeTruthy();
    await waitFor(() => expect(screen.getByText("正在调用外部模型理解条件，完成后将在本机核对原文…")).toBeTruthy(), { timeout: 1000 });
    fireEvent.click(screen.getByText("取消"));
    expect(capturedSignal?.aborted).toBe(true);
    rejectReq?.(new DOMException("Aborted", "AbortError"));
    expect(screen.queryByRole("alert")).toBeNull();
    expect(screen.getByText("开始检索")).toBeTruthy();
  });

  it("突出展示回退提醒，支持排除使用标签移除", async () => {
    api.smartSearch.mockResolvedValueOnce({
      ...first,
      turns: [{
        text: "绿色信贷减排效应，不要倾向得分匹配",
        interpretation: "模型调用失败，已用本地解析",
        conditions: [
          { kind: "term", label: "绿色信贷" },
          { kind: "avoid_method", label: "排除使用 · 倾向得分匹配" },
        ],
      }],
    });
    render(<SmartSearchView ready active seed={{ sourceId: "docs", text: "绿色信贷减排效应，不要倾向得分匹配" }} />);
    await screen.findByRole("option", { name: "技术文件" });
    fireEvent.click(screen.getByText("开始检索"));
    const fbNote = await screen.findByText(/模型调用失败，已用本地解析/);
    expect(fbNote.closest("p")?.className).toBe("smart-fallback-note");
    fireEvent.click(screen.getByLabelText("移除条件 排除使用 · 倾向得分匹配"));
    await waitFor(() => expect(api.smartSearch).toHaveBeenLastCalledWith(
      { remove: 1, session_id: "ss1", revision: 1, source_id: "docs" },
      expect.any(AbortSignal),
    ));
  });
});
