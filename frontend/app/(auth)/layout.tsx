import { Mail } from "lucide-react";
import { Suspense } from "react";

import { LoadingState } from "@/components/states";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="flex min-h-screen flex-col items-center justify-center bg-muted/40 px-4 py-12">
      <div className="mb-6 flex items-center gap-2">
        <Mail className="size-5" aria-hidden />
        <span className="font-semibold">DMARC Analyzer</span>
      </div>
      <div className="w-full max-w-sm rounded-xl border bg-card p-6 shadow-sm">
        <Suspense fallback={<LoadingState rows={3} />}>{children}</Suspense>
      </div>
    </div>
  );
}
