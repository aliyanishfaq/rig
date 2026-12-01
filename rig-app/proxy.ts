import { createServerClient } from "@supabase/ssr";
import { NextResponse, type NextRequest } from "next/server";
import { authMode, authConfig } from "@/lib/auth/config";
export async function proxy(request: NextRequest) {
  if (authMode() === "local") return NextResponse.next();
  try {
    const { url, key } = authConfig();
    let response = NextResponse.next({ request });
    const client = createServerClient(url, key, {
      cookies: {
        getAll: () => request.cookies.getAll(),
        setAll(values) {
          values.forEach(({ name, value }) => request.cookies.set(name, value));
          response = NextResponse.next({ request });
          values.forEach(({ name, value, options }) =>
            response.cookies.set(name, value, options),
          );
        },
      },
    });
    const {
      data: { user },
      error,
    } = await client.auth.getUser();
    if (error || !user) {
      const login = NextResponse.redirect(new URL("/login", request.url));
      response.cookies.getAll().forEach((cookie) => login.cookies.set(cookie));
      return login;
    }
    response.headers.set("Cache-Control", "private, no-store");
    return response;
  } catch {
    return NextResponse.redirect(
      new URL("/login?error=configuration", request.url),
    );
  }
}
export const config = { matcher: ["/", "/drives/:path*"] };
