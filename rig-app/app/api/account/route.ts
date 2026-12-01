import { authMode } from "@/lib/auth/config";
import { createClient } from "@/lib/supabase/server";
export async function GET() {
  if (authMode() === "local")
    return Response.json(
      { mode: "local", user: null },
      { headers: { "Cache-Control": "no-store" } },
    );
  try {
    const client = await createClient();
    const {
      data: { user },
      error,
    } = await client.auth.getUser();
    return Response.json(
      {
        mode: authMode(),
        user: error || !user ? null : { email: user.email, id: user.id },
      },
      { headers: { "Cache-Control": "no-store" } },
    );
  } catch {
    return Response.json(
      { detail: "Sign-in configuration is unavailable." },
      { status: 503 },
    );
  }
}
