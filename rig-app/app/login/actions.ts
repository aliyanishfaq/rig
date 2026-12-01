"use server";
import { redirect } from "next/navigation";
import { createClient } from "@/lib/supabase/server";
import { authMode, authConfig } from "@/lib/auth/config";
export async function startGoogleAuth() {
  if (authMode() !== "google") redirect("/login?error=configuration");
  const client = await createClient();
  const { data, error } = await client.auth.signInWithOAuth({
    provider: "google",
    options: {
      redirectTo: new URL("/auth/callback", authConfig().site).href,
      skipBrowserRedirect: true,
    },
  });
  if (error || !data.url) redirect("/login?error=signin");
  redirect(data.url);
}
export async function signOut() {
  if (authMode() === "google") {
    const client = await createClient();
    await client.auth.signOut();
  }
  redirect("/login");
}
