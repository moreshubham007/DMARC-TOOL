"use client";

import { Building2, CreditCard, LifeBuoy, Megaphone, Settings, ShieldAlert, Users } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { Suspense, useEffect } from "react";

import { useAuth } from "@/components/auth-provider";
import { BrandMark } from "@/components/common";
import { ErrorState, LoadingState } from "@/components/states";
import { ThemeToggle } from "@/components/theme-toggle";
import { Button } from "@/components/ui/button";
import { cn } from "@/lib/utils";

const NAV = [
  { href: "/platform/organizations", label: "Organizations", icon: Building2 },
  { href: "/platform/users", label: "Users", icon: Users },
  { href: "/platform/billing", label: "Billing", icon: CreditCard },
  { href: "/platform/updates", label: "Updates", icon: Megaphone },
  { href: "/platform/support", label: "Support", icon: LifeBuoy },
  { href: "/platform/settings", label: "Settings", icon: Settings },
];

/**
 * Separate from the (app) route group on purpose: a pure platform-admin account may
 * belong to zero organizations, so it must never depend on AppShell's "pick an
 * organization" gate. Every page here calls PlatformAdmin-only endpoints directly;
 * this layout only decides whether to show them at all.
 */
function PlatformShell({ children }: { children: React.ReactNode }) {
  const { status, me, refresh, logout } = useAuth();
  const pathname = usePathname();
  const router = useRouter();

  useEffect(() => {
    if (status === "anonymous") router.replace(`/login?next=${encodeURIComponent(pathname)}`);
  }, [status, pathname, router]);

  if (status === "loading" || status === "anonymous") {
    return (
      <div className="mx-auto max-w-5xl p-8">
        <LoadingState rows={4} label="Loading your account" />
      </div>
    );
  }
  if (status === "error" || !me) {
    return (
      <div className="mx-auto max-w-xl p-8">
        <ErrorState
          error={new Error("Could not load your account.")}
          onRetry={() => void refresh()}
        />
      </div>
    );
  }
  if (!me.user.is_platform_admin) {
    return (
      <div className="mx-auto mt-24 max-w-md space-y-3 rounded-xl border bg-card p-8 text-center">
        <ShieldAlert className="mx-auto size-8 text-muted-foreground" aria-hidden />
        <h1 className="text-xl font-semibold">Not available</h1>
        <p className="text-sm text-muted-foreground">
          This area is for platform administrators only.
        </p>
        <Button asChild variant="outline">
          <Link href="/dashboard">Back to the dashboard</Link>
        </Button>
      </div>
    );
  }

  const isActive = (href: string) => pathname === href || pathname.startsWith(`${href}/`);

  return (
    <div className="min-h-screen">
      <header className="flex items-center justify-between gap-4 border-b bg-sidebar px-4 py-3 md:px-8">
        <div className="flex items-center gap-6">
          <span className="flex items-center gap-2 font-semibold tracking-tight">
            <BrandMark className="size-6" />
            Inbox Fairy
            <span className="rounded bg-foreground px-1.5 py-0.5 text-xs font-medium text-background">
              Platform admin
            </span>
          </span>
          <nav aria-label="Platform admin" className="flex gap-1">
            {NAV.map((item) => (
              <Link
                key={item.href}
                href={item.href}
                aria-current={isActive(item.href) ? "page" : undefined}
                className={cn(
                  "flex items-center gap-1.5 rounded-md px-3 py-1.5 text-sm transition-colors",
                  isActive(item.href)
                    ? "bg-muted font-medium text-foreground"
                    : "text-muted-foreground hover:bg-muted hover:text-foreground",
                )}
              >
                <item.icon className="size-4" aria-hidden />
                {item.label}
              </Link>
            ))}
          </nav>
        </div>
        <div className="flex items-center gap-2">
          <ThemeToggle />
          {me.organizations.length > 0 && (
            <Button asChild variant="ghost" size="sm">
              <Link href="/dashboard">Back to your organization</Link>
            </Button>
          )}
          <Button
            variant="ghost"
            size="sm"
            onClick={async () => {
              await logout();
              router.replace("/login");
            }}
          >
            Sign out
          </Button>
        </div>
      </header>
      <main key={pathname} className="page-enter mx-auto w-full max-w-400 flex-1 space-y-6 p-4 md:p-8">
        {children}
      </main>
    </div>
  );
}

export default function PlatformLayout({ children }: { children: React.ReactNode }) {
  return (
    <Suspense
      fallback={
        <div className="mx-auto max-w-5xl p-8">
          <LoadingState rows={4} />
        </div>
      }
    >
      <PlatformShell>{children}</PlatformShell>
    </Suspense>
  );
}
