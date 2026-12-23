"use client";

import { RefreshCw } from "lucide-react";
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { RequireOrg } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { CodeValue, CopyButton } from "@/components/common";
import { ErrorState, LoadingState, PageHeader } from "@/components/states";
import { DnsStatusBadge, YesNo } from "@/components/status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { can } from "@/lib/permissions";
import type { DnsRecordInstruction, ReportingSetup } from "@/lib/types";

function RecordCard({
  title,
  description,
  record,
}: {
  title: string;
  description: React.ReactNode;
  record: DnsRecordInstruction;
}) {
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2">
          {title}
          <Badge variant="secondary">
            {record.publisher === "customer" ? "You publish this" : "We publish this"}
          </Badge>
        </CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="grid gap-1.5 sm:grid-cols-[6rem_1fr_auto] sm:items-center">
          <span className="text-sm text-muted-foreground">Type</span>
          <span className="font-mono text-sm sm:col-span-2">{record.record_type}</span>
          <span className="text-sm text-muted-foreground">Name</span>
          <CodeValue value={record.name} />
          <CopyButton value={record.name} label="Copy name" />
          {record.value !== null && (
            <>
              <span className="text-sm text-muted-foreground">Value</span>
              <CodeValue value={record.value} />
              <CopyButton value={record.value} label="Copy value" />
            </>
          )}
        </div>
        <p className="text-sm text-muted-foreground">{record.note}</p>
      </CardContent>
    </Card>
  );
}

function DomainSetupPage() {
  const { id } = useParams<{ id: string }>();
  const { currentOrg } = useAuth();
  const setup = useApi<ReportingSetup>(`/domains/${id}/reporting-setup`);
  const [checking, setChecking] = useState(false);

  async function checkNow() {
    setChecking(true);
    try {
      await api(`/domains/${id}/dns-check`, { method: "POST" });
      setup.reload();
      toast.success("DNS checked.");
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "DNS check failed.");
    } finally {
      setChecking(false);
    }
  }

  if (setup.error) return <ErrorState error={setup.error} onRetry={setup.reload} />;
  if (!setup.data) return <LoadingState rows={6} />;
  const s = setup.data;

  return (
    <>
      <PageHeader
        title={`Set up reporting for ${s.domain_name}`}
        description="Point your DMARC aggregate reports (rua) to our reporting address. You make the DNS change at your DNS provider."
        actions={
          <>
            {can.runDnsCheck(currentOrg?.role) && (
              <Button onClick={checkNow} disabled={checking}>
                <RefreshCw className={checking ? "animate-spin" : undefined} />
                {checking ? "Checking…" : "Check DNS now"}
              </Button>
            )}
            <Button asChild variant="outline">
              <Link href={`/domains/${id}`}>Domain details</Link>
            </Button>
          </>
        }
      />

      <Card>
        <CardHeader>
          <CardTitle>Status</CardTitle>
          <CardDescription>Last checked {formatDateTime(s.last_checked_at)}</CardDescription>
        </CardHeader>
        <CardContent>
          <ol className="space-y-3 text-sm">
            <li className="flex flex-wrap items-center justify-between gap-2">
              <span>1. Your DMARC record sends reports to us</span>
              <YesNo value={s.dns_record_detected} yes="Detected in DNS" no="Not detected yet" />
            </li>
            <li className="flex flex-wrap items-center justify-between gap-2">
              <span>2. Reporting authorization record</span>
              <DnsStatusBadge status={s.authorization_status} />
            </li>
            <li className="flex flex-wrap items-center justify-between gap-2">
              <span>3. Reports received</span>
              <YesNo value={s.reports_received} yes="Receiving reports" no="None received yet" />
            </li>
          </ol>
          {s.dns_record_detected && !s.reports_received && (
            <p className="mt-4 text-sm text-muted-foreground">
              DNS is set up. Receivers usually send reports once a day, so the first ones normally
              arrive within 24–48 hours.
            </p>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Your reporting address</CardTitle>
          <CardDescription>The same address for every domain. Keep it in your DMARC record’s rua= tag.</CardDescription>
        </CardHeader>
        <CardContent className="flex flex-wrap items-center gap-2">
          <div className="min-w-0 flex-1">
            <CodeValue value={s.reporting_address} />
          </div>
          <CopyButton value={s.reporting_address} label="Copy address" />
        </CardContent>
      </Card>

      <RecordCard
        title="DMARC record"
        description={
          <>
            Current status: <DnsStatusBadge status={s.dmarc_status} />. We keep your existing policy and
            report destinations; only <code>rua=</code> changes.
          </>
        }
        record={s.dmarc_record}
      />
      <RecordCard
        title="Reporting authorization"
        description="Receivers check this record before sending reports to an address outside your domain."
        record={s.authorization_record}
      />
      <RecordCard
        title="SMTP TLS reporting (optional)"
        description={
          <>
            Shows whether mail sent to you arrives encrypted. Reports appear under{" "}
            <Link href="/tls-reports" className="underline underline-offset-4">
              TLS reports
            </Link>
            .
          </>
        }
        record={s.tls_rpt_record}
      />
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <DomainSetupPage />
    </RequireOrg>
  );
}
