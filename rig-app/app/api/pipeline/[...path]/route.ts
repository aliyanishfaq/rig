import { proxy } from "@/lib/pipeline-proxy";
import { authMode } from "@/lib/auth/config";
import { createClient } from "@/lib/supabase/server";
export const runtime = "nodejs";
export const dynamic = "force-dynamic";
async function handler(
  request: Request,
  context: { params: Promise<{ path: string[] }> },
) {
  let accessToken: string | undefined;
  if (authMode() === "google") {
    try {
      const client = await createClient();
      // This only extracts the token. FastAPI independently verifies it.
      const {
        data: { session },
      } = await client.auth.getSession();
      if (!session)
        return Response.json(
          { detail: "Sign in with Google to continue." },
          { status: 401 },
        );
      accessToken = session.access_token;
    } catch {
      return Response.json(
        { detail: "Sign-in is unavailable." },
        { status: 503 },
      );
    }
  }
  return proxy(request, (await context.params).path, accessToken);
}
export { handler as GET, handler as POST, handler as HEAD };
