"use client";
import { useEffect, useRef, useState } from "react";
import {
  Play,
  Pause,
  Maximize,
  Minimize,
  MoreHorizontal,
  RotateCcw,
  HelpCircle,
  X,
  Loader2,
} from "lucide-react";
import { Button } from "@/components/ui/button";
import { Slider } from "@/components/ui/slider";
import {
  Select,
  SelectTrigger,
  SelectValue,
  SelectContent,
  SelectItem,
} from "@/components/ui/select";
import {
  DropdownMenu,
  DropdownMenuTrigger,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuSeparator,
  DropdownMenuSub,
  DropdownMenuSubTrigger,
  DropdownMenuSubContent,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
} from "@/components/ui/dropdown-menu";
import {
  connectReplay,
  type ReplayBridge,
  type ReplayState,
} from "./replay-bridge";
import { cn } from "@/lib/utils";
const initial: ReplayState = {
  ready: false,
  playing: false,
  time: 0,
  duration: 0,
  camera: "",
  cameras: [],
  world: "",
  worlds: [],
  speed: "3",
  status: "",
};
function timestamp(time: number) {
  return `${Math.floor(time / 60)}:${(time % 60).toFixed(1).padStart(4, "0")}`;
}
function cameraLabel(label: string) {
  return label === "Drive with your Tesla"
    ? "Follow car"
    : label === "Free orbit"
      ? "Free camera"
      : label;
}
export function InteractiveViewer({ src }: { src: string }) {
  const iframe = useRef<HTMLIFrameElement>(null),
    bridge = useRef<ReplayBridge | null>(null);
  const [state, setState] = useState(initial),
    [error, setError] = useState(""),
    [attached, setAttached] = useState(false),
    [expanded, setExpanded] = useState(false),
    [help, setHelp] = useState(false),
    [attempt, setAttempt] = useState(0);
  useEffect(
    () => () => {
      bridge.current?.dispose();
    },
    [],
  );
  useEffect(() => {
    const changed = () => {
      if (!document.fullscreenElement) setExpanded(false);
    };
    document.addEventListener("fullscreenchange", changed);
    return () => {
      document.removeEventListener("fullscreenchange", changed);
      if (document.fullscreenElement) void document.exitFullscreen();
    };
  }, []);
  useEffect(() => {
    if (!expanded) return;
    const before = document.body.style.overflow;
    document.body.style.overflow = "hidden";
    return () => {
      document.body.style.overflow = before;
    };
  }, [expanded]);
  function loaded() {
    bridge.current?.dispose();
    try {
      bridge.current = connectReplay(iframe.current!, setState);
      setAttached(true);
      setError("");
    } catch (e) {
      setError((e as Error).message);
    }
  }
  async function fullscreen() {
    if (expanded) {
      if (document.fullscreenElement) await document.exitFullscreen();
      setExpanded(false);
    } else {
      setExpanded(true);
      try {
        await document.documentElement.requestFullscreen();
      } catch {
        /* Expanded layout remains usable when native fullscreen is unavailable. */
      }
    }
  }
  return (
    <section
      aria-label="Interactive replay"
      className={cn(
        "flex flex-col overflow-hidden rounded-md border bg-white",
        expanded && "fixed inset-0 z-40 rounded-none border-0",
      )}
    >
      <div
        className={cn(
          "relative min-h-[340px] bg-neutral-950",
          expanded ? "min-h-0 flex-1" : "h-[min(66vh,700px)]",
        )}
      >
        <iframe
          key={`${src}-${attempt}`}
          ref={iframe}
          title="Interactive 3D scene"
          src={src}
          onLoad={loaded}
          className={cn("absolute inset-0 h-full w-full border-0", !attached && "opacity-0")}
          allow="fullscreen"
        />
        {!attached && !error && <div role="status" className="absolute inset-0 flex items-center justify-center text-sm text-neutral-300">Loading scene…</div>}
        {state.ready && !error && (
          <div className="absolute left-3 top-3 sm:left-4 sm:top-4">
            <Select
              value={state.camera}
              onValueChange={(value) => bridge.current?.camera(value)}
            >
              <SelectTrigger
                aria-label="Camera view"
                className="h-9 min-w-36 max-w-52 rounded-md border-black/10 bg-white/95 shadow-sm backdrop-blur"
              >
                <SelectValue />
              </SelectTrigger>
              <SelectContent position="popper">
                {state.cameras.map((option) => (
                  <SelectItem key={option.value} value={option.value}>
                    {cameraLabel(option.label)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
        )}
        {help && (
          <div className="absolute right-3 top-3 max-w-[min(320px,calc(100%-24px))] rounded-md border bg-white p-4 shadow-sm">
            <div className="mb-3 flex items-center justify-between gap-8">
              <h3 className="text-sm font-semibold">Explore the scene</h3>
              <Button
                variant="ghost"
                size="icon-sm"
                aria-label="Close controls help"
                onClick={() => setHelp(false)}
              >
                <X />
              </Button>
            </div>
            <dl className="grid grid-cols-[1fr_auto] gap-x-6 gap-y-2 text-sm">
              <dt>Orbit</dt>
              <dd className="text-muted-foreground">Drag</dd>
              <dt>Move sideways</dt>
              <dd className="text-muted-foreground">Right-drag</dd>
              <dt>Zoom</dt>
              <dd className="text-muted-foreground">Scroll</dd>
              <dt>Travel in free camera</dt>
              <dd className="text-muted-foreground">W A S D</dd>
              <dt>Move up / down</dt>
              <dd className="text-muted-foreground">Q / E</dd>
              <dt>Play / pause in scene</dt>
              <dd className="text-muted-foreground">Space</dd>
            </dl>
          </div>
        )}
        {error && (
          <div
            role="alert"
            className="absolute inset-0 flex flex-col items-center justify-center gap-4 bg-muted p-6 text-center text-sm"
          >
            <p>{error}</p>
            <Button
              variant="outline"
              onClick={() => {
                setState(initial);
                setError("");
                setAttempt((n) => n + 1);
              }}
            >
              Reload replay
            </Button>
          </div>
        )}
      </div>
      <div className="flex min-h-16 items-center gap-2 border-t px-3 py-3 sm:gap-4 sm:px-4">
        <Button
          variant="ghost"
          size="icon"
          className="shrink-0"
          aria-label={state.playing ? "Pause replay" : "Play replay"}
          title={state.playing ? "Pause" : "Play"}
          disabled={!state.ready || !!error}
          onClick={() => bridge.current?.play()}
        >
          {!state.ready && !error ? (
            <Loader2 className="animate-spin" />
          ) : state.playing ? (
            <Pause className="fill-current" />
          ) : (
            <Play className="fill-current" />
          )}
        </Button>
        <Slider
          aria-label="Replay timeline"
          className="min-w-12 flex-1"
          value={[state.time]}
          min={0}
          max={state.duration || 1}
          step={0.025}
          disabled={!state.ready || !!error}
          onValueChange={([time]) => bridge.current?.seek(time)}
        />
        <output
          aria-label="Replay time"
          className="shrink-0 text-xs tabular-nums text-muted-foreground sm:text-sm"
        >
          {timestamp(state.time)} <span>/ {timestamp(state.duration)}</span>
        </output>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button
              variant="ghost"
              size="icon"
              aria-label="Viewer options"
              title="Viewer options"
            >
              <MoreHorizontal />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end" side="top" className="w-52">
            <DropdownMenuItem
              disabled={!state.ready}
              onSelect={() => bridge.current?.reset()}
            >
              <RotateCcw />
              Reset camera
            </DropdownMenuItem>
            {state.worlds.length > 1 && (
              <DropdownMenuSub>
                <DropdownMenuSubTrigger>Reconstruction</DropdownMenuSubTrigger>
                <DropdownMenuSubContent>
                  <DropdownMenuRadioGroup
                    value={state.world}
                    onValueChange={(value) => bridge.current?.world(value)}
                  >
                    {state.worlds.map((option) => (
                      <DropdownMenuRadioItem
                        value={option.value}
                        key={option.value}
                      >
                        {option.label}
                      </DropdownMenuRadioItem>
                    ))}
                  </DropdownMenuRadioGroup>
                </DropdownMenuSubContent>
              </DropdownMenuSub>
            )}
            <DropdownMenuSub>
              <DropdownMenuSubTrigger disabled={!state.ready}>
                Movement speed
              </DropdownMenuSubTrigger>
              <DropdownMenuSubContent>
                <DropdownMenuRadioGroup
                  value={state.speed}
                  onValueChange={(value) => bridge.current?.speed(value)}
                >
                  {[
                    ["1", "Slow"],
                    ["3", "Normal"],
                    ["6", "Fast"],
                    ["12", "Very fast"],
                  ].map(([value, label]) => (
                    <DropdownMenuRadioItem value={value} key={value}>
                      {label}
                    </DropdownMenuRadioItem>
                  ))}
                </DropdownMenuRadioGroup>
              </DropdownMenuSubContent>
            </DropdownMenuSub>
            <DropdownMenuSeparator />
            <DropdownMenuItem onSelect={() => setHelp((value) => !value)}>
              <HelpCircle />
              Camera controls
            </DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>
        <Button
          variant="ghost"
          size="icon"
          aria-label={expanded ? "Exit fullscreen" : "Fullscreen replay"}
          title={expanded ? "Exit fullscreen" : "Fullscreen"}
          onClick={fullscreen}
        >
          {expanded ? <Minimize /> : <Maximize />}
        </Button>
      </div>
    </section>
  );
}
