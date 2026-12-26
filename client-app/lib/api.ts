import type {
  Connection,
  JobClientReportPayload,
  EvaluationJob,
  EvaluationJobListResponse,
  FailedCasesResponse,
  HealthResponse,
  JobOptionsResponse,
  JobReportPayload,
  JobSummaryResult,
  ModelsResponse,
  QueueScheduleResult,
  RunComparison,
  QueueStatsResult,
  RegradeResult,
  SettingValues,
  Guide,
  Study,
  StudySummary,
  TargetCheckResult,
  TestSet,
  TestSetDetail,
  TracesResponse
} from "./types";
import { requestDownload, requestJson } from "./apiClient";
import { validateJobOptions } from "./jobForm";

export function listConnections(): Promise<Connection[]> {
  return requestJson<Connection[]>("/connections");
}

/** `config` is llmrel.yaml text with one target; an empty key keeps the saved one. */
export function saveConnection(config: string, key: string): Promise<Connection> {
  return requestJson<Connection>("/connections", { method: "POST", body: { config, key } });
}

export function deleteConnection(id: string): Promise<void> {
  return requestJson<void>(`/connections/${encodeURIComponent(id)}`, { method: "DELETE" });
}

export function getJobFailedCasesCsv(jobId: string): Promise<Blob> {
  return requestDownload(`/evaluation-jobs/${encodeURIComponent(jobId)}/failed-cases.csv`);
}

export function listJobs(params?: {
  status?: string;
  limit?: number;
  offset?: number;
  sortBy?: "created_at" | "updated_at";
  sortOrder?: "asc" | "desc";
  searchQuery?: string;
}): Promise<EvaluationJobListResponse> {
  const query = new URLSearchParams();
  if (params?.status && params.status !== "all") {
    query.set("status", params.status);
  }
  if (typeof params?.limit === "number" && params.limit > 0) {
    query.set("limit", String(params.limit));
  }
  if (typeof params?.offset === "number" && params.offset >= 0) {
    query.set("offset", String(params.offset));
  }
  if (params?.sortBy) {
    query.set("sort_by", params.sortBy);
  }
  if (params?.sortOrder) {
    query.set("sort_order", params.sortOrder);
  }
  const normalizedSearchQuery = (params?.searchQuery || "").trim();
  if (normalizedSearchQuery) {
    query.set("q", normalizedSearchQuery);
  }
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return requestJson<EvaluationJobListResponse>(`/evaluation-jobs${suffix}`);
}

export function getJobOptions(): Promise<JobOptionsResponse> {
  return requestJson<JobOptionsResponse>("/evaluation-jobs/options").then(validateJobOptions);
}

/** One prompt through a configured target; nothing is stored. POSTs carry no client timeout. */
export function checkTarget(targetId: string, body: { prompt?: string; settings?: SettingValues } = {}): Promise<TargetCheckResult> {
  return requestJson<TargetCheckResult>(`/targets/${encodeURIComponent(targetId)}/check`, { method: "POST", body });
}

export function listTestSets(): Promise<TestSet[]> {
  return requestJson<TestSet[]>("/test-sets");
}

export function getTestSet(name: string, version?: string): Promise<TestSetDetail> {
  return requestJson<TestSetDetail>(`/test-sets/${encodeURIComponent(name)}${version ? `?version=${encodeURIComponent(version)}` : ""}`);
}

/** Every save adds a version; `based_on` is the newest version the user has seen (0: a new set), so nobody's change is overwritten. */
export function saveTestSet(body: { name: string; based_on: number; note?: string }
  & ({ cases: unknown[] } | { content: string; format: string } | { input_path: string } | { job_id: string })): Promise<TestSet> {
  return requestJson<TestSet>("/test-sets", { method: "POST", body });
}

export function getGuide(): Promise<Guide> {
  return requestJson<Guide>("/guide");
}

export function listStudies(): Promise<StudySummary[]> {
  return requestJson<StudySummary[]>("/studies");
}

export function getStudy(studyId: string): Promise<Study> {
  return requestJson<Study>(`/studies/${encodeURIComponent(studyId)}`);
}

/** Stores one draft per candidate and returns the call count; nothing runs before startStudy. */
export function createStudy(payload: Record<string, unknown>): Promise<Study> {
  return requestJson<Study>("/studies", { method: "POST", body: payload });
}

export function startStudy(studyId: string): Promise<Study> {
  return requestJson<Study>(`/studies/${encodeURIComponent(studyId)}/start`, { method: "POST" });
}

export function createJob(payload: Record<string, unknown>): Promise<EvaluationJob> {
  return requestJson<EvaluationJob>("/evaluation-jobs", { method: "POST", body: payload });
}

