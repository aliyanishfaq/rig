/** Adapter for the published, same-origin replay contract. No scene files are changed. */
export type ReplayOption = { value: string; label: string };
export type ReplayState = {
  ready: boolean;
  playing: boolean;
  time: number;
  duration: number;
  camera: string;
  cameras: ReplayOption[];
  world: string;
  worlds: ReplayOption[];
  speed: string;
  status: string;
};
export type ReplayBridge = {
  play(): void;
  seek(time: number): void;
  camera(value: string): void;
  world(value: string): void;
  speed(value: string): void;
  reset(): void;
  dispose(): void;
};
export function connectReplay(
  frame: HTMLIFrameElement,
  onState: (state: ReplayState) => void,
): ReplayBridge {
  const doc = frame.contentDocument,
    win = frame.contentWindow;
  if (!doc || !win || !doc.querySelector("#viewport"))
    throw new Error("The interactive replay could not load. Try reloading it.");
  const play = doc.querySelector<HTMLButtonElement>("#play")!,
    scrub = doc.querySelector<HTMLInputElement>("#scrub")!,
    camera = doc.querySelector<HTMLSelectElement>("#view")!,
    world = doc.querySelector<HTMLSelectElement>("#world")!,
    speed = doc.querySelector<HTMLInputElement>("#speed")!,
    reset = doc.querySelector<HTMLButtonElement>("#reset")!;
  if (!play || !scrub || !camera || !world || !speed || !reset)
    throw new Error("This replay does not support the current controls.");
  const style = doc.createElement("style");
  style.textContent = `body > header, body > footer {display:none!important} body {display:block!important} #viewport {position:fixed!important;inset:0!important;width:100%!important;height:100%!important;background:#171717!important} #status {font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",sans-serif!important;border-radius:4px!important;background:#fff!important;color:#242529!important;border:1px solid #e6e6e9!important;box-shadow:0 4px 16px #0001!important}`;
  doc.head.append(style);
  // Focus moves between the iframe canvas and React controls. It must not change
  // playback. The renderer's document visibility handler still pauses hidden tabs.
  const keepPlayback = (event: Event) => event.stopImmediatePropagation();
  win.addEventListener("blur", keepPlayback, true);
  win.addEventListener("focus", keepPlayback, true);
  let previous = "";
  const options = (select: HTMLSelectElement) =>
    Array.from(select.options)
      .filter((option) => option.value)
      .map((option) => ({ value: option.value, label: option.text }));
  function sync() {
    const state: ReplayState = {
      ready: !play.disabled,
      playing: play.getAttribute("aria-pressed") === "true",
      time: Number(scrub.value),
      duration: Number(scrub.max) || 0,
      camera: camera.value,
      cameras: options(camera),
      world: world.value,
      worlds: options(world),
      speed: speed.value,
      status: doc!.querySelector<HTMLElement>("#status")?.hidden
        ? ""
        : doc!.querySelector("#status")?.textContent || "",
    };
    const signature = JSON.stringify(state);
    if (signature !== previous) {
      previous = signature;
      onState(state);
    }
  }
  function change(
    element: HTMLInputElement | HTMLSelectElement,
    value: string,
    type: string,
  ) {
    element.value = value;
    const event = doc!.createEvent("Event");
    event.initEvent(type, true, false);
    element.dispatchEvent(event);
    sync();
  }
  const timer = window.setInterval(sync, 100);
  sync();
  return {
    play() {
      play.click();
      sync();
    },
    seek(time) {
      change(scrub, String(time), "input");
    },
    camera(value) {
      change(camera, value, "change");
    },
    world(value) {
      change(world, value, "change");
    },
    speed(value) {
      change(speed, value, "input");
    },
    reset() {
      reset.click();
      sync();
    },
    dispose() {
      window.clearInterval(timer);
      win.removeEventListener("blur", keepPlayback, true);
      win.removeEventListener("focus", keepPlayback, true);
      style.remove();
    },
  };
}
