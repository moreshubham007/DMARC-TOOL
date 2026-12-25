"use client";

import { ShieldAlert } from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useEffect } from "react";

import { useAuth } from "@/components/auth-provider";
import { ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";

/**
 * Renders a platform admin page only for a signed-in platform admin. Each page guards itself
 * (as RequireOrg does under (app)), so the layout always renders the page and Next.js can
 * validate it for instant navigation.
 */
export function RequirePlatformAdmin({ children }: { children: React.ReactNode }) {
  const { status, me, refresh } = useAuth();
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
  return children;
}
