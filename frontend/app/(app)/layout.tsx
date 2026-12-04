import { Suspense } from "react";

import { AppShell } from "@/components/app-shell";
import { LoadingState } from "@/components/states";

// Everything under (app) needs a signed-in, verified user with a current organization.
// Data is fetched in the browser; the server only renders the loading shell.
export default function AppLayout({ children }: { children: React.ReactNode }) {
  return (
    <Suspense
      fallback={
        <div className="mx-auto max-w-5xl p-8">
          <LoadingState rows={4} />
        </div>
      }
    >
      <AppShell>{children}</AppShell>
    </Suspense>
  );
}
