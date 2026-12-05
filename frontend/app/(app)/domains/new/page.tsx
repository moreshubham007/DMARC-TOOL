"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";

import { RequireOrg } from "@/components/app-shell";
import { Field, FormMessage } from "@/components/form";
import { PageHeader } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { api, ApiError } from "@/lib/api";
import type { Domain } from "@/lib/types";

function NewDomainPage() {
  const router = useRouter();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const domain = new FormData(event.currentTarget).get("domain");
    setBusy(true);
    setError(null);
    try {
      const created = await api<{ domain: Domain }>("/domains", { method: "POST", body: { domain } });
      router.push(`/domains/${created.domain.id}/setup`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not add the domain.");
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader
        title="Add domain"
        description="We read your current DMARC record and give you the reporting address to add. We never change your DNS."
      />
      <Card className="max-w-lg">
        <CardContent>
          <form onSubmit={submit} className="space-y-4" noValidate>
            <FormMessage error={error} />
            <Field
              label="Domain name"
              name="domain"
              placeholder="example.com"
              autoComplete="off"
              hint="The domain in your From: addresses, without https:// or www."
              required
            />
            <Button type="submit" disabled={busy}>
              {busy ? "Checking DNS…" : "Add domain"}
            </Button>
          </form>
        </CardContent>
      </Card>
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <NewDomainPage />
    </RequireOrg>
  );
}
