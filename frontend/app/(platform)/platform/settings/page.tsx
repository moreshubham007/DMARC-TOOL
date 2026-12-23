"use client";

import { useState } from "react";
import { toast } from "sonner";

import { CodeValue } from "@/components/common";
import { ConfirmButton } from "@/components/confirm-button";
import { FormMessage } from "@/components/form";
import { ErrorState, LoadingState, PageHeader } from "@/components/states";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import type { ReportingAddressSettings } from "@/lib/types";

function ReportingAddressCard({ data, onSaved }: { data: ReportingAddressSettings; onSaved: () => void }) {
  const [address, setAddress] = useState("");
  const [error, setError] = useState<string | null>(null);
  const next = address.trim().toLowerCase() || "the new address";
  const nextDomain = next.split("@")[1] || "<domain>";

  return (
    <Card>
      <CardHeader>
        <CardTitle>Reporting address</CardTitle>
        <CardDescription>
          The one address every customer publishes in rua=. Each organization&apos;s domain setup page shows it
          in the DMARC and SMTP TLS records.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-6">
        <div className="space-y-1.5">
          <p className="text-sm font-medium">Current address</p>
          <CodeValue value={data.current} />
        </div>

        <div className="space-y-1.5">
          <Label htmlFor="reporting-address">New address</Label>
          <div className="flex flex-wrap items-center gap-2">
            <Input
              id="reporting-address"
              type="email"
              autoComplete="off"
              maxLength={320}
              placeholder="reports@example.com"
              value={address}
              onChange={(e) => setAddress(e.target.value)}
              className="max-w-sm"
            />
            <ConfirmButton
              label="Change address"
              title={`Change the reporting address to ${next}?`}
              description={
                <>
                  <p>Every organization&apos;s setup page shows the new address right away.</p>
                  <p>
                    Before you confirm, make sure mail to {next} reaches the reports mailbox (the IMAP settings
                    on the server). If the part after @ changes, also publish a TXT record at
                    *._report._dmarc.{nextDomain} with the value v=DMARC1, or receivers will not send reports
                    to it.
                  </p>
                  <p>
                    {data.current} and every earlier address stay accepted, and domains that publish them stay
                    verified, so reports keep arriving while customers update their DNS. Post an update to
                    tell them.
                  </p>
                </>
              }
              confirmLabel="Change address"
              onConfirm={async () => {
                setError(null);
                try {
                  await api("/platform/reporting-address", { method: "PUT", body: { address } });
                  toast.success("Reporting address changed.");
                  setAddress("");
                  onSaved();
                } catch (err) {
                  setError(err instanceof ApiError ? err.message : "Could not change the address.");
                }
              }}
            />
          </div>
          <FormMessage error={error} />
        </div>

        <div className="space-y-1.5">
          <p className="text-sm font-medium">Earlier addresses, still accepted</p>
          {data.previous.length === 0 ? (
            <p className="text-sm text-muted-foreground">None. The address has not been changed.</p>
          ) : (
            <ul className="space-y-1 text-sm">
              {data.previous.map((a) => (
                <li key={a} className="font-mono">
                  {a}
                </li>
              ))}
            </ul>
          )}
        </div>
      </CardContent>
    </Card>
  );
}

export default function PlatformSettingsPage() {
  const settings = useApi<ReportingAddressSettings>("/platform/reporting-address");
  return (
    <>
      <PageHeader title="Settings" description="Platform-wide settings that apply to every organization." />
      {settings.error ? (
        <ErrorState error={settings.error} onRetry={settings.reload} />
      ) : !settings.data ? (
        <LoadingState rows={3} />
      ) : (
        <ReportingAddressCard data={settings.data} onSaved={settings.reload} />
      )}
    </>
  );
}
