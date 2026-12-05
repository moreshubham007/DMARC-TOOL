"use client";

import { useState } from "react";
import { toast } from "sonner";

import { RequireOrg } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { Field, FormMessage } from "@/components/form";
import { PageHeader } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { api, ApiError } from "@/lib/api";
import { can, ROLE_LABELS } from "@/lib/permissions";

function OrganizationSettingsPage() {
  const { currentOrg, refresh } = useAuth();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  if (!currentOrg) return null;
  const editable = can.updateOrganization(currentOrg.role);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = new FormData(event.currentTarget).get("name");
    setBusy(true);
    setError(null);
    try {
      await api("/organizations/current", { method: "PATCH", body: { name } });
      await refresh();
      toast.success("Organization updated.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Update failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <>
      <PageHeader title="Organization" />
      <Card className="max-w-xl">
        <CardHeader>
          <CardTitle>{currentOrg.name}</CardTitle>
          <CardDescription>
            Identifier <code>{currentOrg.slug}</code> · your role: {ROLE_LABELS[currentOrg.role]}
          </CardDescription>
        </CardHeader>
        <CardContent>
          {editable ? (
            <form onSubmit={submit} className="space-y-4" noValidate>
              <FormMessage error={error} />
              <Field label="Organization name" name="name" defaultValue={currentOrg.name} required />
              <Button type="submit" disabled={busy}>
                {busy ? "Saving…" : "Save"}
              </Button>
            </form>
          ) : (
            <p className="text-sm text-muted-foreground">Only owners can change organization settings.</p>
          )}
        </CardContent>
      </Card>
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <OrganizationSettingsPage />
    </RequireOrg>
  );
}
