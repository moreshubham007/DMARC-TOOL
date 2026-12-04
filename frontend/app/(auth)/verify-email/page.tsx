"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";

import { useAuth } from "@/components/auth-provider";
import { FormMessage } from "@/components/form";
import { LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import { api, ApiError } from "@/lib/api";
import type { Message } from "@/lib/types";

export default function VerifyEmailPage() {
  const token = useSearchParams().get("token");
  const { status, refresh } = useAuth();
  const [result, setResult] = useState<{ ok: boolean; text: string } | null>(null);
  const started = useRef(false);

  useEffect(() => {
    if (!token || started.current) return;
    started.current = true; // links are single-use: never submit twice (e.g. StrictMode)
    api<Message>("/auth/verify-email", { method: "POST", body: { token } })
      .then((r) => {
        setResult({ ok: true, text: r.detail });
        void refresh();
      })
      .catch((err) =>
        setResult({ ok: false, text: err instanceof ApiError ? err.message : "Verification failed." }),
      );
  }, [token, refresh]);

  if (!token) return <FormMessage error="This verification link is incomplete." />;
  if (!result) return <LoadingState rows={2} label="Verifying your email" />;
  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Email verification</h1>
      <FormMessage error={result.ok ? null : result.text} success={result.ok ? result.text : null} />
      <Button asChild className="w-full">
        <Link href={status === "authenticated" ? "/dashboard" : "/login"}>
          {status === "authenticated" ? "Go to dashboard" : "Sign in"}
        </Link>
      </Button>
    </div>
  );
}
