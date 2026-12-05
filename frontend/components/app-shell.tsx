"use client";

import {
  Building2,
  ChevronsUpDown,
  CreditCard,
  FileText,
  Globe,
  Inbox,
  LayoutDashboard,
  LogOut,
  Mail,
  Server,
  Settings,
  ShieldAlert,
  User,
  Users,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { toast } from "sonner";

import { useAuth } from "@/components/auth-provider";
import { Field, FormMessage } from "@/components/form";
import { ErrorState, LoadingState } from "@/components/states";
import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { api, ApiError } from "@/lib/api";
import { ROLE_LABELS } from "@/lib/permissions";
import { cn } from "@/lib/utils";

const NAV = [
  { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
  { href: "/domains", label: "Domains", icon: Globe },
  { href: "/reports", label: "Reports", icon: FileText },
  { href: "/sources", label: "Sending sources", icon: Server },
  { href: "/ingestion", label: "Ingestion", icon: Inbox },
];

const SETTINGS_NAV = [
  { href: "/settings/profile", label: "Profile", icon: User },
  { href: "/settings/organization", label: "Organization", icon: Building2 },
  { href: "/settings/members", label: "Members", icon: Users },
  { href: "/settings/billing", label: "Billing", icon: CreditCard },
];

// Hidden here for owners only (cosmetic); the backend is what actually enforces it,
// so an admin hitting the URL directly still gets a 403 from every call it makes.
const OWNER_NAV = [{ href: "/settings/danger-zone", label: "Danger zone", icon: ShieldAlert }];

function NavLink({
  href,
  label,
  icon: Icon,
  active,
}: {
  href: string;
  label: string;
  icon: typeof Globe;
  active: boolean;
}) {
  return (
    <Link
      href={href}
      aria-current={active ? "page" : undefined}
      className={cn(
        "flex items-center gap-2 whitespace-nowrap rounded-md px-3 py-2 text-sm transition-colors",
        active
          ? "bg-muted font-medium text-foreground"
          : "text-muted-foreground hover:bg-muted hover:text-foreground",
      )}
    >
      <Icon className="size-4" aria-hidden />
      {label}
    </Link>
  );
}

function OrgSwitcher() {
  const { me, currentOrg, switchOrganization } = useAuth();
  const router = useRouter();
  if (!me) return null;

  async function choose(slug: string) {
    try {
      await switchOrganization(slug);
      router.push("/dashboard");
    } catch (error) {
      toast.error(error instanceof ApiError ? error.message : "Could not switch organization.");
    }
  }

  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="outline" className="w-full justify-between">
          <span className="truncate">{currentOrg?.name ?? "Select organization"}</span>
          <span className="sr-only">(switch organization)</span>
          <ChevronsUpDown className="opacity-60" />
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="start" className="w-64">
        <DropdownMenuLabel>Organizations</DropdownMenuLabel>
        {me.organizations.map((org) => (
          <DropdownMenuItem
            key={org.slug}
            onSelect={() => void choose(org.slug)}
            disabled={org.slug === me.current_organization || org.status !== "active"}
          >
            <span className="truncate">{org.name}</span>
            <span className="ml-auto text-xs text-muted-foreground">{ROLE_LABELS[org.role]}</span>
          </DropdownMenuItem>
        ))}
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function UserMenu() {
  const { me, logout } = useAuth();
  const router = useRouter();
  if (!me) return null;
  return (
    <DropdownMenu>
      <DropdownMenuTrigger asChild>
        <Button variant="ghost" size="sm">
          <User aria-hidden />
          <span className="sr-only">Account menu for </span>
          <span className="hidden max-w-48 truncate sm:inline">{me.user.email}</span>
        </Button>
      </DropdownMenuTrigger>
      <DropdownMenuContent align="end">
        <DropdownMenuItem asChild>
          <Link href="/settings/profile">
            <Settings /> Settings
          </Link>
        </DropdownMenuItem>
        {me.user.is_platform_admin && (
          <DropdownMenuItem asChild>
            <Link href="/platform/organizations">
              <ShieldAlert /> Platform admin
            </Link>
          </DropdownMenuItem>
        )}
        <DropdownMenuSeparator />
        <DropdownMenuItem
          onSelect={async () => {
            await logout();
            router.replace("/login");
          }}
        >
          <LogOut /> Sign out
        </DropdownMenuItem>
      </DropdownMenuContent>
    </DropdownMenu>
  );
}

function VerifyEmailNotice() {
  const { me, logout } = useAuth();
  const router = useRouter();
  const [sending, setSending] = useState(false);
  async function resend() {
    setSending(true);
    try {
      await api("/auth/resend-verification", { method: "POST" });
      toast.success("Verification email sent.");
    } catch (error) {
      toast.error(error instanceof ApiError ? error.message : "Could not send the email.");
    } finally {
      setSending(false);
    }
  }
  return (
    <div className="mx-auto mt-24 max-w-md space-y-4 rounded-xl border bg-card p-8 text-center">
      <Mail className="mx-auto size-8 text-muted-foreground" aria-hidden />
      <h1 className="text-xl font-semibold">Verify your email address</h1>
      <p className="text-sm text-muted-foreground">
        We sent a link to <strong className="text-foreground">{me?.user.email}</strong>. Open it to
        start using DMARC Analyzer.
      </p>
      <div className="flex justify-center gap-2">
        <Button onClick={resend} disabled={sending}>
          {sending ? "Sending…" : "Resend email"}
        </Button>
        <Button
          variant="outline"
          onClick={async () => {
            await logout();
            router.replace("/login");
          }}
        >
          Sign out
        </Button>
      </div>
    </div>
  );
}

function CreateOrganizationForm() {
  const { refresh } = useAuth();
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const name = new FormData(event.currentTarget).get("name");
    setBusy(true);
    setError(null);
    try {
      await api("/organizations", { method: "POST", body: { name } });
      await refresh(); // it is now current; the dashboard renders in its place
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not create the organization.");
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-3" noValidate>
      <FormMessage error={error} />
      <Field
        label="Organization name"
        name="name"
        autoComplete="organization"
        minLength={2}
        hint="Usually your company name. You can rename it later."
        required
      />
      <Button type="submit" className="w-full" disabled={busy}>
        {busy ? "Creating…" : "Create organization"}
      </Button>
    </form>
  );
}

function NoOrganization() {
  const { me } = useAuth();
  if (me && me.organizations.length > 0) {
    return (
      <div className="mx-auto mt-24 max-w-md space-y-3 rounded-xl border bg-card p-8">
        <h1 className="text-xl font-semibold">Choose an organization</h1>
        <p className="text-sm text-muted-foreground">Select which organization to work in.</p>
        <OrgSwitcher />
      </div>
    );
  }
  return (
    <div className="mx-auto mt-24 max-w-md space-y-4 rounded-xl border bg-card p-8">
      <div>
        <h1 className="text-xl font-semibold">Name your organization</h1>
        <p className="text-sm text-muted-foreground">
          Your domains, reports and team members live inside it. If a colleague invites you to
          theirs instead, accept that invitation and you can skip this.
        </p>
      </div>
      <CreateOrganizationForm />
      {me?.user.is_platform_admin && (
        <Button asChild variant="outline" className="w-full">
          <Link href="/platform/organizations">
            <ShieldAlert /> Go to platform admin
          </Link>
        </Button>
      )}
    </div>
  );
}

/** Renders a page only for a signed-in, verified user with a current organization. */
export function RequireOrg({ children }: { children: React.ReactNode }) {
  const { status, me, currentOrg, refresh } = useAuth();
  const pathname = usePathname();
  const search = useSearchParams().toString();
  const router = useRouter();

  useEffect(() => {
    if (status !== "anonymous") return;
    const here = search ? `${pathname}?${search}` : pathname; // keep filters across sign-in
    router.replace(`/login?next=${encodeURIComponent(here)}`);
  }, [status, pathname, search, router]);

  if (status === "loading" || status === "anonymous") {
    return (
      <div className="mx-auto max-w-5xl p-8">
        <LoadingState rows={4} label="Loading your account" />
      </div>
    );
  }
  if (status === "error" || !me) {
    return (
      <div className="mx-auto max-w-xl p-8">
        <ErrorState error={new Error("Could not load your account.")} onRetry={() => void refresh()} />
      </div>
    );
  }
  if (!me.user.email_verified) return <VerifyEmailNotice />;
  if (!currentOrg) return <NoOrganization />;
  return children;
}

// Always renders {children} so Next.js can validate every page for instant navigation;
// each page's RequireOrg decides what is shown before sign-in.
export function AppShell({ children }: { children: React.ReactNode }) {
  const { me, currentOrg } = useAuth();
  const pathname = usePathname();
  if (!me?.user.email_verified || !currentOrg) return children;

  const isActive = (href: string) => pathname === href || pathname.startsWith(`${href}/`);

  return (
    <div className="flex min-h-screen flex-col md:flex-row">
      <aside className="border-b bg-sidebar md:sticky md:top-0 md:h-screen md:w-60 md:shrink-0 md:border-r md:border-b-0">
        <div className="flex items-center gap-2 px-4 py-4">
          <Mail className="size-5" aria-hidden />
          <span className="font-semibold">DMARC Analyzer</span>
        </div>
        <div className="px-3 pb-3">
          <OrgSwitcher />
        </div>
        <nav aria-label="Main" className="flex gap-1 overflow-x-auto px-3 pb-3 md:flex-col md:overflow-visible">
          {NAV.map((item) => (
            <NavLink key={item.href} {...item} active={isActive(item.href)} />
          ))}
          <p className="hidden px-3 pt-4 pb-1 text-xs font-medium text-muted-foreground md:block">
            Settings
          </p>
          {SETTINGS_NAV.map((item) => (
            <NavLink key={item.href} {...item} active={isActive(item.href)} />
          ))}
          {currentOrg.role === "owner" &&
            OWNER_NAV.map((item) => (
              <NavLink key={item.href} {...item} active={isActive(item.href)} />
            ))}
        </nav>
      </aside>
      <div className="flex min-w-0 flex-1 flex-col">
        <header className="flex items-center justify-end gap-2 border-b px-4 py-2 md:px-8">
          <span className="text-xs text-muted-foreground">{ROLE_LABELS[currentOrg.role]}</span>
          <UserMenu />
        </header>
        <main className="mx-auto w-full max-w-6xl flex-1 space-y-6 p-4 md:p-8">{children}</main>
      </div>
    </div>
  );
}
