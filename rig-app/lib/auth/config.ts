export function authMode() {
  const mode = process.env.RIG_AUTH_MODE || "local";
  if (mode !== "google" && mode !== "email" && mode !== "local")
    throw new Error("RIG_AUTH_MODE must be email, google, or local");
  return mode;
}
export function authConfig() {
  const url = process.env.SUPABASE_URL;
  const key = process.env.SUPABASE_PUBLISHABLE_KEY;
  const site = process.env.RIG_SITE_URL;
  if (!url || !key || !site)
    throw new Error(
      "Set SUPABASE_URL, SUPABASE_PUBLISHABLE_KEY, and RIG_SITE_URL to enable sign-in.",
    );
  return { url, key, site };
}
