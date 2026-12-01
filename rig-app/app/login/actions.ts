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
  if (authMode() !== "local") {
    const client = await createClient();
    await client.auth.signOut();
  }
  redirect("/login");
}

export type EmailState = { email: string; sent: boolean; error: string };
export async function emailSignIn(previous: EmailState, form: FormData): Promise<EmailState> {
  const email = String(form.get("email") || "").trim().toLowerCase();
  const state = { email, sent: previous.sent, error: "" };
  if (authMode() !== "email") return { ...state, error: "Email sign-in is not configured." };
  if (email.length > 254 || !/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(email))
    return { ...state, error: "Enter a valid email address." };
  const client = await createClient();
  if (form.get("intent") === "verify") {
    const token = String(form.get("code") || "").trim();
    if (!/^\d{6,10}$/.test(token)) return { ...state, error: "Enter the code from your email." };
    const { data, error } = await client.auth.verifyOtp({ email, token, type: "email" });
    if (error || !data.session) return { ...state, error: "That code is invalid or expired. Request a new code and try again." };
    redirect("/drives");
  }
  const { error } = await client.auth.signInWithOtp({ email, options: { shouldCreateUser: true } });
  if (error) return { ...state, error: "We couldn’t send a code. Wait a minute and try again. If this continues, contact Rig support." };
  return { email, sent: true, error: "" };
}
