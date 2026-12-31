"use client";

import Link from "next/link";
import { useState } from "react";

import { Field, FormMessage } from "@/components/form";
import { Turnstile } from "@/components/turnstile";
import { Button } from "@/components/ui/button";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import type { Message } from "@/lib/types";

export default function RegisterPage() {
  const [error, setError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const check = useApi<{ turnstile_site_key: string | null }>("/auth/register");
  const siteKey = check.data?.turnstile_site_key;
  const [token, setToken] = useState<string | null>(null);
  const [attempt, setAttempt] = useState(0);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      const result = await api<Message>("/auth/register", {
        method: "POST",
        body: {
          email: form.get("email"),
          password: form.get("password"),
          full_name: form.get("full_name") || null,
          turnstile_token: token ?? "",
        },
      });
      setDone(result.detail);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Registration failed.");
      setAttempt((n) => n + 1); // the check's pass is spent
    } finally {
      setBusy(false);
    }
  }

  if (done) {
    return (
      <div className="space-y-4">
        <h1 className="text-xl font-semibold">Check your email</h1>
        <FormMessage success={done} />
        <p className="text-sm text-muted-foreground">
          Open the verification link, then{" "}
          <Link href="/login" className="text-foreground underline underline-offset-4">
            sign in
          </Link>
          .
        </p>
      </div>
    );
  }

  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      <div>
        <h1 className="text-xl font-semibold">Create your account</h1>
        <p className="text-sm text-muted-foreground">
          Verify your email address, then name your organization.
        </p>
      </div>
      <FormMessage error={error} />
      <Field label="Full name" name="full_name" autoComplete="name" />
      <Field label="Email" name="email" type="email" autoComplete="email" required />
      <Field
        label="Password"
        name="password"
        type="password"
        autoComplete="new-password"
        minLength={12}
        hint="At least 12 characters."
        required
      />
      {siteKey && <Turnstile key={attempt} siteKey={siteKey} onToken={setToken} />}
      <Button
        type="submit"
        className="w-full"
        disabled={busy || check.loading || (Boolean(siteKey) && token === null)}
      >
        {busy ? "Creating account…" : "Create account"}
      </Button>
      <p className="text-center text-xs text-muted-foreground">
        Read how we handle your data in our{" "}
        <Link href="/privacy" className="text-foreground underline underline-offset-4">
          privacy and cookies policy
        </Link>
        .
      </p>
      <p className="text-center text-sm text-muted-foreground">
        Already have an account?{" "}
        <Link href="/login" className="text-foreground underline-offset-4 hover:underline">
          Sign in
        </Link>
      </p>
    </form>
  );
}
