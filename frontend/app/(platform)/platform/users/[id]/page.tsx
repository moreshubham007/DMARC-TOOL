"use client";

import { useParams, useRouter } from "next/navigation";
import { toast } from "sonner";

import { useAuth } from "@/components/auth-provider";
import { ConfirmButton } from "@/components/confirm-button";
import { RequirePlatformAdmin } from "@/components/require-platform-admin";
import { ErrorState, LoadingState, PageHeader } from "@/components/states";
import { YesNo } from "@/components/status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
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
import type { PlatformUserDetail } from "@/lib/types";

function PlatformUserDetailPage() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const { me } = useAuth();
  const user = useApi<PlatformUserDetail>(`/platform/users/${id}`);

  function fail(err: unknown, fallback: string) {
    toast.error(err instanceof ApiError ? err.message : fallback);
  }

  if (user.error) return <ErrorState error={user.error} onRetry={user.reload} />;
  if (!user.data) return <LoadingState rows={6} />;
  const u = user.data;
  const isSelf = me?.user.email === u.email;

  return (
    <>
      <PageHeader
        title={u.full_name ?? u.email}
        description={
          <>
            <span className="break-all">{u.email}</span> · joined {formatDate(u.created_at)}
          </>
        }
        actions={
          isSelf ? undefined : (
            <>
              {u.is_active ? (
                <ConfirmButton
                  label="Suspend"
                  title={`Suspend ${u.email}?`}
                  description={<p>They are signed out immediately and cannot log back in until reactivated.</p>}
                  confirmLabel="Suspend user"
                  destructive
                  onConfirm={async () => {
                    try {
                      await api(`/platform/users/${id}/suspend`, { method: "POST" });
                      toast.success("User suspended.");
                      user.reload();
                    } catch (err) {
                      fail(err, "Could not suspend the user.");
                    }
                  }}
                />
              ) : (
                <Button
                  onClick={async () => {
                    try {
                      await api(`/platform/users/${id}/reactivate`, { method: "POST" });
                      toast.success("User reactivated.");
                      user.reload();
                    } catch (err) {
                      fail(err, "Could not reactivate the user.");
                    }
                  }}
                >
                  Reactivate
                </Button>
              )}
              <ConfirmButton
                label="Delete"
                destructive
                title={`Delete ${u.email}?`}
                description={
                  <>
                    <p>This cannot be undone.</p>
                    <p>
                      Blocked if they are the sole owner of any organization — transfer ownership
                      there first, or delete that organization.
                    </p>
                  </>
                }
                confirmLabel="Delete user"
                onConfirm={async () => {
                  try {
                    await api(`/platform/users/${id}`, { method: "DELETE" });
                    toast.success("User deleted.");
                    router.push("/platform/users");
                  } catch (err) {
                    fail(err, "Could not delete the user.");
                  }
                }}
              />
            </>
          )
        }
      />

      {isSelf && (
        <p className="text-sm text-muted-foreground">
          You cannot suspend or delete your own account from here.
        </p>
      )}

      <Card>
        <CardHeader>
          <CardTitle>Account</CardTitle>
        </CardHeader>
        <CardContent>
          <dl className="grid grid-cols-[10rem_1fr] gap-y-2 text-sm">
            <dt className="text-muted-foreground">Status</dt>
            <dd>
              <Badge variant={u.is_active ? "secondary" : "destructive"}>
                {u.is_active ? "Active" : "Suspended"}
              </Badge>
            </dd>
            <dt className="text-muted-foreground">Email</dt>
            <dd>
              <YesNo value={u.email_verified} yes="Verified" no="Not verified" />
            </dd>
            <dt className="text-muted-foreground">Platform admin</dt>
            <dd>{u.is_platform_admin ? "Yes" : "No"}</dd>
          </dl>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Organizations</CardTitle>
        </CardHeader>
        <CardContent>
          {u.organizations.length === 0 ? (
            <p className="text-sm text-muted-foreground">Not a member of any organization.</p>
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Organization</TableHead>
                  <TableHead>Role</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {u.organizations.map((o) => (
                  <TableRow key={o.slug}>
                    <TableCell>{o.name}</TableCell>
                    <TableCell>{ROLE_LABELS[o.role]}</TableCell>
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
    <RequirePlatformAdmin>
      <PlatformUserDetailPage />
    </RequirePlatformAdmin>
  );
}
