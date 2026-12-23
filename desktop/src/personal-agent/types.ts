export type NormalizationMode = "ws-v1";

export interface RefInput {
  source_id: string;
  location_id: string;
  asset_id: string;
  version_id: string;
  chunk_id: string;
  start: number;
  end: number;
  normalization: NormalizationMode;
  quote_hash: string;
}

export interface CandidateEvidence {
  n: number;
  location_id: string;
  asset_id: string;
  source_id: string | null;
  name: string;
  ext: string;
  version_id: string;
  chunk_id: string;
  topics: string[];
  page: number | null;
  sheet: string | null;
  range?: { page: number | null; char_start: number | null; char_end: number | null };
  snippet: string;
  excerpt?: string;
  path?: string;
  pending_update: boolean;
  focus_match?: boolean;
  ref: RefInput | null;
  anchor_issue: "ambiguous_match" | "unmatched" | null;
}

export interface CandidateMissing {
  topic: string;
  reason: "no_match" | "budget";
}

export interface CandidateResponse {
  goal: string;
  hard_constraints: string[];
  scope: { source_id: string | null; source_label?: string; project_id?: string | null };
  evidence: CandidateEvidence[];
  missing_evidence: CandidateMissing[];
  coverage: { topic: string; references: number[]; documents: number }[];
  stale_warnings: string[];
  budget: { max_chars: number; used_chars: number };
  meta: { mode: string; model_calls: number; retry_query: string | null; notice: string };
  checked_at: string;
}

export type ReferenceState = "current" | "pending" | "changed" | "unavailable" | "check_failed";

export interface ReviewPreviewTarget {
  location_id: string;
  name: string;
  ext: string;
  path: string;
  page: number | null;
  sheet: string | null;
}

export interface SavedRefMeta extends RefInput {
  name?: string;
  page?: number | null;
  sheet?: string | null;
}

export interface ReviewItem {
  ref: SavedRefMeta;
  name: string;
  current_name: string | null;
  ext: string | null;
  path: string | null;
  state: ReferenceState;
  reason: string | null;
  saved_version_id: string;
  current_version_id: string | null;
  page: number | null;
  sheet: string | null;
  snippet: string | null;
  saved_excerpt_available: boolean;
  saved_snippet: string | null;
  current_preview: ReviewPreviewTarget | null;
}

export interface ScopeIssue {
  code: string;
  message: string;
}

export interface ReviewResponse {
  checked_at: string;
  source_label: string;
  scope_issue: ScopeIssue | null;
  items: ReviewItem[];
  task_id?: string | null;
  current_revision?: number | null;
  stale_revision?: boolean;
}

export interface SavedTaskSummary {
  task_id: string;
  source_id: string | null;
  source_label: string;
  revision: number;
  goal: string;
  next_step_summary: string;
  has_progress: boolean;
  ref_count: number;
  created_at: string;
  updated_at: string;
  saved_at: string;
}