/** Copies the frozen dataset and settings; swapping the model (or, with a server config, the target) or some settings keeps the pair comparable. */
export function duplicateJob(jobId: string, swap?: ({ provider: string; model_name: string } | { target_id: string })
  & { model_version?: string; settings?: SettingValues }): Promise<EvaluationJob> {
  return requestJson<EvaluationJob>(`/evaluation-jobs/${jobId}/duplicate`, { method: "POST", ...(swap ? { body: swap } : {}) });
}

export function retryJob(jobId: string, queue = true): Promise<EvaluationJob> {
  return requestJson<EvaluationJob>(`/evaluation-jobs/${jobId}/retry`, {
    method: "POST",
    body: { queue }
  });
}

/** Grades the saved answers again without calling the model; `save` stores the outcome as a new job. */
export function regradeJob(jobId: string, body: { save: boolean; edits?: Record<string, unknown>[]; rules_from_job_id?: string }): Promise<RegradeResult> {
  return requestJson<RegradeResult>(`/evaluation-jobs/${encodeURIComponent(jobId)}/regrade`, { method: "POST", body });
}

export function getJob(jobId: string): Promise<EvaluationJob> {
  return requestJson<EvaluationJob>(`/evaluation-jobs/${jobId}`);
}

/** Schedules execution and returns at once (HTTP 202); poll the job for progress. */
export function runJob(jobId: string): Promise<EvaluationJob> {
  return requestJson<EvaluationJob>(`/evaluation-jobs/${jobId}/run`, { method: "POST" });
}

export function queueJob(jobId: string): Promise<EvaluationJob> {
  return requestJson<EvaluationJob>(`/evaluation-jobs/${jobId}/queue`, { method: "POST" });
}

export function cancelJob(jobId: string, reason = ""): Promise<EvaluationJob> {
  return requestJson<EvaluationJob>(`/evaluation-jobs/${jobId}/cancel`, {
    method: "POST",
    body: { reason }
  });
}

export function processQueue(maxJobs = 10): Promise<QueueScheduleResult> {
  return requestJson<QueueScheduleResult>(`/evaluation-jobs/process-queue?max_jobs=${maxJobs}`, {
    method: "POST"
  });
}

export function getQueueStats(): Promise<QueueStatsResult> {
  return requestJson<QueueStatsResult>("/evaluation-jobs/queue/stats");
}

export function getJobSummary(jobId: string): Promise<JobSummaryResult> {
  return requestJson<JobSummaryResult>(`/evaluation-jobs/${jobId}/summary`);
}

export function getJobFailedCases(
  jobId: string,
  options?: { limit?: number; offset?: number; errorType?: string; category?: string }
): Promise<FailedCasesResponse> {
  const query = new URLSearchParams();
  query.set("limit", String(options?.limit ?? 50));
  query.set("offset", String(options?.offset ?? 0));
  if (options?.errorType) query.set("error_type", options.errorType);
  if (options?.category) query.set("category", options.category);
  return requestJson<FailedCasesResponse>(`/evaluation-jobs/${jobId}/failed-cases?${query.toString()}`);
}

export function getJobTraces(
  jobId: string,
  options?: { limit?: number; offset?: number; onlyFailed?: boolean; testCaseId?: string; withReply?: boolean }
): Promise<TracesResponse> {
  const query = new URLSearchParams();
  query.set("limit", String(options?.limit ?? 50));
  query.set("offset", String(options?.offset ?? 0));
  query.set("only_failed", String(options?.onlyFailed ?? true));
  const normalizedTestCaseId = (options?.testCaseId || "").trim();
  if (normalizedTestCaseId) {
    query.set("test_case_id", normalizedTestCaseId);
  }
  if (options?.withReply) query.set("include_target_result", "true");
  return requestJson<TracesResponse>(`/evaluation-jobs/${jobId}/traces?${query.toString()}`);
}

export function getJobReport(jobId: string): Promise<JobReportPayload> {
  return requestJson<JobReportPayload>(`/evaluation-jobs/${jobId}/report`);
}

export function getJobClientReport(jobId: string, failedCaseLimit = 20): Promise<JobClientReportPayload> {
  return requestJson<JobClientReportPayload>(
    `/evaluation-jobs/${jobId}/client-report?failed_case_limit=${failedCaseLimit}`
  );
}

export function getHealth(): Promise<HealthResponse> {
  return requestJson<HealthResponse>("/health");
}

export function getModels(): Promise<ModelsResponse> {
  return requestJson<ModelsResponse>("/models");
}

/** Backend-owned comparison; HTTP 409 carries the eligibility issues when runs are not comparable. */
export function compareRuns(baselineRunId: string, candidateRunId: string): Promise<RunComparison> {
  return requestJson<RunComparison>("/internal/metrics/compare", {
    method: "POST",
    body: { run_ids: [baselineRunId, candidateRunId] }
  });
}
