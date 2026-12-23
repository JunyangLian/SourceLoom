import { isTauri } from "./tauri";

export interface ScanRun {
  run_id: string;
  state: "running" | "done" | "failed";
  files_seen: number;
  files_new: number;
  files_updated: number;
  files_moved: number;
  files_missing: number;
  errors: number;
  message: string | null;
  started_at: string;
  finished_at: string | null;
}

export interface SourceStats {
  counts: Record<string, number>;
  available: number;
  selected?: number;
  discovered?: number;
  stale: number;
  missing: number;
  offline: number;
  last_run: ScanRun | null;
}

export interface SourceParseProgress {
  total: number;
  parsed: number;
  failed: number;
  empty: number;
  pending: number;
  locked: number;
  unsupported: number;
}

export interface Source {
  source_id: string;
  root_uri: string;
  label: string;
  state: "active" | "paused";
  health: string;
  last_scan_at: string | null;
  l0_completed_at: string | null;
  excludes: string;
  selection_mode?: boolean;
  kind?: string;
  stats: SourceStats;
  parse: SourceParseProgress;
  scanning: boolean;
}

export interface InventoryFile {
  location_id: string;
  asset_id: string;
  name: string;
  path: string;
  rel_path: string;
  ext: string;
  size: number;
  mtime: string | null;
  selected: boolean;
  selected_at: string | null;
  first_seen_at: string | null;
  status: "discovered" | "queued" | "ingested" | "failed";
  version_id: string | null;
  version_state: string | null;
  chars: number;
  message: string | null;
  job_id: string | null;
  job_stage: string | null;
}

export interface Activity {
  collected?: string[];
  pending: number;
  updates: number;
  recent: { location_id: string; name: string; path: string; ext: string; label: string }[];
}

export interface InventoryFiles {
  items: InventoryFile[];
  total: number;
  limit: number;
  offset: number;
}

export interface InventoryFacets {
  exts: { ext: string; count: number }[];
  dirs: { dir: string; count: number }[];
  summary: { total: number; selected: number; discovered: number };
}

export interface VersionSide {
  asset_id: string;
  location_id: string | null;
  name: string | null;
  path: string | null;
  date: string | null;
  size: number;
  version_id: string | null;
  is_current: boolean;
  version_state: string | null;
  selected: boolean;
  parse_state: string | null;
  chars: number;
}

export interface VersionCandidate {
  candidate_id: string;
  source_id: string;
  kind: "overwrite" | "similar";
  state: string;
  resolution: string | null;
  similarity: number | null;
  reason: string | null;
  error: string | null;
  created_at: string;
  updated_at: string;
  left: VersionSide;
  right: VersionSide;
  latest_disk: VersionSide;
  kb_current: VersionSide;
  has_preview: boolean;
  diff?: VersionDiff;
}

export interface VersionDiff {
  fingerprint?: string;
  available: boolean;
  reason?: string;
  summary?: {
    left_chunks: number;
    right_chunks: number;
    shared: number;
    removed: number;
    added: number;
    modified: number;
  };
  added?: { chunk_id: string | null; page: number | null; text: string }[];
  removed?: { chunk_id: string | null; page: number | null; text: string }[];
  modified?: {
    similarity: number;
    left: { chunk_id: string | null; page: number | null; text: string };
    right: { chunk_id: string | null; page: number | null; text: string };
  }[];
}

export interface OriginUpdate {
  candidate_id: string;
  kind: "origin_update";
  state: string;
  reason: string | null;
  error: string | null;
  created_at: string;
  updated_at: string;
  origin: {
    origin_id: string;
    path: string;
    name: string;
    state: string;
    baseline: { size: number; mtime: string | null };
    last_checked_at: string | null;
    last_change_at: string | null;
    last_error: string | null;
  } | null;
  left: VersionSide;
  right: VersionSide;
  has_diff: boolean;
  diff?: VersionDiff;
}

export interface SpriteRecentItem {
  location_id: string;
  asset_id: string;
  name: string;
  path: string;
  ext: string;
  size: number;
  status: "pending" | "processing" | "searchable" | "failed";
  selected?: boolean;
  message: string | null;
  chars: number;
  snippet: string;
  collected_at: string;
  version_id: string | null;
}

export interface IngestRecord {
  record_id: string;
  asset_id: string;
  location_id: string | null;
  name: string;
  path: string | null;
  library_id: string | null;
  library_name: string | null;
  status: "success" | "failed" | "processing";
  message: string | null;
  chars: number;
  created_at: string;
}

export interface SearchItem {
  location_id: string;
  asset_id: string;
  name: string;
  path: string;
  directory: string;
  rel_path: string;
  ext: string;
  size: number;
  mtime: string | null;
  availability: string;
  index_level: string;
  semantic: boolean;
  match: "name" | "content" | "both" | "semantic";
  snippet: string | null;
  page: number | null;
  sheet: string | null;
  bbox: number[][] | null;
  range:
    | { kind: "page"; page: number }
    | { kind: "text"; startOffset: number; endOffset: number }
    | null;
  stale: boolean;
  source_id: string;
  source_label: string;
  family_id?: string | null;
  family_size?: number;
  family_title?: string;
  version_label?: string | null;
  matched_folder?: string | null;
  weak?: boolean;
  family_versions?: {
    asset_id: string;
    location_id: string | null;
    path: string | null;
    name: string | null;
    rel_path?: string | null;
    version_label: string;
  }[];
}

export interface SearchResponse {
  query: string;
  total: number;
  strong: number;
  items: SearchItem[];
  index_level: string;
  content_hits: number;
  truncated: boolean;
  stale: boolean;
  rewritten: string | null;
  vector_used: boolean;
  vector_model: string | null;
  vector_error: string | null;
}

export interface AgentCitation {
  n: number;
  location_id: string;
  asset_id: string;
  name: string;
  rel_path: string | null;
  ext: string;
  page: number | null;
  range: SearchItem["range"];
  snippet: string | null;
  sub: number;
}

export interface AgentFile {
  name: string;
  rel_path: string | null;
  ext: string;
  location_id: string;
  cited: number;
}

export interface AgentPlanEvent {
  type: "plan";
  sub_questions: { question: string; queries: string[] }[];
  /** 追问被改写后的独立问题；未改写时为 null。 */
  rewritten?: string | null;
  mode: "model" | "fallback";
}

export interface AgentStepEvent {
  type: "step";
  id: number;
  tool: "search" | "read" | "pack";
  label: string;
  sub: number;
}

export interface AgentStepDoneEvent {
  type: "step_done";
  id: number;
  summary: string;
  ms: number;
  count: number;
}

export interface AgentEvidence {
  n: number;
  cite: number | null;
  location_id: string;
  name: string;
  rel_path: string | null;
  ext: string;
  page: number | null;
  range: SearchItem["range"];
  snippet: string | null;
  sub: number;
}

export interface SmartSession {
  session_id: string;
  source_id: string | null;
  title: string;
  revision: number;
  updated_at: string;
}
export interface SmartCondition {
  kind: "format" | "exclude_format" | "year" | "language" | "term" | "method" | "paper" | "exclude" | "avoid_method" | "prefer";
  hints?: string[];
  label: string;
}
export interface SmartHit {
  location_id: string;
  asset_id: string;
  version_id: string;
  name: string;
  path: string;
  ext: string;
  level: "full" | "partial" | "related";
  missing: number[];
  clipped: boolean;
  status_conflicts?: { index: number; reason: string; match: string; snippet: string }[];
  evidence: { hint?: boolean; conflict?: boolean; conflict_reason?: string; index: number; chunk_id: string;
    snippet: string; match: string; offset: number; page: number | null; sheet: string | null }[];
}
export interface SmartSearchTiming {
  parse_ms: number;
  verify_ms: number;
  persist_ms: number;
  server_total_ms: number;
  used_model?: boolean;
  fallback_code?: string | null;
}
export interface SmartResult extends Omit<SmartSession, "title"> {
  turns: { text: string; conditions: SmartCondition[]; interpretation?: string }[];
  items: SmartHit[];
  checked: number;
  limited: boolean;
  chunk_limit: number;
  timing?: SmartSearchTiming;
}

