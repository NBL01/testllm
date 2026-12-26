type JobStatus = "draft" | "queued" | "running" | "completed" | "failed" | "canceled";

/** What the model server reported about itself; `weak` means no build details. */
export type Fingerprint = {
  server_kind: string;
  server_version?: string;
  model_as_sent: string;
  response_model?: string;
  digest?: string;
  quantization?: string;
  context_len?: number;
  weak: boolean;
};

export type TargetCheckResult = {
  ok: boolean;
  error_type: string | null;
  error: string | null;
  latency_ms: number;
  output: string | null;
  contexts: unknown[] | null;
  tool_calls: unknown[] | null;
  raw: string | null;
  metadata?: { recorder?: { model_calls: number; problem?: string }; telemetry?: { spans: number; problem?: string }; missing?: Record<string, string> };
};

export type Guide = {
  steps: { demo_run: boolean; configure_target: boolean; real_run: boolean; ask_advisor: boolean };
  latest_completed_job_id: string | null;
  demo_job: Record<string, unknown> | null;
};

export type StudyRanking = {
  id: string;
  rank: number;
  pass_rate: number;
  ci_low: number | null;
  ci_high: number | null;
  pass_hat_k: number | null;
  p95_latency_ms: number;
  weakest: { category: string; failed_cases: number; cases: number; error_type: string } | null;
  failed_calls: number;
  standing: "leader" | "similar" | "worse" | "unresolved" | "failed_calls";
};

export type Study = {
  study_id: string;
  input_path: string;
  dataset_version: string | null;
  cases: number;
  repeat_count: number;
  temperature: number;
  total_calls: number;
  started: boolean;
  finished: boolean;
  jobs: { job_id: string; label: string; provider: string; model_name: string; status: string;
    failure_reason: string | null; progress_done: number | null; progress_total: number | null }[];
  issues: string[];
  recommendation: { verdict: string; preview: boolean; cases: number; min_effect: number; top_tier: string[]; ranking: StudyRanking[] } | null;
};

export type StudySummary = {
  study_id: string;
  created_at: string;
  input_path: string;
  dataset_version: string | null;
  candidates: string[];
  open_jobs: number;
};

export type SettingValue = string | number | boolean;
export type SettingValues = Record<string, SettingValue>;

export type EvaluationJob = {
  job_id: string;
  status: JobStatus;
  input_path: string;
  provider: string;
  model_name: string;
  model_version?: string;
  target_id?: string | null;
  seed?: number;
  top_p?: number | null;
  /** Everything the job set on its target, defaults included. */
  settings?: SettingValues;
  dataset_version: string | null;
  evaluation_mode: string;
  oracle_profile: string;
  temperature: number;
  max_output_tokens: number;
  timeout_seconds: number;
  repeat_count: number;
  limit: number | null;
  notes: string;
  linked_run_id: string | null;
  source_job_id?: string | null;
  dataset_sha256?: string | null;
  dataset_snapshot?: Record<string, unknown>[];
  queued_at?: string | null;
  failure_reason: string | null;
  created_at: string;
  started_at: string | null;
  completed_at: string | null;
  updated_at: string;
  /** List responses only: attempt outcomes of the linked run, null before execution. */
  attempts?: number | null;
  passed_attempts?: number | null;
  /** Live progress while the API process executes this job. */
  progress_done?: number | null;
  progress_total?: number | null;
  stop_requested?: boolean;
  /** Single-job responses only, once the run has probed its server. */
  fingerprint?: Fingerprint | null;
  /** Single-job responses only: the job whose saved answers this one graded again. */
  regraded_from?: string | null;
};

/** One test case as the API keeps it; fields this app does not edit travel along unchanged. */
export type TestCaseRow = Record<string, unknown> & { id: string; category: string; prompt: string; expected_answer: string;
  oracle_type: string; metadata?: Record<string, unknown>; status?: string };

type TestSetVersion = { version: number; case_count: number; note: string; created_at: string };
export type TestSet = TestSetVersion & { name: string; input_path: string };
/** One version of a set with its cases; `versions` lists all of them, the newest first. */
export type TestSetDetail = TestSet & { cases: TestCaseRow[]; versions: TestSetVersion[] };

export type RegradeResult = {
  attempts: number;
  passed_before: number;
  passed_after: number;
  items: { test_case_id: string; attempt_index: number; actual_answer: string | null; was_correct: boolean; is_correct: boolean;
    error_type: string | null; explanation: string | null }[];
  job: EvaluationJob | null;
};

export type EvaluationJobListResponse = {
  total: number;
  limit: number;
  offset: number;
  items: EvaluationJob[];
};

export type QueueScheduleResult = {
  requested_max_jobs: number;
  scheduled_count: number;
  job_ids: string[];
};

export type QueueStatsResult = {
  total: number;
  by_status: {
    draft: number;
    queued: number;
    running: number;
    completed: number;
    failed: number;
    canceled: number;
  };
};

export type JobSummaryResult = {
  job: EvaluationJob;
  report: {
    total_test_cases: number;
    passed: number;
    failed: number;
    accuracy: number;
    pass_rate_ci_low?: number | null;
    pass_rate_ci_high?: number | null;
    average_latency_ms: number;
    schema_case_count?: number;
    measurement_notes?: string[];
    latency_sources?: Record<string, number>;
    unique_test_cases?: number;
    p95_latency_ms?: number;
    p50_latency_ms?: number;
    repeat_k?: number | null;
    pass_at_k?: number | null;
    pass_hat_k?: number | null;
    schema_pass_rate?: number | null;
    schema_attempt_count?: number;
    category_reports?: { category: string; total_test_cases: number; passed: number; failed: number; accuracy: number }[];
    error_distribution?: Record<string, number>;
    flaky_cases?: { test_case_id: string; category: string; passed: number; attempts: number; flip_rate: number }[];
  };
};

