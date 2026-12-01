"use client";
import { useRef, useState } from "react";
import { useRouter } from "next/navigation";
import useSWR from "swr";
import {
  Upload,
  Camera as CameraIcon,
  Check,
  X,
  Loader2,
  Box,
  Play,
  Orbit,
  ChevronDown,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { Progress } from "@/components/ui/progress";
import {
  Select,
  SelectTrigger,
  SelectValue,
  SelectContent,
  SelectItem,
} from "@/components/ui/select";
import {
  Collapsible,
  CollapsibleTrigger,
  CollapsibleContent,
} from "@/components/ui/collapsible";
import { cameras, type Camera, type Health } from "./types";
import { api, upload } from "./api";
import { cameraForFilename, fileError } from "./files";
import { cn } from "@/lib/utils";
export function UploadDrive() {
  const router = useRouter(),
    picker = useRef<HTMLInputElement>(null),
    key = useRef("");
  const [files, setFiles] = useState<Partial<Record<Camera, File>>>({}),
    [error, setError] = useState(""),
    [drag, setDrag] = useState(false),
    [busy, setBusy] = useState(false),
    [progress, setProgress] = useState(0);
  const [worldlabsKey, setWorldlabsKey] = useState("");
  const [recipe, setRecipe] = useState("ultra"),
    [quality, setQuality] = useState("hybrid"),
    [offset, setOffset] = useState("4"),
    [length, setLength] = useState("24");
  const { data: health, error: healthError } = useSWR<Health>("/health", api, {
    refreshInterval: 10000,
  });
  const count = Object.keys(files).length;
  const changed = () => {
    key.current = "";
    setError("");
  };
  function assign(incoming: File[], role?: Camera) {
    if (busy) return;
    const next = { ...files };
    let issue = "";
    for (const file of incoming) {
      const invalid = fileError(file);
      if (invalid) {
        issue = invalid;
        continue;
      }
      const target = role || cameraForFilename(file.name);
      if (!target) {
        issue =
          "Some filenames do not identify a camera. Choose those clips in the matching camera slots below.";
        continue;
      }
      if (!role && next[target]) {
        issue = `Two clips match ${target.replaceAll("_", " ")}. Choose one recording per camera.`;
        continue;
      }
      next[target] = file;
    }
    setFiles(next);
    key.current = "";
    setError(issue);
  }
  async function submit() {
    if (count !== 6 || busy) return;
    if (!health?.personal_keys) {
      setError("Restart the Rig API to enable personal World Labs keys.");
      return;
    }
    if (
      (health.auth_mode !== "local" || worldlabsKey.trim()) &&
      !/^[!-~]{8,4096}$/.test(worldlabsKey.trim())
    ) {
      setError("Enter a valid World Labs API key without spaces.");
      return;
    }
    const start = Number(offset),
      seconds = Number(length);
    if (
      !offset ||
      !length ||
      !Number.isFinite(start) ||
      start < 0 ||
      start > 3600 ||
      !Number.isFinite(seconds) ||
      seconds < 6 ||
      seconds > 24 ||
      (seconds * 4) % 1
    ) {
      setError(
        "Choose a start from 0–3600 seconds and a duration from 6–24 seconds in quarter-second steps.",
      );
      return;
    }
    const signatures = cameras.map(([role]) => {
      const f = files[role]!;
      return `${f.name}:${f.size}:${f.lastModified}`;
    });
    if (new Set(signatures).size !== 6) {
      setError("Each camera needs a different clip.");
      return;
    }
    setBusy(true);
    setError("");
    setProgress(0);
    key.current ||= crypto.randomUUID();
    const body = new FormData();
    cameras.forEach(([role]) => body.append(role, files[role]!));
    body.append("worldlabs_api_key", worldlabsKey);
    body.append("recipe", recipe);
    body.append("quality", quality);
    body.append("offset_seconds", offset);
    body.append("duration_seconds", length);
    try {
      const job = await upload(body, key.current, setProgress);
      setWorldlabsKey("");
      router.push(`/drives/${job.id}`);
    } catch (e) {
      setError((e as Error).message);
      setBusy(false);
    }
  }
  return (
    <div>
      <div className="mb-10 max-w-3xl">
        <h1 className="text-3xl font-semibold">
          Convert dashcam footage to 3D
        </h1>
        <p className="mt-4 text-lg leading-relaxed text-muted-foreground">
          Rig lets you convert your dashcam feed into a 3D world, similar to
          Tesla’s V15 Reality View.
        </p>
      </div>
      <div className="grid items-start gap-8 lg:grid-cols-[1fr_320px]">
        <section className="min-w-0 space-y-6" aria-label="Camera clips">
          <div className="flex items-center justify-between">
            <h2 className="text-xl font-semibold">Add your camera clips</h2>
            <Badge variant="secondary" className="rounded-md px-3 py-1">
              {count} of 6 added
            </Badge>
          </div>
          <div
            onDragOver={(e) => {
              e.preventDefault();
              if (!busy) setDrag(true);
            }}
            onDragLeave={() => setDrag(false)}
            onDrop={(e) => {
              e.preventDefault();
              setDrag(false);
              assign(Array.from(e.dataTransfer.files));
            }}
            className={cn(
              "flex min-h-60 flex-col items-center justify-center rounded-md border border-dashed bg-white px-6 py-10 text-center transition-colors",
              drag ? "border-foreground bg-muted" : "border-neutral-300",
            )}
          >
            <div className="mb-4 rounded-md bg-muted p-3">
              <Upload className="size-6" strokeWidth={1.5} />
            </div>
            <h3 className="text-lg font-medium">Drop your six clips here</h3>
            <p className="mb-5 mt-1 text-sm text-muted-foreground">
              Original MP4 files from the same recording · Up to 1 GiB each
            </p>
            <Button
              variant="secondary"
              disabled={busy}
              onClick={() => picker.current?.click()}
            >
              Browse files
            </Button>
            <input
              ref={picker}
              type="file"
              multiple
              accept=".mp4,video/mp4"
              className="sr-only"
              aria-label="Browse six camera clips"
              disabled={busy}
              onChange={(e) => {
                assign(Array.from(e.target.files || []));
                e.target.value = "";
              }}
            />
          </div>
          <div className="grid gap-3 sm:grid-cols-2">
            {cameras.map(([role, label]) => (
              <div
                key={role}
                className={cn(
                  "relative flex min-w-0 items-center gap-3 rounded-md border bg-white px-4 py-4",
                  files[role] && "border-neutral-400",
                )}
              >
                <div className="rounded-md bg-muted p-2.5">
                  {files[role] ? (
                    <Check className="size-4" />
                  ) : (
                    <CameraIcon className="size-4 text-muted-foreground" />
                  )}
                </div>
                <label className="min-w-0 flex-1 cursor-pointer">
                  <span className="block text-sm font-medium">{label}</span>
                  <span className="mt-1 block truncate text-xs text-muted-foreground">
                    {files[role]?.name || "Choose clip"}
                  </span>
                  <input
                    className="sr-only"
                    type="file"
                    accept=".mp4,video/mp4"
                    aria-label={`${label} camera clip`}
                    disabled={busy}
                    onChange={(e) => {
                      if (e.target.files?.[0])
                        assign([e.target.files[0]], role);
                      e.target.value = "";
                    }}
                  />
                </label>
                {files[role] && (
                  <Button
                    size="icon-sm"
                    variant="ghost"
                    aria-label={`Remove ${label} clip`}
                    disabled={busy}
                    onClick={() => {
                      setFiles((prev) => {
                        const next = { ...prev };
                        delete next[role];
                        return next;
                      });
                      changed();
                    }}
                  >
                    <X className="size-3.5" />
                  </Button>
                )}
              </div>
            ))}
          </div>
          <p className="text-sm leading-relaxed text-muted-foreground">
            Camera names in Tesla filenames are matched automatically. You can
            also select each camera individually.
          </p>
        </section>
        <Card className="gap-0 rounded-md border-neutral-200 p-6 shadow-[0_4px_24px_-16px_#0003]">
          <div className="mb-6 flex items-center gap-3">
            <Box className="size-5" strokeWidth={1.5} />
            <h2 className="text-lg font-semibold">Create your world</h2>
          </div>
          <fieldset disabled={busy} className="space-y-6">
            <div className="space-y-2">
              <Label htmlFor="worldlabs-key">World Labs API key</Label>
              <Input
                id="worldlabs-key"
                type="password"
                autoComplete="off"
                spellCheck={false}
                value={worldlabsKey}
                maxLength={4096}
                placeholder="Paste your API key"
                aria-describedby="worldlabs-key-help"
                onChange={(e) => {
                  setWorldlabsKey(e.target.value);
                  changed();
                }}
              />
              <p id="worldlabs-key-help" className="text-sm leading-relaxed text-muted-foreground">
                Generation uses your World Labs credits. Your key is encrypted for
                this job and retries, then deleted when the world is complete.
              </p>
            </div>
            <div className="space-y-2">
              <Label>Reconstruction</Label>
              <Select
                value={recipe}
                onValueChange={(v) => {
                  setRecipe(v);
                  changed();
                }}
                disabled={busy}
              >
                <SelectTrigger
                  className="w-full"
                  aria-label="Reconstruction recipe"
                >
                  <SelectValue />
                </SelectTrigger>
                <SelectContent>
                  <SelectItem value="ultra">Ultra</SelectItem>
                  <SelectItem value="standard">Standard</SelectItem>
                </SelectContent>
              </Select>
              <p className="text-sm leading-relaxed text-muted-foreground">
                {recipe === "ultra"
                  ? "Detailed street reconstruction with extended distance coverage."
                  : "The original refined street reconstruction."}
              </p>
            </div>
            <div className="grid grid-cols-2 gap-3">
              <div className="space-y-2">
                <Label htmlFor="offset">Start at (s)</Label>
                <Input
                  id="offset"
                  type="number"
                  min="0"
                  max="3600"
                  step="0.25"
                  value={offset}
                  onChange={(e) => {
                    setOffset(e.target.value);
                    changed();
                  }}
                />
              </div>
              <div className="space-y-2">
                <Label htmlFor="length">Duration (s)</Label>
                <Input
                  id="length"
                  type="number"
                  min="6"
                  max="24"
                  step="0.25"
                  value={length}
                  onChange={(e) => {
                    setLength(e.target.value);
                    changed();
                  }}
                />
              </div>
            </div>
            <Collapsible>
              <CollapsibleTrigger className="flex w-full items-center justify-between text-sm text-muted-foreground">
                Processing options
                <ChevronDown className="size-4" />
              </CollapsibleTrigger>
              <CollapsibleContent className="pt-3">
                <Select
                  value={quality}
                  onValueChange={(v) => {
                    setQuality(v);
                    changed();
                  }}
                  disabled={busy}
                >
                  <SelectTrigger className="w-full" aria-label="Street quality">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="hybrid">Refined street</SelectItem>
                    <SelectItem value="fast">Draft only</SelectItem>
                  </SelectContent>
                </Select>
              </CollapsibleContent>
            </Collapsible>
          </fieldset>
          <div className="my-6 border-t" />
          <div className="space-y-4 text-sm">
            <div className="flex items-center gap-3">
              <Play className="size-4 text-muted-foreground" /> A replay you can
              watch and save
            </div>
            <div className="flex items-center gap-3">
              <Orbit className="size-4 text-muted-foreground" /> An interactive
              world to explore
            </div>
          </div>
          <Button
            className="mt-7 h-12 w-full rounded-md"
            onClick={submit}
            disabled={
              busy ||
              count !== 6 ||
              !health?.personal_keys ||
              !health?.preflight.ready ||
              !health?.worker_alive
            }
          >
            {busy ? (
              <>
                <Loader2 className="animate-spin" />
                {progress < 100
                  ? `Uploading · ${progress}%`
                  : "Verifying your clips…"}
              </>
            ) : (
              "Create world"
            )}
          </Button>
          {busy && (
            <Progress
              value={progress}
              className="mt-3"
              aria-label="Upload progress"
            />
          )}
          <p className="mt-3 text-center text-xs leading-relaxed text-muted-foreground">
            {count < 6
              ? `Add ${6 - count} more camera clip${count === 5 ? "" : "s"} to continue.`
              : "Your progress is saved once the upload finishes."}
          </p>
        </Card>
      </div>
      {error && (
        <p
          role="alert"
          className="mt-6 rounded-md border border-destructive/20 bg-red-50 p-4 text-sm text-destructive"
        >
          {error}
        </p>
      )}
      {health && !health.personal_keys && (
        <p role="status" className="mt-6 rounded-md border p-4 text-sm text-muted-foreground">
          Restart the Rig API to enable personal World Labs keys.
        </p>
      )}
      {(healthError ||
        (health && !health.preflight.ready) ||
        (health && !health.worker_alive)) && (
        <p
          role="status"
          className="mt-6 rounded-md border p-4 text-sm text-muted-foreground"
        >
          Rig API is unavailable.
        </p>
      )}
    </div>
  );
}
