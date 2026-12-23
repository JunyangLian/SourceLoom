import { ApiError, request, requestSseStream } from "../api";
import type {
  CandidateMissing,
  CandidateResponse,
  CitationReviewResult,
  CompareInput,
  CompareResponse,
  ConversationDeletePreview,
  ConversationListResponse,
  ConversationMessagesResponse,
  ConversationSummary,
  DecisionCreateInput,
  DecisionEvaluateInput,
  DecisionEvaluateResponse,
  DecisionListResponse,
  DecisionSaveResponse,
  FindingEvidenceVerifyResult,
  FollowupCreateInput,
  FollowupDetail,
  FollowupOverviewResponse,
  FollowupSuggestion,
  HistoryResponse,
  MaintenanceAction,
  MaintenanceStatus,
  MemoryCategory,
  MemoryDetail,
  ArtifactExportResult,
  ArtifactFormat,
  MemoryListResponse,
  MemoryMarkdownView,
  MemoryScopeType,
  MemoryStatus,
  McpInvokeResult,
  McpToolInfo,
  RoutineListResponse,
  SkillListResponse,
  SkillSummary,
  RefInput,
  ResumeInput,
  ResumeResponse,
  ReviewResponse,
  SaveTaskResponse,
  TaskDetailResponse,
  TaskListResponse,
  TurnSseEvent,
  TurnStreamInput,
  TurnTraceDetail,
} from "./types";

export { ApiError };

export function newRequestId(): string {
  if (typeof crypto !== "undefined" && typeof crypto.randomUUID === "function") {
    return crypto.randomUUID();
  }
  const part = () => Math.floor((1 + Math.random()) * 0x10000).toString(16).slice(1);
  return `${part()}${part()}-${part()}-4${part().slice(1)}-a${part().slice(1)}-${part()}${part()}${part()}`;
}

export interface CandidatesInput {
  goal: string;
  hard_constraints?: string[];
  source_id?: string | null;
  task_id?: string | null;
  max_chars?: number;
  focus_asset_id?: string | null;
}

export interface CreateTaskInput {
  request_id: string;
  goal: string;
  source_id: string | null;
  hard_constraints: string[];
  progress: string;
  next_step: string;
  references: RefInput[];
}

export interface UpdateTaskInput {
  request_id: string;
  base_revision: number;
  goal: string;
  hard_constraints: string[];
  progress: string;
  next_step: string;
  references: RefInput[];
}

export interface ReviewInput {
  task_id?: string | null;
  base_revision?: number | null;
  source_id?: string | null;
  goal?: string;
  hard_constraints?: string[];
  references: RefInput[];
}