type FailedCase = {
  test_case_id: string;
  attempt_index: number;
  category: string | null;
  test_source: string | null;
  oracle_type: string | null;
  expected_answer: string | null;
  actual_answer: string | null;
  is_correct: boolean;
  score: number;
  error_type: string | null;
  explanation: string | null;
  latency_ms: number;
};

export type FailedCasesResponse = {
  total: number;
  limit: number;
  offset: number;
  items: FailedCase[];
};

export type TraceRecord = {
  trace_id: string;
  run_id: string;
  test_case_id: string;
  attempt_index: number;
  prompt: string | null;
  raw_output: string | null;
  normalized_output: string | null;
  expected_answer: string | null;
  oracle_details: Record<string, unknown> | null;
  oracle_config: Record<string, unknown> | null;
  category: string | null;
  test_source: string | null;
  oracle_type: string | null;
  score: number;
  is_correct: boolean;
  error_type: string | null;
  explanation: string | null;
  created_at: string | null;
  /** Only when asked for: what the target replied besides the answer. */
  target_result?: { raw?: string; contexts?: unknown[]; tool_calls?: unknown[] } | null;
};

export type TracesResponse = {
  total: number;
  limit: number;
  offset: number;
  items: TraceRecord[];
};

export type JobReportPayload = {
  job: EvaluationJob;
  run_id: string;
  markdown_report: string;
  report: Record<string, unknown>;
};

export type JobClientReportPayload = {
  job: EvaluationJob;
  run_id: string;
  generated_at: string;
  report: Record<string, unknown>;
  failed_case_total: number;
  failed_cases_sample: FailedCase[];
  markdown_report: string;
};

type DatasetOption = {
  id: string;
  label: string;
  input_path: string;
  dataset_version: string | null;
  evaluation_mode: string;
};

export type JobTarget = {
  id: string;
  provider: string;
  model: string;
  model_version: string;
  /** What a job on this target may change, with the defaults. */
  settings: SettingValues;
  /** Generation settings of a job that this target never receives. */
  not_sent?: string[];
};

export type JobOptionsResponse = {
  providers: string[];
  models_by_provider: Record<string, string[]>;
  settings_by_provider: Record<string, SettingValues>;
  datasets: DatasetOption[];
  oracle_profiles: string[];
  oracle_types?: string[];
  evaluation_modes: string[];
  openai_compatible_base_url?: string;
  /** From llmrel.yaml and from the connections saved in the app. */
  targets?: JobTarget[];
  /** With a config file a job cannot use a built-in model. */
  target_required?: boolean;
  defaults?: { temperature: number; max_output_tokens: number; repeat_count: number; timeout_seconds: number;
    seed: number; top_p: number | null } | null;
};

/** A connection saved in the app: a target as llmrel.yaml holds it; the key itself never comes back. */
export type Connection = {
  definition: {
    id: string; provider: string; model: string; base_url?: string; settings?: SettingValues;
    recorder_upstream?: string; telemetry_wait?: number;
    python?: { callable: string };
    http?: {
      url: string; body: Record<string, unknown>; auth?: { type: string; header?: string };
      response: { output: string; contexts?: string; tool_calls?: string; missing_is_empty?: boolean };
    };
  };
  has_key: boolean;
};

export type HealthResponse = {
  status: string;
};

export type ModelsResponse = {
  ollama_reachable: boolean;
  installed_models: string[];
  available_models: string[];
  error: string | null;
};

export type MetricsReport = JobSummaryResult["report"] & { run_id: string };

export type CaseChange = {
  test_case_id: string;
  category: string;
  attempts: number;
  baseline_passed: number;
  candidate_passed: number;
};

export type StatisticalSignificance = {
  method: string;
  p_value: number;
  discordant_pairs: number;
  improved_cases: number;
  regressed_cases: number;
  alpha: number;
  is_significant: boolean;
  verdict: "improved" | "regressed" | "within_noise" | "inconclusive";
};

export type PairedDifference = {
  mean: number;
  ci_low: number;
  ci_high: number;
  cases: number;
  mde: number;
  min_effect: number;
  cases_needed: number;
  /** Too few cases changed for an interval; ci_high is the most the difference can be, either way. */
  bound_only?: boolean;
};

export type RunComparison = {
  eligibility: { eligible: boolean; research_only: boolean; issues: string[] };
  baseline_report: MetricsReport;
  candidate_report: MetricsReport;
  /** What is recorded as different between the two tested systems. */
  differences: { name: string; baseline: unknown; candidate: unknown }[];
  /** Cases whose replies list other sources or other source text; null when the replies list none. */
  sources_changed?: { cases: number; of: number } | null;
  /** Cases with at least one other answer; 0 means the runs answered word for word the same. */
  answers_changed?: { cases: number; of: number } | null;
  case_changes: { regressions: CaseChange[]; improvements: CaseChange[] };
  statistical_significance?: StatisticalSignificance;
  paired_difference?: PairedDifference | null;
  failed_calls?: {
    cases: number;
    baseline: number;
    candidate: number;
    verdict_counted: StatisticalSignificance["verdict"];
    verdict_left_out: StatisticalSignificance["verdict"];
  } | null;
};
