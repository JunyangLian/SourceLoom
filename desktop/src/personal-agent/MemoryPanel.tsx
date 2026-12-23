import { useCallback, useEffect, useRef, useState, type FormEvent } from "react";
import type { PreviewTarget } from "../views/DocumentPreviewModal";
import { ApiError, paApi } from "./api";
import type {
  MaintenanceAction,
  MaintenanceStatus,
  MemoryCategory,
  MemoryDetail,
  MemoryMarkdownView,
  MemoryScopeType,
  MemoryStatus,
  MemorySummary,
  SavedTaskSummary,
  SkillSummary,
} from "./types";

type MemoryTab = "user" | "project_memory" | "skills" | "markdown";

const MEMORY_TABS: Array<{ key: MemoryTab; label: string }> = [
  { key: "user", label: "用户偏好" },
  { key: "project_memory", label: "项目记忆" },
  { key: "skills", label: "技能库" },
  { key: "markdown", label: "Markdown 预览" },
];

interface MemoryPanelProps {
  active: boolean;
  ready: boolean;
  hidden: boolean;
  recentTasks: SavedTaskSummary[];
  focusMemoryId: string | null;
  onClearFocus: () => void;
  onOpenPreview?: (target: PreviewTarget) => void;
  onMemoryMutated?: (info: { memoryId: string; kind: "purged" | "updated" | "deleted" | "undone" | "resolved" }) => void;
}

const CATEGORY_OPTIONS: Array<{ value: MemoryCategory; label: string }> = [
  { value: "preference", label: "个人偏好" },
  { value: "task_decision", label: "项目进展与决定" },
  { value: "source_note", label: "资料摘记" },
  { value: "entity_link", label: "经验与关联" },
];

function isAbortError(err: unknown): boolean {
  return err instanceof DOMException && err.name === "AbortError";
}

function formatShortTime(ts?: string | null): string {
  if (!ts) return "";
  return ts.slice(0, 16).replace("T", " ");
}

function statusBadgeClass(status: MemoryStatus): string {
  switch (status) {
    case "active":
      return "pa-badge-ok";
    case "needs_review":
    case "candidate":
      return "pa-badge-warn";
    case "deleted":
      return "pa-badge-bad";
    default:
      return "";
  }
}

function explainVerifyReason(reason?: string | null): string {
  switch (reason) {
    case "no_matching_rule":
      return "新版原件中未再找到与原摘记对应口径相符的规则，已保持旧版并标为待复核。";
    case "ambiguous_rule_candidates":
      return "新版原件同一条件下出现多条候选数值规则，系统已保持原值待你复核。";
    case "direction_changed":
      return "新版原件中的比较方向或边界条件发生变化，请打开新版确认。";
    case "cohort_mismatch":
      return "新版原件的适用轮次或分组限定与原摘记不一致，未自动改写。";
    case "unit_missing_or_incompatible":
      return "新版原件缺少单位或单位量纲不兼容，请打开新版核实。";
    case "action_reversed":
      return "新版原件把同一规则的处理动作反转了（如“排除”改为“不再排除”）。旧结论已退出当前事实，相反的新引用没有挂到原结论下，请人工核实。";
    case "metric_scope_changed":
      return "新版原件改变了规则的指标范围（如“作答时间”改为“首题作答时间”）。已保留原摘记与历史版本，未自动更新。";
    case "object_changed":
      return "新版原件改变了规则的适用对象（如“样本”改为“受试者”）。已保留原摘记，未自动更新。";
    case "incomplete_scan":
      return "文档分片较多未完整扫描，保守保留原摘记待核实。";
    case "file_modified_unindexed":
    case "indexing_incomplete":
      return "原件文件已更新但尚未完成索引解析，暂保留原摘记并标为待复核。";
    default:
      return `原依据已发生变化或来源对话已移除（${reason || "unavailable"}）。`;
  }
}

