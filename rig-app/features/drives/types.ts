export const cameras = [
  ["front", "Front"],
  ["back", "Rear"],
  ["left_pillar", "Left pillar"],
  ["right_pillar", "Right pillar"],
  ["left_repeater", "Left repeater"],
  ["right_repeater", "Right repeater"],
] as const;
export type Camera = (typeof cameras)[number][0];
export type Stage = {
  name: string;
  status: string;
  elapsed_seconds: number;
  detail?: string;
};
export type Artifacts = {
  video_url?: string;
  poster_url?: string;
  replay_url?: string;
  credits_url?: string;
};
export type Job = {
  owner_id?: string;
  id: string;
  status: "queued" | "running" | "succeeded" | "failed" | "interrupted";
  created_at: string;
  elapsed_seconds: number;
  current_stage: string;
  active_stages: string[];
  stages: Stage[];
  options: {
    duration_seconds: number;
    offset_seconds: number;
    quality: string;
    recipe?: string;
    street_recipe?: string;
  };
  artifacts: Artifacts;
  preview_artifacts: Artifacts;
  final_replay?: { ready_at?: string; interactive_elapsed_seconds: number };
  warnings: string[];
  error?: string | { message: string };
  review: { status: string; note: string };
};
export type Health = {
  auth_mode?: string;
  personal_keys?: boolean;
  worker_alive: boolean;
  preflight: { ready: boolean };
};
