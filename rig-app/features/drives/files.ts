import { cameras, type Camera } from "./types";
export function cameraForFilename(name: string): Camera | undefined {
  const stem = name
    .toLowerCase()
    .replace(/\.mp4$/, "")
    .replaceAll("-", "_");
  return cameras.find(([role]) =>
    new RegExp(`(?:^|_)${role === "back" ? "(back|rear)" : role}(?:_|$)`).test(
      stem,
    ),
  )?.[0];
}
export function fileError(file: Pick<File, "name" | "size">) {
  if (!/\.mp4$/i.test(file.name)) return "Choose original .mp4 clips.";
  if (!file.size) return "This clip is empty.";
  if (file.size > 1024 ** 3) return "Each clip must be 1 GiB or smaller.";
}
