"use client";

// Live progress of one generation (2026-12-07, owner incident): a REAL
// percentage (finished parts + the engine's own decoding progress — never a
// timer), time left from this server's measured speed, place in line, Cancel.

import { engineName } from "@/components/engines";
import { Button } from "@/components/ui";
import { duration } from "@/lib/client";

export type JobStatus = {
  job_id: string;
  voice_id: string;
  engine: string;
  stage: "queued" | "loading" | "generating" | "encoding" | "done" | "error" | "cancelled";
  sentences: number;
  sentence: number;
  sentences_done: number;
  inner: { fraction: number; detail: string };
  percent: number;
  eta_s: number | null;
  eta_initial_s: number | null;
  estimating: boolean;
  elapsed_s: number;
  queue: { position: number | null; holder: string | null };
  slot?: { busy: boolean; running: string | null; running_s: number; waiting: number };
  error: { code: string; message: string } | null;
  cancel_reason: string | null;
  message?: string;
  library_id?: string | null;
  sentence_timeout_s?: number;
};

const STAGE_TEXT: Record<JobStatus["stage"], string> = {
  queued: "Waiting in line",
  loading: "Loading the engine",
  generating: "Speaking",
  encoding: "Finishing",
  done: "Done",
  error: "Stopped by an error",
  cancelled: "Cancelled",
};

export default function JobProgress({ job, cancelling, onCancel }: { job: JobStatus | null; cancelling: boolean; onCancel: () => void }) {
  const final = job !== null && ["done", "error", "cancelled"].includes(job.stage);
  const expected = job?.eta_initial_s ?? null;
  const slow = job !== null && !final && expected !== null && expected > 5 && job.elapsed_s > 2 * expected;
  const percent = job?.percent ?? 0;
  const bar = job?.stage === "error" ? "bg-red-500" : job?.stage === "cancelled" ? "bg-zinc-400" : "bg-indigo-600";
  const holder = job?.stage === "queued" ? (job.queue.holder ?? (job.slot?.busy ? job.slot.running : null)) : null;
  return (
    <section aria-label="Generation progress" className="card rise p-4 sm:p-5">
      <div className="flex items-center justify-between gap-3">
        <div className="min-w-0">
          <p className="text-sm font-medium text-zinc-900" aria-live="polite">
            {job ? STAGE_TEXT[job.stage] : "Starting…"}
            {job?.stage === "queued" && job.queue.position ? `, number ${job.queue.position}` : ""}
            {job?.stage === "generating" && job.sentences > 1 ? `, part ${Math.max(1, job.sentence)} of ${job.sentences}` : ""}
          </p>
          <p className="mt-0.5 truncate text-xs text-zinc-500">
            {holder ? `Busy with ${holder}` : job ? engineName(job.engine) : ""}
            {job && !final && job.stage !== "queued" && (job.eta_s === null ? ` · ${duration(job.elapsed_s)} so far` : ` · about ${duration(job.eta_s)} left`)}
            {job && final && ` · took ${duration(job.elapsed_s)}`}
          </p>
        </div>
        {!final && (
          <Button size="sm" variant={slow ? "dangerSolid" : "secondary"} busy={cancelling} disabled={!job} onClick={onCancel}>
            {cancelling ? "Stopping…" : "Cancel"}
          </Button>
        )}
      </div>
      <div className="mt-3 flex items-center gap-3">
        <div className="h-2 flex-1 overflow-hidden rounded-full bg-zinc-200" role="progressbar" aria-label="Progress" aria-valuenow={Math.round(percent)} aria-valuemin={0} aria-valuemax={100}>
          <div className={`h-full rounded-full ${bar} transition-[width] duration-500`} style={{ width: `${percent}%` }} />
        </div>
        <span className="w-10 text-right text-xs tabular-nums text-zinc-600">{percent.toFixed(0)}%</span>
      </div>
      {slow && !cancelling && (
        <p role="alert" className="mt-3 text-sm text-amber-800">
          This is taking more than twice as long as expected. You can keep waiting, or cancel and try a shorter text.
        </p>
      )}
    </section>
  );
}
