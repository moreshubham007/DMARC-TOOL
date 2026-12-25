"use client";

import { Plus } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { ConfirmButton } from "@/components/confirm-button";
import { Field, FormMessage } from "@/components/form";
import { FormDialog } from "@/components/form-dialog";
import { RequirePlatformAdmin } from "@/components/require-platform-admin";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
import { ANNOUNCEMENT_KINDS, AnnouncementKindBadge } from "@/components/status";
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
import { Label } from "@/components/ui/label";
import { Select, SelectContent, SelectItem, SelectTrigger, SelectValue } from "@/components/ui/select";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Textarea } from "@/components/ui/textarea";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { AnnouncementKind, AudienceMember, PlatformAnnouncement } from "@/lib/types";

const KINDS = Object.keys(ANNOUNCEMENT_KINDS) as AnnouncementKind[];

/** Posts an update, or edits `update` when given one. */
function UpdateForm({ update, onSaved }: { update?: PlatformAnnouncement; onSaved: () => void }) {
  const [kind, setKind] = useState<AnnouncementKind>(update?.kind ?? "info");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      await api(update ? `/platform/announcements/${update.id}` : "/platform/announcements", {
        method: update ? "PATCH" : "POST",
        body: { title: form.get("title"), kind, body: form.get("body") },
      });
      toast.success(update ? "Update saved." : "Update posted to every user.");
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save the update.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      <DialogHeader>
        <DialogTitle>{update ? "Edit update" : "New update"}</DialogTitle>
        <DialogDescription>
          {update
            ? "Users who already acknowledged it are not asked again. For news everyone must see, post a new update."
            : "Every user sees it under Updates, with a banner on every page until they acknowledge it."}
        </DialogDescription>
      </DialogHeader>
      <FormMessage error={error} />
      <Field label="Title" name="title" autoComplete="off" maxLength={200} required defaultValue={update?.title} />
      <div className="space-y-1.5">
        <Label htmlFor="update-kind">Type</Label>
        <Select value={kind} onValueChange={(v) => setKind(v as AnnouncementKind)}>
          <SelectTrigger id="update-kind" className="w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            {KINDS.map((k) => (
              <SelectItem key={k} value={k}>
                {ANNOUNCEMENT_KINDS[k][2]}
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="space-y-1.5">
        <Label htmlFor="update-body">Message</Label>
        <Textarea
          id="update-body"
          name="body"
          rows={6}
          maxLength={5000}
          required
          defaultValue={update?.body}
          aria-describedby="update-body-hint"
        />
        <p id="update-body-hint" className="text-xs text-muted-foreground">
          Plain text. Line breaks are kept.
        </p>
      </div>
      <DialogFooter>
        <DialogClose asChild>
          <Button type="button" variant="outline">
            Cancel
          </Button>
        </DialogClose>
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : update ? "Save changes" : "Post update"}
        </Button>
      </DialogFooter>
    </form>
  );
}

function PersonList({ people, empty }: { people: AudienceMember[]; empty: string }) {
  if (people.length === 0) return <p className="text-sm text-muted-foreground">{empty}</p>;
  return (
    <ul className="divide-y text-sm">
      {people.map((p) => (
        <li key={p.email} className="flex flex-wrap items-baseline justify-between gap-x-4 py-1.5">
          <span>
            {p.full_name ? `${p.full_name} · ` : ""}
            <span className="text-muted-foreground">{p.email}</span>
          </span>
          {p.acknowledged_at && (
            <span className="text-xs text-muted-foreground">{formatDateTime(p.acknowledged_at)}</span>
          )}
        </li>
      ))}
    </ul>
  );
}