export interface TaskInput {
  goal: string;
  hard_constraints: string[];
  source_id?: string;
  project_id?: string;
  max_chars?: number;
}
export interface SavedTask {
  task_id: string;
  goal: string;
  hard_constraints: string[];
  project_id: string | null;
  source_id: string | null;
  mcp_enabled: boolean;
  max_chars: number;
  revision: number;
  updated_at: string;
}
export type TaskRef = { location_id: string; version_id: string; chunk_id: string };
export interface DecisionInput {
  decision: string;
  rationale: string;
  next_step: string;
  references: TaskRef[];
  revision: number;
}
export interface TaskDecision {
  decision_id: string;
  goal: string;
  decision: string;
  rationale: string;
  next_step: string;
  created_at: string;
  evidence_refs: (TaskRef & {
    name: string; page: number | null; sheet: string | null;
    state: "current" | "pending" | "changed" | "unavailable";
  })[];
}
export interface TaskContext {
  coverage?: { topic: string; references: number[]; documents: number }[];
  goal: string;
  hard_constraints: string[];
  scope: { project_id: string | null; source_id: string | null };
  evidence: {
    n: number; location_id: string; asset_id: string; version_id: string;
    chunk_id: string; name: string; ext: string; path: string;
    page: number | null; sheet: string | null; snippet: string;
    topics: string[]; pending_update: boolean;
  }[];
  missing_evidence: { topic: string; reason: "budget" | "no_match" }[];
  stale_warnings: string[];
  budget: { used_chars: number; max_chars: number };
  meta: { notice: string; retry_query?: string | null };
}

export interface AgentAnswerEvent {
  verification_warnings?: { kind: string; detail: string }[];
  type: "answer";
  mode: "model" | "fallback";
  /** 降级时的说明；模型正常作答时为 null。 */
  note: string | null;
  answer: [string, string][];
  citations: AgentCitation[];
  evidence: AgentEvidence[];
  gaps: string[];
  conflicts: string[];
  files: AgentFile[];
}

export interface AgentDoneEvent {
  type: "done";
  usage: { steps: number; reads: number; chars: number; ms: number; model_calls: number };
}

export type AgentEvent =
  | AgentPlanEvent
  | AgentStepEvent
  | AgentStepDoneEvent
  | AgentAnswerEvent
  | AgentDoneEvent
  | { type: "error"; message: string };

export interface IndexFreshness {
  stale: boolean;
  stale_files: number;
  pending_jobs: number;
  failed_jobs: number;
  sources: {
    source_id: string;
    label: string;
    state: string;
    last_scan_at: string | null;
    last_indexed_at: string | null;
    stale_files: number;
    pending_jobs: number;
    failed_jobs: number;
    stale: boolean;
  }[];
}

export interface IndexJob {
  job_id: string;
  source_id: string;
  version_id: string;
  asset_id: string;
  stage: "l1" | "l2";
  status: string;
  attempts: number;
  error: string | null;
  updated_at: string;
  path: string | null;
  ext: string;
  name: string | null;
}

export interface MaintenanceInfo {
  jobs: Record<string, number>;
  chunks: number;
  artifacts: number;
  db_bytes: number;
  running: {
    running: boolean;
    kind: string | null;
    source_id: string | null;
    started_at: string | null;
    message: string | null;
  };
  budget: {
    date: string;
    l1_used: number;
    l1_limit: number;
    l2_used: number;
    l2_limit: number;
    knowledge_used: number;
    knowledge_limit: number;
  };
  vectors: number;
  vector_skipped?: number;
  embedding: {
    provider: "none" | "openai" | "ollama";
    base_url: string;
    model: string;
    allow_cloud: boolean;
    top_k: number;
    has_key: boolean;
    last_error: string | null;
  };
  knowledge: {
    summaries: number;
    entities: number;
    relations: number;
    questions: number;
    pending: number;
    failed: number;
    jobs: Record<string, number>;
    budget: {
      date: string;
      l1_used: number;
      l1_limit: number;
      l2_used: number;
      l2_limit: number;
      knowledge_used: number;
      knowledge_limit: number;
    };
  };
}

export interface IngestSettings {
  profile: "quiet" | "balanced" | "fast";
  paused: boolean;
  auto_parse: boolean;
  profiles: { key: "quiet" | "balanced" | "fast"; label: string }[];
}

export interface UpdateActivity {
  name: string | null;
  path: string;
  source_id: string;
  source_label: string;
  stage: "L1" | "L2";
  state: string;
  quality: string | null;
  chars: number;
  created_at: string;
}

export interface UpdateFailure {
  job_id: string;
  name: string | null;
  path: string;
  source_id: string;
  source_label: string;
  stage: string;
  attempts: number;
  error: string | null;
  updated_at: string;
}

export interface UpdateOverview {
  auto_parse: boolean;
  paused: boolean;
  profile: "quiet" | "balanced" | "fast";
  watcher_running: boolean;
  watch_enabled: boolean;
  last_sync_at: string | null;
  summary: {
    pending_l1: number;
    pending_l2: number;
    parsed_24h: number;
    failed: number;
    sources: number;
    awaiting_policy: number;
  };
  recent: UpdateActivity[];
  failures: UpdateFailure[];
  generated_at: string;
}

export type ContentPolicy = "deep_parse" | "standard_parse" | "metadata_only" | "exclude_content";

export interface InventoryFileType {
  ext: string;
  label: string;
  count: number;
  bytes: number;
  effective_count: number;
  effective_bytes: number;
  system_excluded_count: number;
  system_excluded_bytes: number;
  count_pct: number;
  bytes_pct: number;
  category: string;
  recommended_policy: ContentPolicy;
  selected_policy: ContentPolicy | null;
  confidence: "high" | "medium" | "low";
  reasons: string[];
  subcategories: Record<string, number>;
  samples: { path: string; size: number }[];
}

export interface InventoryFileTypes {
  items: InventoryFileType[];
  policies: Record<string, ContentPolicy>;
  confirmed: boolean;
  total_files: number;
  total_bytes: number;
  effective_files: number;
  effective_bytes: number;
  system_excluded_files: number;
  system_excluded_bytes: number;
  generated_at: string;
  rules_version: string;
}

export type ExternalPreset = "codex" | "claude_code" | "deepseek" | "custom";
export type ExternalTransport = "mcp" | "http";

export interface ExternalClient {
  client_id: string;
  name: string;
  preset: ExternalPreset;
  preset_label: string;
  preset_hint: string;
  transport: ExternalTransport;
  transport_label: string;
  state: string;
  project_id: string;
  project_name: string;
  project_kind: "global" | "standard" | "";
  created_at: string;
  last_test_at: string | null;
  last_status: "ok" | "failed" | null;
  last_error: string | null;
  call_count: number;
  last_call_at: string | null;
}

export interface ExternalClientConfig {
  client_id: string;
  name: string;
  preset: ExternalPreset;
  transport: ExternalTransport;
  project_id: string;
  project_name: string;
  mcp: {
    command: string;
    args: string[];
    cwd: string | null;
    env: Record<string, string>;
    snippet: string;
  } | null;
  http: {
    base_url: string;
    authorization: string;
    endpoints: { method: string; path: string; description: string }[];
  } | null;
  notes: string[];
}

export type ParseResultStatus =
  | "ok"
  | "failed"
  | "empty"
  | "pending"
  | "locked"
  | "unsupported"
  | "metadata_only";

export interface ParseResultItem {
  location_id: string;
  version_id: string;
  name: string;
  path: string;
  rel_path: string;
  ext: string;
  size: number;
  status: ParseResultStatus;
  stage: "L1" | "L2" | "L1+L2" | null;
  chars: number;
  pages: number;
  quality: string | null;
  message: string | null;
  error: string | null;
  attempts: number;
  updated_at: string | null;
}

export interface ParseResults {
  source_id: string;
  summary: {
    total: number;
    parsed: number;
    failed: number;
    empty: number;
    pending: number;
    locked: number;
    unsupported: number;
    metadata_only: number;
  };
  items: ParseResultItem[];
  total: number;
  limit: number;
  offset: number;
  generated_at: string;
}

export interface DocumentText {
  location_id: string;
  name: string;
  path: string;
  rel_path: string;
  ext: string;
  chars: number;
  truncated: boolean;
  text: string;
}

/** 版式还原译文：译文覆盖层里的一个条目（坐标单位为 PDF 点）。 */
export interface FacsimileItem {
  rect: number[];
  text: string;
  orig: string;
  mark: string;
  indent: number;
}

/** 版式还原译文：原页上的一个文字块（整块去字后由译文覆盖）。 */
export interface FacsimileUnit {
  rect: number[];
  size: number;
  bold: boolean;
  color: string;
  align: string;
  items: FacsimileItem[];
}

