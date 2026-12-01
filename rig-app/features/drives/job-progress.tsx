"use client";
import { Check, Loader2, AlertCircle, ChevronDown, Clock3 } from "lucide-react";
import {
  Task,
  TaskTrigger,
  TaskContent,
  TaskItem,
} from "@/components/ai-elements/task";
import { duration, stageTitle } from "./presentation";
import type { Job } from "./types";
export function JobProgress({ job }: { job: Job }) {
  const running = job.stages.filter((s) => s.status === "running");
  return (
    <section className="rounded-md border bg-white p-6">
      <div className="mb-6 flex items-center justify-between">
        <h2 className="text-lg font-semibold">Processing activity</h2>
        <span className="flex items-center gap-2 text-sm text-muted-foreground">
          <Clock3 className="size-4" />
          {duration(job.elapsed_seconds)}
        </span>
      </div>
      {job.status === "running" || job.status === "queued" ? (
        <div role="status" className="mb-6 rounded-md bg-muted p-4">
          <p className="text-sm font-medium">
            {running.length
              ? running.map((s) => stageTitle(s.name)).join(" · ")
              : "Preparing the next step"}
          </p>
          <p className="mt-2 text-sm text-muted-foreground">
            You can leave this page and return from Your drives. Processing
            continues while the local service is running.
          </p>
        </div>
      ) : null}
      <Task defaultOpen={job.status !== "succeeded"}>
        <TaskTrigger title="Processing steps">
          <button className="flex w-full items-center justify-between text-sm font-medium">
            <span>
              {job.stages.filter((s) => s.status === "succeeded").length} steps
              completed
              {running.length > 0 ? ` · ${running.length} in progress` : ""}
            </span>
            <ChevronDown className="size-4" />
          </button>
        </TaskTrigger>
        <TaskContent>
          <div className="max-h-96 space-y-5 overflow-y-auto pr-2">
            {job.stages.map((stage, i) => (
              <TaskItem key={`${stage.name}-${i}`}>
                <div className="flex items-start gap-3">
                  {stage.status === "succeeded" ? (
                    <Check className="mt-0.5 size-4 shrink-0 text-emerald-700" />
                  ) : stage.status === "running" ? (
                    <Loader2 className="mt-0.5 size-4 shrink-0 animate-spin" />
                  ) : (
                    <AlertCircle className="mt-0.5 size-4 shrink-0 text-destructive" />
                  )}
                  <span className="flex-1 text-foreground">
                    {stageTitle(stage.name)}
                  </span>
                  <span className="text-xs tabular-nums">
                    {duration(stage.elapsed_seconds)}
                  </span>
                </div>
              </TaskItem>
            ))}
          </div>
        </TaskContent>
      </Task>
      <p className="mt-6 text-xs leading-relaxed text-muted-foreground">
        Some steps run together. Times show elapsed work, not a predicted finish
        time.
      </p>
    </section>
  );
}
