"use client";
import Link from "next/link";
import useSWR from "swr";
import { Box, Plus, Play } from "lucide-react";
import { api, artifact } from "./api";
import { recipe, status } from "./presentation";
import type { Job } from "./types";
import { Button } from "@/components/ui/button";
import { Badge } from "@/components/ui/badge";
import { Skeleton } from "@/components/ui/skeleton";
export function DriveLibrary() {
  const { data, error, mutate } = useSWR<{ jobs: Job[] }>("/jobs", api, {
    refreshInterval: 5000,
  });
  const { data: account } = useSWR("/api/account", async (url: string) =>
    (await fetch(url)).json(),
  );
  return (
    <>
      <div className="mb-10 flex items-end justify-between gap-4">
        <div>
          <h1 className="text-4xl font-semibold">My worlds</h1>
          <p className="mt-3 text-muted-foreground">
            {account && account.mode !== "local"
              ? "Recordings saved to your account."
              : "Saved recordings from this local workspace."}
          </p>
        </div>
        <Button asChild>
          <Link href="/drives/new">
            <Plus />
            New drive
          </Link>
        </Button>
      </div>
      {error ? (
        <div role="alert" className="rounded-md border p-6">
          <p>
            We couldn’t load your drives. Check that the pipeline is running.
          </p>
          <Button className="mt-4" variant="outline" onClick={() => mutate()}>
            Try again
          </Button>
        </div>
      ) : !data ? (
        <div className="grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <Skeleton key={i} className="h-64 rounded-md" />
          ))}
        </div>
      ) : data.jobs.length === 0 ? (
        <div className="rounded-md border bg-white py-24 text-center">
          <Box
            className="mx-auto mb-5 size-10 text-muted-foreground"
            strokeWidth={1}
          />
          <h2 className="text-2xl font-semibold">No drives yet</h2>
          <p className="mt-3 text-muted-foreground">
            Add six camera clips to create a 3D world.
          </p>
          <Button asChild className="mt-6">
            <Link href="/drives/new">Add a drive</Link>
          </Button>
        </div>
      ) : (
        <div className="grid gap-6 sm:grid-cols-2 lg:grid-cols-3">
          {data.jobs.map((job) => (
            <Link
              key={job.id}
              href={`/drives/${job.id}`}
              className="group overflow-hidden rounded-md border bg-white transition-shadow hover:shadow-lg focus-visible:outline-2"
            >
              <div className="relative flex aspect-video items-center justify-center overflow-hidden bg-neutral-100">
                {artifact(
                  job.artifacts.poster_url || job.preview_artifacts.poster_url,
                ) ? (
                  <img
                    src={artifact(
                      job.artifacts.poster_url ||
                        job.preview_artifacts.poster_url,
                    )}
                    alt="Reconstructed drive preview"
                    className="h-full w-full object-cover transition-transform duration-500 group-hover:scale-[1.03]"
                  />
                ) : (
                  <Box className="size-10 text-neutral-400" strokeWidth={1} />
                )}
                <Badge
                  variant="secondary"
                  className="absolute left-3 top-3 bg-white/95"
                >
                  {status(job)}
                </Badge>
                {job.status === "succeeded" && (
                  <span className="absolute bottom-3 right-3 rounded-md bg-white/90 p-2">
                    <Play className="size-4" />
                  </span>
                )}
              </div>
              <div className="p-5">
                <div className="flex items-center justify-between">
                  <h2 className="text-base font-semibold">
                    {new Date(job.created_at).toLocaleDateString(undefined, {
                      month: "long",
                      day: "numeric",
                    })}{" "}
                    drive
                  </h2>
                  <span className="text-xs text-muted-foreground">
                    {new Date(job.created_at).toLocaleTimeString(undefined, {
                      hour: "numeric",
                      minute: "2-digit",
                    })}
                  </span>
                </div>
                <p className="mt-2 text-sm text-muted-foreground">
                  {recipe(job)} · {job.options.duration_seconds}s ·{" "}
                  {job.options.quality === "fast" ? "Draft" : "Refined"}
                </p>
              </div>
            </Link>
          ))}
        </div>
      )}
    </>
  );
}
