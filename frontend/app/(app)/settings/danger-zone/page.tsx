"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { RequireOrg } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { ConfirmButton } from "@/components/confirm-button";
import { Pagination } from "@/components/common";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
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
import { formatDateTime, humanize } from "@/lib/format";
import { ROLE_LABELS } from "@/lib/permissions";
import type { AuditLogEntry, Member, Message, Page } from "@/lib/types";

const PAGE_SIZE = 50;

function TransferOwnership({ members, onDone }: { members: Member[]; onDone: () => void }) {
  const router = useRouter();
  const { refresh } = useAuth();
  const candidates = members.filter((m) => m.role !== "owner");
  const [memberId, setMemberId] = useState<string>(candidates[0]?.id ?? "");
  const selected = candidates.find((m) => m.id === memberId);

  if (candidates.length === 0) {
    return (
      <p className="text-sm text-muted-foreground">
        Invite another member before you can transfer ownership to them.
      </p>
    );
  }

  return (
    <div className="flex flex-wrap items-end gap-3">
      <div className="space-y-1.5">
        <Label htmlFor="transfer-member">New owner</Label>
        <Select value={memberId} onValueChange={setMemberId}>
          <SelectTrigger id="transfer-member" className="w-64">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {candidates.map((m) => (
              <SelectItem key={m.id} value={m.id}>
                {m.full_name ?? m.email} ({ROLE_LABELS[m.role]})
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <ConfirmButton
        label="Transfer ownership"
        destructive
        title={selected ? `Make ${selected.email} the owner?` : "Transfer ownership?"}
        description={
          <>
            <p>
              <strong className="text-foreground">{selected?.email}</strong> becomes the owner of
              this organization. You become an admin and lose owner-only access, including this
              page, immediately.
            </p>
            <p>An owner can transfer ownership back to you later the same way.</p>
          </>
        }
        confirmLabel="Transfer ownership"
        onConfirm={async () => {
          if (!memberId) return;
          try {
            const result = await api<Message>("/organizations/current/transfer-ownership", {
              method: "POST",
              body: { member_id: memberId },
            });
            toast.success(result.detail);
            await refresh();
            onDone();
            router.push("/dashboard");
          } catch (err) {
            toast.error(err instanceof ApiError ? err.message : "Could not transfer ownership.");
          }
        }}
      />
    </div>
  );
}

function AuditLogDetails({ entry }: { entry: AuditLogEntry }) {
  if (!entry.details) return <span className="text-muted-foreground">–</span>;
  const pairs = Object.entries(entry.details);
  if (pairs.length === 0) return <span className="text-muted-foreground">–</span>;
  return (
    <ul className="space-y-0.5 text-xs text-muted-foreground">
      {pairs.map(([key, value]) => (
        <li key={key}>
          <span className="font-medium text-foreground">{humanize(key)}:</span> {String(value)}
        </li>
      ))}
    </ul>
  );
}

function DangerZonePage() {
  const [page, setPage] = useState(1);
  const members = useApi<Member[]>("/organizations/current/members");
  const auditLog = useApi<Page<AuditLogEntry>>("/organizations/current/audit-log", {
    page,
    page_size: PAGE_SIZE,
  });

  return (
    <>
      <PageHeader
        title="Danger zone"
        description="Owner-only settings for this organization. Visible only to you."
      />

      <Card>
        <CardHeader>
          <CardTitle>Transfer ownership</CardTitle>
          <CardDescription>
            Make another member the owner. You immediately become an admin; the new owner gets
            every owner-only permission, including this page.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {members.error ? (
            <ErrorState error={members.error} onRetry={members.reload} />
          ) : !members.data ? (
            <LoadingState rows={2} />
          ) : (
            <TransferOwnership members={members.data} onDone={members.reload} />
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Audit log</CardTitle>
          <CardDescription>
            Security-relevant actions recorded for this organization: membership changes, domain
            and organization updates, logins. Never shows passwords or tokens.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {auditLog.error ? (
            <ErrorState error={auditLog.error} onRetry={auditLog.reload} />
          ) : !auditLog.data ? (
            <LoadingState rows={6} />
          ) : auditLog.data.total === 0 ? (
            <EmptyState title="Nothing recorded yet" />
          ) : (
            <>
              <div className="overflow-x-auto">
                <Table>
                  <TableHeader>
                    <TableRow>
                      <TableHead>When</TableHead>
                      <TableHead>Action</TableHead>
                      <TableHead>By</TableHead>
                      <TableHead>Details</TableHead>
                    </TableRow>
                  </TableHeader>
                  <TableBody>
                    {auditLog.data.items.map((entry) => (
                      <TableRow key={entry.id} className="align-top">
                        <TableCell className="whitespace-nowrap">
                          {formatDateTime(entry.created_at)}
                        </TableCell>
                        <TableCell className="font-medium">{humanize(entry.action)}</TableCell>
                        <TableCell className="break-all">{entry.actor_email ?? "System"}</TableCell>
                        <TableCell>
                          <AuditLogDetails entry={entry} />
                        </TableCell>
                      </TableRow>
                    ))}
                  </TableBody>
                </Table>
              </div>
              <Pagination
                page={page}
                pageSize={PAGE_SIZE}
                total={auditLog.data.total}
                onPage={setPage}
              />
            </>
          )}
        </CardContent>
      </Card>
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <DangerZonePage />
    </RequireOrg>
  );
}
