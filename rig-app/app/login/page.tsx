import { Button } from "@/components/ui/button";
import { startGoogleAuth } from "./actions";
import { authMode } from "@/lib/auth/config";
export default async function Login({
  searchParams,
}: {
  searchParams: Promise<{ error?: string }>;
}) {
  const { error } = await searchParams;
  const enabled = authMode() === "google";
  return (
    <section className="mx-auto max-w-sm py-20">
      <h1 className="text-3xl font-semibold">Sign in to Rig</h1>
      <p className="mb-8 mt-3 text-muted-foreground">
        Upload camera clips and access your saved drives.
      </p>
      <form action={startGoogleAuth}>
        <Button className="h-11 w-full" variant="outline" disabled={!enabled}>
          <svg className="size-4" viewBox="0 0 24 24" aria-hidden="true">
            <path
              fill="#4285F4"
              d="M21.6 12.23c0-.71-.06-1.4-.18-2.07H12v3.92h5.38a4.6 4.6 0 0 1-2 3.02v2.54h3.24c1.9-1.75 2.98-4.33 2.98-7.41Z"
            />
            <path
              fill="#34A853"
              d="M12 22c2.7 0 4.97-.9 6.63-2.36l-3.24-2.54c-.9.6-2.05.96-3.39.96-2.61 0-4.82-1.76-5.61-4.13H3.04v2.62A10 10 0 0 0 12 22Z"
            />
            <path
              fill="#FBBC05"
              d="M6.39 13.93A6 6 0 0 1 6.08 12c0-.67.11-1.32.31-1.93V7.45H3.04A10 10 0 0 0 2 12c0 1.61.38 3.14 1.04 4.55l3.35-2.62Z"
            />
            <path
              fill="#EA4335"
              d="M12 5.94c1.47 0 2.79.5 3.83 1.5l2.87-2.87A9.63 9.63 0 0 0 12 2a10 10 0 0 0-8.96 5.45l3.35 2.62C7.18 7.7 9.39 5.94 12 5.94Z"
            />
          </svg>
          Continue with Google
        </Button>
      </form>
      {(!enabled || error) && (
        <p role="status" className="mt-4 text-sm text-muted-foreground">
          {!enabled
            ? "Google sign-in has not been configured for this local workspace."
            : "Sign-in could not be completed. Please try again."}
        </p>
      )}
    </section>
  );
}