/** 版式还原译文：一页的版面数据。 */
export interface FacsimilePage {
  number: number;
  width: number;
  height: number;
  units: FacsimileUnit[];
}

/** 版式还原译文的进度与结果。 */
export interface FacsimileStatus {
  location_id: string;
  state: "idle" | "running" | "done" | "error";
  stage: "layout" | "translate" | null;
  done: number;
  total: number;
  percent?: number;
  message: string | null;
  page_count: number;
  translated_pages: number;
  model: string | null;
  pages: FacsimilePage[];
}

export interface TranslationSettings {
  backend: "mt" | "llm";
  direction: "auto" | "zh-en" | "en-zh";
}

export interface TranslateModelStatus {
  pair: string;
  state: "missing" | "downloading" | "ready" | "error";
  progress: number;
  bytes: number;
  error: string | null;
}

export interface TranslateEngineStatus {
  available: boolean;
  message: string | null;
}

export type TranslatePair = "zh-en" | "en-zh";

export interface ExternalTestResult {
  client_id: string;
  ok: boolean;
  status: "ok" | "failed";
  message: string;
  latency_ms: number;
}

export interface FullCoverageSource {
  source_id: string;
  label: string;
  root_uri: string;
  created_at: string;
  l0_completed_at: string | null;
  l1_completed_at: string | null;
  l2_completed_at: string | null;
  full_coverage_at: string | null;
  full_coverage_seconds: number | null;
}

export interface FullCoverage {
  complete: boolean;
  started_at: string | null;
  completed_at: string | null;
  time_to_full_coverage_seconds: number | null;
  elapsed_seconds: number | null;
  l0_complete: boolean;
  l1_complete: boolean;
  l2_complete: boolean;
  l0_completed_at: string | null;
  l1_completed_at: string | null;
  l2_completed_at: string | null;
  l0_seconds: number | null;
  l1_seconds: number | null;
  l2_seconds: number | null;
  pending_l1: number;
  pending_l2: number;
  failed: number;
  ocr_failed: number;
  unsupported: number;
  excluded: number;
  sources: FullCoverageSource[];
}

export interface OverviewStats {
  files: { available: number; missing: number; offline: number; stale: number };
  by_ext: { ext: string; count: number }[];
  sources: {
    source_id: string;
    label: string;
    root_uri: string;
    state: string;
    health: string;
    last_scan_at: string | null;
    l0_completed_at: string | null;
    l1_completed_at: string | null;
    l2_completed_at: string | null;
    full_coverage_at: string | null;
    available: number;
    stale: number;
  }[];
  coverage: {
    directory_level: string;
    directory_indexed: number;
    content_level: string;
    content_indexed: number;
    content_pending: number;
    content_empty: number;
    content_failed: number;
    content_locked: number;
    content_unsupported: number;
    low_quality: number;
    ocr_indexed: number;
    ocr_empty: number;
    ocr_failed: number;
    ocr_locked: number;
    ocr_pending: number;
    mixed_pdf: number;
    ocr_policy: "windows" | "rapidocr";
    ocr_available: boolean;
    ocr_engine: string;
    ocr_languages: string[];
    ocr_message: string | null;
  };
  maintenance: MaintenanceInfo;
  derived: {
    entities_stale: boolean;
    topics_stale: boolean;
    entities_built: boolean;
    topics_built: boolean;
    statement: string;
  };
  ingest: IngestSettings;
  full_coverage: FullCoverage;
}

export interface Citation {
  n: number;
  chunk_id: string;
  asset_id: string;
  location_id: string;
  name: string;
  path: string;
  page: number | null;
  sheet: string | null;
  snippet: string;
  ocr: boolean;
  semantic: boolean;
  version_id: string;
  mtime: string | null;
  bbox: number[][] | null;
  family_id?: string | null;
  family_size?: number;
  family_title?: string;
  version_label?: string | null;
  sources?: {
    asset_id: string;
    location_id: string | null;
    path: string | null;
    name: string | null;
    version_label: string;
  }[];
}

export interface RetrievalPlan {
  intent: string;
  label: string;
  intent_hint?: string | null;
  budget: number;
  per_family: number;
  per_asset: number;
  min_families: number;
  output_mode: string;
  deduplicate_by: string[];
  required_coverage: string[];
  reason: string;
  candidates?: number;
  used?: number;
  families?: number;
  facets?: { name: string; covered: boolean }[];
  missing?: string[];
  reranked?: boolean;
  rerank_kept?: number;
  rerank_empty?: boolean;
  rerank_error?: string | null;
  knowledge_used?: number;
  summary_sources?: number;
  relation_sources?: number;
  faq_sources?: number;
  knowledge_pending?: number;
  knowledge_error?: number;
}

export interface AnswerResult {
  question: string;
  answer: string;
  refused: boolean;
  reason: string | null;
  provider: "extractive" | "openai" | "ollama" | "library";
  model: string | null;
  citations: Citation[];
  evidence_count: number;
  warning: string | null;
  session_id?: string | null;
  plan?: RetrievalPlan | null;
  scope?: RetrievalScopeInfo | null;
  coverage: {
    content_indexed: number;
    content_pending: number;
    content_empty: number;
    content_failed: number;
    content_metadata_only: number;
    ocr_indexed: number;
    ocr_pending: number;
  };
}

export type RetrievalScope = "project" | "expanded" | "global";

export interface RetrievalScopeInfo {
  requested: RetrievalScope;
  used: RetrievalScope;
  expanded: boolean;
  project_id: string | null;
}

export interface ProjectStats {
  assets: number;
  primary: number;
  linked: number;
  excluded: number;
  usable: number;
  parsed: number;
  embedded: number;
  failed: number;
  pending: number;
  sources: number;
  last_updated: string | null;
}

export interface ProjectSource {
  source_id: string;
  relation_type: "primary" | "linked";
  path_prefix: string;
  label: string;
  root_uri: string;
  state: string;
  health: string;
  last_scan_at: string | null;
  available: number;
}

export interface Project {
  project_id: string;
  name: string;
  description: string;
  status: "active" | "archived";
  kind: "global" | "standard";
  retrieval_policy: "project_first" | "expanded" | "global";
  privacy_policy: "external_allowed" | "local_only";
  created_at: string;
  updated_at: string;
  stats?: ProjectStats;
  sources?: ProjectSource[];
  source_count?: number;
  primary_count?: number;
  linked_count?: number;
  excluded_count?: number;
}

export interface ProjectAsset {
  asset_id: string;
  location_id: string;
  name: string;
  path: string;
  rel_path?: string;
  ext: string;
  size: number;
  membership_type: "primary" | "linked" | "excluded";
  priority?: number;
  source_label?: string;
  parse_state?: string | null;
  parse_message?: string | null;
  projects?: string[];
}

export interface ChatSession {
  session_id: string;
  title: string;
  created_at: string;
  updated_at: string;
  message_count: number;
}

export interface ChatMessage {
  message_id: string;
  role: "user" | "assistant";
  content: string;
  created_at: string;
  payload: AnswerResult | null;
}

export interface KnowledgeFact {
  atom_id: string;
  knowledge_type: string;
  subject: string;
  predicate: string;
  value: unknown;
  unit: string;
  statement: string;
  verification_level: string;
  lifecycle_status?: string;
  evidence?: { quote: string; asset_id?: string; chunk_id?: string }[];
}

export interface KnowledgePack {
  query: string;
  facts: KnowledgeFact[];
  source_statements: { atom_id: string; quote: string; asset_id?: string }[];
  evidence: { snippet?: string | null; path?: string | null; name?: string | null }[];
  related_documents?: { asset_id: string; name?: string | null; path?: string | null }[];
  conflicts: unknown[];
  missing_evidence: unknown[];
  coverage: Record<string, unknown>;
  budget: { max_facts: number; max_chars: number; used_facts: number; used_chars: number };
}

export interface KnowledgePage {
  project: { project_id: string; name: string; description: string } | null;
  sections: { id: string; title: string; items: Record<string, unknown>[] }[];
  coverage?: Record<string, unknown>;
  generated_at?: string;
}

export interface IntelligenceStatus {
  mode: "none" | "local" | "external";
  capabilities: { provider: string; tasks: Record<string, boolean> };
  health: { configured: boolean; has_key: boolean; model: string | null; policy: string };
  allowed_tasks: Record<string, boolean>;
}

