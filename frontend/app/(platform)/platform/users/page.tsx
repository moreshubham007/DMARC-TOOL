"use client";

import { Plus } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { Pagination } from "@/components/common";
import { Field, FormMessage } from "@/components/form";
import { RequirePlatformAdmin } from "@/components/require-platform-admin";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
import { YesNo } from "@/components/status";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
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
import { formatDate, formatExact } from "@/lib/format";
import type { Page, PlatformUser } from "@/lib/types";

const PAGE_SIZE = 25;

function CreateUserDialog({ onCreated }: { onCreated: () => void }) {
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      await api("/platform/users", {
        method: "POST",
        body: { email: form.get("email"), full_name: form.get("full_name") || null },
      });
      toast.success("User created. They have been emailed a link to choose a password.");
      setOpen(false);
      onCreated();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not create the user.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>
          <Plus /> Create user
        </Button>
      </DialogTrigger>
      <DialogContent>
        <form onSubmit={submit} className="space-y-4" noValidate>
          <DialogHeader>
            <DialogTitle>Create user</DialogTitle>
            <DialogDescription>
              We email them a link to choose their own password; you never see it. The link is valid for 7
              days. Then add them to an organization from its page.
            </DialogDescription>
          </DialogHeader>
          <FormMessage error={error} />
          <Field label="Email address" name="email" type="email" autoComplete="off" required />
          <Field label="Full name (optional)" name="full_name" autoComplete="off" />
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="outline">
                Cancel
              </Button>
            </DialogClose>
            <Button type="submit" disabled={busy}>
              {busy ? "Creating…" : "Create user"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function PlatformUsersPage() {
  const router = useRouter();
  const params = useSearchParams();
  const search = params.get("q") ?? "";
  const page = Math.max(1, Number(params.get("page")) || 1);

  const users = useApi<Page<PlatformUser>>("/platform/users", {
    search: search || undefined,
    page,
    page_size: PAGE_SIZE,
  });

  function update(changes: Record<string, string | null>) {
    const next = new URLSearchParams(params.toString());
    for (const [key, value] of Object.entries(changes)) {
      if (value === null || value === "") next.delete(key);
      else next.set(key, value);
    }
    const qs = next.toString();
    router.replace(qs ? `/platform/users?${qs}` : "/platform/users");
  }

  return (
    <>
      <PageHeader
        title="Users"
        description="Every account on the platform, across every organization."
        actions={<CreateUserDialog onCreated={users.reload} />}
      />
      <Input
        placeholder="Search by email or name…"
        defaultValue={search}
        className="max-w-sm"
        onChange={(e) => update({ q: e.target.value, page: null })}
        aria-label="Search users"
      />
      {users.error ? (
        <ErrorState error={users.error} onRetry={users.reload} />
      ) : !users.data ? (
        <LoadingState rows={6} />
      ) : users.data.total === 0 ? (
        <EmptyState title="No users found" />
      ) : (
        <div className="rounded-xl border bg-card shadow-xs p-2">
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>User</TableHead>
                  <TableHead>Account</TableHead>
                  <TableHead>Email</TableHead>
                  <TableHead className="text-right">Organizations</TableHead>
                  <TableHead>Joined</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {users.data.items.map((u) => (
                  <TableRow key={u.id}>
                    <TableCell className="font-medium">
                      <Link href={`/platform/users/${u.id}`} className="hover:underline">
                        {u.full_name ?? u.email}
                      </Link>
                      {u.full_name && <div className="text-xs text-muted-foreground">{u.email}</div>}
                    </TableCell>
                    <TableCell className="space-x-1">
                      <Badge variant={u.is_active ? "secondary" : "destructive"}>
                        {u.is_active ? "active" : "suspended"}
                      </Badge>
                      {u.is_platform_admin && <Badge variant="outline">Platform admin</Badge>}
                    </TableCell>
                    <TableCell>
                      <YesNo value={u.email_verified} yes="Verified" no="Not verified" />
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatExact(u.organization_count)}
                    </TableCell>
                    <TableCell className="whitespace-nowrap">{formatDate(u.created_at)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <Pagination
            page={page}
            pageSize={PAGE_SIZE}
            total={users.data.total}
            onPage={(p) => update({ page: p > 1 ? String(p) : null })}
          />
        </div>
      )}
    </>
  );
}

export default function Page() {
  return (
    <RequirePlatformAdmin>
      <PlatformUsersPage />
    </RequirePlatformAdmin>
  );
}