export const paApi = {
  listTasks: (
    params: { q?: string; limit?: number; offset?: number } = {},
    signal?: AbortSignal,
  ) => {
    const query = new URLSearchParams();
    if (params.q) query.set("q", params.q);
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const qs = query.toString();
    return request<TaskListResponse>(`/api/personal-agent/tasks${qs ? `?${qs}` : ""}`, { signal });
  },

  candidates: (input: CandidatesInput, signal?: AbortSignal) =>
    request<CandidateResponse>("/api/personal-agent/candidates", {
      method: "POST",
      body: JSON.stringify(input),
      signal,
    }),

  createTask: (input: CreateTaskInput, signal?: AbortSignal) =>
    request<SaveTaskResponse>("/api/personal-agent/tasks", {
      method: "POST",
      body: JSON.stringify(input),
      signal,
    }),

  getTask: (taskId: string, signal?: AbortSignal) =>
    request<TaskDetailResponse>(`/api/personal-agent/tasks/${encodeURIComponent(taskId)}`, { signal }),

  updateTask: (taskId: string, input: UpdateTaskInput, signal?: AbortSignal) =>
    request<SaveTaskResponse>(`/api/personal-agent/tasks/${encodeURIComponent(taskId)}`, {
      method: "PUT",
      body: JSON.stringify(input),
      signal,
    }),

  history: (
    taskId: string,
    params: { limit?: number; offset?: number } = {},
    signal?: AbortSignal,
  ) => {
    const query = new URLSearchParams();
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const qs = query.toString();
    return request<HistoryResponse>(
      `/api/personal-agent/tasks/${encodeURIComponent(taskId)}/history${qs ? `?${qs}` : ""}`,
      { signal },
    );
  },

  review: (input: ReviewInput, signal?: AbortSignal) =>
    request<ReviewResponse>("/api/personal-agent/review", {
      method: "POST",
      body: JSON.stringify(input),
      signal,
    }),

  compare: (input: CompareInput, signal?: AbortSignal) =>
    request<CompareResponse>("/api/personal-agent/compare", {
      method: "POST",
      body: JSON.stringify(input),
      signal,
    }),

  evaluateDecision: (input: DecisionEvaluateInput, signal?: AbortSignal) =>
    request<DecisionEvaluateResponse>("/api/personal-agent/decisions/evaluate", {
      method: "POST",
      body: JSON.stringify(input),
      signal,
    }),

  saveDecision: (input: DecisionCreateInput, signal?: AbortSignal) =>
    request<DecisionSaveResponse>("/api/personal-agent/decisions", {
      method: "POST",
      body: JSON.stringify(input),
      signal,
    }),

  listDecisions: (
    taskId: string,
    params: { limit?: number; offset?: number } = {},
    signal?: AbortSignal,
  ) => {
    const query = new URLSearchParams();
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const qs = query.toString();
    return request<DecisionListResponse>(
      `/api/personal-agent/tasks/${encodeURIComponent(taskId)}/decisions${qs ? `?${qs}` : ""}`,
      { signal },
    );
  },

  deleteTask: (taskId: string, revision: number) =>
    request<{ deleted: boolean }>(
      `/api/personal-agent/tasks/${encodeURIComponent(taskId)}?revision=${revision}`,
      { method: "DELETE" },
    ),

  resume: (input: ResumeInput, signal?: AbortSignal) =>
    request<ResumeResponse>("/api/personal-agent/resume", {
      method: "POST",
      body: JSON.stringify(input),
      signal,
    }),

  listConversations: (
    params: { q?: string; limit?: number; offset?: number } = {},
    signal?: AbortSignal,
  ) => {
    const query = new URLSearchParams();
    if (params.q) query.set("q", params.q);
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const qs = query.toString();
    return request<ConversationListResponse>(`/api/personal-agent/conversations${qs ? `?${qs}` : ""}`, { signal });
  },

  createConversation: (
    input: { title?: string | null; task_id?: string | null; source_id?: string | null } = {},
    signal?: AbortSignal,
  ) =>
    request<ConversationSummary>("/api/personal-agent/conversations", {
      method: "POST",
      body: JSON.stringify(input),
      signal,
    }),

  updateConversation: (
    conversationId: string,
    input: { title?: string; pinned?: boolean; task_id?: string | null },
    signal?: AbortSignal,
  ) =>
    request<ConversationSummary>(`/api/personal-agent/conversations/${encodeURIComponent(conversationId)}`, {
      method: "PATCH",
      body: JSON.stringify(input),
      signal,
    }),

  previewDeleteConversation: (conversationId: string, signal?: AbortSignal) =>
    request<ConversationDeletePreview>(
      `/api/personal-agent/conversations/${encodeURIComponent(conversationId)}/delete-preview`,
      { signal },
    ),

  deleteConversation: (conversationId: string, deleteStandaloneMemories = false) =>
    request<{
      conversation_id: string;
      deleted: boolean;
      archived_auto?: number;
      removed_standalone?: number;
    }>(
      `/api/personal-agent/conversations/${encodeURIComponent(conversationId)}${deleteStandaloneMemories ? "?delete_standalone_memories=true" : ""}`,
      { method: "DELETE" },
    ),

  listMessages: (
    conversationId: string,
    params: { cursor?: string | null; limit?: number } = {},
    signal?: AbortSignal,
  ) => {
    const query = new URLSearchParams();
    if (params.cursor) query.set("cursor", params.cursor);
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    const qs = query.toString();
    return request<ConversationMessagesResponse>(
      `/api/personal-agent/conversations/${encodeURIComponent(conversationId)}/messages${qs ? `?${qs}` : ""}`,
      { signal },
    );
  },

  streamTurn: (
    conversationId: string,
    input: TurnStreamInput,
    onEvent: (event: TurnSseEvent) => void,
    signal?: AbortSignal,
  ) =>
    requestSseStream<TurnSseEvent>(
      `/api/personal-agent/conversations/${encodeURIComponent(conversationId)}/turns`,
      input,
      onEvent,
      signal,
    ),

  getMessageTrace: (conversationId: string, messageId: string, signal?: AbortSignal) =>
    request<TurnTraceDetail>(
      `/api/personal-agent/conversations/${encodeURIComponent(conversationId)}/messages/${encodeURIComponent(messageId)}/trace`,
      { signal },
    ),

  cancelTurn: (conversationId: string, requestId: string) =>
    request<{ conversation_id: string; request_id: string; status: string; cancel_requested: boolean }>(
      `/api/personal-agent/conversations/${encodeURIComponent(conversationId)}/turns/${encodeURIComponent(requestId)}/cancel`,
      { method: "POST" },
    ),

  reviewCitation: (conversationId: string, messageId: string, n: number, signal?: AbortSignal) =>
    request<CitationReviewResult>(
      `/api/personal-agent/conversations/${encodeURIComponent(conversationId)}/messages/${encodeURIComponent(messageId)}/citations/${n}/review`,
      { method: "POST", signal },
    ),

  listMemories: (
    params: {
      q?: string;
      category?: MemoryCategory | "";
      layer?: string;
      status?: MemoryStatus | "";
      topic?: string;
      include_deleted?: boolean;
      limit?: number;
      offset?: number;
    } = {},
    signal?: AbortSignal,
  ) => {
    const query = new URLSearchParams();
    if (params.q) query.set("q", params.q);
    if (params.category) query.set("category", params.category);
    if (params.layer) query.set("layer", params.layer);
    if (params.status) query.set("status", params.status);
    if (params.topic) query.set("topic", params.topic);
    if (params.include_deleted) query.set("include_deleted", "true");
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.offset !== undefined) query.set("offset", String(params.offset));
    const qs = query.toString();
    return request<MemoryListResponse>(`/api/personal-agent/memories${qs ? `?${qs}` : ""}`, { signal });
  },

  getMemory: (memoryId: string, signal?: AbortSignal) =>
    request<MemoryDetail>(`/api/personal-agent/memories/${encodeURIComponent(memoryId)}`, { signal }),

  memoriesMarkdownView: (params: { task_id?: string; layer?: string } = {}, signal?: AbortSignal) => {
    const query = new URLSearchParams();
    if (params.task_id) query.set("task_id", params.task_id);
    if (params.layer) query.set("layer", params.layer);
    const qs = query.toString();
    return request<MemoryMarkdownView>(
      `/api/personal-agent/memories/markdown-view${qs ? `?${qs}` : ""}`,
      { signal },
    );
  },

  listSkills: (includeDisabled = true, signal?: AbortSignal) =>
    request<SkillListResponse>(
      `/api/personal-agent/skills${includeDisabled ? "" : "?include_disabled=false"}`,
      { signal },
    ),

  createSkill: (
    input: {
      name: string;
      description?: string;
      trigger_keywords?: string[];
      prompt_template: string;
      allowed_tools?: string[];
      enabled?: boolean;
    },
    signal?: AbortSignal,
  ) =>
    request<SkillSummary>("/api/personal-agent/skills", {
      method: "POST",
      body: JSON.stringify(input),
      signal,
    }),

  updateSkill: (
    skillId: string,
    input: {
      name?: string;
      description?: string;
      trigger_keywords?: string[];
      prompt_template?: string;
      allowed_tools?: string[];
      enabled?: boolean;
    },
    signal?: AbortSignal,
  ) =>
    request<SkillSummary>(`/api/personal-agent/skills/${encodeURIComponent(skillId)}`, {
      method: "PATCH",
      body: JSON.stringify(input),
      signal,
    }),

  deleteSkill: (skillId: string, signal?: AbortSignal) =>
    request<{ skill_id: string; deleted: boolean; disabled: boolean; is_builtin: boolean }>(
      `/api/personal-agent/skills/${encodeURIComponent(skillId)}`,
      { method: "DELETE", signal },
    ),

  saveAsSkill: (
    conversationId: string,
    messageId: string,
    payload: { name?: string; description?: string; prompt_template?: string; trigger_keywords?: string[] } = {},
    signal?: AbortSignal,
  ) =>
    request<SkillSummary>(
      `/api/personal-agent/conversations/${encodeURIComponent(conversationId)}/messages/${encodeURIComponent(messageId)}/save-as-skill`,
      { method: "POST", body: JSON.stringify(payload), signal },
    ),

  exportArtifact: (
    conversationId: string,
    messageId: string,
    format: ArtifactFormat,
    signal?: AbortSignal,
  ) =>
    request<ArtifactExportResult>(
      `/api/personal-agent/conversations/${encodeURIComponent(conversationId)}/messages/${encodeURIComponent(messageId)}/export-artifact`,
      { method: "POST", body: JSON.stringify({ format }), signal },
    ),

  listRoutines: (signal?: AbortSignal) =>
    request<RoutineListResponse>("/api/personal-agent/followups/routines", { signal }),

  listMcpTools: (signal?: AbortSignal) =>
    request<{ items: McpToolInfo[]; total: number }>("/api/personal-agent/mcp/tools", { signal }),

  invokeMcpTool: (
    toolName: string,
    input: { args?: Record<string, unknown>; approved?: boolean; local_only?: boolean },
    signal?: AbortSignal,
  ) =>
    request<McpInvokeResult>(
      `/api/personal-agent/mcp/tools/${encodeURIComponent(toolName)}/invoke`,
      { method: "POST", body: JSON.stringify(input), signal },
    ),

  createMemory: (
    input: {
      category: MemoryCategory;
      memory_layer?: "user" | "project_memory";
      title: string;
      content: string;
      why_remembered?: string;
      scope_type?: MemoryScopeType;
      scope_task_id?: string | null;
      scope_topic?: string;
      use_cases?: string[];
      locked?: boolean;
      user_confirmed?: boolean;
      sources?: Array<{
        source_kind: string;
        conversation_id?: string | null;
        message_id?: string | null;
        task_id?: string | null;
        ref?: RefInput | null;
        doc_name?: string | null;
        excerpt?: string;
      }>;
    },
    signal?: AbortSignal,
  ) =>
    request<MemoryDetail>("/api/personal-agent/memories", {
      method: "POST",
      body: JSON.stringify(input),
      signal,
    }),

  updateMemory: (
    memoryId: string,
    input: {
      base_revision: number;
      title?: string;
      content?: string;
      why_remembered?: string;
      scope_type?: MemoryScopeType;
      scope_task_id?: string | null;
      scope_topic?: string;
      use_cases?: string[];
      resume_auto_override?: boolean;
      change_reason?: string;
    },
    signal?: AbortSignal,
  ) =>
    request<MemoryDetail>(`/api/personal-agent/memories/${encodeURIComponent(memoryId)}`, {
      method: "PATCH",
      body: JSON.stringify(input),
      signal,
    }),

  lockMemory: (
    memoryId: string,
    input: { locked: boolean; auto_override_paused?: boolean; base_revision?: number },
  ) =>
    request<MemoryDetail>(`/api/personal-agent/memories/${encodeURIComponent(memoryId)}/lock`, {
      method: "POST",
      body: JSON.stringify(input),
    }),

  confirmMemory: (memoryId: string, confirm = true) =>
    request<MemoryDetail>(`/api/personal-agent/memories/${encodeURIComponent(memoryId)}/confirm`, {
      method: "POST",
      body: JSON.stringify({ confirm }),
    }),

  archiveMemory: (memoryId: string, archived = true) =>
    request<MemoryDetail>(`/api/personal-agent/memories/${encodeURIComponent(memoryId)}/archive`, {
      method: "POST",
      body: JSON.stringify({ archived }),
    }),

  deleteMemory: (memoryId: string) =>
    request<MemoryDetail>(`/api/personal-agent/memories/${encodeURIComponent(memoryId)}`, {
      method: "DELETE",
    }),

  restoreMemory: (memoryId: string, input: { target_revision?: number | null; reason?: string } = {}) =>
    request<MemoryDetail>(`/api/personal-agent/memories/${encodeURIComponent(memoryId)}/restore`, {
      method: "POST",
      body: JSON.stringify(input),
    }),

  purgeMemory: (memoryId: string, confirm: boolean) =>
    request<{ memory_id: string; purged: boolean }>(
      `/api/personal-agent/memories/${encodeURIComponent(memoryId)}/purge`,
      { method: "POST", body: JSON.stringify({ confirm }) },
    ),

  getMaintenanceStatus: (signal?: AbortSignal) =>
    request<MaintenanceStatus>("/api/personal-agent/maintenance/status", { signal }),

  setMaintenanceEnabled: (enabled: boolean) =>
    request<MaintenanceStatus>("/api/personal-agent/maintenance/settings", {
      method: "PATCH",
      body: JSON.stringify({ enabled }),
    }),

  runMaintenance: (input: { scan_sources?: boolean; max_batch?: number } = {}) =>
    request<{ scanned_source_changes: number; paused: boolean; processed: number; actions: MaintenanceAction[] }>(
      "/api/personal-agent/maintenance/run",
      {
        method: "POST",
        body: JSON.stringify({ scan_sources: input.scan_sources ?? true, max_batch: input.max_batch ?? 10 }),
      },
    ),

  listMaintenanceActions: (limit = 30, signal?: AbortSignal) =>
    request<{ items: MaintenanceAction[] }>(`/api/personal-agent/maintenance/actions?limit=${limit}`, { signal }),

  undoMaintenanceAction: (actionId: string) =>
    request<MaintenanceAction>(`/api/personal-agent/maintenance/actions/${encodeURIComponent(actionId)}/undo`, {
      method: "POST",
    }),

  resolveMaintenanceConflict: (actionId: string, choice: "keep_old" | "adopt_new" | "save_separate") =>
    request<MaintenanceAction>(`/api/personal-agent/maintenance/actions/${encodeURIComponent(actionId)}/resolve`, {
      method: "POST",
      body: JSON.stringify({ choice }),
    }),

  // ------------------------------------------------------------ Beta 5.4B 应用内跟进
  suggestFollowup: (input: { text: string }, signal?: AbortSignal) =>
    request<FollowupSuggestion>("/api/personal-agent/followups/suggest", {
      method: "POST",
      body: JSON.stringify(input),
      signal,
    }),

  listFollowupsOverview: (
    params: { cursor?: string | null; limit?: number; followup_id?: string | null } = {},
    signal?: AbortSignal,
  ) => {
    const query = new URLSearchParams();
    if (params.cursor) query.set("cursor", params.cursor);
    if (params.limit !== undefined) query.set("limit", String(params.limit));
    if (params.followup_id) query.set("followup_id", params.followup_id);
    const qs = query.toString();
    return request<FollowupOverviewResponse>(
      `/api/personal-agent/followups/overview${qs ? `?${qs}` : ""}`,
      { signal },
    );
  },

  createFollowup: (input: FollowupCreateInput, signal?: AbortSignal) =>
    request<FollowupDetail>("/api/personal-agent/followups", {
      method: "POST",
      body: JSON.stringify(input),
      signal,
    }),

  getFollowup: (followupId: string, signal?: AbortSignal) =>
    request<FollowupDetail>(`/api/personal-agent/followups/${encodeURIComponent(followupId)}`, { signal }),

  markFollowupSeen: (followupId: string) =>
    request<{ followup_id: string; marked: number; unread_count: number }>(
      `/api/personal-agent/followups/${encodeURIComponent(followupId)}/seen`,
      { method: "POST" },
    ),

  setFollowupsEnabled: (enabled: boolean) =>
    request<{ enabled: boolean; paused_at: string | null }>("/api/personal-agent/followups/settings", {
      method: "PATCH",
      body: JSON.stringify({ enabled }),
    }),

  followupAction: (followupId: string, action: "pause" | "resume" | "resolve") =>
    request<FollowupDetail>(
      `/api/personal-agent/followups/${encodeURIComponent(followupId)}/${action}`,
      { method: "POST" },
    ),

  cancelFollowup: (followupId: string) =>
    request<FollowupDetail>(`/api/personal-agent/followups/${encodeURIComponent(followupId)}`, {
      method: "DELETE",
    }),

  feedbackFinding: (findingId: string, feedback: "resolved" | "dismissed" | "wrong_link") =>
    request<{ finding_id: string; state: string }>(
      `/api/personal-agent/findings/${encodeURIComponent(findingId)}/feedback`,
      { method: "POST", body: JSON.stringify({ feedback }) },
    ),

  retryFinding: (findingId: string) =>
    request<{ finding_id: string; state: string; review_state: string | null; pending_reason: string | null }>(
      `/api/personal-agent/findings/${encodeURIComponent(findingId)}/retry`,
      { method: "POST" },
    ),

  verifyFindingEvidence: (findingId: string, index: number, signal?: AbortSignal) =>
    request<FindingEvidenceVerifyResult>(
      `/api/personal-agent/findings/${encodeURIComponent(findingId)}/evidence/${index}/verify`,
      { method: "POST", signal },
    ),
};

export function pickRefInput(ref: RefInput): RefInput {
  return {
    source_id: ref.source_id,
    location_id: ref.location_id,
    asset_id: ref.asset_id,
    version_id: ref.version_id,
    chunk_id: ref.chunk_id,
    start: ref.start,
    end: ref.end,
    normalization: ref.normalization,
    quote_hash: ref.quote_hash,
  };
}

export function refKey(ref: RefInput): string {
  return [
    ref.source_id,
    ref.location_id,
    ref.asset_id,
    ref.version_id,
    ref.chunk_id,
    ref.start,
    ref.end,
    ref.normalization,
    ref.quote_hash,
  ].join("|");
}

export function missingReasonLabel(m: CandidateMissing): string {
  return m.reason === "budget" ? "受篇幅限制未收录" : "本次未找到";
}
