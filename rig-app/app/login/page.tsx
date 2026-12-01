import { EmailLogin } from "@/features/account/email-login";
export const dynamic = "force-dynamic";
export default function Login() {
  return <section className="mx-auto max-w-sm py-20">
    <h1 className="text-3xl font-semibold">Sign in to Rig</h1>
    <p className="mb-8 mt-3 text-muted-foreground">Enter your email to create an account or sign in.</p>
    <EmailLogin />
  </section>;
}
