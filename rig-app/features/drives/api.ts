import type { Job } from "./types";
export async function api<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch("/api/pipeline" + path, init);
  const data = await response.json();
  if (!response.ok)
    throw new Error(
      typeof data.detail === "string"
        ? data.detail
        : "Please check your files and options, then try again.",
    );
  return data;
}
export function artifact(url?: string) {
  if (!url) return undefined;
  const parsed = new URL(url, "http://localhost");
  if (parsed.pathname.startsWith("/access/")) return "/media" + parsed.pathname;
  return parsed.pathname.startsWith("/jobs/")
    ? "/api/pipeline" + parsed.pathname
    : undefined;
}
export async function upload(
  body: FormData,
  key: string,
  onProgress: (percent: number) => void,
): Promise<Job> {
  const target = await api<{url:string; authorization?:string}>("/upload-target", {method:"POST"});
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", target.url);
    if (target.authorization) xhr.setRequestHeader("Authorization", target.authorization);
    xhr.setRequestHeader("Idempotency-Key", key);
    xhr.upload.onprogress = (event) => {
      if (event.lengthComputable)
        onProgress(Math.round((event.loaded / event.total) * 100));
    };
    xhr.onerror = () =>
      reject(
        new Error(
          "Upload connection lost. Retry with the same files to safely recover your job.",
        ),
      );
    xhr.onload = () => {
      try {
        const data = JSON.parse(xhr.responseText);
        if (xhr.status >= 200 && xhr.status < 300) resolve(data);
        else
          reject(
            new Error(
              typeof data.detail === "string"
                ? data.detail
                : "Upload rejected. Check the six clips and selected interval.",
            ),
          );
      } catch {
        reject(new Error("The upload service did not respond. Please retry."));
      }
    };
    xhr.send(body);
  });
}
