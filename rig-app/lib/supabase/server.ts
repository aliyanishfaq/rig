import { createServerClient } from "@supabase/ssr";
import { cookies } from "next/headers";
import type { NextResponse } from "next/server";
import { authConfig } from "@/lib/auth/config";
export async function createClient(response?: NextResponse) {
  const { url, key } = authConfig();
  const store = await cookies();
  return createServerClient(url, key, {
    auth: { experimental: { appendPkceFlowIdToRedirects: true } },
    cookies: {
      getAll: () => store.getAll(),
      setAll(values) {
        // Preserve session cookies on the actual OAuth redirect response.
        for (const { name, value, options } of values)
          response?.cookies.set(name, value, options);
        for (const { name, value, options } of values)
          store.set(name, value, options);
      },
    },
  });
}
