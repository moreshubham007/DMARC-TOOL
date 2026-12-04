"use client";

import { useParams, useRouter } from "next/navigation";
import { toast } from "sonner";

import { ConfirmButton } from "@/components/confirm-button";
import { ErrorState, LoadingState, PageHeader } from "@/components/states";
import { Badge } from "@/components/ui/badge";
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
import { formatDate } from "@/lib/format";
import { ROLE_LABELS } from "@/lib/permissions";
import type { PlatformOrganizationDetail } from "@/lib/types";

export default function PlatformOrganizationDetailPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const org = useApi<PlatformOrganizationDetail>(`/platform/organizations/${id}`);

  function fail(err: unknown, fallback: string) {
    toast.error(err instanceof ApiError ? err.message : fallback);
  }

  if (org.error) return <ErrorState error={org.error} onRetry={org.reload} />;
  if (!org.data) return <LoadingState rows={6} />;
  const o = org.data;
  const suspended = o.status === "suspended";

  return (
    <>
      <PageHeader
        title={o.name}
        description={
          <>
            <code className="text-xs">{o.slug}</code> ·{" "}
            <Badge variant={suspended ? "destructive" : "secondary"}>{o.status}</Badge> · created{" "}
            {formatDate(o.created_at)}
          </>
        }
        actions={
          <>
            {suspended ? (
              <Button
                onClick={async () => {
                  try {
                    await api(`/platform/organizations/${id}/reactivate`, { method: "POST" });
                    toast.success("Organization reactivated.");
                    org.reload();
                  } catch (err) {
                    fail(err, "Could not reactivate the organization.");
                  }
                }}
              >
                Reactivate
              </Button>
            ) : (
              <ConfirmButton
                label="Suspend"
                title={`Suspend ${o.name}?`}
                description={
                  <p>
                    Every member of this organization is immediately locked out. Reports already
                    received are kept and this can be reversed at any time.
                  </p>
                }
                confirmLabel="Suspend organization"
                destructive
                onConfirm={async () => {
                  try {
                    await api(`/platform/organizations/${id}/suspend`, { method: "POST" });
                    toast.success("Organization suspended.");
                    org.reload();
                  } catch (err) {
                    fail(err, "Could not suspend the organization.");
                  }
                }}
              />
            )}
            <ConfirmButton
              label="Delete"
              destructive
              title={`Delete ${o.name}?`}
              description={
                <>
                  <p>This cannot be undone.</p>
                  <p>
                    Only possible because this organization has never added a domain. Once a
                    domain is added, it can only be suspended, never deleted, to protect any
                    reports it may have received.
                  </p>
                </>
              }
              confirmLabel="Delete organization"
              onConfirm={async () => {
                try {
                  await api(`/platform/organizations/${id}`, { method: "DELETE" });
                  toast.success("Organization deleted.");
                  router.push("/platform/organizations");
                } catch (err) {
                  fail(err, "Could not delete the organization.");
                }
              }}
            />
          </>
        }
      />

      <Card>
        <CardHeader>
          <CardTitle>Members</CardTitle>
        </CardHeader>
        <CardContent>
          {o.members.length === 0 ? (
            <p className="text-sm text-muted-foreground">No members.</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Member</TableHead>
                  <TableHead>Role</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {o.members.map((m) => (
                  <TableRow key={m.id}>
                    <TableCell>
                      <div className="font-medium">{m.full_name ?? m.email}</div>
                      {m.full_name && <div className="text-xs text-muted-foreground">{m.email}</div>}
                    </TableCell>
                    <TableCell>{ROLE_LABELS[m.role]}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Domains</CardTitle>
          <CardDescription>{o.domain_count} total (including disabled domains).</CardDescription>
        </CardHeader>
        <CardContent>
          {o.domain_names.length === 0 ? (
            <p className="text-sm text-muted-foreground">No domains have ever been added.</p>
          ) : (
            <ul className="list-inside list-disc text-sm">
              {o.domain_names.map((name) => (
                <li key={name}>{name}</li>
              ))}
            </ul>
          )}
        </CardContent>
      </Card>
    </>
  );
}
