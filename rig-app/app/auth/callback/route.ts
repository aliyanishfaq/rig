import { NextResponse } from "next/server";
import { createClient } from "@/lib/supabase/server";
import { authMode, authConfig } from "@/lib/auth/config";
export async function GET(request: Request) {
  if (authMode() !== "google")
    return NextResponse.redirect(
      new URL("/login?error=configuration", request.url),
    );
  const code = new URL(request.url).searchParams.get("code");
  const response = NextResponse.redirect(new URL("/drives", authConfig().site));
  response.headers.set("Cache-Control", "private, no-store");
  if (code) {
    const client = await createClient(response);
    const flowId = new URL(request.url).searchParams.get("sb_flow_id");
    const { data, error } = await client.auth.exchangeCodeForSession(
      code, flowId ? { flowId } : undefined,
    );
    if (!error && data.session && data.user) return response;
  }
  response.headers.set("location", new URL("/login?error=callback", authConfig().site).href);
  return response;
}