export default function MemoryPanel({
  active,
  ready,
  hidden,
  recentTasks,
  focusMemoryId,
  onClearFocus,
  onOpenPreview,
  onMemoryMutated,
}: MemoryPanelProps) {
  const [items, setItems] = useState<MemorySummary[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");

  const [query, setQuery] = useState("");
  const [categoryFilter, setCategoryFilter] = useState<MemoryCategory | "">("");
  const [showTrash, setShowTrash] = useState(false);

  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<MemoryDetail | null>(null);
  const [detailLoading, setDetailLoading] = useState(false);
  const [actionBusy, setActionBusy] = useState(false);
  const [actionError, setActionError] = useState("");
  const [actionNotice, setActionNotice] = useState("");

  // 新建表单
  const [creating, setCreating] = useState(false);
  const [newCategory, setNewCategory] = useState<MemoryCategory>("preference");
  const [newTitle, setNewTitle] = useState("");
  const [newContent, setNewContent] = useState("");
  const [newWhy, setNewWhy] = useState("");
  const [newScopeType, setNewScopeType] = useState<MemoryScopeType>("topic");
  const [newScopeTaskId, setNewScopeTaskId] = useState("");
  const [newScopeTopic, setNewScopeTopic] = useState("");
  const [newUseCases, setNewUseCases] = useState("");

  // 编辑态（含 409 冲突保留用户草稿）
  const [editing, setEditing] = useState(false);
  const [editBaseRevision, setEditBaseRevision] = useState<number>(1);
  const [editTitle, setEditTitle] = useState("");
  const [editContent, setEditContent] = useState("");
  const [editWhy, setEditWhy] = useState("");
  const [editScopeType, setEditScopeType] = useState<MemoryScopeType>("topic");
  const [editScopeTopic, setEditScopeTopic] = useState("");
  const [editReason, setEditReason] = useState("");
  const [conflictLatest, setConflictLatest] = useState<MemorySummary | null>(null);

  const [purgeConfirm, setPurgeConfirm] = useState(false);

  const [maintStatus, setMaintStatus] = useState<MaintenanceStatus | null>(null);
  const [maintActions, setMaintActions] = useState<MaintenanceAction[]>([]);
  const [maintBusy, setMaintBusy] = useState(false);

  const [activeTab, setActiveTab] = useState<MemoryTab>("project_memory");
  const [skillsList, setSkillsList] = useState<SkillSummary[]>([]);
  const [skillsLoading, setSkillsLoading] = useState(false);
  const [skillsError, setSkillsError] = useState("");
  const [skillCreating, setSkillCreating] = useState(false);
  const [newSkillName, setNewSkillName] = useState("");
  const [newSkillDescription, setNewSkillDescription] = useState("");
  const [newSkillKeywords, setNewSkillKeywords] = useState("");
  const [newSkillPrompt, setNewSkillPrompt] = useState("");
  const [skillSaving, setSkillSaving] = useState(false);
  const [markdownView, setMarkdownView] = useState<MemoryMarkdownView | null>(null);
  const [markdownLoading, setMarkdownLoading] = useState(false);
  const [markdownError, setMarkdownError] = useState("");
  const [markdownCopied, setMarkdownCopied] = useState(false);

  const listSeqRef = useRef(0);
  const listAbortRef = useRef<AbortController | null>(null);
  const detailSeqRef = useRef(0);
  const detailAbortRef = useRef<AbortController | null>(null);
  const loadedOnceRef = useRef(false);

  const loadList = useCallback(
    async (
      qVal = query,
      catVal = categoryFilter,
      trashVal = showTrash,
    ) => {
      if (!active || !ready) return;
      listAbortRef.current?.abort();
      const ctrl = new AbortController();
      listAbortRef.current = ctrl;
      const seq = ++listSeqRef.current;
      setLoading(true);
      setError("");
      try {
        const res = await paApi.listMemories(
          {
            q: qVal || undefined,
            category: catVal || undefined,
            status: trashVal ? "deleted" : undefined,
            include_deleted: trashVal,
            limit: 50,
            offset: 0,
          },
          ctrl.signal,
        );
        if (seq !== listSeqRef.current || ctrl.signal.aborted) return;
        const list = Array.isArray(res?.items) ? res.items : [];
        setItems(list);
        setTotal(typeof res?.total === "number" ? res.total : list.length);
      } catch (err) {
        if (seq !== listSeqRef.current || isAbortError(err)) return;
        setError(err instanceof ApiError ? err.message : "读取记忆列表失败，请重试。");
      } finally {
        if (seq === listSeqRef.current) setLoading(false);
      }
    },
    [active, ready, query, categoryFilter, showTrash],
  );

  const loadDetail = useCallback(
    async (memId: string) => {
      if (!active || !ready) return;
      detailAbortRef.current?.abort();
      const ctrl = new AbortController();
      detailAbortRef.current = ctrl;
      const seq = ++detailSeqRef.current;
      setDetailLoading(true);
      setActionError("");
      setPurgeConfirm(false);
      try {
        const d = await paApi.getMemory(memId, ctrl.signal);
        if (seq !== detailSeqRef.current || ctrl.signal.aborted) return;
        setDetail(d);
        setSelectedId(d.memory_id);
      } catch (err) {
        if (seq !== detailSeqRef.current || isAbortError(err)) return;
        setActionError(err instanceof ApiError ? err.message : "读取记忆详情失败。");
      } finally {
        if (seq === detailSeqRef.current) setDetailLoading(false);
      }
    },
    [active, ready],
  );

  const loadMaintenance = useCallback(async () => {
    if (!active || !ready) return;
    try {
      const [st, acts] = await Promise.all([
        paApi.getMaintenanceStatus(),
        paApi.listMaintenanceActions(20),
      ]);
      if (st && typeof st.enabled === "boolean") setMaintStatus(st);
      if (Array.isArray(acts?.items)) setMaintActions(acts.items);
    } catch {
      // 自动维护状态读取失败不影响手工管理我的记忆
    }
  }, [active, ready]);

  const loadSkills = useCallback(async () => {
    if (!active || !ready) return;
    setSkillsLoading(true);
    setSkillsError("");
    try {
      const res = await paApi.listSkills(true);
      setSkillsList(Array.isArray(res?.items) ? res.items : []);
    } catch (err) {
      setSkillsError(err instanceof ApiError ? err.message : "读取技能库失败，请重试。");
    } finally {
      setSkillsLoading(false);
    }
  }, [active, ready]);

  const loadMarkdownView = useCallback(async () => {
    if (!active || !ready) return;
    setMarkdownLoading(true);
    setMarkdownError("");
    try {
      const res = await paApi.memoriesMarkdownView();
      setMarkdownView(res);
      setMarkdownCopied(false);
    } catch (err) {
      setMarkdownError(err instanceof ApiError ? err.message : "生成 Markdown 视图失败，请重试。");
    } finally {
      setMarkdownLoading(false);
    }
  }, [active, ready]);

  function switchTab(tab: MemoryTab) {
    setActiveTab(tab);
    if (tab === "skills") void loadSkills();
    if (tab === "markdown") void loadMarkdownView();
  }

  async function handleToggleSkill(skill: SkillSummary) {
    setSkillsError("");
    try {
      const updated = await paApi.updateSkill(skill.skill_id, { enabled: !skill.enabled });
      setSkillsList((prev) => prev.map((s) => (s.skill_id === skill.skill_id ? updated : s)));
    } catch (err) {
      setSkillsError(err instanceof ApiError ? err.message : "更新技能失败，请重试。");
    }
  }

  async function handleCreateSkill(event: FormEvent) {
    event.preventDefault();
    const name = newSkillName.trim();
    const prompt = newSkillPrompt.trim();
    if (!name || !prompt) {
      setSkillsError("请填写技能名称与提示模板。");
      return;
    }
    setSkillSaving(true);
    setSkillsError("");
    try {
      const keywords = newSkillKeywords
        .split(/[,，、\s]+/)
        .map((item) => item.trim())
        .filter(Boolean);
      const created = await paApi.createSkill({
        name,
        description: newSkillDescription.trim(),
        trigger_keywords: keywords,
        prompt_template: prompt,
      });
      setSkillsList((prev) => [...prev, created]);
      setSkillCreating(false);
      setNewSkillName("");
      setNewSkillDescription("");
      setNewSkillKeywords("");
      setNewSkillPrompt("");
    } catch (err) {
      setSkillsError(err instanceof ApiError ? err.message : "新建技能失败，请重试。");
    } finally {
      setSkillSaving(false);
    }
  }

  async function handleDeleteSkill(skill: SkillSummary) {
    setSkillsError("");
    try {
      const res = await paApi.deleteSkill(skill.skill_id);
      if (res.deleted) {
        setSkillsList((prev) => prev.filter((s) => s.skill_id !== skill.skill_id));
      } else {
        setSkillsList((prev) => prev.map((s) => (
          s.skill_id === skill.skill_id ? { ...s, enabled: false } : s
        )));
      }
    } catch (err) {
      setSkillsError(err instanceof ApiError ? err.message : "删除技能失败，请重试。");
    }
  }

  useEffect(() => {
    if (!active || !ready) return;
    if (!hidden) {
      loadedOnceRef.current = true;
      void loadList();
      void loadMaintenance();
    }
  }, [active, ready, hidden, loadList, loadMaintenance]);

  useEffect(() => {
    if (!active || !ready || !focusMemoryId) return;
    setCreating(false);
    setEditing(false);
    void loadList(query, categoryFilter, showTrash);
    void loadDetail(focusMemoryId);
    onClearFocus();
  }, [active, ready, focusMemoryId, loadList, loadDetail, onClearFocus, query, categoryFilter, showTrash]);

  useEffect(() => {
    if (!active) {
      listAbortRef.current?.abort();
      detailAbortRef.current?.abort();
    }
  }, [active]);

  function beginEdit(d: MemoryDetail) {
    setEditing(true);
    setConflictLatest(null);
    setActionError("");
    setActionNotice("");
    setEditBaseRevision(d.current_revision);
    setEditTitle(d.title);
    setEditContent(d.content);
    setEditWhy(d.why_remembered);
    setEditScopeType(d.scope_type);
    setEditScopeTopic(d.scope_topic);
    setEditReason("");
  }

  async function handleCreateSubmit(e: FormEvent) {
    e.preventDefault();
    if (!newTitle.trim() || !newContent.trim() || actionBusy) return;
    setActionBusy(true);
    setActionError("");
    setActionNotice("");
    try {
      const useCases = newUseCases
        .split(/[,，\n]/)
        .map((s) => s.trim())
        .filter(Boolean);
      const created = await paApi.createMemory({
        category: newCategory,
        memory_layer: activeTab === "user" ? "user" : "project_memory",
        title: newTitle.trim(),
        content: newContent.trim(),
        why_remembered: newWhy.trim() || "用户在我的记忆中主动保存",
        scope_type: newScopeType,
        scope_task_id: newScopeType === "task" && newScopeTaskId ? newScopeTaskId : null,
        scope_topic: newScopeTopic.trim(),
        use_cases: useCases,
      });
      setCreating(false);
      setNewTitle("");
      setNewContent("");
      setNewWhy("");
      setNewScopeTopic("");
      setNewUseCases("");
      setShowTrash(false);
      setDetail(created);
      setSelectedId(created.memory_id);
      setActionNotice("已创建个人记忆。");
      void loadList(query, categoryFilter, false);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "创建记忆失败，请重试。");
    } finally {
      setActionBusy(false);
    }
  }

  async function handleEditSubmit(e: FormEvent) {
    e.preventDefault();
    if (!detail || !editTitle.trim() || !editContent.trim() || actionBusy) return;
    setActionBusy(true);
    setActionError("");
    setActionNotice("");
    try {
      const updated = await paApi.updateMemory(detail.memory_id, {
        base_revision: editBaseRevision,
        title: editTitle.trim(),
        content: editContent.trim(),
        why_remembered: editWhy.trim(),
        scope_type: editScopeType,
        scope_topic: editScopeTopic.trim(),
        change_reason: editReason.trim() || "手动修改",
      });
      setDetail(updated);
      setEditing(false);
      setConflictLatest(null);
      setActionNotice("已保存修改（已暂停自动覆盖此条记忆）。");
      onMemoryMutated?.({ memoryId: updated.memory_id, kind: "updated" });
      void Promise.all([loadList(), loadMaintenance()]);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409 && err.code === "revision_conflict") {
        const detailObj = err.detail as Record<string, unknown> | undefined;
        const latest = (detailObj?.latest as MemorySummary | undefined) ?? null;
        setConflictLatest(latest);
        setActionError("该记忆已在其他窗口更新，已保留你当前修改草稿。请核对最新版后重试保存。");
      } else {
        setActionError(err instanceof ApiError ? err.message : "保存修改失败，请重试。");
      }
    } finally {
      setActionBusy(false);
    }
  }

  async function handleToggleLock(d: MemoryDetail) {
    setActionBusy(true);
    setActionError("");
    try {
      const updated = await paApi.lockMemory(d.memory_id, {
        locked: !d.locked,
        base_revision: d.current_revision,
      });
      setDetail(updated);
      setActionNotice(updated.locked ? "已锁定，禁止自动改写正文。" : "已解除锁定。");
      void loadList();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "锁定切换失败。");
    } finally {
      setActionBusy(false);
    }
  }

  async function handleConfirm(d: MemoryDetail, confirm: boolean) {
    setActionBusy(true);
    setActionError("");
    try {
      const updated = await paApi.confirmMemory(d.memory_id, confirm);
      setDetail(updated);
      setActionNotice(confirm ? "已确认生效。" : "已停用候选记录。");
      void loadList();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "状态操作失败。");
    } finally {
      setActionBusy(false);
    }
  }

  async function handleSoftDelete(d: MemoryDetail) {
    setActionBusy(true);
    setActionError("");
    try {
      await paApi.deleteMemory(d.memory_id);
      setDetail(null);
      setSelectedId(null);
      setEditing(false);
      setActionNotice("已移入回收站，并立即退出对话召回。");
      onMemoryMutated?.({ memoryId: d.memory_id, kind: "deleted" });
      void Promise.all([loadList(), loadMaintenance()]);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "删除失败。");
    } finally {
      setActionBusy(false);
    }
  }

  async function handleRestoreTrash(d: MemoryDetail) {
    setActionBusy(true);
    setActionError("");
    try {
      const updated = await paApi.restoreMemory(d.memory_id, { reason: "从回收站恢复" });
      setDetail(updated);
      setShowTrash(false);
      setActionNotice(
        updated.status === "needs_review"
          ? "已恢复，但原件依据已变化，暂标记为“待复核”。"
          : "已重验原件并恢复为有效记忆。",
      );
      void loadList(query, categoryFilter, false);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "恢复失败。");
    } finally {
      setActionBusy(false);
    }
  }

  async function handleRestoreRevision(d: MemoryDetail, rev: number) {
    setActionBusy(true);
    setActionError("");
    try {
      const updated = await paApi.restoreMemory(d.memory_id, {
        target_revision: rev,
        reason: `恢复到第 ${rev} 版`,
      });
      setDetail(updated);
      setActionNotice(`已根据第 ${rev} 版内容生成第 ${updated.current_revision} 版。`);
      void loadList();
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "恢复历史版本失败。");
    } finally {
      setActionBusy(false);
    }
  }

  async function handlePurgeConfirmed(d: MemoryDetail) {
    setActionBusy(true);
    setActionError("");
    try {
      await paApi.purgeMemory(d.memory_id, true);
      setDetail(null);
      setSelectedId(null);
      setEditing(false);
      setConflictLatest(null);
      setPurgeConfirm(false);
      setActionNotice("已彻底清除正文、版本历史与索引，旧事件不再自动重建该记录。");
      onMemoryMutated?.({ memoryId: d.memory_id, kind: "purged" });
      await Promise.all([loadList(), loadMaintenance()]);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "彻底删除失败。");
    } finally {
      setActionBusy(false);
    }
  }

  async function handleToggleMaintenance() {
    if (maintBusy) return;
    setMaintBusy(true);
    setActionError("");
    try {
      const nextEnabled = !(maintStatus?.enabled ?? true);
      const updated = await paApi.setMaintenanceEnabled(nextEnabled);
      setMaintStatus(updated);
      setActionNotice(updated.enabled ? "已恢复自动记忆维护。" : "已暂停自动维护（不影响原件核验与手工修改）。");
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "切换自动维护状态失败。");
    } finally {
      setMaintBusy(false);
    }
  }

  async function handleRunMaintenance() {
    if (maintBusy) return;
    setMaintBusy(true);
    setActionError("");
    try {
      const res = await paApi.runMaintenance({ scan_sources: true, max_batch: 15 });
      setActionNotice(
        res.paused
          ? "自动维护当前已暂停。"
          : `来源核查完成：处理 ${res.processed} 个事件，新增变更 ${res.actions?.length ?? 0} 条。`,
      );
      await Promise.all([loadList(), loadMaintenance()]);
      if (selectedId) void loadDetail(selectedId);
    } catch (err) {
      setActionError(err instanceof ApiError ? err.message : "来源变更维护运行失败。");
    } finally {
      setMaintBusy(false);
    }
  }

  async function handleUndoMaintAction(actionId: string) {
    if (maintBusy) return;
    setMaintBusy(true);
    setActionError("");
    try {
      const updated = await paApi.undoMaintenanceAction(actionId);
      setMaintActions((prev) => prev.map((a) => (a.action_id === actionId ? updated : a)));
      setActionNotice("已撤销该条自动维护操作，相同事件不再自动生效。");
      if (updated.memory_id) {
        onMemoryMutated?.({ memoryId: updated.memory_id, kind: "undone" });
      }
      void Promise.all([loadList(), loadMaintenance()]);
      if (selectedId) void loadDetail(selectedId);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setActionError(err.message);
        void Promise.all([loadList(), loadMaintenance()]);
        if (err.code === "memory_purged") {
          setDetail(null);
          setSelectedId(null);
        } else if (selectedId) {
          void loadDetail(selectedId);
        }
      } else {
        setActionError(err instanceof ApiError ? err.message : "撤销自动操作失败。");
      }
    } finally {
      setMaintBusy(false);
    }
  }

  async function handleResolveConflict(actionId: string, choice: "keep_old" | "adopt_new" | "save_separate") {
    if (maintBusy) return;
    setMaintBusy(true);
    setActionError("");
    try {
      const updated = await paApi.resolveMaintenanceConflict(actionId, choice);
      setMaintActions((prev) => prev.map((a) => (a.action_id === actionId ? updated : a)));
      setActionNotice(
        choice === "keep_old"
          ? "已保留原受保护记忆内容。"
          : choice === "adopt_new"
            ? "已按新版资料更新该记录。"
            : "已将新版资料分开保存为独立摘记。",
      );
      if (updated.memory_id) {
        onMemoryMutated?.({ memoryId: updated.memory_id, kind: "resolved" });
      }
      void Promise.all([loadList(), loadMaintenance()]);
      if (selectedId) void loadDetail(selectedId);
    } catch (err) {
      if (err instanceof ApiError && err.status === 409) {
        setActionError(err.message);
        void Promise.all([loadList(), loadMaintenance()]);
        if (err.code === "memory_purged") {
          setDetail(null);
          setSelectedId(null);
        } else if (selectedId) {
          void loadDetail(selectedId);
        }
      } else {
        setActionError(err instanceof ApiError ? err.message : "冲突仲裁失败，请重试。");
      }
    } finally {
      setMaintBusy(false);
    }
  }

  return (
    <section className="pa-mem-shell" aria-label="我的记忆" hidden={hidden}>
      <div className="pa-mem-tabs" role="tablist" aria-label="记忆与技能分类">
        {MEMORY_TABS.map((tab) => (
          <button
            key={tab.key}
            type="button"
            role="tab"
            aria-selected={activeTab === tab.key}
            className={activeTab === tab.key ? "pa-mem-tab is-active" : "pa-mem-tab"}
            onClick={() => switchTab(tab.key)}
          >
            {tab.label}
          </button>
        ))}
      </div>
      {activeTab !== "skills" && activeTab !== "markdown" && (
      <>
      <aside className="pa-mem-sidebar" aria-label="记忆筛选与列表">
        <div className="pa-mem-toolbar">
          <button
            type="button"
            className="primary small"
            disabled={!ready}
            onClick={() => {
              setCreating(true);
              setEditing(false);
              setActionError("");
              setActionNotice("");
            }}
          >
            + 新建记忆
          </button>
          <label className="pa-inline-check">
            <input
              type="checkbox"
              checked={showTrash}
              onChange={(e) => {
                const next = e.target.checked;
                setShowTrash(next);
                setSelectedId(null);
                setDetail(null);
                void loadList(query, categoryFilter, next);
              }}
            />
            回收站
          </label>
        </div>

        <div className="pa-mem-filters">
          <input
            type="search"
            aria-label="搜索记忆"
            placeholder="搜索标题、正文或主题…"
            value={query}
            onChange={(e) => {
              const v = e.target.value;
              setQuery(v);
              void loadList(v, categoryFilter, showTrash);
            }}
          />
          <select
            aria-label="按分类筛选"
            value={categoryFilter}
            onChange={(e) => {
              const v = e.target.value as MemoryCategory | "";
              setCategoryFilter(v);
              void loadList(query, v, showTrash);
            }}
          >
            <option value="">全部分类</option>
            {CATEGORY_OPTIONS.map((opt) => (
              <option key={opt.value} value={opt.value}>{opt.label}</option>
            ))}
          </select>
        </div>

        {error && (
          <div className="pa-chat-sidebar-err">
            <span>{error}</span>
            <button type="button" className="ghost small" onClick={() => void loadList()}>重试</button>
          </div>
        )}

        <ul className="pa-mem-list">
          {(activeTab === "user"
            ? items.filter((it) => (it.memory_layer || "project_memory") === "user")
            : items.filter((it) => (it.memory_layer || "project_memory") !== "user")
          ).map((item) => {
            const activeItem = item.memory_id === selectedId && !creating;
            return (
              <li key={item.memory_id} className={`pa-conv-item ${activeItem ? "is-active" : ""}`}>
                <button
                  type="button"
                  className="pa-conv-select"
                  aria-label={`查看记忆 ${item.title}`}
                  onClick={() => {
                    setCreating(false);
                    setEditing(false);
                    void loadDetail(item.memory_id);
                  }}
                >
                  <div className="pa-conv-title-row">
                    <span className={`pa-badge ${statusBadgeClass(item.status)}`}>{item.status_label}</span>
                    {item.locked && <span className="pa-badge">已锁定</span>}
                    <span className="pa-conv-title">{item.title}</span>
                  </div>
                  <p className="pa-mem-snippet">{item.content}</p>
                  <small className="pa-conv-meta">
                    {item.category_label} · {item.scope_label} · 第 {item.current_revision} 版
                  </small>
                </button>
              </li>
            );
          })}
          {!loading && items.length === 0 && (
            <li className="pa-conv-empty">
              {showTrash ? "回收站为空" : `当前没有记忆条目（总计 ${total} 条）`}
            </li>
          )}
        </ul>
      </aside>

      <div className="pa-mem-detail-pane">
        <div className="pa-maint-bar" aria-label="自动维护状态与控制">
          <div className="pa-row-inline">
            <span className={`pa-badge ${maintStatus?.enabled === false ? "pa-badge-warn" : "pa-badge-ok"}`}>
              {maintStatus?.enabled === false ? "自动维护已暂停" : "自动维护运行中"}
            </span>
            {(maintStatus?.unresolved_conflicts ?? 0) > 0 && (
              <span className="pa-badge pa-badge-warn">{maintStatus?.unresolved_conflicts} 条待仲裁冲突</span>
            )}
          </div>
          <div className="pa-actions">
            <button
              type="button"
              className="ghost small"
              disabled={!ready || maintBusy}
              onClick={() => void handleRunMaintenance()}
            >
              检查来源更新
            </button>
            <button
              type="button"
              className="ghost small"
              disabled={!ready || maintBusy}
              onClick={() => void handleToggleMaintenance()}
            >
              {maintStatus?.enabled === false ? "恢复自动维护" : "暂停自动维护"}
            </button>
          </div>
        </div>

        {maintActions.length > 0 && (
          <section className="pa-maint-panel" aria-label="最近自动变更与冲突">
            <strong>最近自动变更与冲突（{maintActions.length}）</strong>
            <div className="pa-maint-list">
              {maintActions.slice(0, 6).map((act) => (
                <div key={act.action_id} className={`pa-maint-item ${act.action_type === "conflict" && !act.resolved ? "is-conflict" : ""}`}>
                  <div className="pa-row">
                    <div className="pa-row-inline">
                      <span className={`pa-badge ${act.action_type === "conflict" && !act.resolved ? "pa-badge-warn" : "pa-badge-ok"}`}>
                        {act.undone
                          ? "已撤销"
                          : act.resolved
                            ? `已解决（${act.resolution}）`
                            : act.action_type === "created"
                              ? "已记住"
                              : act.action_type === "updated"
                                ? "已更新"
                                : act.action_type === "conflict"
                                  ? "有冲突"
                                  : "已去重"}
                      </span>
                      <span>{act.summary}</span>
                    </div>
                    <div className="pa-actions">
                      {act.memory_id && !act.undone && (
                        <button
                          type="button"
                          className="ghost small"
                          onClick={() => {
                            setCreating(false);
                            setEditing(false);
                            void loadDetail(act.memory_id!);
                          }}
                        >
                          查看记忆
                        </button>
                      )}
                      {!act.undone && (act.action_type === "created" || act.action_type === "updated") && (
                        <button
                          type="button"
                          className="ghost small"
                          disabled={maintBusy}
                          onClick={() => void handleUndoMaintAction(act.action_id)}
                        >
                          撤销
                        </button>
                      )}
                    </div>
                  </div>
                  {act.before_content && act.after_content && (
                    <div className="pa-maint-diff">
                      <span className="pa-mem-diff-old">- {act.before_content}</span>
                      <span className="pa-mem-diff-new">+ {act.after_content}</span>
                    </div>
                  )}
                  {act.action_type === "conflict" && !act.resolved && !act.undone && (
                    <div className="pa-actions">
                      <button
                        type="button"
                        className="ghost small"
                        disabled={maintBusy}
                        onClick={() => void handleResolveConflict(act.action_id, "keep_old")}
                      >
                        保留原值
                      </button>
                      <button
                        type="button"
                        className="primary small"
                        disabled={maintBusy}
                        onClick={() => void handleResolveConflict(act.action_id, "adopt_new")}
                      >
                        采用新版
                      </button>
                      <button
                        type="button"
                        className="ghost small"
                        disabled={maintBusy}
                        onClick={() => void handleResolveConflict(act.action_id, "save_separate")}
                      >
                        分开保存
                      </button>
                    </div>
                  )}
                </div>
              ))}
            </div>
          </section>
        )}

        {actionNotice && <div className="pa-note" role="status">{actionNotice}</div>}
        {actionError && <div className="pa-error" role="alert">{actionError}</div>}

        {creating ? (
          <form className="pa-mem-form" onSubmit={handleCreateSubmit} aria-label="新建个人记忆">
            <h3>新建个人记忆</h3>
            <label>
              记忆分类
              <select
                aria-label="新记忆分类"
                value={newCategory}
                onChange={(e) => setNewCategory(e.target.value as MemoryCategory)}
              >
                {CATEGORY_OPTIONS.map((opt) => (
                  <option key={opt.value} value={opt.value}>{opt.label}</option>
                ))}
              </select>
            </label>
            <label>
              记忆标题
              <input
                type="text"
                aria-label="新记忆标题"
                maxLength={160}
                value={newTitle}
                placeholder="例如：科研汇报输出顺序"
                onChange={(e) => setNewTitle(e.target.value)}
              />
            </label>
            <label>
              记住了什么
              <textarea
                aria-label="新记忆正文"
                rows={3}
                maxLength={2000}
                value={newContent}
                placeholder="例如：科研汇报先列待核实项"
                onChange={(e) => setNewContent(e.target.value)}
              />
            </label>
            <label>
              为什么记住
              <input
                type="text"
                aria-label="新记忆原因"
                maxLength={500}
                value={newWhy}
                placeholder="说明记录缘由或适用边界"
                onChange={(e) => setNewWhy(e.target.value)}
              />
            </label>
            <div className="pa-resume-two-col">
              <label>
                适用范围
                <select
                  aria-label="新记忆适用范围"
                  value={newScopeType}
                  onChange={(e) => setNewScopeType(e.target.value as MemoryScopeType)}
                >
                  <option value="topic">限定主题/场景</option>
                  <option value="global">全局通用偏好</option>
                  <option value="task">绑定单个任务</option>
                </select>
              </label>
              {newScopeType === "task" ? (
                <label>
                  选择任务
                  <select
                    aria-label="绑定任务"
                    value={newScopeTaskId}
                    onChange={(e) => setNewScopeTaskId(e.target.value)}
                  >
                    <option value="">请选择任务…</option>
                    {recentTasks.map((t) => (
                      <option key={t.task_id} value={t.task_id}>{t.goal}</option>
                    ))}
                  </select>
                </label>
              ) : (
                <label>
                  限定主题关键词
                  <input
                    type="text"
                    aria-label="限定主题"
                    value={newScopeTopic}
                    placeholder="例如：科研汇报 星桥研究"
                    onChange={(e) => setNewScopeTopic(e.target.value)}
                  />
                </label>
              )}
            </div>
            <label>
              适用场景标签（逗号分隔，选填）
              <input
                type="text"
                aria-label="适用场景"
                value={newUseCases}
                placeholder="科研汇报, 项目复盘"
                onChange={(e) => setNewUseCases(e.target.value)}
              />
            </label>
            <div className="pa-actions">
              <button
                type="submit"
                className="primary small"
                disabled={actionBusy || !newTitle.trim() || !newContent.trim()}
              >
                保存记忆
              </button>
              <button type="button" className="ghost small" onClick={() => setCreating(false)}>
                取消
              </button>
            </div>
          </form>
        ) : detailLoading ? (
          <p className="pa-muted">正在加载记忆详情并核验依据…</p>
        ) : detail ? (
          <div className="pa-mem-detail">
            <div className="pa-row">
              <div className="pa-row-inline">
                <span className={`pa-badge ${statusBadgeClass(detail.status)}`}>{detail.status_label}</span>
                <span className="pa-badge">{detail.category_label}</span>
                {detail.locked && <span className="pa-badge">已锁定</span>}
                {detail.auto_override_paused && <span className="pa-badge">已暂停自动覆盖</span>}
                <small className="pa-muted">第 {detail.current_revision} 版</small>
              </div>
              <div className="pa-actions">
                {detail.status === "deleted" ? (
                  <>
                    <button
                      type="button"
                      className="primary small"
                      disabled={actionBusy}
                      onClick={() => void handleRestoreTrash(detail)}
                    >
                      从回收站恢复
                    </button>
                    {purgeConfirm ? (
                      <>
                        <button
                          type="button"
                          className="danger small"
                          disabled={actionBusy}
                          onClick={() => void handlePurgeConfirmed(detail)}
                        >
                          确认彻底删除
                        </button>
                        <button type="button" className="ghost small" onClick={() => setPurgeConfirm(false)}>
                          取消
                        </button>
                      </>
                    ) : (
                      <button
                        type="button"
                        className="danger small"
                        disabled={actionBusy}
                        onClick={() => setPurgeConfirm(true)}
                      >
                        彻底删除
                      </button>
                    )}
                  </>
                ) : (
                  <>
                    {!editing && (
                      <button
                        type="button"
                        className="ghost small"
                        disabled={actionBusy}
                        onClick={() => beginEdit(detail)}
                      >
                        编辑
                      </button>
                    )}
                    <button
                      type="button"
                      className="ghost small"
                      disabled={actionBusy}
                      onClick={() => void handleToggleLock(detail)}
                    >
                      {detail.locked ? "解除锁定" : "锁定防覆盖"}
                    </button>
                    {(detail.status === "candidate" || detail.status === "needs_review") && (
                      <button
                        type="button"
                        className="primary small"
                        disabled={actionBusy}
                        onClick={() => void handleConfirm(detail, true)}
                      >
                        确认有效
                      </button>
                    )}
                    <button
                      type="button"
                      className="danger small"
                      disabled={actionBusy}
                      onClick={() => void handleSoftDelete(detail)}
                    >
                      移入回收站
                    </button>
                  </>
                )}
              </div>
            </div>

            {editing ? (
              <form className="pa-mem-form" onSubmit={handleEditSubmit} aria-label="编辑个人记忆">
                {conflictLatest && (
                  <div className="pa-conflict-box" role="alert">
                    <p>
                      远端已更新至第 {conflictLatest.current_revision} 版（内容：{conflictLatest.content}）。你当前的输入草稿已保留。
                    </p>
                    <button
                      type="button"
                      className="ghost small"
                      onClick={() => {
                        setEditBaseRevision(conflictLatest.current_revision);
                        setConflictLatest(null);
                      }}
                    >
                      基于第 {conflictLatest.current_revision} 版继续覆盖保存
                    </button>
                  </div>
                )}
                <label>
                  标题
                  <input
                    type="text"
                    aria-label="编辑记忆标题"
                    value={editTitle}
                    onChange={(e) => setEditTitle(e.target.value)}
                  />
                </label>
                <label>
                  正文内容
                  <textarea
                    aria-label="编辑记忆正文"
                    rows={3}
                    value={editContent}
                    onChange={(e) => setEditContent(e.target.value)}
                  />
                </label>
                <label>
                  为什么记住
                  <input
                    type="text"
                    aria-label="编辑记忆原因"
                    value={editWhy}
                    onChange={(e) => setEditWhy(e.target.value)}
                  />
                </label>
                <div className="pa-resume-two-col">
                  <label>
                    适用范围
                    <select
                      aria-label="编辑记忆适用范围"
                      value={editScopeType}
                      onChange={(e) => setEditScopeType(e.target.value as MemoryScopeType)}
                    >
                      <option value="topic">限定主题</option>
                      <option value="global">全局通用</option>
                      <option value="task">绑定任务</option>
                    </select>
                  </label>
                  <label>
                    主题关键词
                    <input
                      type="text"
                      aria-label="编辑记忆主题"
                      value={editScopeTopic}
                      onChange={(e) => setEditScopeTopic(e.target.value)}
                    />
                  </label>
                </div>
                <label>
                  修改说明（选填）
                  <input
                    type="text"
                    aria-label="修改说明"
                    value={editReason}
                    placeholder="说明本次修正原因"
                    onChange={(e) => setEditReason(e.target.value)}
                  />
                </label>
                <div className="pa-actions">
                  <button type="submit" className="primary small" disabled={actionBusy}>
                    保存修改
                  </button>
                  <button
                    type="button"
                    className="ghost small"
                    onClick={() => {
                      setEditing(false);
                      setConflictLatest(null);
                    }}
                  >
                    取消编辑
                  </button>
                </div>
              </form>
            ) : (
              <div className="pa-mem-explain">
                <div className="pa-resume-subbox">
                  <strong>记住了什么</strong>
                  <h4>{detail.title}</h4>
                  <p className="pa-chat-block-text">{detail.content}</p>
                </div>
                <div className="pa-resume-two-col">
                  <div className="pa-resume-subbox">
                    <strong>为什么记住</strong>
                    <p>{detail.why_remembered || "未填写原因"}</p>
                  </div>
                  <div className="pa-resume-subbox">
                    <strong>在哪些场景使用</strong>
                    <p>{detail.scope_label}</p>
                    {detail.use_cases.length > 0 && (
                      <small className="pa-muted">场景：{detail.use_cases.join("、")}</small>
                    )}
                  </div>
                </div>
                <div className="pa-resume-subbox">
                  <strong>依据是什么与何时由谁修改</strong>
                  <p>
                    来源：{detail.source_summary} · 最近修改：{formatShortTime(detail.updated_at)}（
                    {detail.updated_by === "user" ? "用户" : "系统/Agent"}）
                  </p>
                  {detail.verify_state !== "current" && (
                    <p className="pa-ref-reason" role="status">
                      核验提示：{explainVerifyReason(detail.verify_reason || detail.verify_state)}
                    </p>
                  )}
                  {detail.sources.map((src) => (
                    <div key={src.memory_source_id} className="pa-mem-src-row">
                      <div className="pa-row">
                        <div className="pa-row-inline">
                          <span className="pa-badge">{src.source_kind}</span>
                          {src.doc_name && <strong>{src.doc_name}</strong>}
                          {src.is_historical ? (
                            <span className="pa-badge">历史版本来源</span>
                          ) : (
                            src.state !== "current" && (
                              <span className="pa-badge pa-badge-warn">
                                {src.state === "changed" ? "原件已改版" : `已失效（${src.reason || "unavailable"}）`}
                              </span>
                            )
                          )}
                        </div>
                        <div className="pa-actions">
                          {src.source_kind === "document_ref" &&
                            !src.is_historical &&
                            (src.state === "current" || src.state === "pending") &&
                            src.ref &&
                            src.path &&
                            onOpenPreview && (
                              <button
                                type="button"
                                className="ghost small"
                                onClick={() =>
                                  onOpenPreview({
                                    locationId: src.ref!.location_id,
                                    name: src.doc_name || src.ref!.location_id,
                                    ext: src.ext || "md",
                                    path: src.path!,
                                    focus: {
                                      page: src.page ?? null,
                                      sheet: src.sheet ?? null,
                                      snippet: src.excerpt || "",
                                      match: src.excerpt || "",
                                    },
                                  })
                                }
                              >
                                查看原文
                              </button>
                            )}
                          {src.source_kind === "document_ref" &&
                            !src.is_historical &&
                            src.state === "changed" &&
                            src.current_preview?.path &&
                            onOpenPreview && (
                              <button
                                type="button"
                                className="ghost small"
                                onClick={() =>
                                  onOpenPreview({
                                    locationId: src.current_preview!.location_id,
                                    name: src.current_preview!.name || src.doc_name || "新版原件",
                                    ext: src.current_preview!.ext || src.ext || "md",
                                    path: src.current_preview!.path,
                                    focus: {
                                      page: null,
                                      sheet: null,
                                      snippet: "",
                                      match: "",
                                    },
                                  })
                                }
                              >
                                打开新版核实
                              </button>
                            )}
                        </div>
                      </div>
                      {src.excerpt && <p className="pa-snippet">{src.excerpt}</p>}
                    </div>
                  ))}
                </div>

                {detail.diff && detail.versions.length >= 2 && (
                  <div className="pa-resume-subbox" aria-label="版本差异对比">
                    <strong>
                      版本差异（第 {detail.diff.from_revision} 版 → 第 {detail.diff.to_revision} 版）
                    </strong>
                    <p className="pa-mem-diff-old">- {detail.diff.before}</p>
                    <p className="pa-mem-diff-new">+ {detail.diff.after}</p>
                  </div>
                )}

                <div className="pa-resume-subbox" aria-label="版本历史">
                  <strong>版本历史（{detail.versions.length}）</strong>
                  {detail.versions.map((ver) => (
                    <div key={ver.version_id} className="pa-row">
                      <span>
                        第 {ver.revision} 版 · {ver.change_reason} · {formatShortTime(ver.created_at)}（
                        {ver.actor === "user" ? "用户" : "Agent"}）
                      </span>
                      {ver.revision !== detail.current_revision && detail.status !== "deleted" && (
                        <button
                          type="button"
                          className="ghost small"
                          disabled={actionBusy}
                          onClick={() => void handleRestoreRevision(detail, ver.revision)}
                        >
                          恢复此版本
                        </button>
                      )}
                    </div>
                  ))}
                </div>
              </div>
            )}
          </div>
        ) : (
          <div className="pa-chat-welcome">
            <h2>个人记忆库（我的记忆）</h2>
            <p>
              左侧选择一条记忆查看“记住了什么、为什么、依据、修改记录与适用场景”，或点击“+ 新建记忆”添加偏好、决定与摘记。
            </p>
          </div>
        )}
      </div>
      </>
      )}
      {activeTab === "skills" && (
        <div className="pa-mem-panel pa-mem-skills" role="tabpanel" aria-label="技能库">
          <div className="pa-row">
            <h3>技能库（程序性记忆）</h3>
            <div className="pa-actions">
              <button
                type="button"
                className="ghost small"
                onClick={() => setSkillCreating((prev) => !prev)}
              >
                + 新建技能
              </button>
              <button type="button" className="ghost small" onClick={() => void loadSkills()} disabled={skillsLoading}>
                刷新
              </button>
            </div>
          </div>
          <p className="muted small-text">
            每轮最多按需激活 1–2 个技能，只允许调用已注册的只读工具，不能绕过 local_only 与核验。
          </p>
          {skillCreating && (
            <form className="pa-mem-form" aria-label="新建技能" onSubmit={handleCreateSkill}>
              <h3>新建自定义技能</h3>
              <label>
                技能名称
                <input
                  type="text"
                  value={newSkillName}
                  placeholder="例如：合同付款条款核查"
                  onChange={(event) => setNewSkillName(event.target.value)}
                />
              </label>
              <label>
                技能描述
                <input
                  type="text"
                  value={newSkillDescription}
                  placeholder="一句话说明这个技能做什么"
                  onChange={(event) => setNewSkillDescription(event.target.value)}
                />
              </label>
              <label>
                触发词
                <input
                  type="text"
                  value={newSkillKeywords}
                  placeholder="用逗号分隔，例如：付款条款, 合同核查"
                  onChange={(event) => setNewSkillKeywords(event.target.value)}
                />
              </label>
              <label>
                提示模板
                <textarea
                  rows={3}
                  value={newSkillPrompt}
                  placeholder="按条款核对付款条件，并标注每份资料的生效状态。"
                  onChange={(event) => setNewSkillPrompt(event.target.value)}
                />
              </label>
              <div className="pa-actions">
                <button type="submit" className="primary small" disabled={skillSaving}>
                  {skillSaving ? "保存中…" : "保存技能"}
                </button>
                <button
                  type="button"
                  className="ghost small"
                  disabled={skillSaving}
                  onClick={() => setSkillCreating(false)}
                >
                  取消
                </button>
              </div>
            </form>
          )}
          {skillsError && <div className="alert error">{skillsError}</div>}
          {skillsLoading ? (
            <p className="muted small-text">正在读取技能库…</p>
          ) : skillsList.length === 0 ? (
            <p className="muted small-text">暂无技能</p>
          ) : (
            <ul className="pa-skill-list">
              {skillsList.map((sk) => (
                <li key={sk.skill_id} className="pa-skill-row">
                  <div className="pa-row">
                    <div className="pa-row-inline">
                      <span className="pa-badge">/{sk.slug}</span>
                      {sk.is_builtin && <span className="pa-badge">内置</span>}
                      <strong>{sk.name}</strong>
                      <span className={`pa-badge ${sk.enabled ? "pa-badge-ok" : "pa-badge-warn"}`}>
                        {sk.enabled ? "已启用" : "已停用"}
                      </span>
                    </div>
                    <div className="pa-actions">
                      <button
                        type="button"
                        className="ghost small"
                        onClick={() => void handleToggleSkill(sk)}
                      >
                        {sk.enabled ? "停用" : "启用"}
                      </button>
                      <button
                        type="button"
                        className="ghost small"
                        onClick={() => void handleDeleteSkill(sk)}
                      >
                        {sk.is_builtin ? "停用内置" : "删除"}
                      </button>
                    </div>
                  </div>
                  <p className="pa-muted small-text">{sk.description}</p>
                  <small className="pa-muted">
                    触发词：{sk.trigger_keywords.join("、") || "无"} · 可用工具：
                    {sk.allowed_tools.join("、") || "默认只读工具"}
                  </small>
                </li>
              ))}
            </ul>
          )}
        </div>
      )}
      {activeTab === "markdown" && (
        <div className="pa-mem-panel pa-mem-markdown" role="tabpanel" aria-label="Markdown 预览">
          <div className="pa-row">
            <h3>Markdown 记忆总览</h3>
            <div className="pa-actions">
              <button
                type="button"
                className="ghost small"
                disabled={!markdownView?.markdown}
                onClick={() => {
                  void navigator.clipboard?.writeText(markdownView?.markdown || "").then(() => {
                    setMarkdownCopied(true);
                  }).catch(() => undefined);
                }}
              >
                {markdownCopied ? "已复制" : "复制 Markdown"}
              </button>
              <button
                type="button"
                className="ghost small"
                onClick={() => void loadMarkdownView()}
                disabled={markdownLoading}
              >
                刷新
              </button>
            </div>
          </div>
          {markdownError && <div className="alert error">{markdownError}</div>}
          {markdownLoading ? (
            <p className="muted small-text">正在生成 Markdown 视图…</p>
          ) : (
            <pre className="pa-markdown-preview">{markdownView?.markdown || "暂无记忆内容"}</pre>
          )}
        </div>
      )}
    </section>
  );
}
