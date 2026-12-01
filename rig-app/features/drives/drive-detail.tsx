"use client";
import { useState } from "react";
import Link from "next/link";
import useSWR from "swr";
import { toast } from "sonner";
import { Box, Download, Loader2, Play, Orbit } from "lucide-react";
import { api, artifact } from "./api";
import { recipe, status } from "./presentation";
import type { Job } from "./types";
import { JobProgress } from "./job-progress";
import { InteractiveViewer } from "@/features/viewer/interactive-viewer";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Tabs, TabsList, TabsTrigger, TabsContent } from "@/components/ui/tabs";
import { Skeleton } from "@/components/ui/skeleton";
export function DriveDetail({ id }: { id: string }) {
  const {
    data: job,
    error,
    mutate,
  } = useSWR<Job>(`/jobs/${id}`, api, {
    refreshInterval: (data) =>
      data && ["queued", "running"].includes(data.status) ? 3000 : 0,
  });
  const [tab, setTab] = useState("video"),
    [pending, setPending] = useState(false),
    [mediaError, setMediaError] = useState(false);
  async function resumeProcessing() {
    setPending(true);
    try {
      await api(`/jobs/${id}/retry`, {
        method: "POST",
      });
      await mutate();
      toast.success("Processing resumed");
    } catch (e) {
      toast.error((e as Error).message);
    } finally {
      setPending(false);
    }
  }
  if (error)
    return (
      <div role="alert">
        <h1 className="text-3xl font-semibold">
          This drive couldn’t be loaded
        </h1>
        <p className="mt-4 text-muted-foreground">{error.message}</p>
        <Button onClick={() => mutate()} className="mt-6">
          Try again
        </Button>
      </div>
    );
  if (!job)
    return (
      <div className="space-y-6">
        <Skeleton className="h-12 w-72" />
        <Skeleton className="aspect-video w-full rounded-md" />
      </div>
    );
  const final = job.status === "succeeded",
    finalWorld = final || !!job.final_replay?.ready_at,
    output = finalWorld ? job.artifacts : job.preview_artifacts,
    ready = !!output.replay_url;
  return (
    <>
      <Link
        href="/drives"
        className="text-sm text-muted-foreground hover:text-foreground"
      >
        Drives /{" "}
        {new Date(job.created_at).toLocaleDateString(undefined, {
          month: "short",
          day: "numeric",
        })}
      </Link>
      <div className="mb-8 mt-6 flex flex-wrap items-center justify-between gap-4">
        <div>
          <div className="mb-3 flex gap-2">
            <Badge variant="secondary">{recipe(job)}</Badge>
            <Badge variant="outline">{status(job)}</Badge>
          </div>
          <h1 className="text-3xl font-semibold md:text-4xl">
            {final
              ? "Reconstruction complete"
              : finalWorld
                ? "Your world is ready"
              : ready
                ? "Preview ready"
                : job.status === "failed" || job.status === "interrupted"
                  ? "Processing needs attention"
                  : "Processing your clips"}
          </h1>
          <p className="mt-3 text-muted-foreground">
            {job.options.duration_seconds} seconds · Six cameras ·{" "}
            {final
              ? "Play the drive or explore it from any angle."
              : finalWorld
                ? job.status === "running"
                  ? "Explore your refined world while we render its video."
                  : "Your refined world is available. Resume processing to finish its video."
              : ready
                ? "Explore the preview while we finish your world."
                : "Follow along as your clips become a moving world."}
          </p>
        </div>
        {output.video_url && (
          <Button asChild variant="outline">
            <a href={artifact(output.video_url)} download={`rig-${id}.mp4`}>
              <Download />
              Save video
            </a>
          </Button>
        )}
      </div>
      {(job.status === "failed" || job.status === "interrupted") && (
        <div
          role="alert"
          className="mb-6 rounded-md border border-destructive/20 bg-red-50 p-5 text-sm"
        >
          <p className="font-medium">Processing needs attention</p>
          <p className="mt-2 break-words text-muted-foreground">
            {typeof job.error === "string"
              ? job.error
              : job.error?.message ||
                "Processing stopped. Resume from the saved checkpoints."}
          </p>
          <Button
            className="mt-4"
            disabled={pending}
            onClick={resumeProcessing}
          >
            {pending ? "Resuming…" : "Resume processing"}
          </Button>
        </div>
      )}
      {ready ? (
        <section className="mb-8">
          <Tabs
            value={output.video_url ? tab : "interactive"}
            onValueChange={setTab}
          >
            <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
              <TabsList>
                <TabsTrigger value="video" disabled={!output.video_url}>
                  <Play className="size-4" />
                  Replay
                </TabsTrigger>
                <TabsTrigger value="interactive">
                  <Orbit className="size-4" />
                  Interactive
                </TabsTrigger>
              </TabsList>
              <div className="flex items-center gap-4">
                <span className="text-sm text-muted-foreground">
                  {finalWorld
                    ? job.options.quality === "fast"
                      ? "Draft"
                      : "Refined"
                    : "Draft preview"}
                </span>
              </div>
            </div>
            <TabsContent value="video">
              <div className="overflow-hidden rounded-md bg-neutral-950">
                <video
                  key={output.video_url}
                  src={artifact(output.video_url)}
                  poster={artifact(output.poster_url)}
                  controls
                  playsInline
                  preload="metadata"
                  className="aspect-video w-full"
                  onError={() => setMediaError(true)}
                />
              </div>
              {mediaError && (
                <p role="alert" className="mt-3 text-sm text-destructive">
                  The video couldn’t load. Refresh this page to retry.
                </p>
              )}
            </TabsContent>
            <TabsContent value="interactive">
              <InteractiveViewer
                key={output.replay_url}
                src={artifact(output.replay_url)!}
              />
            </TabsContent>
          </Tabs>
        </section>
      ) : (
        <div className="mb-8 flex min-h-72 flex-col items-center justify-center rounded-md border bg-white p-8 text-center">
          <div className="mb-6 rounded-md bg-muted p-5">
            <Box className="size-10" strokeWidth={1} />
          </div>
          <h2 className="text-xl font-semibold">
            {job.status === "failed" || job.status === "interrupted"
              ? "Processing paused"
              : "Reconstructing the scene"}
          </h2>
          <p className="mt-3 max-w-md text-sm leading-relaxed text-muted-foreground">
            Your interactive preview will appear here as soon as it’s ready.
            Street refinement can take several minutes.
          </p>
          {["queued", "running"].includes(job.status) && (
            <Loader2 className="mt-6 size-5 animate-spin text-muted-foreground" />
          )}
        </div>
      )}
      <JobProgress job={job} />
      {output.credits_url && (
        <a
          href={artifact(output.credits_url)}
          target="_blank"
          rel="noreferrer"
          className="mt-6 inline-block text-xs text-muted-foreground underline underline-offset-4"
        >
          Scene credits
        </a>
      )}
    </>
  );
}
