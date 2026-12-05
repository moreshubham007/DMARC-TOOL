"use client";

import Link from "next/link";

import { RequireOrg } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { PageHeader } from "@/components/states";
import { YesNo } from "@/components/status";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { ROLE_LABELS } from "@/lib/permissions";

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
