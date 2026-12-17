import { fireEvent, render, screen, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiError } from "../api";
import type { MemoryDetail, MemorySummary } from "./types";
import Workspace from "./Workspace";

const mocks = vi.hoisted(() => ({
  libraries: vi.fn(),
  request: vi.fn(),
  requestSseStream: vi.fn(),
}));

vi.mock("../api", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../api")>();
  return {
    ...actual,
    request: mocks.request,
    requestSseStream: mocks.requestSseStream,
    api: { ...actual.api, libraries: mocks.libraries },
  };
});

function makeMem(id: string, overrides: Partial<MemoryDetail> = {}): MemoryDetail {
  return {
    memory_id: id,
    category: "preference",
    category_label: "个人偏好",
    title: "科研汇报顺序",
    content: "科研汇报先列待核实项",
    why_remembered: "用户明确指定的汇报习惯",
    scope_type: "topic",
    scope_task_id: null,
    scope_topic: "科研汇报 星桥",
    scope_label: "限定主题：科研汇报 星桥",
    use_cases: ["科研汇报"],
    status: "active",
    status_label: "有效",
    locked: false,
    user_edited: false,
    auto_override_paused: false,
    user_confirmed: true,
    current_revision: 1,
    created_by: "user",
    updated_by: "user",
    source_summary: "用户显式输入",
    last_verified_at: "2026-12-17T10:00:00+08:00",
    verify_state: "current",
    verify_reason: null,
    deleted_at: null,
    created_at: "2026-12-17T10:00:00+08:00",
    updated_at: "2026-12-17T10:00:00+08:00",
    has_local_only: false,
    sources: [
      {
        memory_source_id: `src_${id}`,
        revision: 1,
        source_kind: "user_input",
        conversation_id: null,
        message_id: null,
        task_id: null,
        task_revision: null,
        decision_id: null,
        ref: null,
        doc_name: null,
        excerpt: "科研汇报先列待核实项",
        local_only: false,
        state: "current",
        reason: null,
        created_at: "2026-12-17T10:00:00+08:00",
      },
    ],
    versions: [
      {
        version_id: `ver_${id}_1`,
        revision: 1,
        title: "科研汇报顺序",
        content: "科研汇报先列待核实项",
        scope_type: "topic",
        scope_task_id: null,
        scope_topic: "科研汇报 星桥",
        why_remembered: "用户明确指定的汇报习惯",
        change_reason: "初始记录",
        actor: "user",
        created_at: "2026-12-17T10:00:00+08:00",
      },
    ],
    diff: null,
    events: [],
    relations: [],
    ...overrides,
  };
}

beforeEach(() => {
  localStorage.clear();
  mocks.libraries.mockReset().mockResolvedValue({
    items: [{ library_id: "src_a", name: "甲库" }],
  });
  mocks.request.mockReset();
  mocks.requestSseStream.mockReset();
});