export interface AnswerSettings {
  provider: "extractive" | "openai" | "ollama";
  base_url: string;
  model: string;
  allow_cloud: boolean;
  top_k: number;
  reasoning_effort?: "low" | "high" | "max";
  max_tokens?: number;
  has_key: boolean;
  api_key?: string;
  fast_enabled?: boolean;
  fast_provider?: "openai" | "ollama";
  fast_base_url?: string;
  fast_model?: string;
  fast_api_key?: string;
  has_fast_key?: boolean;
  local_fallback_enabled?: boolean;
  local_fallback_base_url?: string;
  local_fallback_model?: string;
  allow_lan_local?: boolean;
}

export interface EmbeddingSettings {
  provider: "none" | "openai" | "ollama";
  base_url: string;
  model: string;
  allow_cloud: boolean;
  top_k: number;
  has_key: boolean;
  last_error: string | null;
  api_key?: string;
}

export interface QuerySettings {
  custom: string[][];
  builtin_groups: number;
}

export interface OcrEngineInfo {
  available: boolean;
  engine: string;
  label: string;
  languages: string[];
  message: string | null;
}

export interface OcrSettings {
  policy: "windows" | "rapidocr";
  engines: OcrEngineInfo[];
}

export interface StorageInfo {
  data_dir: string;
  default_dir: string;
  source: "default" | "custom" | "env";
  env_home: string | null;
  pointer: string;
  packaged: boolean;
  size_bytes: number;
  restart_required?: boolean;
  copied_entries?: number;
}

export interface PrivacySettings {
  cloud_redaction_enabled: boolean;
  cloud_redaction_preset?: "strict_pii" | "full_entity" | string;
}

export type AppUpdateChannel = "auto" | "official" | "github";

export interface AppUpdateSettings {
  current_version: string;
  channel: AppUpdateChannel;
  official_url: string;
  github_url: string;
  manifest_url: string;
  github_repo: string;
  last_checked_at: string | null;
  last_remote_version: string | null;
  last_source?: string | null;
}

export interface AppUpdateCheckResult {
  current_version: string;
  latest_version: string;
  has_update: boolean;
  channel: AppUpdateChannel;
  source: "official" | "github" | "manifest";
  source_label: string;
  endpoint: string;
  checked_at: string;
  tag: string;
  notes: string;
  published_at: string | null;
  release_url: string;
  asset_name: string;
  download_url: string;
  size_bytes: number;
  sha256: string | null;
}

export interface AppUpdateDownloadStatus {
  status: "idle" | "downloading" | "verified" | "error";
  version: string | null;
  url: string | null;
  installer_path: string | null;
  downloaded_bytes: number;
  total_bytes: number;
  progress: number;
  sha256: string | null;
  sha256_verified: boolean;
  error: string | null;
}

export interface PrepareUpdateResult {
  ready: boolean;
  current_version: string;
  schema_version: number;
  data_dir: string;
  pointer: string;
  pointer_written: boolean;
  checkpoint_ok: boolean;
  backup_kind: string;
  backup_path: string;
}

export interface MaintenanceEvent {
  event_id: number;
  type: string;
  source_id: string | null;
  detail: string | null;
  outcome: string | null;
  timestamp: string;
}

export interface DuplicateFile {
  location_id: string;
  asset_id: string;
  name: string;
  path: string;
  ext: string;
  size: number;
  date: string | null;
  chars: number;
  source_label: string;
  managed: boolean;
}

export interface DuplicateGroup {
  signature: string;
  similarity: number;
  reason: "identical" | "similar";
  items: DuplicateFile[];
}

export interface KnowledgeLibrary {
  library_id: string;
  name: string;
  kind: "library" | "inbox" | "legacy";
  path: string;
  is_default: boolean;
  can_add: boolean;
  can_delete: boolean;
  file_count: number;
  char_count: number;
  updated_at: string | null;
  update_count: number;
}

export interface DocumentFamilySummary {
  family_id: string;
  title: string;
  confidence: string;
  size: number;
  members: {
    asset_id: string;
    version_label: string;
    similarity: number;
    path: string | null;
  }[];
}

export interface DocumentFamilyMember {
  asset_id: string;
  location_id: string | null;
  path: string | null;
  name: string | null;
  rel_path: string | null;
  version_label: string;
}

export interface FamilyContentSource {
  chunk_id: string;
  asset_id: string;
  location_id: string | null;
  path: string | null;
  name: string | null;
}

export interface FamilyContentGroup {
  content_group_id: string;
  normalized_hash: string;
  text: string;
  created_at: string;
  sources: FamilyContentSource[];
}

export interface DocumentFamilyDetail {
  family: {
    family_id: string;
    title: string;
    confidence: string;
    rules_version: string;
    created_at: string;
    updated_at: string;
  };
  members: DocumentFamilyMember[];
  content_groups: FamilyContentGroup[];
}

export interface FamilyDiffItem {
  content_group_id: string;
  text: string;
  sources: {
    asset_id: string;
    name: string | null;
    path: string | null;
    version_label: string;
  }[];
}

export interface FamilyDiffChange {
  similarity: number;
  left: FamilyDiffItem;
  right: FamilyDiffItem;
}

export interface FamilyDiff {
  family_id: string;
  family_title: string;
  left: { asset_id: string; name: string | null; path: string | null; version_label: string };
  right: { asset_id: string; name: string | null; path: string | null; version_label: string };
  summary: {
    left_groups: number;
    right_groups: number;
    shared: number;
    removed: number;
    added: number;
    modified: number;
  };
  shared: FamilyDiffItem[];
  removed: FamilyDiffItem[];
  added: FamilyDiffItem[];
  modified: FamilyDiffChange[];
  truncated: {
    shared: boolean;
    removed: boolean;
    added: boolean;
    modified: boolean;
  };
}

// 安装版由 Tauri 资源服务器加载，相对 /api 会返回 index.html；直接访问本机核心。
// 开发模式下同样可用（FastAPI CORS 允许 localhost:1420）。
const API_BASE = "http://127.0.0.1:8737";

let apiToken: string | null = null;
let tokenPromise: Promise<string> | null = null;

const wait = (ms: number) => new Promise((resolve) => window.setTimeout(resolve, ms));

async function readApiToken(): Promise<string> {
  if (apiToken) return apiToken;
  if (!tokenPromise) {
    tokenPromise = (async () => {
      // 安装版 onefile 启动需要解包，给核心最多 30 秒写入令牌。
      for (let attempt = 0; attempt < 120; attempt += 1) {
        try {
          let token = "";
          if (isTauri()) {
            const { invoke } = await import("@tauri-apps/api/core");
            token = (await invoke<string>("api_token")).trim();
          } else {
            const response = await fetch("/__shiyuan_token", { cache: "no-store" });
            if (response.ok) token = (await response.text()).trim();
          }
          if (token) {
            apiToken = token;
            return token;
          }
        } catch {
          /* 核心尚未写入令牌时继续重试 */
        }
        await wait(250);
      }
      throw new Error("无法获取本地核心访问令牌，请确认桌面端或核心已启动");
    })();
  }
  try {
    return await tokenPromise;
  } finally {
    tokenPromise = null;
  }
}

const REQUEST_TIMEOUT_MS = 30_000;
// 文档预览/正文可能要读取大文件，给更宽的超时，但不允许无限挂起。
const DOCUMENT_TIMEOUT_MS = 60_000;

function timeoutFor(path: string): number {
  return path.startsWith("/api/document/") ? DOCUMENT_TIMEOUT_MS : REQUEST_TIMEOUT_MS;
}

async function fetchWithTimeout(
  url: string,
  init: RequestInit,
  path: string,
): Promise<Response> {
  const timeoutSig = AbortSignal.timeout(timeoutFor(path));
  const anyFn = (AbortSignal as { any?: (signals: AbortSignal[]) => AbortSignal }).any;
  const signal = init.signal ? (typeof anyFn === "function" ? anyFn([init.signal, timeoutSig]) : init.signal) : timeoutSig;
  try {
    return await fetch(url, { ...init, signal });
  } catch (err) {
    if (init.signal?.aborted) {
      throw err;
    }
    if (err instanceof DOMException && (err.name === "AbortError" || err.name === "TimeoutError")) {
      throw new Error("请求超时，请稍后再试");
    }
    throw err;
  }
}

