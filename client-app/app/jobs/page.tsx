"use client";

import { useState } from "react";
import Link from "next/link";
import { getQueueStats, listJobs } from "@/lib/api";
import { useRemoteResource } from "@/lib/useRemoteResource";
import { formatDate, formatPercent } from "@/lib/format";
import { useLocale } from "@/app/LocaleProvider";
import { Meter, PageHeader, Pager, StatusPill } from "@/app/ui";
import type { TranslationKey } from "@/lib/i18n";

const STATUSES = ["draft", "queued", "running", "completed", "failed", "canceled"] as const;
const STATUS_CHIP_KEYS: Record<"all" | (typeof STATUSES)[number], TranslationKey> = {
  all: "statusChip.all",
  draft: "statusChip.draft",
  queued: "statusChip.queued",
  running: "statusChip.running",
  completed: "statusChip.completed",
  failed: "statusChip.failed",
  canceled: "statusChip.canceled"
};
const SORT_KEYS: Record<"created_at:desc" | "created_at:asc" | "updated_at:desc", TranslationKey> = {
  "created_at:desc": "jobs.sort.newest",
  "created_at:asc": "jobs.sort.oldest",
  "updated_at:desc": "jobs.sort.updated"
};

export default function JobsPage() {
  const { locale, t } = useLocale();
  const [statusFilter, setStatusFilter] = useState("all");
  const [searchInput, setSearchInput] = useState("");
  const [searchFilter, setSearchFilter] = useState("");
  const [sortBy, setSortBy] = useState<"created_at" | "updated_at">("created_at");
  const [sortOrder, setSortOrder] = useState<"desc" | "asc">("desc");
  const [jobsOffset, setJobsOffset] = useState(0);
  // Completed jobs picked for comparison, in selection order: the first is the baseline.
  const [selected, setSelected] = useState<string[]>([]);
  const [refresh, setRefresh] = useState(0);
  const jobsPageSize = 25;
  const stats = useRemoteResource("queue-stats", getQueueStats, refresh, 3000);
  const queueStats = stats.data;
  const shouldPoll = !!queueStats?.by_status.queued || !!queueStats?.by_status.running;
  const result = useRemoteResource(JSON.stringify([statusFilter, jobsOffset, sortBy, sortOrder, searchFilter]),
    () => listJobs({ status: statusFilter, limit: jobsPageSize, offset: jobsOffset, sortBy, sortOrder, searchQuery: searchFilter }),
    refresh, shouldPoll ? 3000 : 0);
  const jobs = result.data?.items || [];
  const totalJobs = result.data?.total || 0;
  const loading = result.loading;
  function load() { setRefresh(value => value + 1); }

  const queued = queueStats?.by_status.queued ?? 0;
  const filtered = statusFilter !== "all" || !!searchFilter;
  function applySearch() { setSearchFilter(searchInput.trim()); setJobsOffset(0); }

  return (
    <main className="page">
      <PageHeader title={t("jobs.title")} subtitle={t("jobs.subtitle")}>
        <button className="btn btn-secondary" onClick={() => void load()} type="button">{t("common.refresh")}</button>
        <Link className="btn btn-primary" href="/jobs/new">{t("jobs.newJob")}</Link>
      </PageHeader>

      <section className="panel">
        <div className="chips" role="group" aria-label={t("jobs.filterByStatus")}>
          {(["all", ...STATUSES] as const).map(status => (
            <button key={status} className="chip" aria-pressed={statusFilter === status} type="button"
              onClick={() => { setStatusFilter(status); setJobsOffset(0); }}>
              {t(STATUS_CHIP_KEYS[status])}
              {queueStats && <span className="chip-count">{status === "all" ? queueStats.total : queueStats.by_status[status] ?? 0}</span>}
            </button>
          ))}
        </div>
        <div className="toolbar">
          <label className="search">
            <span className="sr-only">{t("jobs.searchLabel")}</span>
            <input
              className="input"
              type="search"
              placeholder={t("jobs.searchPlaceholder")}
              value={searchInput}
              onChange={(event) => setSearchInput(event.target.value)}
              onKeyDown={(event) => { if (event.key === "Enter") applySearch(); }}
            />
          </label>
          <button className="btn btn-secondary" onClick={applySearch} type="button">
            {t("jobs.applySearch")}
          </button>
          {selected.length === 2 ? <Link className="btn btn-primary" href={`/compare?baseline=${selected[0]}&candidate=${selected[1]}`}>{t("jobs.compareSelected")}</Link>
            : <span className="meta">{selected.length ? t("jobs.selectOneMore") : t("jobs.selectTwo")}</span>}
          {searchFilter && <button
            className="btn btn-secondary"
            onClick={() => {
              setSearchInput("");
              setSearchFilter("");
              setJobsOffset(0);
            }}
            type="button"
          >
            {t("jobs.clearSearch")}
          </button>}
          <label>
            <span className="sr-only">{t("jobs.sortLabel")}</span>
            <select value={`${sortBy}:${sortOrder}`} onChange={(event) => {
              const [by, order] = event.target.value.split(":") as ["created_at" | "updated_at", "desc" | "asc"];
              setSortBy(by); setSortOrder(order); setJobsOffset(0);
            }}>
              {(Object.entries(SORT_KEYS) as [keyof typeof SORT_KEYS, TranslationKey][]).map(([value, key]) => (
                <option key={value} value={value}>{t(key)}</option>
              ))}
            </select>
          </label>
        </div>
        {searchFilter && <p className="meta">{t("jobs.searchActive")} <code>{searchFilter}</code></p>}
        {(queued > 0 || !!queueStats?.by_status.running) && <p className="meta" role="status">{t("jobs.pollingNotice")}</p>}
        {result.error && <p className="error" role="alert">{t("jobs.errorPrefix")} {result.error}</p>}
        {stats.error && <p className="error" role="alert">{t("jobs.queueStatsErrorPrefix")} {stats.error}</p>}
        {loading && !jobs.length && <p className="meta">{t("jobs.loading")}</p>}
        {!loading && !result.error && jobs.length === 0 && <div className="empty">
          {filtered ? <p>{t("jobs.emptyFiltered")}</p> : <>
            <p>{t("jobs.emptyNone")}</p>
            <Link className="btn btn-primary" href="/jobs/new">{t("jobs.createFirst")}</Link>
          </>}
        </div>}
        {jobs.length > 0 && (
          <div className="table-wrap" tabIndex={0} role="region" aria-label={t("jobs.tableRegion")}>
            <table className="job-table">
              <thead>
                <tr>
                  <th>{t("jobs.col.job")}</th>
                  <th>{t("jobs.col.status")}</th>
                  <th>{t("jobs.col.model")}</th>
                  <th className="col-optional">{t("jobs.col.dataset")}</th>
                  <th>{t("jobs.col.result")}</th>
                  <th className="col-optional">{t("jobs.col.owner")}</th>
                </tr>
              </thead>
              <tbody>
                {jobs.map((job) => {
                  const rate = job.attempts ? (job.passed_attempts ?? 0) / job.attempts : null;
                  const owner = [job.submitted_by, job.client_name, job.team_name].filter(Boolean).join(" · ");
                  return (
                    <tr key={job.job_id}>
                      <td>
                        {job.status === "completed" && <input type="checkbox" className="row-select"
                          aria-label={t("jobs.selectForComparison", { name: job.project_name || job.job_id })}
                          checked={selected.includes(job.job_id)}
                          disabled={!selected.includes(job.job_id) && selected.length === 2}
                          onChange={event => setSelected(current => event.target.checked ? [...current, job.job_id] : current.filter(id => id !== job.job_id))} />}
                        <Link href={`/jobs/${job.job_id}`}>
                          <strong>{job.project_name || t("jobs.jobFallback", { id: job.job_id.slice(0, 8) })}</strong>
                        </Link>
                        <div className="meta"><code>{job.job_id.slice(0, 8)}</code> · {formatDate(job.created_at, locale)}</div>
                      </td>
                      <td>
                        <StatusPill status={job.status} />
                      </td>
                      <td>
                        <code>{job.model_name}</code>
                        <div className="meta">{job.provider}</div>
                      </td>
                      <td className="col-optional">
                        {job.dataset_version || t("common.auto")}
                        <div className="meta">{job.evaluation_mode}</div>
                      </td>
                      <td>
                        {job.status === "running" && job.progress_total ? <>
                          <span className="meta">{t("jobs.attemptsProgress", { done: job.progress_done ?? 0, total: job.progress_total })}</span>
                          <Meter small tone="neutral" rate={(job.progress_done ?? 0) / job.progress_total} />
                        </> : rate === null ? <span className="meta">{job.linked_run_id ? t("jobs.noAttempts") : t("jobs.notRun")}</span> : <>
                          <strong>{formatPercent(rate, 0, locale)}</strong>{" "}
                          <span className="meta">{t("jobs.passedCount", { passed: job.passed_attempts ?? 0, total: job.attempts ?? 0 })}</span>
                          <Meter small rate={rate} />
                        </>}
                      </td>
                      <td className="meta col-optional">{owner || "—"}</td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        )}
        <Pager offset={jobsOffset} count={jobs.length} total={totalJobs} pageSize={jobsPageSize} loading={loading} onPage={setJobsOffset} />
      </section>
    </main>
  );
}