describe("Personal Agent Beta 5.2 MemoryPanel", () => {
  it("active=false 时零请求；新建记忆、查看解释、409 冲突保留草稿、差异恢复、锁定与彻底删除全链路", async () => {
    const inactive = render(<Workspace active={false} ready />);
    expect(mocks.request).not.toHaveBeenCalled();
    inactive.unmount();

    const storeMap = new Map<string, MemoryDetail>();
    let patchCount = 0;

    mocks.request.mockImplementation(async (path: string, init?: RequestInit) => {
      const method = init?.method || "GET";
      if (path.startsWith("/api/personal-agent/tasks") || path.startsWith("/api/personal-agent/conversations")) {
        return { items: [], total: 0, limit: 20, offset: 0 };
      }
      if (path.startsWith("/api/personal-agent/memories?") && method === "GET") {
        const url = new URL("http://localhost" + path);
        const statusParam = url.searchParams.get("status");
        const includeDel = url.searchParams.get("include_deleted") === "true";
        const arr = Array.from(storeMap.values()).filter((m) => {
          if (statusParam) return m.status === statusParam;
          return includeDel || m.status !== "deleted";
        });
        return { items: arr as MemorySummary[], total: arr.length, limit: 50, offset: 0 };
      }
      if (path === "/api/personal-agent/memories" && method === "POST") {
        const body = JSON.parse(String(init?.body)) as { title: string; content: string; why_remembered?: string };
        const created = makeMem("mem_1", {
          title: body.title,
          content: body.content,
          why_remembered: body.why_remembered || "手动保存",
        });
        storeMap.set("mem_1", created);
        return created;
      }
      if (path === "/api/personal-agent/memories/mem_1" && method === "GET") {
        return storeMap.get("mem_1")!;
      }
      if (path === "/api/personal-agent/memories/mem_1" && method === "PATCH") {
        patchCount += 1;
        const body = JSON.parse(String(init?.body)) as { base_revision: number; content: string };
        const cur = storeMap.get("mem_1")!;
        if (patchCount === 1) {
          const remoteLatest = makeMem("mem_1", {
            content: "远端窗口新版本内容",
            current_revision: 2,
          });
          storeMap.set("mem_1", remoteLatest);
          throw new ApiError(409, "conflict", { code: "revision_conflict", latest: remoteLatest });
        }
        const nextRev = cur.current_revision + 1;
        const updated = makeMem("mem_1", {
          ...cur,
          content: body.content,
          current_revision: nextRev,
          auto_override_paused: true,
          user_edited: true,
          versions: [
            {
              version_id: `ver_${nextRev}`,
              revision: nextRev,
              title: cur.title,
              content: body.content,
              scope_type: cur.scope_type,
              scope_task_id: null,
              scope_topic: cur.scope_topic,
              why_remembered: cur.why_remembered,
              change_reason: "手动修改",
              actor: "user",
              created_at: "2026-12-17T10:05:00+08:00",
            },
            ...cur.versions,
          ],
          diff: {
            from_revision: cur.current_revision,
            to_revision: nextRev,
            before: cur.content,
            after: body.content,
            title_changed: false,
          },
        });
        storeMap.set("mem_1", updated);
        return updated;
      }
      if (path === "/api/personal-agent/memories/mem_1/lock" && method === "POST") {
        const body = JSON.parse(String(init?.body)) as { locked: boolean };
        const updated = { ...storeMap.get("mem_1")!, locked: body.locked };
        storeMap.set("mem_1", updated);
        return updated;
      }
      if (path === "/api/personal-agent/memories/mem_1/restore" && method === "POST") {
        const body = JSON.parse(String(init?.body)) as { target_revision?: number };
        const cur = storeMap.get("mem_1")!;
        if (body.target_revision) {
          const targetV = cur.versions.find((v) => v.revision === body.target_revision)!;
          const nextRev = cur.current_revision + 1;
          const restored = { ...cur, content: targetV.content, current_revision: nextRev };
          storeMap.set("mem_1", restored);
          return restored;
        }
        const restored = { ...cur, status: "active" as const, status_label: "有效" };
        storeMap.set("mem_1", restored);
        return restored;
      }
      if (path === "/api/personal-agent/memories/mem_1" && method === "DELETE") {
        const cur = storeMap.get("mem_1")!;
        const deleted = { ...cur, status: "deleted" as const, status_label: "回收站" };
        storeMap.set("mem_1", deleted);
        return deleted;
      }
      if (path === "/api/personal-agent/memories/mem_1/purge" && method === "POST") {
        storeMap.delete("mem_1");
        return { memory_id: "mem_1", purged: true };
      }
      return {};
    });

    render(<Workspace active ready />);
    fireEvent.click(screen.getByRole("button", { name: "我的记忆" }));

    // 1. 新建记忆并检查详情解释四字段
    fireEvent.click(await screen.findByRole("button", { name: "+ 新建记忆" }));
    fireEvent.change(screen.getByLabelText("新记忆标题"), { target: { value: "科研汇报顺序" } });
    fireEvent.change(screen.getByLabelText("新记忆正文"), { target: { value: "科研汇报先列待核实项" } });
    fireEvent.change(screen.getByLabelText("新记忆原因"), { target: { value: "汇报规范要求" } });
    fireEvent.click(screen.getByRole("button", { name: "保存记忆" }));

    await screen.findByText("已创建个人记忆。");
    expect(screen.getByText("记住了什么")).toBeTruthy();
    expect(screen.getByText("为什么记住")).toBeTruthy();
    expect(screen.getByText("在哪些场景使用")).toBeTruthy();
    expect(screen.getByText("依据是什么与何时由谁修改")).toBeTruthy();

    // 2. 编辑遇 409 保留草稿并允许基于最新版保存，展示版本差异与恢复历史版
    fireEvent.click(screen.getByRole("button", { name: "编辑" }));
    fireEvent.change(screen.getByLabelText("编辑记忆正文"), { target: { value: "本地草稿待保存" } });
    fireEvent.click(screen.getByRole("button", { name: "保存修改" }));

    await screen.findByText(/远端已更新至第 2 版/);
    expect((screen.getByLabelText("编辑记忆正文") as HTMLTextAreaElement).value).toBe("本地草稿待保存");

    fireEvent.click(screen.getByRole("button", { name: /基于第 2 版继续覆盖保存/ }));
    fireEvent.click(screen.getByRole("button", { name: "保存修改" }));
    await screen.findByLabelText("版本差异对比");
    expect(screen.getAllByText(/本地草稿待保存/).length).toBeGreaterThanOrEqual(1);

    // 3. 锁定防覆盖 -> 恢复第 1 版 -> 移入回收站 -> 彻底删除
    fireEvent.click(screen.getByRole("button", { name: "锁定防覆盖" }));
    await screen.findByRole("button", { name: "解除锁定" });

    fireEvent.click(screen.getAllByRole("button", { name: "恢复此版本" })[0]);
    await screen.findByText(/已根据第 .* 版内容生成第 4 版/);

    fireEvent.click(screen.getByRole("button", { name: "移入回收站" }));
    await screen.findByText(/已移入回收站/);

    fireEvent.click(screen.getByLabelText("回收站"));
    fireEvent.click(await screen.findByRole("button", { name: /查看记忆 科研汇报顺序/ }));
    fireEvent.click(await screen.findByRole("button", { name: "彻底删除" }));
    fireEvent.click(screen.getByRole("button", { name: "确认彻底删除" }));

    await waitFor(() => {
      expect(screen.getByText(/已彻底清除正文、版本历史与索引/)).toBeTruthy();
    });
  });

  it("对话卡片中的 M1 记忆点击后直达我的记忆详情页，且支持删对话关联预览", async () => {
    const conv = {
      conversation_id: "conv_m",
      title: "包含记忆的对话",
      pinned: false,
      pinned_at: null,
      linked_task_id: null,
      linked_task: null,
      source_id: null,
      message_count: 2,
      created_at: "2026-12-17T10:00:00+08:00",
      updated_at: "2026-12-17T10:00:00+08:00",
      last_message_at: null,
    };
    localStorage.setItem("pa_active_conversation_v1", "conv_m");
    const mem = makeMem("mem_jump");

    mocks.request.mockImplementation(async (path: string) => {
      if (path.startsWith("/api/personal-agent/tasks")) {
        return { items: [], total: 0, limit: 20, offset: 0 };
      }
      if (path.startsWith("/api/personal-agent/conversations?")) {
        return { items: [conv], total: 1, limit: 50, offset: 0 };
      }
      if (path.includes("/messages")) {
        return {
          conversation: conv,
          items: [
            {
              message_id: "a_1",
              conversation_id: "conv_m",
              seq: 2,
              role: "assistant",
              request_id: "req_1",
              reply_to_message_id: "u_1",
              status: "completed",
              mode: "local",
              scope: { source_id: null, source_label: "全部知识库" },
              content: "已参考记忆 M1。",
              blocks: [],
              gaps: [],
              clarification: null,
              citations: [],
              invalidated_citations: [],
              memories: [
                {
                  id: "M1",
                  memory_id: "mem_jump",
                  category: "preference",
                  category_label: "个人偏好",
                  title: "科研汇报顺序",
                  content: "科研汇报先列待核实项",
                  why_remembered: "用户指定",
                  scope_type: "topic",
                  scope_label: "限定主题：科研汇报",
                  source_summary: "用户显式输入",
                  user_confirmed: true,
                  locked: false,
                  verify_state: "current",
                  source_warning: null,
                  local_only: false,
                },
              ],
              stats: { model_calls: 0, retrieval_calls: 0, elapsed_ms: 5 },
              created_at: "2026-12-17T10:01:00+08:00",
              updated_at: "2026-12-17T10:01:00+08:00",
            },
          ],
          next_cursor: null,
          has_more: false,
        };
      }
      if (path.startsWith("/api/personal-agent/memories?")) {
        return { items: [mem], total: 1, limit: 50, offset: 0 };
      }
      if (path === "/api/personal-agent/memories/mem_jump") {
        return mem;
      }
      return {};
    });

    render(<Workspace active ready />);
    const btn = await screen.findByRole("button", { name: "查看记忆 M1" });
    fireEvent.click(btn);
    await screen.findByText("记住了什么");
    expect(screen.getAllByText("科研汇报先列待核实项").length).toBeGreaterThanOrEqual(1);
  });

  it("Beta 5.3 自动维护暂停/恢复、冲突仲裁（保留原值/采用新版/分开保存）、撤销与对话内简洁提示", async () => {
    const conv = {
      conversation_id: "conv_53",
      title: "自动维护对话",
      pinned: false,
      pinned_at: null,
      linked_task_id: null,
      linked_task: null,
      source_id: null,
      message_count: 2,
      created_at: "2026-12-17T10:00:00+08:00",
      updated_at: "2026-12-17T10:00:00+08:00",
      last_message_at: null,
    };
    localStorage.setItem("pa_active_conversation_v1", "conv_53");

    let maintEnabled = true;
    const acts = [
      {
        action_id: "act_created",
        event_id: "ev_1",
        memory_id: "mem_auto_1",
        action_type: "created",
        summary: "已记住：科研汇报先列待核实项",
        before_revision: null,
        after_revision: 1,
        before_content: null,
        after_content: "科研汇报先列待核实项",
        proposed: {},
        resolved: false,
        resolution: null as string | null,
        undone: false,
        created_at: "2026-12-17T10:01:00+08:00",
        resolved_at: null,
        undone_at: null,
      },
      {
        action_id: "act_conflict",
        event_id: "ev_2",
        memory_id: "mem_locked_1",
        action_type: "conflict",
        summary: "原件《导师意见.md》新版内容与受保护记忆不一致",
        before_revision: 1,
        after_revision: null,
        before_content: "不足 30 秒排除",
        after_content: "不足 45 秒排除",
        proposed: { doc_name: "导师意见.md", after_content: "不足 45 秒排除" },
        resolved: false,
        resolution: null as string | null,
        undone: false,
        created_at: "2026-12-17T10:02:00+08:00",
        resolved_at: null,
        undone_at: null,
      },
    ];

    mocks.request.mockImplementation(async (path: string, init?: RequestInit) => {
      const method = init?.method || "GET";
      if (path.startsWith("/api/personal-agent/tasks")) {
        return { items: [], total: 0, limit: 20, offset: 0 };
      }
      if (path.startsWith("/api/personal-agent/conversations?")) {
        return { items: [conv], total: 1, limit: 50, offset: 0 };
      }
      if (path.includes("/messages")) {
        return {
          conversation: conv,
          items: [
            {
              message_id: "a_53",
              conversation_id: "conv_53",
              seq: 2,
              role: "assistant",
              request_id: "r_53",
              reply_to_message_id: null,
              status: "completed",
              mode: "local",
              scope: { source_id: null, source_label: "全部知识库" },
              content: "已核对规则。",
              blocks: [{ kind: "fact", label: "原文依据", content: "作答不足 30 秒排除。", citations: [] }],
              gaps: [],
              clarification: null,
              citations: [],
              invalidated_citations: [],
              maintenance_actions: [acts[0]],
              stats: { model_calls: 0, retrieval_calls: 0, elapsed_ms: 5 },
              created_at: "2026-12-17T10:01:00+08:00",
              updated_at: "2026-12-17T10:01:00+08:00",
            },
          ],
          next_cursor: null,
          has_more: false,
        };
      }
      if (path.startsWith("/api/personal-agent/memories?")) {
        return { items: [makeMem("mem_auto_1"), makeMem("mem_locked_1", { locked: true, content: "不足 30 秒排除" })], total: 2, limit: 50, offset: 0 };
      }
      if (path === "/api/personal-agent/maintenance/status") {
        return { enabled: maintEnabled, paused_at: null, updated_at: "2026-12-17T10:00:00+08:00", pending_events: 0, unresolved_conflicts: 1 };
      }
      if (path === "/api/personal-agent/maintenance/settings" && method === "PATCH") {
        const body = JSON.parse(String(init?.body)) as { enabled: boolean };
        maintEnabled = body.enabled;
        return { enabled: maintEnabled, paused_at: maintEnabled ? null : "2026-12-17T10:03:00+08:00", updated_at: "2026-12-17T10:03:00+08:00", pending_events: 0, unresolved_conflicts: 1 };
      }
      if (path.startsWith("/api/personal-agent/maintenance/actions?")) {
        return { items: acts };
      }
      if (path === "/api/personal-agent/maintenance/actions/act_created/undo" && method === "POST") {
        acts[0].undone = true;
        return { ...acts[0] };
      }
      if (path === "/api/personal-agent/maintenance/actions/act_conflict/resolve" && method === "POST") {
        acts[1].resolved = true;
        acts[1].resolution = "adopt_new";
        return { ...acts[1] };
      }
      return {};
    });

    render(<Workspace active ready />);
    // 对话内只显示简洁变更提示与撤销按钮
    await screen.findByText("已记住 1 条");
    expect(screen.getByRole("button", { name: "撤销自动记住" })).toBeTruthy();

    // 进入我的记忆核查自动维护控制与冲突仲裁
    fireEvent.click(screen.getByRole("button", { name: "我的记忆" }));
    await screen.findByText("自动维护运行中");

    // 暂停自动维护
    fireEvent.click(screen.getByRole("button", { name: "暂停自动维护" }));
    await screen.findByText("自动维护已暂停");
    expect(screen.getByRole("button", { name: "恢复自动维护" })).toBeTruthy();

    // 冲突展示差异与三种仲裁操作，点击“采用新版”
    expect(screen.getByRole("button", { name: "保留原值" })).toBeTruthy();
    expect(screen.getByRole("button", { name: "分开保存" })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: "采用新版" }));
    await screen.findByText("已按新版资料更新该记录。");

    // 撤销自动创建
    fireEvent.click(screen.getByRole("button", { name: "撤销" }));
    await screen.findByText(/已撤销该条自动维护操作/);
  });
});
