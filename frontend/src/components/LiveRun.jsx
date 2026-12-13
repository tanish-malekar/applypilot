import { ArrowUpRight, CheckCheck, FileCheck2, History, ShieldCheck } from "lucide-react";
import BrowserEvidence from "./BrowserEvidence.jsx";
import FormQuestions from "./FormQuestions.jsx";
import Takeover from "./Takeover.jsx";
import { pretty, statusNames } from "../lib/ui.js";

const PROGRESS = {
  queued:
    "Waiting in your queue. Applications go out one at a time, spaced a few minutes apart.",
  running: "Your agents are tailoring the resume and filling the form.",
};

export default function LiveRun({ run, busy, onResume }) {
  const pending = run.pending?.[0];
  return (
    <div className="run-content">
      <div className="run-heading">
        <span className="eyebrow">{run.job.company}</span>
        <h3>{run.job.title}</h3>
        {run.job.source_url && (
          <a className="text-link" href={run.job.source_url} target="_blank" rel="noopener noreferrer">
            Original job posting <ArrowUpRight size={14} />
          </a>
        )}
      </div>
      {PROGRESS[run.status] && (
        <p className="notice" role="status">
          {PROGRESS[run.status]}
        </p>
      )}
      {run.status === "needs_user" && (
        <Takeover runId={run.run_id} reason={run.takeover?.reason} />
      )}
      {run.status === "needs_information" && pending && (
        <FormQuestions pending={pending} onResume={onResume} busy={busy} />
      )}
      {run.status === "unconfirmed" && (
        <p className="notice">
          Submit was clicked but the site showed no confirmation. Check your email
          before applying again.
        </p>
      )}
      {run.status === "ready_not_submitted" && (
        <p className="notice">
          This server is in practice mode: the form was filled and verified but not
          submitted.
        </p>
      )}
      {run.verification && (
        <div className={"verification " + (run.verification.passed ? "verified" : "failed")}>
          <ShieldCheck size={16} />
          <span>
            {run.verification.passed
              ? "Every filled field was read back and matches."
              : run.verification.errors.join("; ")}
          </span>
        </div>
      )}
      {run.receipt && (
        <div className="receipt">
          <CheckCheck size={19} />
          <div>
            <b>Application submitted</b>
            <code>{run.receipt}</code>
          </div>
        </div>
      )}
      {run.fields?.length > 0 && (
        <details className="disclosure">
          <summary>
            <span>
              <FileCheck2 size={16} /> Filled fields
            </span>
            <span className="activity-count">{run.fields.length}</span>
          </summary>
          <dl className="filled-fields">
            {run.fields.map((field) => (
              <div key={field.label}>
                <dt>{field.label}</dt>
                <dd>{[field.value].flat().join(", ")}</dd>
              </div>
            ))}
          </dl>
        </details>
      )}
      {run.browser?.screenshot && (
        <details className="disclosure">
          <summary>
            <span>
              <FileCheck2 size={16} /> Browser evidence
            </span>
          </summary>
          <BrowserEvidence path={`/api/runs/${run.run_id}/screenshot?t=${run.trace.length}`} />
        </details>
      )}
      <details className="disclosure" open={run.status === "failed"}>
        <summary>
          <span>
            <History size={16} /> Agent activity
          </span>
          <span className="activity-count">{statusNames[run.status] || pretty(run.status)}</span>
        </summary>
        <ol className="agent-timeline">
          {run.trace.map((event, index) => (
            <li key={index}>
              <span className="timeline-dot" />
              <div>
                <b>{pretty(event.agent)}</b>
                <p>{event.message}</p>
              </div>
            </li>
          ))}
        </ol>
      </details>
    </div>
  );
}
