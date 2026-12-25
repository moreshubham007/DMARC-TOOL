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
import { Badge } from "@/components/ui/badge";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { formatDate, formatExact } from "@/lib/format";
import type { Page, PlatformOrganization } from "@/lib/types";

const PAGE_SIZE = 25;

function CreateOrganizationDialog({ onCreated }: { onCreated: () => void }) {
  const [open, setOpen] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      await api("/platform/organizations", {
        method: "POST",
        body: { name: form.get("name"), owner_email: form.get("owner_email") },
      });
      toast.success("Organization created.");
      setOpen(false);
      onCreated();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not create the organization.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>
          <Plus /> Create organization
        </Button>
      </DialogTrigger>
      <DialogContent>
        <form onSubmit={submit} className="space-y-4" noValidate>
          <DialogHeader>
            <DialogTitle>Create organization</DialogTitle>
            <DialogDescription>
              The owner must already have an account. Create one under Users first if they
              don&apos;t. You can add more members from the organization&apos;s page afterwards.
            </DialogDescription>
          </DialogHeader>
          <FormMessage error={error} />
          <Field label="Organization name" name="name" autoComplete="off" required />
          <Field
            label="Owner's email address"
            name="owner_email"
            type="email"
            autoComplete="off"
            required
          />
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="outline">
                Cancel
              </Button>
            </DialogClose>
            <Button type="submit" disabled={busy}>
              {busy ? "Creating…" : "Create organization"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function PlatformOrganizationsPage() {
  const router = useRouter();
  const params = useSearchParams();
  const search = params.get("q") ?? "";
  const page = Math.max(1, Number(params.get("page")) || 1);

  const orgs = useApi<Page<PlatformOrganization>>("/platform/organizations", {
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
    router.replace(qs ? `/platform/organizations?${qs}` : "/platform/organizations");
  }

  return (
    <>
      <PageHeader
        title="Organizations"
        description="Every organization on the platform, across every customer."
        actions={<CreateOrganizationDialog onCreated={orgs.reload} />}
      />
      <Input
        placeholder="Search by name or slug…"
        defaultValue={search}
        className="max-w-sm"
        onChange={(e) => update({ q: e.target.value, page: null })}
        aria-label="Search organizations"
      />
      {orgs.error ? (
        <ErrorState error={orgs.error} onRetry={orgs.reload} />
      ) : !orgs.data ? (
        <LoadingState rows={6} />
      ) : orgs.data.total === 0 ? (
        <EmptyState title="No organizations found" />
      ) : (
        <div className="rounded-xl border bg-card shadow-xs p-2">
          <div className="overflow-x-auto">
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Organization</TableHead>
                  <TableHead>Owner</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead className="text-right">Members</TableHead>
                  <TableHead className="text-right">Domains</TableHead>
                  <TableHead>Created</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {orgs.data.items.map((org) => (
                  <TableRow key={org.id}>
                    <TableCell className="font-medium">
                      <Link href={`/platform/organizations/${org.id}`} className="hover:underline">
                        {org.name}
                      </Link>
                      <div className="text-xs text-muted-foreground">{org.slug}</div>
                    </TableCell>
                    <TableCell className="break-all">{org.owner_email ?? "–"}</TableCell>
                    <TableCell>
                      <Badge variant={org.status === "active" ? "secondary" : "destructive"}>
                        {org.status}
                      </Badge>
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatExact(org.member_count)}
                    </TableCell>
                    <TableCell className="text-right tabular-nums">
                      {formatExact(org.domain_count)}
                    </TableCell>
                    <TableCell className="whitespace-nowrap">{formatDate(org.created_at)}</TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          </div>
          <Pagination
            page={page}
            pageSize={PAGE_SIZE}
            total={orgs.data.total}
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
      <PlatformOrganizationsPage />
    </RequirePlatformAdmin>
  );
}
