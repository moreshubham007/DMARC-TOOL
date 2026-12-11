import { Mail } from "lucide-react";
import Link from "next/link";
import { Suspense } from "react";

import { LoadingState } from "@/components/states";
import { ThemeToggle } from "@/components/theme-toggle";

export default function AuthLayout({ children }: { children: React.ReactNode }) {
  return (
    <div className="relative flex min-h-screen flex-col items-center justify-center bg-[radial-gradient(ellipse_at_top,var(--accent),var(--background)_60%)] px-4 py-12">
      <div className="absolute top-4 right-4">
        <ThemeToggle />
      </div>
      <div className="mb-6 flex items-center gap-2.5">
        <span className="dark header-gloss flex size-9 items-center justify-center rounded-lg">
          <Mail className="size-5" aria-hidden />
        </span>
        <span className="text-lg font-semibold tracking-tight">DMARC Analyzer</span>
      </div>
      <div className="animate-in fade-in slide-in-from-bottom-2 w-full max-w-sm rounded-xl border bg-card p-6 shadow-lg shadow-primary/5 duration-300">
        <Suspense fallback={<LoadingState rows={3} />}>{children}</Suspense>
      </div>
      <Link href="/privacy" className="mt-6 text-xs text-muted-foreground underline-offset-4 hover:underline">
        Privacy and cookies
      </Link>
    </div>
  );
}
