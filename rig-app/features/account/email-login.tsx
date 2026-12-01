"use client";
import { useActionState } from "react";
import { emailSignIn } from "@/app/login/actions";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
export function EmailLogin() {
  const [state, action, pending] = useActionState(emailSignIn, { email: "", sent: false, error: "" });
  return <form action={action} className="space-y-4">
    <div className="space-y-2"><Label htmlFor="email">Email</Label><Input id="email" name="email" type="email" autoComplete="email" required defaultValue={state.email} /></div>
    {state.sent && <>
      <p role="status" className="text-sm text-muted-foreground">Check your inbox for your sign-in code.</p>
      <div className="space-y-2"><Label htmlFor="code">Email code</Label><Input id="code" name="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6,10}" maxLength={10} /></div>
    </>}
    {state.error && <p role="alert" className="text-sm text-destructive">{state.error}</p>}
    <Button className="w-full" name="intent" value={state.sent ? "verify" : "send"} disabled={pending}>{pending ? "Please wait…" : state.sent ? "Sign in" : "Send code"}</Button>
    {state.sent && <Button className="w-full" variant="ghost" formNoValidate name="intent" value="send" disabled={pending}>Send a new code</Button>}
  </form>;
}
