"use client";

import { useRouter } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { RequireOrg } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { ConfirmButton } from "@/components/confirm-button";
import { Field, FormMessage } from "@/components/form";
import { ErrorState, LoadingState, PageHeader } from "@/components/states";
import { Button } from "@/components/ui/button";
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
import { formatDate } from "@/lib/format";
import { can, ROLE_LABELS } from "@/lib/permissions";
import type { Invitation, Member, Message, Role } from "@/lib/types";

const ROLES: Role[] = ["owner", "admin", "analyst", "viewer"];
const ROLE_HELP: Record<Role, string> = {
  owner: "Everything, including owners and organization settings",
  admin: "Manage domains and members",
  analyst: "View reports and run DNS checks",
  viewer: "Read-only",
};

function InviteForm({ actor, onInvited }: { actor: Role; onInvited: () => void }) {
  const [role, setRole] = useState<Role>("viewer");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const allowed = ROLES.filter((r) => can.manageRole(actor, r));

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const formEl = event.currentTarget;
    const email = new FormData(formEl).get("email");
    setBusy(true);
    setError(null);
    try {
      const result = await api<Message>("/organizations/current/invitations", {
        method: "POST",
        body: { email, role },
      });
      toast.success(result.detail);
      formEl.reset();
      onInvited();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Invitation failed.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3" noValidate>
      <FormMessage error={error} />
      <div className="grid gap-3 sm:grid-cols-[1fr_12rem_auto] sm:items-end">
        <Field label="Email address" name="email" type="email" autoComplete="off" required />
        <div className="space-y-1.5">
          <Label htmlFor="invite-role">Role</Label>
          <Select value={role} onValueChange={(v) => setRole(v as Role)}>
            <SelectTrigger id="invite-role" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {allowed.map((r) => (
                <SelectItem key={r} value={r}>
                  {ROLE_LABELS[r]}
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        </div>
        <Button type="submit" disabled={busy}>
          {busy ? "Sending…" : "Send invitation"}
        </Button>
      </div>
      <p className="text-xs text-muted-foreground">{ROLE_HELP[role]}. The invitation expires in 7 days.</p>
    </form>
  );
}

function MembersPage() {
  const router = useRouter();
  const { currentOrg, refresh } = useAuth();
  const members = useApi<Member[]>("/organizations/current/members");
  const manage = !!currentOrg && can.manageMembers(currentOrg.role);
  const invitations = useApi<Invitation[]>(manage ? "/organizations/current/invitations" : null);
  if (!currentOrg) return null;
  const actor = currentOrg.role;

  async function cancelInvitation(invitation: Invitation) {
    try {
      await api(`/organizations/current/invitations/${invitation.id}`, { method: "DELETE" });
      toast.success(`The invitation to ${invitation.email} was cancelled.`);
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not cancel the invitation.");
    }
    invitations.reload();
  }

  async function changeRole(member: Member, role: Role) {
    try {
      await api(`/organizations/current/members/${member.id}`, { method: "PATCH", body: { role } });
      toast.success(`${member.email} is now ${ROLE_LABELS[role]}.`);
      members.reload();
      if (member.is_you) await refresh();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not change the role.");
    }
  }

  async function remove(member: Member) {
    try {
      await api(`/organizations/current/members/${member.id}`, { method: "DELETE" });
      if (member.is_you) {
        await refresh();
        router.replace("/dashboard");
        return;
      }
      toast.success(`${member.email} no longer has access.`);
      members.reload();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not remove the member.");
    }
  }

  return (
    <>
      <PageHeader title="Members" description={`People with access to ${currentOrg.name}.`} />
      {manage && (
        <Card>
          <CardHeader>
            <CardTitle>Invite someone</CardTitle>
            <CardDescription>They join after signing in with this email address.</CardDescription>
          </CardHeader>
          <CardContent>
            <InviteForm actor={actor} onInvited={invitations.reload} />
          </CardContent>
        </Card>
      )}
      {manage && invitations.data && invitations.data.length > 0 && (
        <Card>
          <CardHeader>
            <CardTitle>Pending invitations</CardTitle>
            <CardDescription>
              Not members yet: each person gets access only after they verify their email and accept.
            </CardDescription>
          </CardHeader>
          <CardContent>
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Email</TableHead>
                  <TableHead>Role</TableHead>
                  <TableHead>Invited</TableHead>
                  <TableHead>Expires</TableHead>
                  <TableHead className="sr-only">Actions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {invitations.data.map((i) => (
                  <TableRow key={i.id}>
                    <TableCell className="font-medium">{i.email}</TableCell>
                    <TableCell>{ROLE_LABELS[i.role]}</TableCell>
                    <TableCell>{formatDate(i.invited_at)}</TableCell>
                    <TableCell>{formatDate(i.expires_at)}</TableCell>
                    <TableCell className="text-right">
                      {can.manageRole(actor, i.role) && (
                        <ConfirmButton
                          label="Cancel invitation"
                          variant="ghost"
                          destructive
                          title={`Cancel the invitation to ${i.email}?`}
                          description="The link in their email stops working. You can invite them again later."
                          confirmLabel="Cancel invitation"
                          onConfirm={() => cancelInvitation(i)}
                        />
                      )}
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </CardContent>
        </Card>
      )}
      {members.error ? (
        <ErrorState error={members.error} onRetry={members.reload} />
      ) : !members.data ? (
        <LoadingState />
      ) : (
        <div className="rounded-xl border bg-card shadow-xs p-2">
          <Table>
            <TableHeader>
              <TableRow>
                <TableHead>Member</TableHead>
                <TableHead>Role</TableHead>
                <TableHead>Joined</TableHead>
                <TableHead className="sr-only">Actions</TableHead>
              </TableRow>
            </TableHeader>
            <TableBody>
              {members.data.map((m) => {
                const editable = manage && can.manageRole(actor, m.role);
                return (
                  <TableRow key={m.id}>
                    <TableCell>
                      <div className="font-medium">{m.full_name ?? m.email}</div>
                      {m.full_name && <div className="text-xs text-muted-foreground">{m.email}</div>}
                      {m.is_you && <div className="text-xs text-muted-foreground">You</div>}
                    </TableCell>
                    <TableCell>
                      {editable ? (
                        <Select value={m.role} onValueChange={(v) => void changeRole(m, v as Role)}>
                          <SelectTrigger className="w-32" aria-label={`Role for ${m.email}`}>
                            <SelectValue />
                          </SelectTrigger>
                          <SelectContent>
                            {ROLES.filter((r) => can.manageRole(actor, r)).map((r) => (
                              <SelectItem key={r} value={r}>
                                {ROLE_LABELS[r]}
                              </SelectItem>
                            ))}
                          </SelectContent>
                        </Select>
                      ) : (
                        ROLE_LABELS[m.role]
                      )}
                    </TableCell>
                    <TableCell>{formatDate(m.joined_at)}</TableCell>
                    <TableCell className="text-right">
                      {(editable || m.is_you) && (
                        <ConfirmButton
                          label={m.is_you ? "Leave" : "Revoke access"}
                          variant="ghost"
                          destructive
                          title={m.is_you ? `Leave ${currentOrg.name}?` : `Revoke access for ${m.email}?`}
                          description={
                            m.is_you
                              ? "You lose access immediately. Someone must invite you to come back."
                              : "They lose access immediately and are signed out of this organization. You can invite them again later."
                          }
                          confirmLabel={m.is_you ? "Leave" : "Revoke access"}
                          onConfirm={() => remove(m)}
                        />
                      )}
                    </TableCell>
                  </TableRow>
                );
              })}
            </TableBody>
          </Table>
        </div>
      )}
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <MembersPage />
    </RequireOrg>
  );
}
