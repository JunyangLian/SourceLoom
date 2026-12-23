import { render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import DocumentPreviewModal, { DocumentPreviewContent, type PreviewTarget } from "./DocumentPreviewModal";

const mocks = vi.hoisted(() => ({
  documentText: vi.fn(),
  documentSourceBlob: vi.fn(),
}));

vi.mock("../api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api")>();
  return {
    ...actual,
    api: {
      ...actual.api,
      documentText: mocks.documentText,
      documentSourceBlob: mocks.documentSourceBlob,
    },
  };
});

vi.mock("../activity", () => ({ rememberLocation: vi.fn() }));
vi.mock("../tauri", () => ({ openFile: vi.fn() }));

function target(overrides: Partial<PreviewTarget> = {}): PreviewTarget {
  return {
    locationId: "loc_1",
    name: "远帆采购第一批讨论稿.md",
    ext: "md",
    path: "C:\\Users\\demo\\secret\\docs\\远帆采购第一批讨论稿.md",
    focus: {
      page: null,
      sheet: null,
      snippet: "第一段 第二段 内容。",
      match: "",
      quote: "第一段 第二段 内容。",
    },
    ...overrides,
  };
}

beforeEach(() => {
  mocks.documentText.mockReset().mockResolvedValue({ text: "第一段\n\n第二段 内容。\n尾部" });
  mocks.documentSourceBlob.mockReset().mockResolvedValue({
    text: async () => "第一段\n\n第二段 内容。\n尾部",
  });
});

describe("DocumentPreviewModal 引用高亮", () => {
  it("摘录与正文换行不一致时仍定位并高亮原文", async () => {
    const { container } = render(<DocumentPreviewContent target={target()} />);
    await waitFor(() => expect(container.querySelector("mark.pa-preview-highlight")).toBeTruthy());
    expect(container.querySelector("mark.pa-preview-highlight")?.textContent).toBe("第一段\n\n第二段 内容。");
    expect(screen.queryByText("原文已变更或移出，无法精确高亮")).toBeNull();
  });

  it("原文确实缺失时提示无法精确高亮", async () => {
    render(<DocumentPreviewContent target={target({
      focus: {
        page: null,
        sheet: null,
        snippet: "完全不存在的内容",
        match: "",
        quote: "完全不存在的内容",
      },
    })} />);
    await waitFor(() =>
      expect(screen.getByText("原文已变更或移出，无法精确高亮")).toBeTruthy(),
    );
  });

  it("弹窗头部不暴露本机绝对路径", async () => {
    render(<DocumentPreviewModal target={target()} onClose={() => undefined} />);
    await waitFor(() =>
      expect(screen.getByRole("dialog", { name: /远帆采购第一批讨论稿\.md 的预览/ })).toBeTruthy(),
    );
    expect(document.body.textContent || "").not.toContain("C:\\Users");
    expect(document.body.textContent || "").toContain("远帆采购第一批讨论稿.md");
  });
});