async function requestBlob(path: string, retry = true): Promise<Blob> {
  const token = await readApiToken();
  const response = await fetchWithTimeout(
    `${API_BASE}${path}`,
    // 文件内容可能很大：绕过 HTTP 缓存直接取，避免缓存读写卡住时请求迟迟不到达核心
    { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" },
    path,
  );
  if (response.status === 401 && retry) {
    apiToken = null;
    return requestBlob(path, false);
  }
  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`);
  }
  return response.blob();
}

// 各视图有自己的轮询定时器；同一路径上一轮还没返回时复用同一个请求，
// 避免核心变慢时 pending 请求越堆越多（配合超时一起兜底）。
const inflightReads = new Map<string, Promise<unknown>>();

export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;
  readonly code?: string;
  readonly currentRevision?: number;

  constructor(status: number, message: string, detail: unknown) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    if (detail && typeof detail === "object") {
      const obj = detail as Record<string, unknown>;
      if (typeof obj.code === "string") this.code = obj.code;
      if (typeof obj.current_revision === "number") this.currentRevision = obj.current_revision;
    }
  }
}

async function requestOnce<T>(path: string, init?: RequestInit, retry = true): Promise<T> {
  const token = await readApiToken();
  const response = await fetchWithTimeout(
    `${API_BASE}${path}`,
    {
      ...init,
      headers: {
        "Content-Type": "application/json",
        Authorization: `Bearer ${token}`,
        ...(init?.headers ?? {}),
      },
    },
    path,
  );
  if (response.status === 401 && retry) {
    // 核心重启后令牌会变；清缓存并重取一次。
    apiToken = null;
    return requestOnce<T>(path, init, false);
  }
  if (!response.ok) {
    let rawDetail: unknown = null;
    let message = `${response.status} ${response.statusText}`;
    try {
      const body = await response.json();
      if (body?.detail !== undefined) {
        rawDetail = body.detail;
        if (typeof body.detail === "string") {
          message = body.detail;
        } else if (body.detail && typeof body.detail === "object" && typeof body.detail.message === "string") {
          message = body.detail.message;
        } else {
          message = JSON.stringify(body.detail);
        }
      }
    } catch {
      /* 保留状态码信息 */
    }
    throw new ApiError(response.status, message, rawDetail);
  }
  return (await response.json()) as T;
}

// 只读请求（GET）合并同一路径的在途调用；带自定义 signal 或写操作保持原样。
export function request<T>(path: string, init?: RequestInit, retry = true): Promise<T> {
  const method = (init?.method ?? "GET").toUpperCase();
  if (method !== "GET" || init?.signal) {
    return requestOnce<T>(path, init, retry);
  }
  const pending = inflightReads.get(path) as Promise<T> | undefined;
  if (pending) return pending;
  const task = requestOnce<T>(path, init, retry).finally(() => {
    inflightReads.delete(path);
  });
  inflightReads.set(path, task);
  return task;
}

// 代理式检索用 SSE 推送执行步骤；不设整体超时，由调用方的 AbortSignal 控制。
async function requestStream(
  path: string,
  body: unknown,
  onEvent: (event: unknown) => void,
  signal?: AbortSignal,
  retry = true,
): Promise<void> {
  const token = await readApiToken();
  const response = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify(body),
    signal,
  });
  if (response.status === 401 && retry) {
    apiToken = null;
    return requestStream(path, body, onEvent, signal, false);
  }
  if (!response.ok) {
    let detail = `${response.status} ${response.statusText}`;
    try {
      const data = await response.json();
      if (data?.detail) detail = typeof data.detail === "string" ? data.detail : JSON.stringify(data.detail);
    } catch {
      /* 保留状态码信息 */
    }
    throw new Error(detail);
  }
  if (!response.body) throw new Error("本地核心没有返回流式响应");

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  const dispatch = (frame: string) => {
    const payload = frame
      .split("\n")
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trimStart())
      .join("\n");
    if (!payload) return;
    try {
      onEvent(JSON.parse(payload));
    } catch {
      /* 忽略无法解析的帧，避免单帧错误打断整条流 */
    }
  };
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true });
    let index = buffer.indexOf("\n\n");
    while (index >= 0) {
      dispatch(buffer.slice(0, index));
      buffer = buffer.slice(index + 2);
      index = buffer.indexOf("\n\n");
    }
  }
  if (buffer.trim()) dispatch(buffer);
}

/** 通用 SSE 流请求：支持 401 刷新令牌、UTF-8 跨包、\r\n\r\n 半包缓冲、结构化 ApiError 与取消信号。 */
export async function requestSseStream<T = unknown>(
  path: string,
  body: unknown,
  onEvent: (event: T) => void,
  signal?: AbortSignal,
  retry = true,
): Promise<void> {
  const token = await readApiToken();
  const response = await fetch(`${API_BASE}${path}`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Accept: "text/event-stream",
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify(body),
    signal,
  });
  if (response.status === 401 && retry) {
    apiToken = null;
    return requestSseStream<T>(path, body, onEvent, signal, false);
  }
  if (!response.ok) {
    let rawDetail: unknown = null;
    let message = `${response.status} ${response.statusText}`;
    try {
      const parsed = await response.json();
      if (parsed?.detail !== undefined) {
        rawDetail = parsed.detail;
        if (typeof parsed.detail === "string") {
          message = parsed.detail;
        } else if (parsed.detail && typeof parsed.detail === "object" && typeof parsed.detail.message === "string") {
          message = parsed.detail.message;
        } else {
          message = JSON.stringify(parsed.detail);
        }
      }
    } catch {
      /* 保留状态码信息 */
    }
    throw new ApiError(response.status, message, rawDetail);
  }
  if (!response.body) {
    throw new ApiError(500, "本地核心没有返回流式响应", null);
  }

  const reader = response.body.getReader();
  const decoder = new TextDecoder("utf-8");
  let buffer = "";
  const dispatch = (frame: string) => {
    const payload = frame
      .replace(/\r\n/g, "\n")
      .split("\n")
      .filter((line) => line.startsWith("data:"))
      .map((line) => line.slice(5).trimStart())
      .join("\n");
    if (!payload) return;
    try {
      onEvent(JSON.parse(payload) as T);
    } catch {
      /* 忽略无法解析的损坏帧，避免打断流式读取 */
    }
  };
  for (;;) {
    const { value, done } = await reader.read();
    if (done) break;
    buffer += decoder.decode(value, { stream: true }).replace(/\r\n/g, "\n");
    let index = buffer.indexOf("\n\n");
    while (index >= 0) {
      dispatch(buffer.slice(0, index));
      buffer = buffer.slice(index + 2);
      index = buffer.indexOf("\n\n");
    }
  }
  buffer += decoder.decode();
  if (buffer.trim()) dispatch(buffer);
}

export const api = {
  health: () => request<{ status: string; version: string; db: string }>("/api/health"),
  sources: () => request<{ items: Source[] }>("/api/sources"),
  addSource: (root: string) =>
    request<{
      source_id: string;
      root_uri: string;
      label: string;
      created: boolean;
      covered_by: string | null;
      merged: { source_id: string; label: string; root_uri: string }[];
    }>("/api/sources?selection_mode=1", { method: "POST", body: JSON.stringify({ root }) }),
  scan: (id: string) => request<{ state: string }>(`/api/sources/${id}/scan`, { method: "POST" }),
  ocr: (id: string) =>
    request<{ state: string; pending: number }>(`/api/sources/${id}/ocr`, { method: "POST" }),
  setState: (id: string, state: "active" | "paused") =>
    request<{ state: string }>(`/api/sources/${id}/state?state=${state}`, { method: "POST" }),
  removeSource: (id: string) => request<{ assets_cleared: number }>(`/api/sources/${id}`, { method: "DELETE" }),
  search: (query: string, options: { limit?: number; offset?: number; sourceId?: string;
    ext?: string; projectId?: string; scope?: RetrievalScope; mtimeDays?: number } = {}) => {
    const params = new URLSearchParams({ q: query, limit: String(options.limit ?? 50) });
    if (options.offset) params.set("offset", String(options.offset));
    if (options.sourceId) params.set("source_id", options.sourceId);
    if (options.ext) params.set("ext", options.ext);
    if (options.projectId) params.set("project_id", options.projectId);
    if (options.scope) params.set("scope", options.scope);
    if (options.mtimeDays) params.set("mtime_days", String(options.mtimeDays));
    return request<SearchResponse>(`/api/search?${params.toString()}`);
  },
  // 代理式检索：输入问题，按 SSE 事件逐步回调；signal 用于「停止」。
  smartSessions: () => request<{items: SmartSession[]}>("/api/smart-search"),
  smartSearch: (
    input: { text?: string; remove?: number; session_id?: string; revision?: number; source_id?: string },
    signal?: AbortSignal,
  ) => request<SmartResult>("/api/smart-search", { method: "POST", body: JSON.stringify(input), signal }),
  resumeSearch: (id: string, signal?: AbortSignal) =>
    request<SmartResult>("/api/smart-search/" + encodeURIComponent(id), signal ? { signal } : undefined),
  deleteSearch: (item: SmartSession) =>
    request<{deleted: boolean}>("/api/smart-search/" + encodeURIComponent(item.session_id) +
      "?revision=" + item.revision, { method: "DELETE" }),
  savedTasks: (sourceId: string) =>
    request<{items: SavedTask[]}>("/api/cognitive/tasks" +
      (sourceId ? "?source_id=" + encodeURIComponent(sourceId) : "")),
  saveTask: (input: TaskInput & { mcp_enabled: boolean }, current?: SavedTask) =>
    current ? request<SavedTask>("/api/cognitive/tasks/" + encodeURIComponent(current.task_id), {
      method: "PUT", body: JSON.stringify({ ...input, revision: current.revision }),
    }) : request<SavedTask>("/api/cognitive/tasks", { method: "POST", body: JSON.stringify(input) }),
  resumeTask: (id: string) =>
    request<{task: SavedTask; context: TaskContext | null; scope_issue?: string; decisions: TaskDecision[]}>(
      "/api/cognitive/tasks/" + encodeURIComponent(id)),
  deleteTask: (task: SavedTask) =>
    request<{deleted: boolean}>("/api/cognitive/tasks/" + encodeURIComponent(task.task_id) +
      "?revision=" + task.revision, { method: "DELETE" }),
  recordDecision: (id: string, data: DecisionInput) =>
    request<SavedTask>("/api/cognitive/tasks/" + encodeURIComponent(id) + "/decisions",
      { method: "POST", body: JSON.stringify(data) }),
  taskContext: (input: TaskInput) =>
    request<TaskContext>("/api/cognitive/context", { method: "POST", body: JSON.stringify(input) }),
  agentQuery: (
    input: {
      question: string;
      sourceId?: string;
      ext?: string;
      mtimeDays?: number;
      history?: { question: string; answer: string }[];
    },
    onEvent: (event: AgentEvent) => void,
    signal?: AbortSignal,
  ) =>
    requestStream(
      "/api/agent/query",
      {
        question: input.question,
        source_id: input.sourceId,
        ext: input.ext,
        mtime_days: input.mtimeDays,
        history: input.history ?? [],
      },
      (event) => onEvent(event as AgentEvent),
      signal,
    ),
  stats: () => request<OverviewStats>("/api/stats"),
  freshness: (projectId?: string) => {
    const params = new URLSearchParams();
    if (projectId) params.set("project_id", projectId);
    const query = params.toString();
    return request<IndexFreshness>(`/api/freshness${query ? `?${query}` : ""}`);
  },
  projects: (options: { includeArchived?: boolean; externalOnly?: boolean } = {}) => {
    const params = new URLSearchParams();
    if (options.includeArchived) params.set("include_archived", "true");
    if (options.externalOnly) params.set("external_only", "true");
    return request<{ items: Project[]; total: number }>(`/api/projects?${params.toString()}`);
  },
  createProject: (payload: {
    name: string;
    description?: string;
    folders?: string[];
    retrieval_policy?: string;
    privacy_policy?: string;
  }) =>
    request<{ project: Project; sources: { source_id?: string; root?: string; error?: string; assets_linked?: number }[] }>(
      "/api/projects",
      { method: "POST", body: JSON.stringify(payload) },
    ),
  project: (id: string) => request<Project>(`/api/projects/${id}`),
  updateProject: (id: string, payload: Partial<{
    name: string;
    description: string;
    status: string;
    retrieval_policy: string;
    privacy_policy: string;
  }>) =>
    request<{ project: Project }>(`/api/projects/${id}`, {
      method: "PATCH",
      body: JSON.stringify(payload),
    }),
  deleteProject: (id: string) =>
    request<{ deleted: boolean }>(`/api/projects/${id}`, { method: "DELETE" }),
  addProjectSource: (id: string, payload: {
    root?: string;
    source_id?: string;
    relation_type?: string;
    path_prefix?: string;
  }) =>
    request<{ source_id: string; assets_linked: number }>(`/api/projects/${id}/sources`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  removeProjectSource: (id: string, sourceId: string) =>
    request<{ removed: boolean; assets_removed: number }>(
      `/api/projects/${id}/sources/${sourceId}`,
      { method: "DELETE" },
    ),
  projectAssets: (id: string, options: {
    membership?: string;
    q?: string;
    limit?: number;
    offset?: number;
  } = {}) => {
    const params = new URLSearchParams({
      limit: String(options.limit ?? 100),
      offset: String(options.offset ?? 0),
    });
    if (options.membership) params.set("membership", options.membership);
    if (options.q) params.set("q", options.q);
    return request<{ items: ProjectAsset[]; total: number; limit: number; offset: number }>(
      `/api/projects/${id}/assets?${params.toString()}`,
    );
  },
  addProjectAssets: (id: string, payload: {
    asset_ids?: string[];
    paths?: string[];
    membership_type?: string;
    priority?: number;
  }) =>
    request<{ updated: number; missing?: string[] }>(`/api/projects/${id}/assets`, {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  removeProjectAsset: (id: string, assetId: string) =>
    request<{ removed: boolean; action?: string }>(
      `/api/projects/${id}/assets/${assetId}`,
      { method: "DELETE" },
    ),
  projectKnowledge: (id: string) =>
    request<{
      summaries: { title: string; summary: string; path?: string | null }[];
      entities: { name: string; type: string; description: string; path?: string | null }[];
      relations: { subject: string; predicate: string; object: string; path?: string | null }[];
      questions: { question: string; answer: string; path?: string | null }[];
    }>(`/api/projects/${id}/knowledge`),
  assets: (options: { unassigned?: boolean; q?: string; limit?: number; offset?: number } = {}) => {
    const params = new URLSearchParams({
      limit: String(options.limit ?? 100),
      offset: String(options.offset ?? 0),
    });
    if (options.unassigned) params.set("unassigned", "true");
    if (options.q) params.set("q", options.q);
    return request<{ items: ProjectAsset[]; total: number; limit: number; offset: number }>(
      `/api/assets?${params.toString()}`,
    );
  },
  intelligence: () => request<IntelligenceStatus>("/api/intelligence"),
  knowledgePage: () => request<KnowledgePage>("/api/knowledge/page"),
  knowledgePack: (query: string, options: { limit?: number; maxChars?: number } = {}) => {
    const params = new URLSearchParams({
      q: query,
      limit: String(options.limit ?? 8),
      max_chars: String(options.maxChars ?? 6000),
      level: "2",
    });
    return request<KnowledgePack>(`/api/knowledge/pack?${params.toString()}`);
  },
  answerSettings: () => request<AnswerSettings>("/api/settings/answer"),
  saveAnswerSettings: (payload: Record<string, unknown>) =>
    request<AnswerSettings>("/api/settings/answer", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  embeddingSettings: () => request<EmbeddingSettings>("/api/settings/embedding"),
  saveEmbeddingSettings: (payload: Record<string, unknown>) =>
    request<EmbeddingSettings>("/api/settings/embedding", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  querySettings: () => request<QuerySettings>("/api/settings/query"),
  saveQuerySettings: (payload: Record<string, unknown>) =>
    request<QuerySettings>("/api/settings/query", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  ocrSettings: () => request<OcrSettings>("/api/settings/ocr"),
  saveOcrSettings: (payload: Record<string, unknown>) =>
    request<OcrSettings>("/api/settings/ocr", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  ingestSettings: () => request<IngestSettings>("/api/settings/ingest"),
  saveIngestSettings: (payload: {
    profile?: string;
    paused?: boolean;
    auto_parse?: boolean;
  }) =>
    request<IngestSettings>("/api/settings/ingest", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  storageInfo: () => request<StorageInfo>("/api/settings/storage"),
  setStorageLocation: (path: string) =>
    request<StorageInfo>("/api/settings/storage", {
      method: "PUT",
      body: JSON.stringify({ path }),
    }),
  privacySettings: () => request<PrivacySettings>("/api/settings/privacy"),
  savePrivacySettings: (payload: PrivacySettings) =>
    request<PrivacySettings>("/api/settings/privacy", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  appUpdateSettings: () => request<AppUpdateSettings>("/api/app-update/settings"),
  saveAppUpdateSettings: (payload: { channel?: AppUpdateChannel; manifest_url?: string; github_repo?: string }) =>
    request<AppUpdateSettings>("/api/app-update/settings", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  checkAppUpdate: (channel?: AppUpdateChannel) =>
    request<AppUpdateCheckResult>("/api/app-update/check", {
      method: "POST",
      body: JSON.stringify(channel ? { channel } : {}),
    }),
  startAppUpdateDownload: (payload: {
    download_url: string;
    version: string;
    asset_name?: string;
    sha256?: string | null;
  }) =>
    request<AppUpdateDownloadStatus>("/api/app-update/download", {
      method: "POST",
      body: JSON.stringify(payload),
    }),
  appUpdateDownloadStatus: () => request<AppUpdateDownloadStatus>("/api/app-update/download"),
  prepareSystemUpdate: () =>
    request<PrepareUpdateResult>("/api/system/prepare-update", { method: "POST" }),
  translationSettings: () => request<TranslationSettings>("/api/settings/translation"),
  saveTranslationSettings: (payload: Record<string, unknown>) =>
    request<TranslationSettings>("/api/settings/translation", {
      method: "PUT",
      body: JSON.stringify(payload),
    }),
  translateEngine: () => request<TranslateEngineStatus>("/api/translate/engine"),
  translateModels: () =>
    request<Record<TranslatePair, TranslateModelStatus>>("/api/translate/models"),
  downloadTranslateModel: (pair: TranslatePair) =>
    request<TranslateModelStatus>("/api/translate/models/download", {
      method: "POST",
      body: JSON.stringify({ pair }),
    }),
  deleteTranslateModel: (pair: TranslatePair) =>
    request<TranslateModelStatus>(`/api/translate/models/${pair}`, { method: "DELETE" }),
  translate: (
    payload: { text: string; direction?: string; backend?: string },
    signal?: AbortSignal,
  ) =>
    request<{ text: string; direction: string; backend: string }>("/api/translate", {
      method: "POST",
      body: JSON.stringify(payload),
      signal,
    }),
  updatesOverview: () => request<UpdateOverview>("/api/updates/overview"),
  checkUpdates: () =>
    request<{ started: string[] }>("/api/updates/check", { method: "POST" }),
  rebuildFamilies: () =>
    request<{ state: string }>("/api/families/rebuild", { method: "POST" }),
  documentFamilies: (limit = 50) =>
    request<{ items: DocumentFamilySummary[] }>(`/api/families?limit=${limit}`),
  documentFamily: (id: string, limit = 1000) =>
    request<DocumentFamilyDetail>(`/api/families/${id}?limit=${limit}`),
  documentFamilyMembers: (id: string) =>
    request<{
      family_id: string;
      title: string;
      confidence: string;
      members: DocumentFamilyMember[];
    }>(`/api/families/${id}/members`),
  familyMembersByAsset: (assetId: string) =>
    request<{
      family_id: string;
      title: string;
      confidence: string;
      members: DocumentFamilyMember[];
    }>(`/api/families/by-asset/${encodeURIComponent(assetId)}/members`),
  familyDiff: (
    id: string,
    leftAssetId: string,
    rightAssetId: string,
    limit = 200,
  ) => {
    const params = new URLSearchParams({
      left_asset_id: leftAssetId,
      right_asset_id: rightAssetId,
      limit: String(limit),
    });
    return request<FamilyDiff>(`/api/families/${id}/diff?${params.toString()}`);
  },
  inventoryFileTypes: (sourceId?: string) =>
    request<InventoryFileTypes>(
      `/api/inventory/file-types${sourceId ? `?source_id=${encodeURIComponent(sourceId)}` : ""}`,
    ),
  saveInventoryPolicies: (sourceId: string, policies: Record<string, ContentPolicy>) =>
    request<{
      source_id: string;
      policies: Record<string, ContentPolicy>;
      confirmed: boolean;
      started: boolean;
    }>("/api/inventory/policies", {
      method: "PUT",
      body: JSON.stringify({ source_id: sourceId, policies }),
    }),
  inventoryFiles: (
    sourceId: string,
    options: { q?: string; ext?: string; subdir?: string; selected?: string;
      limit?: number; offset?: number } = {},
  ) => {
    const params = new URLSearchParams({
      source_id: sourceId,
      limit: String(options.limit ?? 200),
      offset: String(options.offset ?? 0),
    });
    if (options.q) params.set("q", options.q);
    if (options.ext) params.set("ext", options.ext);
    if (options.subdir) params.set("subdir", options.subdir);
    if (options.selected) params.set("selected", options.selected);
    return request<InventoryFiles>(`/api/inventory/files?${params.toString()}`);
  },
  inventoryFacets: (sourceId: string) =>
    request<InventoryFacets>(
      `/api/inventory/files/facets?source_id=${encodeURIComponent(sourceId)}`,
    ),
  selectFiles: (sourceId: string, locationIds: string[], selected: boolean) =>
    request<{ changed: number; activated: number; started: boolean }>(
      "/api/inventory/select",
      {
        method: "POST",
        body: JSON.stringify({ source_id: sourceId, location_ids: locationIds, selected }),
      },
    ),
  activity: (ids: string[]) => {
    const params = new URLSearchParams();
    ids.forEach((id) => params.append("recent", id));
    return request<Activity>("/api/activity?" + params.toString());
  },
  thumbnail: (id: string) => requestBlob("/api/inbox/thumbnail?location_id=" + encodeURIComponent(id)),
  discardPending: (locationIds: string[]) =>
    request<{ removed: number; files_failed?: number }>("/api/inbox/discard", {
      method: "POST", body: JSON.stringify({ location_ids: locationIds }),
    }),
  ingestRecords: (limit = 50) =>
    request<{ items: IngestRecord[] }>(`/api/inbox/ingest-records?limit=${limit}`),
  versionCandidates: (state = "active") =>
    request<{ items: VersionCandidate[]; counts: Record<string, number> }>(
      `/api/versions/candidates?state=${encodeURIComponent(state)}`,
    ),
  duplicates: (limit = 50, offset = 0, sourceId?: string) =>
    request<{ items: DuplicateGroup[]; count: number; threshold: number }>(
      `/api/duplicates?limit=${limit}&offset=${offset}`
      + (sourceId ? `&source_id=${encodeURIComponent(sourceId)}` : ""),
    ),
  decideDuplicates: (
    signature: string,
    decision: "keep_all" | "keep_one",
    keepAssetId?: string,
    sourceId?: string,
  ) =>
    request<{
      signature: string;
      decision: string;
      keep_asset_id: string;
      removed: number;
      deleted_files: number;
    }>("/api/duplicates/decide", {
      method: "POST",
      body: JSON.stringify({
        signature,
        decision,
        ...(keepAssetId ? { keep_asset_id: keepAssetId } : {}),
        ...(sourceId ? { source_id: sourceId } : {}),
      }),
    }),
  versionCandidate: (candidateId: string) =>
    request<VersionCandidate>(
      `/api/versions/candidates/${encodeURIComponent(candidateId)}`,
    ),
  versionAction: (candidateId: string, action: "current" | "independent" | "later") =>
    request<{ state: string; needs_parse?: boolean; message?: string }>(
      `/api/versions/candidates/${encodeURIComponent(candidateId)}/action`,
      { method: "POST", body: JSON.stringify({ action }) },
    ),
  assetVersions: (assetId: string) =>
    request<{
      asset_id: string;
      superseded_by: string | null;
      path: string | null;
      versions: {
        version_id: string; date: string; size: number; is_current: boolean;
        state: string; parse_state: string | null; chars: number;
      }[];
    }>(`/api/assets/${encodeURIComponent(assetId)}/versions`),
  versionText: (versionId: string) =>
    request<{ version_id: string; text: string }>(
      `/api/document/version-text?version_id=${encodeURIComponent(versionId)}`,
    ),
  libraries: () =>
    request<{ items: KnowledgeLibrary[]; count: number }>("/api/libraries"),
  createLibrary: (name: string) =>
    request<KnowledgeLibrary>("/api/libraries", {
      method: "POST",
      body: JSON.stringify({ name }),
    }),
  renameLibrary: (libraryId: string, name: string) =>
    request<KnowledgeLibrary>(`/api/libraries/${encodeURIComponent(libraryId)}`, {
      method: "PATCH",
      body: JSON.stringify({ name }),
    }),
  deleteLibrary: (libraryId: string) =>
    request<{ library_id: string; assets_cleared: number }>(
      `/api/libraries/${encodeURIComponent(libraryId)}`,
      { method: "DELETE" },
    ),
  addLibraryFiles: (libraryId: string, paths: string[]) =>
    request<{
      library_id: string;
      collected: number;
      started: boolean;
      items: {
        name: string; source_path: string; path?: string;
        status: string; message: string; location_id?: string | null;
      }[];
    }>(`/api/libraries/${encodeURIComponent(libraryId)}/files`, {
      method: "POST",
      body: JSON.stringify({ paths }),
    }),
  importLibraryLocations: (libraryId: string, locationIds: string[]) =>
    request<{
      library_id: string;
      library_name: string;
      moved: number;
      skipped?: number;
      started: boolean;
    }>(`/api/libraries/${encodeURIComponent(libraryId)}/import`, {
      method: "POST",
      body: JSON.stringify({ location_ids: locationIds }),
    }),
  removeLibraryFiles: (libraryId: string, locationIds: string[]) =>
    request<{ library_id: string; removed: number }>(
      `/api/libraries/${encodeURIComponent(libraryId)}/files/remove`, {
        method: "POST",
        body: JSON.stringify({ location_ids: locationIds }),
      }),
  libraryUpdates: (libraryId: string, limit = 100) =>
    request<{ items: OriginUpdate[]; count: number }>(
      `/api/libraries/${encodeURIComponent(libraryId)}/updates?limit=${limit}`,
    ),
  libraryUpdateDetail: (libraryId: string, candidateId: string, diff = true) =>
    request<OriginUpdate>(
      `/api/libraries/${encodeURIComponent(libraryId)}/updates/`
      + `${encodeURIComponent(candidateId)}?diff=${diff ? 1 : 0}`,
    ),
  checkLibraryUpdates: (libraryId: string) =>
    request<{ checked: number; changed: number; created: number; missing: number }>(
      `/api/libraries/${encodeURIComponent(libraryId)}/updates/check`,
      { method: "POST" },
    ),
  libraryUpdateAction: (
    libraryId: string,
    candidateId: string,
    action: "adopt" | "keep_both" | "dismiss",
    fingerprint?: string,
  ) =>
    request<{
      candidate_id: string;
      state: string;
      resolution?: string;
      needs_parse?: boolean;
      message?: string;
      path?: string;
    }>(
      `/api/libraries/${encodeURIComponent(libraryId)}/updates/`
      + `${encodeURIComponent(candidateId)}/action`,
      { method: "POST", body: JSON.stringify({ action, fingerprint }) },
    ),
  spriteCollect: (paths: string[]) =>
    request<{
      source_id: string;
      inbox: string;
      collected: number;
      items: {
        name: string; source_path: string; inbox_path?: string;
        status: string; message: string; location_id?: string;
      }[];
    }>("/api/sprite/collect", {
      method: "POST",
      body: JSON.stringify({ paths }),
    }),
  spritePaste: () =>
    request<{
      kind: "text" | "image" | "files";
      source_id: string;
      inbox: string;
      collected: number;
      items: {
        name: string; source_path: string; inbox_path?: string;
        status: string; message: string; location_id?: string | null;
      }[];
    }>("/api/sprite/paste", { method: "POST" }),
  spriteRecent: (limit = 12) =>
    request<{ items: SpriteRecentItem[]; inbox: string }>(
      `/api/sprite/recent?limit=${limit}`,
    ),
  spriteWindow: () =>
    request<{
      x: number | null;
      y: number | null;
      visible: boolean;
      appearance: string;
    }>("/api/sprite/window"),
  saveSpriteWindow: (payload: {
    x?: number;
    y?: number;
    visible?: boolean;
    appearance?: string;
  }) =>
    request<{
      x: number | null;
      y: number | null;
      visible: boolean;
      appearance: string;
    }>("/api/sprite/window", { method: "PUT", body: JSON.stringify(payload) }),
  sourceParseResults: (
    sourceId: string,
    options: { status?: string; limit?: number; offset?: number } = {},
  ) => {
    const params = new URLSearchParams({
      limit: String(options.limit ?? 100),
      offset: String(options.offset ?? 0),
    });
    if (options.status && options.status !== "all") params.set("status", options.status);
    return request<ParseResults>(
      `/api/sources/${sourceId}/parse-results?${params.toString()}`,
    );
  },
  documentText: (locationId: string, maxChars = 200_000) => {
    const params = new URLSearchParams({
      location_id: locationId,
      max_chars: String(maxChars),
    });
    return request<DocumentText>(`/api/document/text?${params.toString()}`);
  },
  documentSourceBlob: (locationId: string) =>
    requestBlob(
      `/api/document/source?location_id=${encodeURIComponent(locationId)}`,
    ),
  documentPreview: (locationId: string) =>
    request<{ kind: string; ext: string; html: string }>(
      `/api/document/preview?location_id=${encodeURIComponent(locationId)}`,
    ),
  documentFacsimile: (locationId: string) =>
    request<FacsimileStatus>(
      `/api/document/facsimile?location_id=${encodeURIComponent(locationId)}`,
    ),
  startDocumentFacsimile: (locationId: string) =>
    request<FacsimileStatus>("/api/document/facsimile", {
      method: "POST",
      body: JSON.stringify({ location_id: locationId }),
    }),
  documentFacsimilePage: (locationId: string, page: number, kind: "bg" | "orig") =>
    requestBlob(
      `/api/document/facsimile/page?location_id=${encodeURIComponent(locationId)}`
      + `&page=${page}&kind=${kind}`,
    ),
  externalClients: (projectId?: string) =>
    request<{ items: ExternalClient[] }>(
      `/api/external/clients${projectId ? `?project_id=${encodeURIComponent(projectId)}` : ""}`,
    ),
  createExternalClient: (payload: {
    name?: string;
    preset: ExternalPreset;
    transport?: ExternalTransport;
    projectId?: string;
  }) =>
    request<{ client: ExternalClient }>("/api/external/clients", {
      method: "POST",
      body: JSON.stringify({
        name: payload.name,
        preset: payload.preset,
        transport: payload.transport,
        project_id: payload.projectId,
      }),
    }),
  deleteExternalClient: (id: string) =>
    request<{ client_id: string; deleted: boolean }>(`/api/external/clients/${id}`, {
      method: "DELETE",
    }),
  externalClientConfig: (id: string) =>
    request<ExternalClientConfig>(`/api/external/clients/${id}/config`),
  testExternalClient: (id: string) =>
    request<ExternalTestResult>(`/api/external/clients/${id}/test`, { method: "POST" }),
  events: (limit = 30) => request<{ items: MaintenanceEvent[] }>(`/api/events?limit=${limit}`),
  maintenance: (
    action: "reindex" | "retry" | "ocr" | "cleanup" | "embed" | "knowledge" | "organize",
    sourceId?: string,
  ) =>
    request<{ kind: string }>(
      `/api/maintenance/${action}${sourceId ? `?source_id=${encodeURIComponent(sourceId)}` : ""}`,
      { method: "POST" },
    ),
  jobs: (options: { status?: string; limit?: number } = {}) => {
    const params = new URLSearchParams({ limit: String(options.limit ?? 20) });
    if (options.status) params.set("status", options.status);
    return request<{ items: IndexJob[] }>(`/api/jobs?${params.toString()}`);
  },
  retryJob: (jobId: string) =>
    request<{ job_id: string; state: string }>(`/api/jobs/${jobId}/retry`, { method: "POST" }),
};

export function formatSize(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  const units = ["KB", "MB", "GB", "TB"];
  let value = bytes / 1024;
  let index = 0;
  while (value >= 1024 && index < units.length - 1) {
    value /= 1024;
    index += 1;
  }
  return `${value < 10 ? value.toFixed(1) : Math.round(value)} ${units[index]}`;
}

export function formatTime(iso: string | null): string {
  if (!iso) return "未同步";
  const date = new Date(iso);
  if (Number.isNaN(date.getTime())) return iso;
  const pad = (n: number) => String(n).padStart(2, "0");
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())} ${pad(date.getHours())}:${pad(date.getMinutes())}`;
}
