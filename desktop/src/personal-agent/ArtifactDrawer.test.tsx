import { fireEvent, render, screen } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import ArtifactDrawer from "./ArtifactDrawer";

const mocks = vi.hoisted(() => ({ request: vi.fn() }));

vi.mock("../api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api")>();
  return { ...actual, request: mocks.request };
});

beforeEach(() => {
  mocks.request.mockReset();
});

describe("ArtifactDrawer 成品导出", () => {
  it("切换格式并生成 Markdown 预览，Excel 格式显示工作簿说明", async () => {
    mocks.request.mockImplementation(async (path: string, init?: RequestInit) => {
      const body = init?.body ? JSON.parse(String(init.body)) as { format: string } : { format: "" };
      if (path.includes("/export-artifact") && body.format === "comparison_xlsx") {
        return {
          format: "comparison_xlsx", filename: "shiyuan_demo.xlsx",
          media_type: "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
          encoding: "base64", content_base64: "UEsDBA==", generated_at: "2026-12-23T10:00:00+08:00",
          conversation_id: "c1", message_id: "m1",
          summary: { citations: 2, gaps: 1, verification: {} },
        };
      }
      return {
        format: "comparison_md", filename: "shiyuan_demo.md",
        media_type: "text/markdown; charset=utf-8", encoding: "utf-8",
        content_text: "# 结构化对比矩阵\n| E1 | 正式通知.md |", generated_at: "2026-12-23T10:00:00+08:00",
        conversation_id: "c1", message_id: "m1",
        summary: { citations: 2, gaps: 1, verification: {} },
      };
    });

    render(<ArtifactDrawer conversationId="c1" messageId="m1" onClose={() => undefined} />);
    fireEvent.click(screen.getByRole("button", { name: "生成预览" }));
    expect(await screen.findByText(/结构化对比矩阵/)).toBeTruthy();
    expect(mocks.request).toHaveBeenCalledWith(
      "/api/personal-agent/conversations/c1/messages/m1/export-artifact",
      expect.objectContaining({ method: "POST" }),
    );

    fireEvent.click(screen.getByRole("tab", { name: "对比矩阵 Excel" }));
    fireEvent.click(screen.getByRole("button", { name: "生成预览" }));
    expect(await screen.findByText(/已生成 Excel 工作簿/)).toBeTruthy();
    expect(screen.getByText("shiyuan_demo.xlsx")).toBeTruthy();
  });
});
