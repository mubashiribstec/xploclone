"use client";

// Live progress of one generation job (2026-12-07, owner incident): stage,
// part N of M, a REAL percentage (finished parts + the engine's own decoding
// progress — never a timer), ETA from this server's measured speed, queue
// position, and Cancel. On error/cancel the bar stays at its last real
// value with the reason; it never jumps to 100 %.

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
  sentence_timeout_s?: number;
};

const STAGES: { id: JobStatus["stage"]; label: string }[] = [
  { id: "queued", label: "Queued" },
  { id: "loading", label: "Loading model" },
  { id: "generating", label: "Generating" },
  { id: "encoding", label: "Encoding WAV" },
  { id: "done", label: "Done" },
];

export function fmtDuration(s: number | null | undefined): string {
  if (s === null || s === undefined || !Number.isFinite(s)) return "—";
  const v = Math.max(0, Math.round(s));
  if (v < 60) return `${v} s`;
  const m = Math.floor(v / 60);
  const r = v % 60;
  return m < 60 ? `${m} min ${String(r).padStart(2, "0")} s` : `${Math.floor(m / 60)} h ${m % 60} min`;
}

export default function JobProgress({
  job,
  cancelling,
  onCancel,
  expectedTotalS,
}: {
  job: JobStatus | null;
  cancelling: boolean;
  onCancel: () => void;
  expectedTotalS: number | null;
}) {
  if (!job) {
    return (
      <div className="rounded-2xl border border-zinc-200 bg-white p-4 text-sm text-zinc-600 shadow-sm">
        Starting…
      </div>
    );
  }
  const final = job.stage === "done" || job.stage === "error" || job.stage === "cancelled";
  const stageIndex = STAGES.findIndex((s) => s.id === job.stage);
  const slow = !final && expectedTotalS !== null && job.elapsed_s > 2 * expectedTotalS && expectedTotalS > 5;
  const barTone = job.stage === "error" ? "bg-red-500" : job.stage === "cancelled" ? "bg-zinc-400" : "bg-indigo-500";
  return (
    <section aria-label="Generation progress" className="rounded-2xl border border-zinc-200 bg-white p-5 shadow-sm">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <ol className="flex flex-wrap items-center gap-1 text-xs">
          {STAGES.map((s, i) => (
            <li
              key={s.id}
              className={`rounded-full px-2 py-0.5 ${
                s.id === job.stage
                  ? "bg-indigo-600 text-white"
                  : !final && i < stageIndex
                    ? "bg-indigo-50 text-indigo-700"
                    : "bg-zinc-100 text-zinc-500"
              }`}
            >
              {s.label}
              {s.id === "queued" && job.stage === "queued" && job.queue.position ? ` (position ${job.queue.position})` : ""}
            </li>
          ))}
          {(job.stage === "error" || job.stage === "cancelled") && (
            <li className={`rounded-full px-2 py-0.5 text-white ${job.stage === "error" ? "bg-red-600" : "bg-zinc-600"}`}>
              {job.stage === "error" ? "Error" : "Cancelled"}
            </li>
          )}
        </ol>
        {!final && (
          <button
            type="button"
            onClick={onCancel}
            disabled={cancelling}
            className={`rounded-lg px-4 py-1.5 text-sm font-semibold ${
              slow ? "bg-red-600 text-white hover:bg-red-700" : "border border-zinc-300 bg-white text-zinc-800 hover:bg-zinc-50"
            } disabled:opacity-50`}
          >
            {cancelling ? "Cancelling…" : "Cancel"}
          </button>
        )}
      </div>

      <div className="mt-4 h-3 w-full overflow-hidden rounded-full bg-zinc-100" role="progressbar" aria-valuenow={job.percent} aria-valuemin={0} aria-valuemax={100}>
        <div className={`h-3 ${barTone} transition-[width] duration-500`} style={{ width: `${job.percent}%` }} />
      </div>

      <div className="mt-2 flex flex-wrap items-center justify-between gap-2 text-sm text-zinc-700">
        <span>
          <strong>{job.percent.toFixed(0)}%</strong>
          {job.sentences > 1 && (
            <>
              {" "}· part {Math.max(1, job.sentence)} of {job.sentences}
            </>
          )}
          {job.stage === "generating" && job.inner.fraction > 0 && (
            <span className="text-zinc-500"> · this part {Math.round(job.inner.fraction * 100)}% decoded</span>
          )}
        </span>
        <span className="text-zinc-600">
          {final
            ? `took ${fmtDuration(job.elapsed_s)}`
            : job.stage === "queued"
              ? `waiting ${fmtDuration(job.elapsed_s)}`
              : job.estimating || job.eta_s === null
                ? `elapsed ${fmtDuration(job.elapsed_s)} · ETA estimating…`
                : `elapsed ${fmtDuration(job.elapsed_s)} · ETA ~${fmtDuration(job.eta_s)}`}
        </span>
      </div>

      <p className="mt-1 text-xs text-zinc-500">
        {job.engine} · {job.voice_id}
        {job.stage === "queued" && job.queue.holder ? ` · slot busy with ${job.queue.holder}` : ""}
        {job.stage === "queued" && job.slot?.busy && !job.queue.holder ? ` · slot busy with ${job.slot.running}` : ""}
      </p>

      {cancelling && !final && (
        <p className="mt-2 text-sm text-zinc-600">
          Cancelling… the engine stops inside the step it is running (usually within seconds; at most
          {" "}{fmtDuration(job.sentence_timeout_s ?? null)} for one part).
        </p>
      )}
      {slow && !cancelling && (
        <p role="alert" className="mt-3 rounded-lg bg-amber-50 p-3 text-sm text-amber-900">
          This is taking longer than expected (more than twice the estimate). Cancel, or keep waiting?
        </p>
      )}
      {job.stage === "error" && (
        <p role="alert" className="mt-3 rounded-lg bg-red-50 p-3 text-sm text-red-800">
          {job.message || job.error?.message || "The job failed."} Stopped at {job.percent.toFixed(0)}%.
        </p>
      )}
      {job.stage === "cancelled" && (
        <p className="mt-3 rounded-lg bg-zinc-50 p-3 text-sm text-zinc-700">
          {job.message || "Cancelled."} Stopped at {job.percent.toFixed(0)}%; nothing was saved.
        </p>
      )}
    </section>
  );
}
