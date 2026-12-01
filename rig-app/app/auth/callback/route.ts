import { NextResponse } from "next/server";
import { createClient } from "@/lib/supabase/server";
import { authMode, authConfig } from "@/lib/auth/config";
export async function GET(request: Request) {
  if (authMode() !== "google")
    return NextResponse.redirect(
      new URL("/login?error=configuration", request.url),
    );
  const code = new URL(request.url).searchParams.get("code");
  if (code) {
    const client = await createClient();
    const { error } = await client.auth.exchangeCodeForSession(code);
    if (!error)
      return NextResponse.redirect(new URL("/drives", authConfig().site));
  }
  return NextResponse.redirect(
    new URL("/login?error=callback", authConfig().site),
  );
}
