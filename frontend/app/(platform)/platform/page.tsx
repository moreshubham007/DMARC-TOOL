"use client";

import { useRouter } from "next/navigation";
import { useEffect } from "react";

import { RequirePlatformAdmin } from "@/components/require-platform-admin";

function PlatformIndexPage() {
  const router = useRouter();
  useEffect(() => {
    router.replace("/platform/organizations");
  }, [router]);
  return null;
}

export default function Page() {
  return (
    <RequirePlatformAdmin>
      <PlatformIndexPage />
    </RequirePlatformAdmin>
  );
}
