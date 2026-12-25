"use client";

import { useParams, useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { ConfirmButton } from "@/components/confirm-button";
import { Field, FormMessage } from "@/components/form";
import { RequirePlatformAdmin } from "@/components/require-platform-admin";
import { ErrorState, LoadingState, PageHeader } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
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
import { formatCount, formatLimit, formatPrices } from "@/lib/format";
import type { Plan, PlatformOrganizationDetail, Role, SubscriptionInfo } from "@/lib/types";

const ROLES: Role[] = ["owner", "admin", "analyst", "viewer"];

function SubscriptionCard({ organizationId }: { organizationId: string }) {
  const subscription = useApi<SubscriptionInfo>(
    `/platform/organizations/${organizationId}/subscription`,
  );
  const plans = useApi<Plan[]>("/platform/billing/plans");
  const [planId, setPlanId] = useState("");
  const [busy, setBusy] = useState(false);

  const info = subscription.data;

  async function assign() {
    if (!planId) return;
    setBusy(true);
    try {
      await api(`/platform/organizations/${organizationId}/subscription`, {
        method: "PUT",
        body: { plan_id: planId },
      });
      toast.success("Plan assigned.");
      subscription.reload();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not assign the plan.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>Subscription</CardTitle>
        <CardDescription>
          Without a plan, an organization has the free trial, then the free tier. Assigning a plan
          starts enforcing its limits immediately.
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-4">
        {info?.plan ? (
          <dl className="grid gap-4 text-sm sm:grid-cols-3">
            <div>
              <dt className="text-muted-foreground">Plan</dt>
              <dd className="font-medium">{info.plan.name}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Price</dt>
              <dd className="font-medium">
                {formatPrices(info.plan.prices)}
              </dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Status</dt>
              <dd className="font-medium">{info.status}</dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Domains</dt>
              <dd>
                {info.usage.domains_used} / {formatLimit(info.usage.domains_limit)}
              </dd>
            </div>
            <div>
              <dt className="text-muted-foreground">Members</dt>
              <dd>
                {info.usage.members_used} / {formatLimit(info.usage.members_limit)}
              </dd>
            </div>
            <div>
              <dt className="text-muted-foreground">History</dt>
              <dd>{formatLimit(info.usage.history_retention_days, "days", "day")}</dd>
            </div>
          </dl>
        ) : (
          <p className="text-sm text-muted-foreground">
            {!info
              ? null
              : info.usage.domains_limit === null && info.usage.ai_limit === null
                ? "No plan assigned, so nothing is limited." // a platform admin's organization
                : info.trial_ends_at
                  ? `No plan assigned. On the free trial until ${formatDate(info.trial_ends_at)}: only AI uses are limited.`
                  : "No plan assigned, so the free tier applies: 1 domain, 1 member, 1 mailbox and 100 AI uses a month."}
          </p>
        )}
        {info && (
          <dl className="text-sm">
            <dt className="text-muted-foreground">AI uses this month</dt>
            <dd>
              {formatCount(info.usage.ai_used)} / {formatLimit(info.usage.ai_limit)}
            </dd>
          </dl>
        )}
        <div className="flex flex-wrap items-end gap-2">
          <div className="space-y-1.5">
            <Label htmlFor="assign-plan">Assign a plan</Label>
            <Select value={planId} onValueChange={setPlanId}>
              <SelectTrigger id="assign-plan" className="w-56">
                <SelectValue placeholder="Choose a plan" />
              </SelectTrigger>
              <SelectContent>
                {(plans.data ?? []).map((p) => (
                  <SelectItem key={p.id} value={p.id}>
                    {p.name} — {formatPrices(p.prices)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <Button onClick={() => void assign()} disabled={busy || !planId}>
            {busy ? "Assigning…" : "Assign"}
          </Button>
          {info?.plan && info.status !== "canceled" && (
            <ConfirmButton
              label="Cancel subscription"
              destructive
              title="Cancel this subscription?"
              description={
                <p>
                  The organization drops to the free tier: 1 domain, 1 member, 1 mailbox and 100
                  AI uses a month. Its data is untouched.
                </p>
              }
              confirmLabel="Cancel subscription"
              onConfirm={async () => {
                try {
                  await api(`/platform/organizations/${organizationId}/subscription`, {
                    method: "DELETE",
                  });
                  toast.success("Subscription canceled.");
                  subscription.reload();
                } catch (err) {
                  toast.error(err instanceof ApiError ? err.message : "Could not cancel it.");
                }
              }}
            />
          )}
        </div>
      </CardContent>
    </Card>
  );
}

function AddMemberForm({ organizationId, onAdded }: { organizationId: string; onAdded: () => void }) {
  const [role, setRole] = useState<Role>("viewer");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formEl = event.currentTarget;
    setBusy(true);
    setError(null);
    try {
      await api(`/platform/organizations/${organizationId}/members`, {
        method: "POST",
        body: { email: new FormData(formEl).get("email"), role },
      });
      toast.success("Member added.");
      formEl.reset();
      onAdded();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not add the member.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3" noValidate>
      <FormMessage error={error} />
      <div className="grid gap-3 sm:grid-cols-[1fr_12rem_auto] sm:items-end">
        <Field label="User's email address" name="email" type="email" autoComplete="off" required />
        <div className="space-y-1.5">
          <Label htmlFor="add-member-role">Role</Label>
          <Select value={role} onValueChange={(v) => setRole(v as Role)}>
            <SelectTrigger id="add-member-role" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {ROLES.map((r) => (
                <SelectItem key={r} value={r}>
                  {ROLE_LABELS[r]}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <Button type="submit" disabled={busy}>
          {busy ? "Adding…" : "Add member"}
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">
        The user must already have an account (create one under Users). They are added directly, without an
        invitation.
      </p>
    </form>
  );
}

function PlatformOrganizationDetailPage() {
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

      <SubscriptionCard organizationId={id} />

      <Card>
        <CardHeader>
          <CardTitle>Members</CardTitle>
        </CardHeader>
        <CardContent className="space-y-6">
          <AddMemberForm organizationId={id} onAdded={org.reload} />
          {o.members.length === 0 ? (
            <p className="text-sm text-muted-foreground">No members.</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Member</TableHead>
                  <TableHead>Role</TableHead>
                  <TableHead className="sr-only">Actions</TableHead>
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
                    <TableCell className="text-right">
                      <ConfirmButton
                        label="Remove"
                        variant="ghost"
                        destructive
                        title={`Remove ${m.email} from ${o.name}?`}
                        description={
                          <p>They lose access to this organization immediately. Their account is kept.</p>
                        }
                        confirmLabel="Remove member"
                        onConfirm={async () => {
                          try {
                            await api(`/platform/organizations/${id}/members/${m.id}`, { method: "DELETE" });
                            toast.success("Member removed.");
                            org.reload();
                          } catch (err) {
                            fail(err, "Could not remove the member.");
                          }
                        }}
                      />
                    </TableCell>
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

export default function Page() {
  return (
    <RequirePlatformAdmin>
      <PlatformOrganizationDetailPage />
    </RequirePlatformAdmin>
  );
}
