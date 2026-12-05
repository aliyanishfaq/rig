"use client";
import Link from "next/link";
import { usePathname } from "next/navigation";
import useSWR from "swr";
import { Plus, FolderClosed, LogOut, Globe, Github } from "lucide-react";
import { cn } from "@/lib/utils";
import { signOut } from "@/app/login/actions";
export function AppShell({ children }: { children: React.ReactNode }) {
  const path = usePathname();
  const { data: account } = useSWR("/api/account", async (url: string) => {
    const r = await fetch(url);
    if (!r.ok) throw new Error("Account unavailable");
    return r.json();
  });
  return (
    <div className="mx-auto flex min-h-screen max-w-[1480px] flex-col md:flex-row">
      <a
        href="https://github.com/aliyanishfaq/rig"
        target="_blank"
        rel="noreferrer"
        aria-label="Rig on GitHub"
        className="fixed top-5 right-5 z-20 flex size-9 items-center justify-center rounded-md text-muted-foreground transition-colors hover:bg-muted hover:text-foreground md:top-8 md:right-8"
      >
        <Github className="size-5" />
      </a>
      <aside className="flex shrink-0 items-center gap-6 py-6 pr-16 pl-6 md:sticky md:top-0 md:h-screen md:w-52 md:flex-col md:items-stretch md:px-6 md:py-12">
        <Link
          href="/"
          className="text-2xl font-semibold tracking-[-.06em]"
          aria-label="Rig home"
        >
          Rig
        </Link>
        <nav aria-label="Drives" className="flex gap-1 md:mt-8 md:flex-col">
          {[
            { href: "/explore", label: "Explore", icon: Globe, active: path === "/" || path.startsWith("/explore") },
            {
              href: "/drives/new",
              label: "New drive",
              icon: Plus,
              active: path === "/drives/new",
            },
            {
              href: "/drives",
              label: "My worlds",
              icon: FolderClosed,
              active:
                path === "/drives" ||
                (path.startsWith("/drives/") && path !== "/drives/new"),
            },
          ].map((item) => (
            <Link
              key={item.href}
              href={item.href}
              aria-current={item.active ? "page" : undefined}
              className={cn(
                "flex items-center gap-2 rounded-md px-3 py-2 text-sm text-muted-foreground transition-colors hover:bg-muted hover:text-foreground",
                item.active && "bg-secondary text-foreground",
              )}
            >
              <item.icon className="hidden size-4 shrink-0 md:block" />
              {item.label}
            </Link>
          ))}
        </nav>
        <div className="hidden mt-auto text-xs text-muted-foreground md:block">
          {account && account.mode !== "local" ? (
            account.user ? (
              <>
                <p className="mb-3 break-all">{account.user.email}</p>
                <form action={signOut}>
                  <button className="flex items-center gap-2">
                    <LogOut className="size-3" />
                    Sign out
                  </button>
                </form>
              </>
            ) : (
              <Link href="/login">Sign in</Link>
            )
          ) : account?.mode === "local" ? (
            <span>Local workspace</span>
          ) : null}
        </div>
      </aside>
      <main className="min-w-0 flex-1 px-6 pb-12 pt-5 md:px-10 md:py-12">
        {children}
      </main>
      <div className="px-6 pb-6 text-xs text-muted-foreground md:hidden">
        {account?.user ? (
          <form action={signOut}>
            <button>Sign out · {account.user.email}</button>
          </form>
        ) : account && account.mode !== "local" ? (
          <Link href="/login">Sign in</Link>
        ) : account?.mode === "local" ? (
          "Local workspace"
        ) : null}
      </div>
    </div>
  );
}
