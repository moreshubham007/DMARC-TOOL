import { Suspense } from "react";

import { getApiHealth } from "@/lib/api";

async function ApiStatus() {
  // Uncached fetch: runs at request time inside the Suspense boundary.
  const health = await getApiHealth();
  const ok = health.status === "ok";
  return (
    <StatusLine color={ok ? "bg-emerald-500" : "bg-red-500"}>
      API: {ok ? "reachable" : "unreachable"}
    </StatusLine>
  );
}

function StatusLine({ color, children }: { color: string; children: React.ReactNode }) {
  return (
    <p className="mt-6 flex items-center gap-2 text-sm text-zinc-700 dark:text-zinc-300">
      <span aria-hidden className={`h-2.5 w-2.5 rounded-full ${color}`} />
      {children}
    </p>
  );
}

export default function Home() {
  return (
    <main className="flex flex-1 items-center justify-center bg-zinc-50 p-8 dark:bg-zinc-950">
      <div className="w-full max-w-md rounded-xl border border-zinc-200 bg-white p-8 dark:border-zinc-800 dark:bg-zinc-900">
        <h1 className="text-2xl font-semibold text-zinc-900 dark:text-zinc-50">
          DMARC Analyzer
        </h1>
        <p className="mt-2 text-sm text-zinc-600 dark:text-zinc-400">
          Development build. Dashboard coming in Phase 7.
        </p>
        <Suspense fallback={<StatusLine color="bg-zinc-400">API: checking…</StatusLine>}>
          <ApiStatus />
        </Suspense>
      </div>
    </main>
  );
}