/** Who has and has not acknowledged an update, fetched when opened. */
function AudienceDialog({ update }: { update: PlatformAnnouncement }) {
  const [open, setOpen] = useState(false);
  const audience = useApi<AudienceMember[]>(
    open ? `/platform/announcements/${update.id}/audience` : null,
  );
  const people = audience.data ?? [];
  const done = people.filter((p) => p.acknowledged_at);
  const waiting = people.filter((p) => !p.acknowledged_at);

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="outline" size="sm" aria-label={`Who acknowledged ${update.title}`}>
          View
        </Button>
      </DialogTrigger>
      <DialogContent className="max-h-[90dvh] overflow-y-auto">
        <DialogHeader>
          <DialogTitle>{update.title}</DialogTitle>
          <DialogDescription>Everyone it was posted to, and whether they acknowledged it.</DialogDescription>
        </DialogHeader>
        {audience.error ? (
          <ErrorState error={audience.error} onRetry={audience.reload} />
        ) : !audience.data ? (
          <LoadingState rows={3} />
        ) : (
          <div className="space-y-4">
            <section className="space-y-1">
              <h3 className="text-sm font-medium">Not acknowledged yet ({waiting.length})</h3>
              <PersonList people={waiting} empty="Everyone has acknowledged it." />
            </section>
            <section className="space-y-1">
              <h3 className="text-sm font-medium">Acknowledged ({done.length})</h3>
              <PersonList people={done} empty="Nobody yet." />
            </section>
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

function Progress({ done, total }: { done: number; total: number }) {
  const share = total > 0 ? done / total : 0;
  return (
    <div className="min-w-36 space-y-1">
      <div className="text-sm tabular-nums">
        {done} of {total} <span className="text-muted-foreground">({Math.round(share * 100)}%)</span>
      </div>
      <div
        className="h-1.5 w-full overflow-hidden rounded-full bg-series-pass/15"
        role="meter"
        aria-label="Acknowledged"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={Math.round(share * 100)}
      >
        <div className="h-full rounded-full bg-series-pass" style={{ width: `${share * 100}%` }} />
      </div>
    </div>
  );
}

function PlatformUpdatesPage() {
  const updates = useApi<PlatformAnnouncement[]>("/platform/announcements");

  const newButton = (
    <FormDialog
      onSaved={updates.reload}
      trigger={
        <Button>
          <Plus /> New update
        </Button>
      }
    >
      {(saved) => <UpdateForm onSaved={saved} />}
    </FormDialog>
  );

  return (
    <>
      <PageHeader
        title="Updates"
        description="Post news to every user: new features, maintenance and incidents. Each user acknowledges it in their app, and you can see who has."
        actions={newButton}
      />
      {updates.error ? (
        <ErrorState error={updates.error} onRetry={updates.reload} />
      ) : !updates.data ? (
        <LoadingState rows={4} />
      ) : updates.data.length === 0 ? (
        <EmptyState
          title="No updates yet"
          description="Post one and every user sees it in their app until they acknowledge it."
        />
      ) : (
        <Table>
          <TableHeader>
            <TableRow>
              <TableHead>Update</TableHead>
              <TableHead>Acknowledged</TableHead>
              <TableHead className="sr-only">Actions</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {updates.data.map((u) => (
              <TableRow key={u.id}>
                <TableCell className="max-w-xl whitespace-normal">
                  <div className="flex flex-wrap items-center gap-2">
                    <AnnouncementKindBadge kind={u.kind} />
                    <span className="text-xs text-muted-foreground">{formatDateTime(u.created_at)}</span>
                  </div>
                  <div className="mt-1 font-medium">{u.title}</div>
                  <p className="line-clamp-2 whitespace-pre-wrap text-sm text-muted-foreground">{u.body}</p>
                </TableCell>
                <TableCell>
                  <Progress done={u.acknowledged_count} total={u.audience_count} />
                </TableCell>
                <TableCell className="text-right">
                  <div className="flex justify-end gap-2">
                    <AudienceDialog update={u} />
                    <FormDialog
                      onSaved={updates.reload}
                      trigger={
                        <Button variant="outline" size="sm" aria-label={`Edit ${u.title}`}>
                          Edit
                        </Button>
                      }
                    >
                      {(saved) => <UpdateForm update={u} onSaved={saved} />}
                    </FormDialog>
                    <ConfirmButton
                      label="Delete"
                      variant="ghost"
                      destructive
                      title={`Delete "${u.title}"?`}
                      description={<p>Users stop seeing it, and who acknowledged it is lost.</p>}
                      confirmLabel="Delete update"
                      onConfirm={async () => {
                        try {
                          await api(`/platform/announcements/${u.id}`, { method: "DELETE" });
                          toast.success("Update deleted.");
                          updates.reload();
                        } catch (err) {
                          toast.error(err instanceof ApiError ? err.message : "Could not delete it.");
                        }
                      }}
                    />
                  </div>
                </TableCell>
              </TableRow>
            ))}
          </TableBody>
        </Table>
      )}
    </>
  );
}

export default function Page() {
  return (
    <RequirePlatformAdmin>
      <PlatformUpdatesPage />
    </RequirePlatformAdmin>
  );
}
