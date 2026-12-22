"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { createJob, getGuide, runJob } from "@/lib/api";
import { jobHref } from "@/lib/format";
import { useRemoteResource } from "@/lib/useRemoteResource";
import { useLocale } from "@/app/LocaleProvider";

const DISMISSED_KEY = "llmrel-guide-dismissed";

export function Guide() {
  const { t } = useLocale();
  const router = useRouter();
  const [dismissed, setDismissed] = useState(true);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const guide = useRemoteResource(dismissed ? null : "guide", getGuide).data;

  useEffect(() => {
    try {
      setDismissed(window.localStorage.getItem(DISMISSED_KEY) === "1");
    } catch {
      setDismissed(false);
    }
  }, []);

  function dismiss() {
    setDismissed(true);
    try {
      window.localStorage.setItem(DISMISSED_KEY, "1");
    } catch {
      // Without storage the guide returns on the next visit.
    }
  }

  async function runDemo(payload: Record<string, unknown>) {
    setBusy(true);
    setError("");
    try {
      const job = await createJob(payload);
      await runJob(job.job_id);
      router.push(jobHref(job.job_id));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : String(failure));
      setBusy(false);
    }
  }

  if (dismissed || !guide) return null;
  const { steps, demo_job: demo, latest_completed_job_id: latest } = guide;
  const state = (done: boolean) => <span className="sr-only"> {t(done ? "guide.done" : "guide.todo")}</span>;
  return (
    <section className="panel" aria-label={t("guide.title")}>
      <div className="panel-head">
        <h2>{t("guide.title")}</h2>
        <button className="btn btn-secondary" type="button" onClick={dismiss}>{t("guide.dismiss")}</button>
      </div>
      <ol className="steps">
        <li className={steps.demo_run ? "done" : undefined}><div>{demo && !steps.demo_run
          ? <button className="btn btn-primary" type="button" disabled={busy} onClick={() => void runDemo(demo)}>{t("guide.demoRun")}</button>
          : t("guide.demoRun")}{state(steps.demo_run)}</div></li>
        <li><div>{latest ? <Link href={jobHref(latest)}><u>{t("guide.readResult")}</u></Link> : t("guide.readResult")}
          <div className="meta">{t("guide.readResultHint")}</div></div></li>
        <li className={steps.configure_target ? "done" : undefined}><div>{t("guide.configureTarget")}{state(steps.configure_target)}
          {!steps.configure_target && <div className="meta">{t("guide.configureTargetHint")} <code>llmrel serve --config llmrel.yaml</code></div>}</div></li>
        <li className={steps.real_run ? "done" : undefined}><div><Link href="/jobs/new"><u>{t("guide.realRun")}</u></Link>{state(steps.real_run)}</div></li>
        <li className={steps.ask_advisor ? "done" : undefined}><div><Link href="/advisor"><u>{t("guide.askAdvisor")}</u></Link>{state(steps.ask_advisor)}</div></li>
      </ol>
      {error && <p className="error" role="alert">{error}</p>}
    </section>
  );
}
