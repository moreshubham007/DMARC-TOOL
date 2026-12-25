"use client";

import { RefreshCw } from "lucide-react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { AiExplanationCard } from "@/components/ai-explanation";
import { RequireOrg } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { ConfirmButton } from "@/components/confirm-button";
import { dkimLabel, EmailHealthCard, PolicyGuideCard } from "@/components/domain-health";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
import { DnsStatusBadge, DomainStatusBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { can } from "@/lib/permissions";
import type { DnsCheck, Domain, EmailHealth, PolicyGuide } from "@/lib/types";

const CHECK_LABELS: Record<DnsCheck["check_type"], string> = {
  dmarc: "DMARC",
  report_authorization: "Authorization",
  spf: "SPF",
  dkim: "DKIM",
};

function DomainDetailPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { currentOrg } = useAuth();
  const domain = useApi<Domain>(`/domains/${id}`);
  const checks = useApi<DnsCheck[]>(`/domains/${id}/dns-checks`, { limit: 20 });
  const guide = useApi<PolicyGuide>(`/domains/${id}/policy-guide`);
  const health = useApi<EmailHealth>(`/domains/${id}/email-health`);
  const [checking, setChecking] = useState(false);
  const role = currentOrg?.role;

  function fail(err: unknown, fallback: string) {
    toast.error(err instanceof ApiError ? err.message : fallback);
  }

  async function checkNow() {
    setChecking(true);
    try {
      await api(`/domains/${id}/dns-check`, { method: "POST" });
      domain.reload();
      checks.reload();
      guide.reload();
      health.reload();
      toast.success("DNS checked.");
    } catch (err) {
      fail(err, "DNS check failed.");
    } finally {
      setChecking(false);
    }
  }

  if (domain.error) return <ErrorState error={domain.error} onRetry={domain.reload} />;
  if (!domain.data) return <LoadingState rows={5} />;
  const d = domain.data;
  const disabled = d.status === "disabled";

  return (
    <>
      <PageHeader
        title={d.domain_name}
        description={<DomainStatusBadge status={d.status} />}
        actions={
          <>
            <Button asChild>
              <Link href={`/domains/${id}/setup`}>Setup instructions</Link>
            </Button>
            <Button asChild variant="outline">
              <Link href={`/dashboard?domain=${id}`}>View analytics</Link>
            </Button>
          </>
        }
      />

      <PolicyGuideCard state={guide} domainName={d.domain_name} />
      <AiExplanationCard kind="domain" subject={id} />
      <EmailHealthCard state={health} />

      {disabled && can.manageDomains(role) && (
        <Card>
          <CardHeader>
            <CardTitle>Actions</CardTitle>
            <CardDescription>This domain is disabled, so new reports for it are refused.</CardDescription>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-2">
            <ConfirmButton
              label="Enable domain"
              title={`Enable ${d.domain_name}?`}
              description={
                <p>
                  We check DNS right away. Reports resume once your DMARC record points to our
                  reporting address.
                </p>
              }
              confirmLabel="Enable domain"
              onConfirm={async () => {
                try {
                  await api(`/domains/${id}/enable`, { method: "POST" });
                  toast.success("Domain enabled.");
                  router.push(`/domains/${id}/setup`);
                } catch (err) {
                  fail(err, "Could not enable the domain.");
                }
              }}
            />
            {can.deleteDomains(role) && (
              <ConfirmButton
                label="Delete permanently"
                destructive
                title={`Permanently delete ${d.domain_name}?`}
                description={
                  <p>
                    Every report, sending source and DNS check for this domain is deleted. This cannot
                    be undone.
                  </p>
                }
                confirmLabel="Delete permanently"
                onConfirm={async () => {
                  try {
                    await api(`/domains/${id}/permanent`, { method: "DELETE" });
                    toast.success("Domain deleted.");
                    router.push("/domains");
                  } catch (err) {
                    fail(err, "Could not delete the domain.");
                  }
                }}
              />
            )}
          </CardContent>
        </Card>
      )}

      {!disabled && (can.runDnsCheck(role) || can.manageDomains(role)) && (
        <Card>
          <CardHeader>
            <CardTitle>Actions</CardTitle>
          </CardHeader>
          <CardContent className="flex flex-wrap gap-2">
            {can.runDnsCheck(role) && (
              <Button variant="outline" size="sm" onClick={checkNow} disabled={checking}>
                <RefreshCw className={checking ? "animate-spin" : undefined} />
                {checking ? "Checking…" : "Check DNS now"}
              </Button>
            )}
            {can.manageDomains(role) && (
              <>
                <ConfirmButton
                  label="Re-verify reporting"
                  title="Re-verify this domain?"
                  description={
                    <>
                      <p>
                        Reports for this domain are refused until the next DNS check confirms your
                        DMARC record still points to our reporting address.
                      </p>
                      <p>The address itself does not change, so there is nothing to update.</p>
                    </>
                  }
                  confirmLabel="Re-verify"
                  onConfirm={async () => {
                    try {
                      await api(`/domains/${id}/reporting-endpoint/rotate`, { method: "POST" });
                      toast.success("Domain must be re-verified. Run a DNS check to resume reports.");
                      router.push(`/domains/${id}/setup`);
                    } catch (err) {
                      fail(err, "Rotation failed.");
                    }
                  }}
                />
                <ConfirmButton
                  label="Disable domain"
                  destructive
                  title={`Disable ${d.domain_name}?`}
                  description={
                    <>
                      <p>New reports for this domain will be refused. Existing reports are kept.</p>
                      <p>Remove our address from your DMARC record so receivers stop sending them.</p>
                    </>
                  }
                  confirmLabel="Disable domain"
                  onConfirm={async () => {
                    try {
                      await api(`/domains/${id}`, { method: "DELETE" });
                      toast.success("Domain disabled.");
                      domain.reload();
                    } catch (err) {
                      fail(err, "Could not disable the domain.");
                    }
                  }}
                />
              </>
            )}
          </CardContent>
        </Card>
      )}

      <Card>
        <CardHeader>
          <CardTitle>DNS check history</CardTitle>
          <CardDescription>Most recent first. Checks also run automatically every few hours.</CardDescription>
        </CardHeader>
        <CardContent>
          {checks.error ? (
            <ErrorState error={checks.error} onRetry={checks.reload} />
          ) : !checks.data ? (
            <LoadingState />
          ) : checks.data.length === 0 ? (
            <EmptyState title="No DNS checks yet" />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Checked</TableHead>
                  <TableHead>Record</TableHead>
                  <TableHead>Result</TableHead>
                  <TableHead>Details</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {checks.data.map((c, i) => (
                  <TableRow key={`${c.checked_at}-${c.check_type}-${i}`}>
                    <TableCell className="whitespace-nowrap">{formatDateTime(c.checked_at)}</TableCell>
                    <TableCell>{c.check_type === "dkim" ? dkimLabel(c) : CHECK_LABELS[c.check_type]}</TableCell>
                    <TableCell>
                      <DnsStatusBadge status={c.status} />
                    </TableCell>
                    <TableCell className="max-w-md">
                      {c.value && <code className="block truncate text-xs" title={c.value}>{c.value}</code>}
                      {c.detail && <span className="text-xs text-muted-foreground">{c.detail}</span>}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <DomainDetailPage />
    </RequireOrg>
  );
}
