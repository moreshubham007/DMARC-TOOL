"use client";

import { useState } from "react";
import { toast } from "sonner";

import { RequireOrg } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { ErrorState, LoadingState, PageHeader } from "@/components/states";
import { AnnouncementKindBadge } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardFooter, CardHeader, CardTitle } from "@/components/ui/card";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { formatDateTime } from "@/lib/format";
import type { Announcement } from "@/lib/types";

function UpdateCard({ update, footer }: { update: Announcement; footer: React.ReactNode }) {
  return (
    <li>
      <Card size="sm">
        <CardHeader>
          <div className="flex flex-wrap items-center gap-2">
            <AnnouncementKindBadge kind={update.kind} />
            <span className="text-xs text-muted-foreground">{formatDateTime(update.created_at)}</span>
          </div>
          <CardTitle>{update.title}</CardTitle>
        </CardHeader>
        <CardContent>
          {/* Plain text from the platform admin; never rendered as HTML. */}
          <p className="whitespace-pre-wrap text-sm">{update.body}</p>
        </CardContent>
        <CardFooter>{footer}</CardFooter>
      </Card>
    </li>
  );
}

/** One column of the board, like a Jira column: a heading with its count, then the cards. */
function Column({
  id,
  title,
  count,
  empty,
  children,
}: {
  id: string;
  title: string;
  count: number;
  empty: string;
  children: React.ReactNode;
}) {
  return (
    <section aria-labelledby={id} className="space-y-3 rounded-xl bg-muted/50 p-3">
      <h2 id={id} className="flex items-center gap-2 px-1 text-sm font-medium">
        {title}
        <span className="rounded-full bg-background px-2 text-xs tabular-nums text-muted-foreground">
          {count}
        </span>
      </h2>
      {count === 0 ? (
        <p className="px-1 py-6 text-center text-sm text-muted-foreground">{empty}</p>
      ) : (
        <ul className="space-y-3">{children}</ul>
      )}
    </section>
  );
}

function UpdatesBoard() {
  const { refresh } = useAuth();
  const updates = useApi<Announcement[]>("/announcements");
  const [busy, setBusy] = useState<string | null>(null);

  async function acknowledge(update: Announcement) {
    setBusy(update.id);
    try {
      await api(`/announcements/${update.id}/acknowledge`, { method: "POST" });
      updates.reload();
      void refresh(); // the count on the nav link and the banner
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not acknowledge the update.");
    } finally {
      setBusy(null);
    }
  }

  if (updates.error) return <ErrorState error={updates.error} onRetry={updates.reload} />;
  if (!updates.data) return <LoadingState rows={4} />;
  const fresh = updates.data.filter((u) => !u.acknowledged_at);
  const seen = updates.data.filter((u) => u.acknowledged_at);

  return (
    <>
      <PageHeader
        title="Updates"
        description="News from the DMARC Analyzer team: new features, maintenance and incidents. Acknowledge each one to confirm you have read it."
      />
      <div className="grid items-start gap-4 md:grid-cols-2">
        <Column id="updates-new" title="New" count={fresh.length} empty="You're all caught up.">
          {fresh.map((u) => (
            <UpdateCard
              key={u.id}
              update={u}
              footer={
                <Button
                  size="sm"
                  onClick={() => void acknowledge(u)}
                  disabled={busy === u.id}
                  aria-label={`Acknowledge ${u.title}`}
                >
                  {busy === u.id ? "Acknowledging…" : "Acknowledge"}
                </Button>
              }
            />
          ))}
        </Column>
        <Column
          id="updates-acknowledged"
          title="Acknowledged"
          count={seen.length}
          empty="Updates you acknowledge move here."
        >
          {seen.map((u) => (
            <UpdateCard
              key={u.id}
              update={u}
              footer={
                <span className="text-xs text-muted-foreground">
                  Acknowledged {formatDateTime(u.acknowledged_at)}
                </span>
              }
            />
          ))}
        </Column>
      </div>
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <UpdatesBoard />
    </RequireOrg>
  );
}
