import { fireEvent, render, screen } from "@testing-library/react";
import { describe, expect, it, vi } from "vitest";
import ApprovalCard from "./ApprovalCard";

describe("ApprovalCard HITL 审批门禁", () => {
  it("展示工具与参数摘要，未批准前不触发执行回调，批准后只调用一次", () => {
    const onApprove = vi.fn();
    const onReject = vi.fn();
    render(
      <ApprovalCard
        approval={{
          approval_id: "ap_1",
          tool: "write_calendar",
          server: "mock-calendar",
          read_only: false,
          allow_cloud: false,
          requires_approval: true,
          timeout_s: 15,
          risk: "side_effect",
          args_summary: { title: "项目评审", date: "2026-12-24" },
          message: "即将写入外部日历，请确认是否批准。",
        }}
        onApprove={onApprove}
        onReject={onReject}
      />,
    );
    expect(screen.getByText("有副作用")).toBeTruthy();
    expect(screen.getByText("write_calendar")).toBeTruthy();
    expect(screen.getByText("项目评审")).toBeTruthy();
    expect(onApprove).not.toHaveBeenCalled();
    expect(onReject).not.toHaveBeenCalled();

    const approveBtn = screen.getByRole("button", { name: "批准执行" });
    fireEvent.click(approveBtn);
    expect(onApprove).toHaveBeenCalledTimes(1);
    expect(onApprove).toHaveBeenCalledWith("ap_1");
    fireEvent.click(approveBtn);
    expect(onApprove).toHaveBeenCalledTimes(1);
    expect(screen.getByText("已批准")).toBeTruthy();
  });

  it("拒绝后调用 onReject 且不再允许批准", () => {
    const onApprove = vi.fn();
    const onReject = vi.fn();
    render(
      <ApprovalCard
        approval={{ approval_id: "ap_2", tool: "send_email", args_summary: {} }}
        onApprove={onApprove}
        onReject={onReject}
      />,
    );
    fireEvent.click(screen.getByRole("button", { name: "拒绝" }));
    expect(onReject).toHaveBeenCalledTimes(1);
    expect(onReject).toHaveBeenCalledWith("ap_2");
    expect(onApprove).not.toHaveBeenCalled();
    expect((screen.getByRole("button", { name: "批准执行" }) as HTMLButtonElement).disabled).toBe(true);
  });
});
