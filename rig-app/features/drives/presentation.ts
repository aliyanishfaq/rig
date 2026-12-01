import type { Job } from "./types";
export function duration(seconds: number) {
  const s = Math.max(0, Math.floor(seconds));
  return s < 60 ? `${s}s` : `${Math.floor(s / 60)}m ${s % 60}s`;
}
export function recipe(job: Job) {
  const r = job.options.recipe || job.options.street_recipe || "";
  return /ultra|distance-refined|r9_refined/.test(r)
    ? "R9 Ultra"
    : /standard|exposure-handover|^r9$/.test(r)
      ? "R9 Standard"
      : "Earlier recipe";
}
export function status(job: Job) {
  if (job.status === "running" && job.final_replay?.ready_at)
    return "World ready · Rendering video";
  return {
    queued: "Queued",
    running: "Creating world",
    succeeded: "Ready to explore",
    failed: "Needs attention",
    interrupted: "Processing paused",
  }[job.status];
}
export function stageTitle(name: string) {
  const names: Record<string, string> = {
    upload: "Saving your six camera clips",
    queue: "Waiting for processing",
    validate_inputs: "Checking your clips",
    prepare: "Synchronizing cameras and motion",
    masks: "Separating the street from moving objects",
    traffic_geometry: "Mapping vehicle positions",
    traffic: "Reconstructing moving vehicles",
    atlas_upload: "Preparing views for reconstruction",
    atlas_cleanup: "Completing the empty street",
    atlas_generation: "Building the surrounding world",
    atlas_local_generation: "Completing nearby surfaces",
    atlas_local_refined: "Refining street detail",
    atlas_local_draft: "Creating the initial street",
    atlas_splats: "Building the persistent 3D world",
    atlas_refinement_wait: "Finishing street refinement",
    publish: "Preparing your interactive world",
    render: "Rendering your replay video",
    verify_outputs: "Checking your finished replay",
    verify_final_replay: "Checking your interactive world",
    preview_publish: "Preparing your first interactive preview",
    preview_render: "Rendering your preview video",
    preview_verify_outputs: "Checking your preview",
  };
  return (
    names[name] ||
    (/exposure/.test(name)
      ? "Balancing street lighting"
      : /axes/.test(name)
        ? "Aligning the 3D world"
        : /blend|compos/.test(name)
          ? "Connecting the reconstructed neighborhoods"
          : /refin/.test(name)
            ? "Refining neighborhood detail"
            : name
                .replaceAll("_", " ")
                .replace(/^atlas /, "")
                .replace(/^./, (c) => c.toUpperCase()))
  );
}
