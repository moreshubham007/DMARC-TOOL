"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { FormMessage } from "@/components/form";
import { LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { api, ApiError } from "@/lib/api";

export default function AcceptInvitationPage() {
  const token = useSearchParams().get("token");
  const router = useRouter();
  const { status, me, refresh } = useAuth();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  if (!token) return <FormMessage error="This invitation link is incomplete." />;
  if (status === "loading") return <LoadingState rows={2} />;

  const here = `/accept-invitation?token=${encodeURIComponent(token)}`;
  if (status !== "authenticated" || !me) {
    return (
      <div className="space-y-4">
        <h1 className="text-xl font-semibold">You are invited</h1>
        <p className="text-sm text-muted-foreground">
          Sign in, or create an account with the email address the invitation was sent to.
        </p>
        <div className="flex gap-2">
          <Button asChild className="flex-1">
            <Link href={`/login?next=${encodeURIComponent(here)}`}>Sign in</Link>
          </Button>
          <Button asChild variant="outline" className="flex-1">
            <Link href="/register">Create account</Link>
          </Button>
        </div>
      </div>
    );
  }

  async function accept() {
    setBusy(true);
    setError(null);
    try {
      await api("/invitations/accept", { method: "POST", body: { token } });
      await refresh();
      router.replace("/dashboard");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not accept the invitation.");
      setBusy(false);
    }
  }

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Join organization</h1>
      <p className="text-sm text-muted-foreground">
        Signed in as <strong className="text-foreground">{me.user.email}</strong>.
      </p>
      <FormMessage error={error} />
      <Button className="w-full" onClick={accept} disabled={busy}>
        {busy ? "Joining…" : "Accept invitation"}
      </Button>
    </div>
  );
}
