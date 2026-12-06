"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useState } from "react";

import { Field, FormMessage } from "@/components/form";
import { Button } from "@/components/ui/button";
import { api, ApiError } from "@/lib/api";
import type { Message } from "@/lib/types";

export default function ResetPasswordPage() {
  const token = useSearchParams().get("token");
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    if (form.get("password") !== form.get("confirm")) {
      setError("The passwords do not match.");
      return;
    }
    setBusy(true);
    setError(null);
    try {
      const result = await api<Message>("/auth/reset-password", {
        method: "POST",
        body: { token, password: form.get("password") },
      });
      setDone(result.detail);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Reset failed.");
    } finally {
      setBusy(false);
    }
  }

  if (!token) return <FormMessage error="This reset link is incomplete. Request a new one." />;
  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      <h1 className="text-xl font-semibold">Choose a new password</h1>
      <FormMessage error={error} success={done} />
      {done ? (
        <Button asChild className="w-full">
          <Link href="/login">Sign in</Link>
        </Button>
      ) : (
        <>
          <Field
            label="New password"
            name="password"
            type="password"
            autoComplete="new-password"
            hint="At least 12 characters. You will be signed out on all devices."
            required
          />
          <Field label="Repeat password" name="confirm" type="password" autoComplete="new-password" required />
          <Button type="submit" className="w-full" disabled={busy}>
            {busy ? "Saving…" : "Set password"}
          </Button>
        </>
      )}
    </form>
  );
}
