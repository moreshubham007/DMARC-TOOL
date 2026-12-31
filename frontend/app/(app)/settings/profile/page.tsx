"use client";

import Link from "next/link";
import { useState } from "react";

import { RequireOrg } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { PageHeader } from "@/components/states";
import { YesNo } from "@/components/status";
import { useTimeZone, ZoneButton, ZoneList } from "@/components/time-zone";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ROLE_LABELS } from "@/lib/permissions";

function TimeZoneCard() {
  const { kept, home, keep } = useTimeZone();
  const [choosing, setChoosing] = useState(false);
  return (
    <Card className="max-w-xl">
      <CardHeader>
        <CardTitle>Time zone</CardTitle>
        <CardDescription>
          Used when you send an email later.{" "}
          {kept ? "It stays the same on every device." : "It follows this device until you choose one."}
        </CardDescription>
      </CardHeader>
      <CardContent className="space-y-2">
        <div className="flex flex-wrap gap-2">
          <ZoneButton zone={home} home={home} open={choosing} onOpen={setChoosing} />
          {kept && (
            <Button variant="ghost" onClick={() => void keep(null)}>
              Use my device&apos;s
            </Button>
          )}
        </div>
        {choosing && (
          <ZoneList
            home={home}
            zone={home}
            onPick={(zone) => {
              setChoosing(false);
              void keep(zone);
            }}
          />
        )}
      </CardContent>
    </Card>
  );
}

function ProfilePage() {
  const { me } = useAuth();
  if (!me) return null;
  return (
    <>
      <PageHeader title="Profile" />
      <Card className="max-w-xl">
        <CardHeader>
          <CardTitle>Your account</CardTitle>
        </CardHeader>
        <CardContent>
          <dl className="grid grid-cols-[8rem_1fr] gap-y-2 text-sm">
            <dt className="text-muted-foreground">Name</dt>
            <dd>{me.user.full_name ?? "–"}</dd>
            <dt className="text-muted-foreground">Email</dt>
            <dd className="break-all">{me.user.email}</dd>
            <dt className="text-muted-foreground">Email status</dt>
            <dd>
              <YesNo value={me.user.email_verified} yes="Verified" no="Not verified" />
            </dd>
          </dl>
        </CardContent>
      </Card>
      <TimeZoneCard />
      <Card className="max-w-xl">
        <CardHeader>
          <CardTitle>Password</CardTitle>
          <CardDescription>
            We email you a reset link. Changing your password signs you out on every device.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <Button asChild variant="outline">
            <Link href="/forgot-password">Reset password</Link>
          </Button>
        </CardContent>
      </Card>
      <Card className="max-w-xl">
        <CardHeader>
          <CardTitle>Organizations</CardTitle>
        </CardHeader>
        <CardContent>
          <ul className="space-y-1 text-sm">
            {me.organizations.map((o) => (
              <li key={o.slug} className="flex justify-between">
                <span>{o.name}</span>
                <span className="text-muted-foreground">{ROLE_LABELS[o.role]}</span>
              </li>
            ))}
          </ul>
        </CardContent>
      </Card>
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <ProfilePage />
    </RequireOrg>
  );
}
