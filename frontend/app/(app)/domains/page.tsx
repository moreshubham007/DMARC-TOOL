"use client";

import { Plus } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { RequireOrg } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { ConfirmButton } from "@/components/confirm-button";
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
import { api, ApiError } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import { can } from "@/lib/permissions";
import type { Domain } from "@/lib/types";

type BulkAction = "check" | "disable" | "enable" | "delete";

// Each bulk action calls the existing per-domain endpoint, so the backend applies the same
// permission checks, rate limits and audit entries as for a single domain.
const ACTIONS: Record<BulkAction, { applies: (d: Domain) => boolean; request: (id: string) => Promise<unknown>; done: string }> = {
  check: {
    applies: (d) => d.status !== "disabled",
    request: (id) => api(`/domains/${id}/dns-check`, { method: "POST" }),
    done: "checked",
  },
  disable: {
    applies: (d) => d.status !== "disabled",
    request: (id) => api(`/domains/${id}`, { method: "DELETE" }),
    done: "disabled",
  },
  enable: {
    applies: (d) => d.status === "disabled",
    request: (id) => api(`/domains/${id}/enable`, { method: "POST" }),
    done: "enabled",
  },
  delete: {
    applies: (d) => d.status === "disabled",
    request: (id) => api(`/domains/${id}/permanent`, { method: "DELETE" }),
    done: "deleted",
  },
};

function DomainsPage() {
  const { currentOrg } = useAuth();
  const domains = useApi<Domain[]>("/domains");
  const [selected, setSelected] = useState<Set<string>>(new Set());
  const [busy, setBusy] = useState(false);
  const role = currentOrg?.role;
  const manage = can.manageDomains(role);
  const selectable = can.runDnsCheck(role);
  const addButton = manage && (
    <Button asChild>
      <Link href="/domains/new">
        <Plus /> Add domain
      </Link>
    </Button>
  );

  const list = domains.data ?? [];
  const chosen = list.filter((d) => selected.has(d.id));
  const targets = (action: BulkAction) => chosen.filter(ACTIONS[action].applies);
  const allSelected = list.length > 0 && chosen.length === list.length;

  function toggle(id: string) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function run(action: BulkAction) {
    const items = targets(action);
    setBusy(true);
    const results = await Promise.allSettled(items.map((d) => ACTIONS[action].request(d.id)));
    setBusy(false);
    const failures = results.flatMap((r, i) =>
      r.status === "rejected"
        ? [`${items[i].domain_name}: ${r.reason instanceof ApiError ? r.reason.message : "request failed"}`]
        : [],
    );
    const ok = items.length - failures.length;
    if (ok > 0) toast.success(`${ok} domain${ok === 1 ? "" : "s"} ${ACTIONS[action].done}.`);
    if (failures.length > 0) toast.error(failures.join("\n"));
    setSelected(new Set());
    domains.reload();
  }

  const count = (action: BulkAction) => targets(action).length;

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
        <>
          {chosen.length > 0 && (
            <div className="flex flex-wrap items-center gap-2 rounded-xl border bg-muted/40 p-3 text-sm">
              <span className="mr-2 font-medium">{chosen.length} selected</span>
              <Button variant="outline" size="sm" disabled={busy || count("check") === 0} onClick={() => run("check")}>
                Check DNS ({count("check")})
              </Button>
              {manage && (
                <>
                  <Button variant="outline" size="sm" disabled={busy || count("enable") === 0} onClick={() => run("enable")}>
                    Enable ({count("enable")})
                  </Button>
                  {count("disable") > 0 && (
                    <ConfirmButton
                      label={`Disable (${count("disable")})`}
                      destructive
                      title={`Disable ${count("disable")} domain${count("disable") === 1 ? "" : "s"}?`}
                      description={
                        <>
                          <p>New reports for these domains will be refused. Existing reports are kept.</p>
                          <p>Remove our address from their DMARC records so receivers stop sending them.</p>
                        </>
                      }
                      confirmLabel="Disable"
                      onConfirm={() => run("disable")}
                    />
                  )}
                </>
              )}
              {can.deleteDomains(role) && count("delete") > 0 && (
                <ConfirmButton
                  label={`Delete permanently (${count("delete")})`}
                  destructive
                  title={`Permanently delete ${count("delete")} domain${count("delete") === 1 ? "" : "s"}?`}
                  description={
                    <>
                      <p>{targets("delete").map((d) => d.domain_name).join(", ")}</p>
                      <p>
                        Every report, sending source and DNS check for these domains is deleted. This cannot be
                        undone. Only disabled domains can be deleted.
                      </p>
                    </>
                  }
                  confirmLabel="Delete permanently"
                  onConfirm={() => run("delete")}
                />
              )}
              <Button variant="ghost" size="sm" onClick={() => setSelected(new Set())}>
                Clear
              </Button>
            </div>
          )}
          <div className="rounded-xl border bg-card shadow-xs">
            <Table>
              <TableHeader>
                <TableRow>
                  {selectable && (
                    <TableHead className="w-10">
                      <input
                        type="checkbox"
                        aria-label="Select all domains"
                        className="size-4 accent-primary"
                        checked={allSelected}
                        onChange={() => setSelected(allSelected ? new Set() : new Set(list.map((d) => d.id)))}
                      />
                    </TableHead>
                  )}
                  <TableHead>Domain</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Published policy</TableHead>
                  <TableHead>Last DNS check</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {domains.data.map((d) => (
                  <TableRow key={d.id} data-state={selected.has(d.id) ? "selected" : undefined}>
                    {selectable && (
                      <TableCell>
                        <input
                          type="checkbox"
                          aria-label={`Select ${d.domain_name}`}
                          className="size-4 accent-primary"
                          checked={selected.has(d.id)}
                          onChange={() => toggle(d.id)}
                        />
                      </TableCell>
                    )}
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
        </>
      )}
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <DomainsPage />
    </RequireOrg>
  );
}