export interface TaskListResponse {
  items: SavedTaskSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface SavedTaskMeta {
  task_id: string;
  source_id: string | null;
  source_label: string;
  revision: number;
  created_at: string;
  updated_at: string;
}

export interface SavedCheckpoint {
  task_id?: string;
  revision: number;
  goal: string;
  hard_constraints: string[];
  progress: string;
  next_step: string;
  evidence_refs: SavedRefMeta[];
  saved_at: string;
}

export interface TaskDetailResponse {
  task: SavedTaskMeta;
  checkpoint: SavedCheckpoint;
  review: ReviewResponse;
}

export interface HistoryResponse {
  task_id: string;
  items: SavedCheckpoint[];
  total: number;
  limit: number;
  offset: number;
}

export interface SaveTaskResponse {
  task_id: string;
  revision: number;
  updated_at: string;
  deduplicated?: boolean;
}

export interface SelectedReference {
  ref: RefInput;
  name: string;
  current_name: string | null;
  ext: string | null;
  path: string | null;
  state: ReferenceState;
  reason: string | null;
  saved_version_id: string;
  current_version_id: string | null;
  page: number | null;
  sheet: string | null;
  snippet: string | null;
  saved_excerpt_available: boolean;
  saved_snippet: string | null;
  current_preview: ReviewPreviewTarget | null;
  includePendingInBrief?: boolean;
}

export interface TextSpanInput {
  start: number;
  end: number;
}

export interface ExtractedField {
  value: string | null;
  quote: string;
  start: number;
  end: number;
}

export interface NumericCandidate {
  quote: string;
  start: number;
  end: number;
  value: string;
  range_high: string | null;
  unit: string | null;
  unit_family: string | null;
  operator: string;
  negated: boolean;
}

export interface CompareSide {
  ref: RefInput;
  source_id: string;
  asset_id: string;
  version_id: string;
  name: string;
  page: number | null;
  sheet: string | null;
  snippet: string;
  entity: ExtractedField | null;
  metric: ExtractedField | null;
  metric_id?: string | null;
  metric_qualifier?: string | null;
  time_scope: ExtractedField | null;
  sample_scope: ExtractedField | null;
  version_relation: ExtractedField | null;
  qualifiers: Record<string, ExtractedField>;
  value: string | null;
  range_high: string | null;
  unit: string | null;
  unit_family: string | null;
  operator: string | null;
  negated: boolean;
  requirement_display: string | null;
  selected_span: ExtractedField | null;
  candidates: NumericCandidate[];
}

export type CompareStatus =
  | "numeric_consistent"
  | "numeric_different"
  | "scope_different"
  | "version_evolution"
  | "possible_conflict"
  | "insufficient_data"
  | "needs_selection";

export interface CompareAssessment {
  status: CompareStatus;
  status_label: string;
  reason_code?: string | null;
  summary: string;
  observations: string[];
  uncertainties: string[];
  technical_notes: string[];
  needs_selection_sides: ("left" | "right")[];
  next_action?: string | null;
  fingerprint: string;
}

export interface CompareResponse {
  task_id: string;
  revision: number;
  focus: string;
  checked_at: string;
  span_base?: "normalized_snippet";
  same_source?: boolean;
  left: CompareSide;
  right: CompareSide;
  assessment: CompareAssessment;
}

export interface CompareInput {
  task_id: string;
  base_revision: number;
  left_ref: RefInput;
  right_ref: RefInput;
  focus: string;
  left_span?: TextSpanInput | null;
  right_span?: TextSpanInput | null;
}

export type DecisionOptionId = "A" | "B";
export type DecisionChoice = DecisionOptionId | "defer";
export type ConstraintKind = "amount" | "duration";
export type ConstraintOperator = "<=" | "<" | ">=" | ">" | "==" | "range";
export type TaxBasis = "included" | "excluded" | "unspecified";
export type RelationMode = "same_metric" | "quote_against_budget";
export type CellStatus = "pass" | "fail" | "needs_verify";

export interface DecisionOptionInput {
  option_id: DecisionOptionId;
  label: string;
  qualitative_notes: string;
}

export interface DecisionConstraintInput {
  constraint_id: string;
  name: string;
  kind: ConstraintKind;
  operator: ConstraintOperator;
  value: string;
  range_high?: string | null;
  unit: string;
  tax_basis: TaxBasis;
  start_event?: string | null;
  scope_note?: string | null;
  source_mode: "user_defined" | "evidence";
  source_ref?: RefInput | null;
  source_span?: TextSpanInput | null;
  confirmed: boolean;
}

export interface DecisionBindingInput {
  option_id: DecisionOptionId;
  constraint_id: string;
  ref: RefInput;
  span?: TextSpanInput | null;
  relation_mode: RelationMode;
  confirmed: boolean;
}

export interface DecisionCellCitation {
  ref: RefInput;
  name: string;
  version_id: string;
  page: number | null;
  sheet: string | null;
  snippet?: string | null;
  relation_mode: RelationMode;
  confirmed: boolean;
}

export interface DecisionCellResult {
  option_id: DecisionOptionId;
  constraint_id: string;
  status: CellStatus;
  status_label: string;
  reason_code: string;
  reason: string;
  next_question: string | null;
  display_value: string;
  extracted: {
    quote?: string;
    start?: number;
    end?: number;
    value: string;
    range_high: string | null;
    unit: string | null;
    unit_family: string | null;
    operator: string;
    negated: boolean;
  } | null;
  selected_span: {
    start: number;
    end: number;
    quote?: string;
    value?: string | null;
  } | null;
  candidates: NumericCandidate[];
  citation: DecisionCellCitation | null;
}

export interface DecisionOptionSummary {
  option_id: DecisionOptionId;
  label: string;
  pass_count: number;
  fail_count: number;
  needs_verify_count: number;
  all_passed: boolean;
  overall_status: "all_passed" | "has_fail" | "has_gaps";
  overall_label: string;
  ordered_summary: string;
}

export interface DecisionEvaluation {
  rule_version: string;
  recommended_option: null;
  summary_text: string;
  both_passed: boolean;
  comparison_note: string | null;
  option_summaries: DecisionOptionSummary[];
  cells: DecisionCellResult[];
  open_questions: string[];
  fingerprint: string;
}

export interface DecisionEvaluateInput {
  task_id: string;
  base_revision: number;
  question: string;
  options: DecisionOptionInput[];
  constraints: DecisionConstraintInput[];
  bindings: DecisionBindingInput[];
}

export interface DecisionEvaluateResponse {
  task_id: string;
  revision: number;
  checked_at: string;
  question: string;
  options: DecisionOptionInput[];
  constraints: DecisionConstraintInput[];
  bindings: DecisionBindingInput[];
  evaluation: DecisionEvaluation;
  fingerprint: string;
}

export interface DecisionCreateInput extends DecisionEvaluateInput {
  request_id: string;
  fingerprint: string;
  choice: DecisionChoice;
  rationale: string;
  next_step: string;
}

export interface DecisionSaveResponse {
  decision_id: string;
  task_id: string;
  task_revision: number;
  choice: DecisionChoice;
  fingerprint?: string;
  created_at: string;
  deduplicated?: boolean;
}

export interface DecisionAffectedItem {
  name: string;
  state: ReferenceState;
  reason: string | null;
  ref: RefInput;
}

export interface DecisionHistoryItem {
  decision_id: string;
  task_id: string;
  task_revision: number;
  rule_version: string;
  fingerprint: string;
  created_at: string;
  recorded: {
    question: string;
    options: DecisionOptionInput[];
    constraints: DecisionConstraintInput[];
    bindings: DecisionBindingInput[];
    evaluation: DecisionEvaluation;
    choice: DecisionChoice;
    rationale: string;
    next_step: string;
  };
  current_evidence_status: {
    checked_at: string;
    needs_review: boolean;
    stale_task_revision: boolean;
    scope_issue: ScopeIssue | null;
    summary: string;
    affected_items: DecisionAffectedItem[];
    items: ReviewItem[];
  };
}

export interface DecisionListResponse {
  task_id: string;
  current_revision: number;
  items: DecisionHistoryItem[];
  total: number;
  limit: number;
  offset: number;
}

export interface ResumeInput {
  message: string;
  task_id?: string | null;
  base_revision?: number | null;
  source_id?: string | null;
  candidate_offset?: number;
  candidate_q?: string | null;
}

export interface ResumeCandidate {
  task_id: string;
  goal: string;
  source_id: string | null;
  source_label: string;
  saved_at: string;
  revision: number;
}

export interface ResumeDecisionSummary {
  decision_id: string;
  task_revision: number;
  created_at: string;
  question: string;
  choice: DecisionChoice | null;
  choice_label: string;
  is_deferred: boolean;
  rationale: string;
  rationale_missing: boolean;
  recorded_next_step: string;
  current_status: {
    checked_at: string | null;
    needs_review: boolean;
    stale_task_revision: boolean;
    scope_issue: ScopeIssue | null;
    summary: string;
    affected_count: number;
  };
}

export interface ResumeEvidenceItem {
  id: string;
  origin: "saved" | "found";
  origin_label: string;
  name: string;
  ext: string | null;
  page: number | null;
  sheet: string | null;
  snippet: string;
  state: "current";
  state_label: string;
  matched_queries: string[];
  model_selected: boolean;
  ref: RefInput;
}

export interface ResumeEvidenceChange {
  origin: "saved" | "found";
  origin_label: string;
  name: string;
  state: ReferenceState;
  state_label: string;
  reason: string | null;
  notice: string;
  saved_version_id: string | null;
  current_version_id: string | null;
  page: number | null;
  sheet: string | null;
  ref: RefInput;
}

export interface ResumeSuggestion {
  source: "local" | "model";
  action: string;
  basis: string;
  evidence_ids: string[];
  insufficient_evidence: boolean;
}

export interface ResumeHistoryEntry {
  revision: number;
  goal: string;
  progress: string;
  next_step: string;
  saved_at: string;
}

export interface ResumeResponse {
  status: "ready" | "partial" | "choose_task" | "no_task";
  mode: "local" | "assisted";
  reason: string | null;
  original_message: string;
  scope: {
    source_id: string | null;
    source_label: string;
    scope_issue?: ScopeIssue | null;
  };
  candidates: ResumeCandidate[];
  candidate_total: number;
  candidate_offset: number;
  has_more_candidates: boolean;
  task: {
    task_id: string;
    source_id: string | null;
    source_label: string;
    revision: number;
    saved_at: string;
    updated_at: string;
  } | null;
  checkpoint: {
    goal: string;
    hard_constraints: string[];
    progress: string;
    has_progress: boolean;
    next_step: string;
    has_next_step: boolean;
    saved_at: string;
    draft_notice: string;
  } | null;
  history: ResumeHistoryEntry[];
  decisions: ResumeDecisionSummary[];
  decisions_total: number;
  evidence: ResumeEvidenceItem[];
  evidence_changes: ResumeEvidenceChange[];
  gaps: string[];
  suggestion: ResumeSuggestion | null;
  checked_at: string;
  stats: {
    elapsed_ms: number;
    retrieval_calls: number;
    model_calls: number;
    queries_tried: string[];
    found_new_count: number;
    saved_ref_count: number;
    current_evidence_count: number;
    changed_ref_count: number;
  };
}

// ---------------------------------------------------------------- Beta 5.1 多对话与流式查证

export interface ConversationLinkedTask {
  task_id: string;
  goal: string;
  revision: number;
  source_id: string | null;
  source_label: string;
}

export interface ConversationSummary {
  conversation_id: string;
  title: string;
  pinned: boolean;
  pinned_at: string | null;
  linked_task_id: string | null;
  linked_task: ConversationLinkedTask | null;
  source_id: string | null;
  message_count: number;
  created_at: string;
  updated_at: string;
  last_message_at: string | null;
}

export interface ConversationListResponse {
  items: ConversationSummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface CitationAlsoIn {
  source_id: string | null;
  source_label: string;
  version_id: string;
  ref: RefInput;
}

export interface ConversationCitation {
  n: number;
  origin: "saved" | "found";
  source_id: string | null;
  source_label: string;
  name: string;
  ext: string;
  page: number | null;
  sheet: string | null;
  excerpt: string;
  state: ReferenceState;
  notice: string | null;
  reason: string | null;
  also_in: CitationAlsoIn[];
  model_selected: boolean;
  ref: RefInput;
}

export interface ConversationBlock {
  kind: "progress" | "fact" | "inference" | "suggestion" | "notice";
  label: string;
  content: string;
  citations: number[];
}

export interface ConversationClarification {
  kind: "choose_task" | "ambiguous_scope";
  message: string;
  original_message?: string;
  candidates: Array<{
    task_id?: string;
    goal?: string;
    source_id: string | null;
    source_label?: string;
    label?: string;
    saved_at?: string;
    revision?: number;
  }>;
  candidate_total?: number;
}

export interface UsageByModel {
  model: string;
  tier: "main" | "fast" | string;
  calls: number;
  input_tokens: number;
  output_tokens: number;
  estimated_cost: number;
}

export interface UsageSummary {
  calls: number;
  input_tokens: number;
  output_tokens: number;
  estimated_cost: number;
  models_used: string[];
  by_model: UsageByModel[];
}

export interface TraceStep {
  kind: string;
  tool: string;
  status: string;
  summary: string;
  hits: number;
  elapsed_ms: number;
  query?: string;
  docs?: string[];
  memory_code?: string;
  memory_state?: "recalled" | "used" | "skipped" | string;
  title?: string;
  reason?: string;
}

export interface ExcludedSource {
  name: string;
  state: string;
  reason: string;
  notice: string;
}

export interface TraceVerification {
  passed: number;
  blocked: number;
  repair_attempted: boolean;
  issues: Array<{ kind: string; detail: string }>;
}

export interface TraceSummary {
  trace_id: string;
  execution_mode: string;
  doc_count: number;
  steps_count: number;
  excluded_count: number;
  excluded_draft_count: number;
  memory_recalled_count: number;
  memory_used_count: number;
  verified_passed: number;
  verified_blocked: number;
  verified_total: number;
  has_blocked: boolean;
}

export interface TurnTraceDetail {
  trace_id: string;
  conversation_id: string;
  message_id: string | null;
  request_id: string;
  execution_mode: string;
  steps: TraceStep[];
  excluded_sources: ExcludedSource[];
  verification: TraceVerification;
  usage: UsageSummary;
  trace_summary: TraceSummary;
  created_at: string;
}

export interface PlanPreview {
  plan_id: string;
  request_id: string;
  message: string;
  scope_label: string;
  steps: string[];
  pinned_constraints: string[];
  expected_model_calls: number;
  uses_cloud: boolean;
  status: string;
}

export interface ConversationMessage {
  message_id: string;
  conversation_id: string;
  seq: number;
  role: "user" | "assistant";
  request_id: string | null;
  reply_to_message_id: string | null;
  status: "completed" | "needs_clarification" | "cancelled" | "error" | "invalidated";
  mode: "local" | "assisted";
  scope: {
    source_id: string | null;
    source_label: string;
    scope_issue?: ScopeIssue | null;
  };
  content: string;
  blocks: ConversationBlock[];
  gaps: string[];
  clarification: ConversationClarification | null;
  citations: ConversationCitation[];
  invalidated_citations: Array<{
    n?: number;
    origin?: string;
    name: string;
    state: ReferenceState;
    reason?: string | null;
    notice: string;
    ref?: RefInput;
  }>;
  memories?: RecalledMemory[];
  used_memory_ids?: string[];
  created_memories?: MemorySummary[];
  maintenance_actions?: MaintenanceAction[];
  usage_summary?: UsageSummary | null;
  trace_summary?: TraceSummary | null;
  stats: {
    model_calls: number;
    retrieval_calls: number;
    elapsed_ms: number;
  };
  created_at: string;
  updated_at: string;
}

export interface ConversationMessagesResponse {
  conversation: ConversationSummary;
  items: ConversationMessage[];
  next_cursor: string | null;
  has_more: boolean;
}

export interface TurnStreamInput {
  request_id: string;
  text: string;
  task_id?: string | null;
  base_revision?: number | null;
  reply_to_message_id?: string | null;
  execution_mode?: "auto" | "direct" | "plan_first";
}

export interface TurnSseEvent {
  seq: number;
  event: "started" | "progress" | "evidence" | "block" | "done" | "cancelled" | "error" | "plan_preview" | "trace_step";
  conversation_id: string;
  request_id: string;
  user_message_id?: string;
  replayed?: boolean;
  stage?: string;
  message?: ConversationMessage | string;
  citations?: ConversationCitation[];
  invalidated_citations?: ConversationMessage["invalidated_citations"];
  index?: number;
  block?: ConversationBlock;
  code?: string;
  usage_summary?: UsageSummary;
  plan?: PlanPreview;
  step?: TraceStep;
}

export interface CitationReviewResult {
  checked_at: string;
  state: ReferenceState;
  reason: string | null;
  notice: string | null;
  name?: string;
  current_name?: string | null;
  ext?: string | null;
  path: string | null;
  page?: number | null;
  sheet?: string | null;
  snippet: string | null;
  ref: RefInput;
}

export type MemoryCategory = "preference" | "task_decision" | "source_note" | "entity_link";
export type MemoryScopeType = "global" | "task" | "topic";
export type MemoryStatus = "candidate" | "active" | "needs_review" | "archived" | "deleted";

export interface MemorySource {
  memory_source_id: string;
  revision: number;
  source_kind: "user_input" | "conversation_message" | "task_revision" | "decision" | "document_ref";
  conversation_id: string | null;
  message_id: string | null;
  task_id: string | null;
  task_revision: number | null;
  decision_id: string | null;
  ref: RefInput | null;
  doc_name: string | null;
  excerpt: string;
  path?: string | null;
  ext?: string | null;
  page?: number | null;
  sheet?: string | null;
  current_preview?: ReviewPreviewTarget | null;
  is_historical?: boolean;
  local_only: boolean;
  state: string;
  reason: string | null;
  created_at: string;
}

export interface MemoryVersion {
  version_id: string;
  revision: number;
  title: string;
  content: string;
  scope_type: MemoryScopeType;
  scope_task_id: string | null;
  scope_topic: string;
  why_remembered: string;
  change_reason: string;
  actor: string;
  created_at: string;
}

export interface MemoryDiff {
  from_revision: number;
  to_revision: number;
  before: string;
  after: string;
  title_changed: boolean;
}

export interface MemorySummary {
  memory_id: string;
  category: MemoryCategory;
  category_label: string;
  memory_layer?: "user" | "project_memory" | string;
  superseded_by?: string | null;
  last_recalled_at?: string | null;
  title: string;
  content: string;
  why_remembered: string;
  scope_type: MemoryScopeType;
  scope_task_id: string | null;
  scope_topic: string;
  scope_label: string;
  use_cases: string[];
  status: MemoryStatus;
  status_label: string;
  locked: boolean;
  user_edited: boolean;
  auto_override_paused: boolean;
  user_confirmed: boolean;
  current_revision: number;
  created_by: string;
  updated_by: string;
  source_summary: string;
  last_verified_at: string | null;
  verify_state: string;
  verify_reason: string | null;
  deleted_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface MemoryDetail extends MemorySummary {
  has_local_only: boolean;
  sources: MemorySource[];
  versions: MemoryVersion[];
  diff: MemoryDiff | null;
  events: Array<{
    event_id: string;
    event_type: string;
    actor: string;
    reason: string;
    created_at: string;
  }>;
  relations: Array<{
    relation_id: string;
    from_memory_id: string;
    to_memory_id: string;
    relation_type: string;
    note: string;
    created_at: string;
  }>;
}

export interface MemoryListResponse {
  items: MemorySummary[];
  total: number;
  limit: number;
  offset: number;
}

export interface SkillSummary {
  skill_id: string;
  slug: string;
  name: string;
  description: string;
  trigger_keywords: string[];
  prompt_template: string;
  allowed_tools: string[];
  scope_type: string;
  scope_task_id: string | null;
  is_builtin: boolean;
  enabled: boolean;
  usage_count: number;
  created_at: string;
  updated_at: string;
}

export interface SkillListResponse {
  items: SkillSummary[];
  total: number;
}

export interface MemoryMarkdownView {
  markdown: string;
  generated_at: string;
  counts: Record<string, number>;
}

export type ArtifactFormat = "comparison_xlsx" | "comparison_md" | "timeline_md" | "brief_html";

export interface ArtifactExportResult {
  format: ArtifactFormat;
  filename: string;
  media_type: string;
  encoding: "utf-8" | "base64";
  content_text?: string;
  content_base64?: string;
  generated_at: string;
  conversation_id: string;
  message_id: string;
  summary: {
    citations: number;
    gaps: number;
    verification: Record<string, unknown>;
  };
}

export interface RoutineTemplate {
  routine_kind: string;
  name: string;
  description: string;
  schedule_cron: string;
  read_only: boolean;
}

export interface RoutineListResponse {
  templates: RoutineTemplate[];
  items: Array<Record<string, unknown>>;
}

export interface McpToolInfo {
  name: string;
  description: string;
  read_only: boolean;
  allow_cloud: boolean;
  requires_approval: boolean;
  timeout_s: number;
  server: string;
}

export interface McpInvokeResult {
  executed: boolean;
  status: "ok" | "pending_approval" | "blocked" | "timeout" | "error";
  tool: string;
  result?: unknown;
  approval?: {
    approval_id: string;
    tool: string;
    server?: string;
    read_only?: boolean;
    allow_cloud?: boolean;
    timeout_s?: number;
    risk?: string;
    args_summary?: Record<string, string>;
    message?: string;
  };
  reason?: string;
  error?: string;
}

export interface RecalledMemory {
  id: string;
  memory_id: string;
  revision?: number;
  category: MemoryCategory;
  category_label: string;
  memory_layer?: string;
  title: string;
  content: string;
  why_remembered: string;
  scope_type: MemoryScopeType;
  scope_label: string;
  source_summary: string;
  user_confirmed: boolean;
  locked: boolean;
  verify_state: string;
  source_warning: string | null;
  local_only: boolean;
  used?: boolean;
}

export interface ConversationDeletePreview {
  conversation_id: string;
  derived_auto_count: number;
  standalone_user_count: number;
  derived_auto: MemorySummary[];
  standalone_user: MemorySummary[];
  followups?: { total: number; active: number };
}

export interface MaintenanceStatus {
  enabled: boolean;
  paused_at: string | null;
  updated_at: string;
  pending_events: number;
  unresolved_conflicts: number;
}

export interface MaintenanceAction {
  action_id: string;
  event_id: string | null;
  memory_id: string | null;
  action_type: "created" | "updated" | "merged" | "conflict" | "deactivated" | "skipped";
  summary: string;
  before_revision: number | null;
  after_revision: number | null;
  before_content: string | null;
  after_content: string | null;
  proposed: {
    doc_name?: string;
    new_title?: string;
    after_content?: string;
    scope_topic?: string;
  };
  resolved: boolean;
  resolution: string | null;
  undone: boolean;
  created_at: string;
  resolved_at: string | null;
  undone_at: string | null;
}

// ---------------------------------------------------------------- Beta 5.4B 应用内跟进

export type FollowupStatus = "active" | "paused" | "resolved" | "cancelled" | "expired";
export type FollowupCardState = "found" | "following" | "unverified" | "paused" | "cancelled" | "expired" | "resolved";

export interface FollowupEvidence {
  ref: RefInput | null;
  doc_name: string | null;
  excerpt: string | null;
  page: number | null;
  sheet: string | null;
  heading: string | null;
  snippet: string | null;
  finding_id?: string;
  evidence_index?: number;
}

export interface FollowupFinding {
  finding_id: string;
  followup_id: string;
  state: "ready" | "candidate" | "resolved" | "dismissed" | "invalidated";
  prev_state: string | null;
  silence_reason: string | null;
  summary: string;
  evidence: FollowupEvidence[];
  pending: string[];
  blockers: string[];
  provisional: boolean;
  model: Record<string, unknown>;
  depends: Record<string, unknown>;
  version_id: string;
  observed_at: string;
  feedback: "resolved" | "dismissed" | "wrong_link" | null;
  review_state: string | null;
  review_attempts: number;
  review_error: string | null;
  review_next_at: string | null;
  pending_reason: string | null;
  can_retry: boolean;
  seen_at: string | null;
  created_at: string;
  updated_at: string;
}

export interface FollowupCard {
  followup_id: string;
  title: string;
  subject: string;
  qualifiers: string[];
  gap_text: string;
  question_text: string;
  origin_kind: string;
  status: FollowupStatus;
  card_state: FollowupCardState;
  status_label: string;
  stopped_reason: string | null;
  stopped_reason_label: string | null;
  conversation_id: string | null;
  message_id: string | null;
  task_id: string | null;
  conversation_title: string | null;
  due_at: string | null;
  completion: Record<string, unknown>;
  scope_type: string;
  scope_source_id: string | null;
  unread_count: number;
  had_wrong_link: boolean;
  pending_reason: string | null;
  can_retry: boolean;
  retry_finding_id: string | null;
  background_work: boolean;
  can_reopen?: boolean;
  primary: FollowupFinding | null;
  others: FollowupFinding[];
  findings_total: number;
  created_at: string;
  updated_at: string;
  resolved_at: string | null;
}

export interface FollowupState {
  enabled: boolean;
  baseline_at: string | null;
  paused_at: string | null;
  last_run_at: string | null;
  last_error: string | null;
}

export interface FollowupOverviewResponse {
  items: FollowupCard[];
  total: number;
  limit: number;
  next_cursor: string | null;
  unread_total: number;
  counts: {
    total: number;
    unread: number;
    new: number;
    active: number;
    paused: number;
    ended: number;
  };
  state: FollowupState;
  checked_at: string;
}

export interface FollowupSuggestion {
  text: string;
  subject: string;
  qualifiers: string[];
  example: string;
}

export interface FollowupCreateInput {
  conversation_id?: string | null;
  message_id?: string | null;
  task_id?: string | null;
  gap_text: string;
  question_text?: string;
  subject: string;
  qualifiers: string[];
  scope_type?: "task" | "source" | "all";
  scope_source_id?: string | null;
  due_at?: string | null;
  completion?: { once?: boolean } & Record<string, unknown>;
  idempotency_key?: string | null;
}

export interface FollowupDetail {
  followup_id: string;
  conversation_id: string | null;
  message_id: string | null;
  task_id: string | null;
  gap_text: string;
  question_text: string;
  subject: string;
  qualifiers: string[];
  status: FollowupStatus;
  stopped_reason: string | null;
  completion: Record<string, unknown>;
  depends: Record<string, unknown>;
  revision: number;
  findings: FollowupFinding[];
  created_at: string;
  updated_at: string;
}

export interface FindingEvidenceVerifyResult {
  checked_at: string;
  finding_id: string;
  evidence_index: number;
  state: ReferenceState;
  reason: string | null;
  notice: string | null;
  name: string | null;
  current_name: string | null;
  ext?: string | null;
  path: string | null;
  page?: number | null;
  sheet?: string | null;
  snippet: string | null;
  ref: RefInput | null;
  finding_state: string | null;
  followup_status: FollowupStatus | null;
}
