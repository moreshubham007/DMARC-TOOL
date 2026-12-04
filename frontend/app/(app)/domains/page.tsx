"use client";

import { Plus } from "lucide-react";
import Link from "next/link";

import { useAuth } from "@/components/auth-provider";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
import { DomainStatusBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useApi } from "@/hooks/use-api";
import { formatDateTime } from "@/lib/format";
import { can } from "@/lib/permissions";
import type { Domain } from "@/lib/types";

export default function DomainsPage() {
  const { currentOrg } = useAuth();
  const domains = useApi<Domain[]>("/domains");
  const manage = can.manageDomains(currentOrg?.role);
  const addButton = manage && (
    <Button asChild>
      <Link href="/domains/new">
        <Plus /> Add domain
      </Link>
    </Button>
  );

  return (
    <>
      <PageHeader title="Domains" description="Domains that send their DMARC reports to us." actions={addButton} />
      {domains.error ? (
        <ErrorState error={domains.error} onRetry={domains.reload} />
      ) : !domains.data ? (
        <LoadingState />
      ) : domains.data.length === 0 ? (
        <EmptyState
          title="No domains yet"
          description={
            manage
              ? "Add a domain to get its reporting address and DNS instructions."
              : "An owner or admin can add domains."
          }
          action={addButton}
        />
      ) : (
        <div className="rounded-xl border">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Domain</TableHead>
                <TableHead>Status</TableHead>
                <TableHead>Published policy</TableHead>
                <TableHead>Last DNS check</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {domains.data.map((d) => (
                <TableRow key={d.id}>
                  <TableCell className="font-medium">
                    <Link href={`/domains/${d.id}`} className="hover:underline">
                      {d.domain_name}
                    </Link>
                  </TableCell>
                  <TableCell>
                    <DomainStatusBadge status={d.status} />
                  </TableCell>
                  <TableCell>{d.dmarc_policy ? `p=${d.dmarc_policy}` : "None found"}</TableCell>
                  <TableCell className="text-muted-foreground">{formatDateTime(d.dns_checked_at)}</TableCell>
                </TableRow>
              ))}
            </TableBody>
          </Table>
        </div>
      )}
    </>
  );
}
