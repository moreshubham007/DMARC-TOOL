"use client";

import {
  Building2,
  ChevronsUpDown,
  CreditCard,
  FileText,
  Globe,
  Inbox,
  LayoutDashboard,
  Lock,
  LogOut,
  Mail,
  Mails,
  Megaphone,
  MessageCircleQuestionMark,
  PanelLeftClose,
  PanelLeftOpen,
  Server,
  Settings,
  ShieldAlert,
  Sparkles,
  User,
  Users,
} from "lucide-react";
import Link from "next/link";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useLayoutEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { useAuth } from "@/components/auth-provider";
import { BrandMark } from "@/components/common";
import { ANNOUNCEMENT_KINDS } from "@/components/status";
import { SupportChat } from "@/components/support-chat";
import { ThemeToggle } from "@/components/theme-toggle";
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
import { Tooltip, TooltipContent, TooltipProvider, TooltipTrigger } from "@/components/ui/tooltip";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { can, ROLE_LABELS } from "@/lib/permissions";
import type { Announcement, AnnouncementKind } from "@/lib/types";
import { cn } from "@/lib/utils";

const MONITOR_NAV = [
  { href: "/dashboard", label: "Dashboard", icon: LayoutDashboard },
  { href: "/reports", label: "Reports", icon: FileText },
  { href: "/sources", label: "Sending sources", icon: Server },
  { href: "/tls-reports", label: "TLS reports", icon: Lock },
];

const MANAGE_NAV = [
  { href: "/domains", label: "Domains", icon: Globe },
  { href: "/ingestion", label: "Ingestion", icon: Inbox },
  { href: "/inbox/accounts", label: "Mailboxes", icon: Mail },
];

const SETTINGS_NAV = [
  { href: "/settings/profile", label: "Profile", icon: User },
  { href: "/settings/organization", label: "Organization", icon: Building2 },
  { href: "/settings/members", label: "Members", icon: Users },
  { href: "/settings/billing", label: "Billing", icon: CreditCard },
];

// AI reply summaries send mail content to an AI provider, so owners and admins decide.
const ADMIN_NAV = [{ href: "/settings/ai", label: "AI", icon: Sparkles }];

// Hidden here for owners only (cosmetic); the backend is what actually enforces it,
// so an admin hitting the URL directly still gets a 403 from every call it makes.
const OWNER_NAV = [{ href: "/settings/danger-zone", label: "Danger zone", icon: ShieldAlert }];

function NavLink({
  href,
  label,
  icon: Icon,
  active,
  collapsed,
  count = 0,
}: {
  href: string;
  label: string;
  icon: typeof Globe;
  active: boolean;
  /** Icon-only rail: the label is kept for screen readers and shown as a tooltip. */
  collapsed: boolean;
  /** Shown as a pill after the label (a dot on the icon when collapsed) when above zero. */
  count?: number;
}) {
  // Always wrapped, so collapsing doesn't remount the link and the label can fade instead of
  // snapping away; the tooltip itself renders only when collapsed. Radix must close it on pointer
  // leave and blur even then (by default an unrendered tooltip never closes on leave), or every
  // link used while expanded shows its tooltip on collapse.
  return (
    <Tooltip disableHoverableContent>
      <TooltipTrigger asChild>
        <Link
          href={href}
          aria-current={active ? "page" : undefined}
          className={cn(
            // Same padding expanded and collapsed, so the icon never moves; the highlight
            // behind the active link is the sliding indicator in AppShell.
            "relative flex items-center gap-2.5 overflow-hidden whitespace-nowrap rounded-md px-3 py-1.5 text-sm transition-colors duration-150",
            active ? "font-medium text-accent-foreground" : "text-muted-foreground hover:bg-muted hover:text-foreground",
          )}
        >
          <span className="relative">
            <Icon className={cn("size-4 transition-colors", active && "text-primary")} aria-hidden />
            {collapsed && count > 0 && (
              <span className="absolute -top-1 -right-1 size-2 rounded-full bg-primary ring-2 ring-sidebar" aria-hidden />
            )}
          </span>
          <span className={cn("transition-opacity duration-200", collapsed && "max-md:sr-only md:opacity-0")}>{label}</span>
          {count > 0 && (
            <span
              className={cn(
                "ml-auto rounded-full bg-primary px-1.5 text-xs font-medium tabular-nums text-primary-foreground transition-opacity duration-200",
                collapsed && "max-md:sr-only md:opacity-0",
              )}
            >
              {count}
              <span className="sr-only"> new</span>
            </span>
          )}
        </Link>
      </TooltipTrigger>
      {collapsed && (
        <TooltipContent side="right">
          {label}
          {count > 0 && ` (${count} new)`}
        </TooltipContent>
      )}
    </Tooltip>
  );
}

function NavSection({ title, collapsed, children }: { title: string; collapsed: boolean; children: React.ReactNode }) {
  return (
    <div className="flex gap-1 md:flex-col md:gap-0.5">
      {/* Fades rather than disappearing when collapsed, so the links below don't jump. */}
      <p
        className={cn(
          "hidden px-3 pt-4 pb-1 text-[11px] font-semibold tracking-wider whitespace-nowrap text-muted-foreground uppercase transition-opacity duration-200 md:block",
          collapsed && "md:opacity-0",
        )}
      >
        {title}
      </p>
      {children}
    </div>
  );
}

// Solid colours by type; text colour chosen for contrast on each.
const BANNER_TONE: Record<AnnouncementKind, string> = {
  info: "bg-blue-600 text-white",
  feature: "bg-green-700 text-white",
  maintenance: "bg-amber-400 text-black",
  incident: "bg-red-600 text-white",
};

/**
 * Full-width bar above the whole app with the newest update not yet acknowledged.
 * Stays on every page until the user acknowledges each one.
 */
function UpdatesBanner({ count }: { count: number }) {
  const { refresh } = useAuth();
  const updates = useApi<Announcement[]>("/announcements");
  const [busy, setBusy] = useState(false);
  const update = updates.data?.find((u) => !u.acknowledged_at);
  if (!update) return null;

  async function acknowledge(id: string) {
    setBusy(true);
    try {
      await api(`/announcements/${id}/acknowledge`, { method: "POST" });
      updates.reload();
      await refresh(); // the nav count; the banner hides at zero
    } catch (error) {
      toast.error(error instanceof ApiError ? error.message : "Could not acknowledge the update.");
    } finally {
      setBusy(false);
    }
  }

  const [, Icon, label] = ANNOUNCEMENT_KINDS[update.kind];
  return (
    <div
      role="region"
      aria-label="Announcement"
      className={cn(
        "animate-in fade-in slide-in-from-top-2 duration-300 flex flex-wrap items-center gap-x-4 gap-y-2 px-4 py-2.5 text-sm md:px-8",
        BANNER_TONE[update.kind],
      )}
    >
      <Icon className="size-5 shrink-0" aria-hidden />
      <p className="min-w-0 flex-1">
        <span className="font-semibold">{label}: {update.title}</span>
        <span className="hidden opacity-90 sm:inline"> — {update.body.split("\n")[0]}</span>
      </p>
      <div className="flex items-center gap-2">
        {count > 1 && (
          <Link href="/updates" className="underline underline-offset-2">
            {count - 1} more
          </Link>
        )}
        <Button
          size="sm"
          variant="secondary"
          onClick={() => void acknowledge(update.id)}
          disabled={busy}
          aria-label={`Acknowledge ${update.title}`}
        >
          {busy ? "Acknowledging…" : "Acknowledge"}
        </Button>
      </div>
    </div>
  );
}

function OrgSwitcher({ collapsed = false }: { collapsed?: boolean }) {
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
        <Button
          variant="outline"
          // One layout for both widths: the avatar stays put and the rest fades and is clipped.
          className="h-auto w-full justify-between gap-2 overflow-hidden px-1.5 py-1.5"
          title={collapsed ? currentOrg?.name : undefined}
        >
          <span className="flex size-7 shrink-0 items-center justify-center rounded-md bg-muted text-xs font-semibold text-foreground uppercase ring-1 ring-border">
            {currentOrg?.name.charAt(0) ?? "?"}
          </span>
          <span
            className={cn(
              "min-w-0 flex-1 text-left transition-opacity duration-200",
              collapsed && "max-md:sr-only md:opacity-0",
            )}
          >
            <span className="block truncate text-sm">{currentOrg?.name ?? "Select organization"}</span>
            {currentOrg && (
              <span className="block text-xs font-normal text-muted-foreground">{ROLE_LABELS[currentOrg.role]}</span>
            )}
          </span>
          <span className="sr-only">(switch organization)</span>
          <ChevronsUpDown
            className={cn("opacity-60 transition-opacity duration-200", collapsed && "max-md:hidden md:opacity-0")}
          />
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
        <DropdownMenuItem asChild>
          <Link href="/privacy">
            <Lock /> Privacy and cookies
          </Link>
        </DropdownMenuItem>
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
        start using Inbox Fairy.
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
const SIDEBAR_KEY = "sidebar-hidden"; // "1" = collapsed to icons (key kept from the hide/show version)

function toggleSidebarStorage(): boolean {
  const next = localStorage.getItem(SIDEBAR_KEY) !== "1";
  localStorage.setItem(SIDEBAR_KEY, next ? "1" : "0");
  return next;
}

export function AppShell({ children }: { children: React.ReactNode }) {
  const { me, currentOrg } = useAuth();
  const pathname = usePathname();
  // The shell only renders after /auth/me loads in the browser, so localStorage is there.
  const [collapsed, setCollapsed] = useState(
    () => typeof window !== "undefined" && localStorage.getItem(SIDEBAR_KEY) === "1",
  );
  const toggleSidebar = useCallback(() => setCollapsed(toggleSidebarStorage()), []);
  useEffect(() => {
    function onKey(e: KeyboardEvent) {
      if (e.key.toLowerCase() !== "b" || !(e.ctrlKey || e.metaKey) || e.altKey || e.shiftKey) return;
      const target = e.target as HTMLElement | null;
      if (target?.closest("input, textarea, [contenteditable=true]")) return; // leave bold etc. alone
      e.preventDefault();
      toggleSidebar();
    }
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [toggleSidebar]);

  // One highlight that glides to the current page's link. Styled directly (no state) so it
  // can follow the nav as it resizes during collapse without re-rendering.
  const navRef = useRef<HTMLElement>(null);
  const pillRef = useRef<HTMLSpanElement>(null);
  useLayoutEffect(() => {
    const nav = navRef.current;
    const pill = pillRef.current;
    if (!nav || !pill) return;
    const place = () => {
      const link = nav.querySelector<HTMLElement>('a[aria-current="page"]');
      pill.style.opacity = link ? "1" : "0";
      if (!link) return;
      pill.style.top = `${link.offsetTop}px`;
      pill.style.left = `${link.offsetLeft}px`;
      pill.style.width = `${link.offsetWidth}px`;
      pill.style.height = `${link.offsetHeight}px`;
    };
    place();
    // On phones the nav is a scrolling row: bring the current page's link into view.
    nav.querySelector('a[aria-current="page"]')?.scrollIntoView?.({ block: "nearest", inline: "nearest" });
    const observer = new ResizeObserver(place);
    observer.observe(nav);
    return () => observer.disconnect();
  }, [pathname, currentOrg]);

  if (!me?.user.email_verified || !currentOrg) return children;

  const isActive = (href: string) => pathname === href || pathname.startsWith(`${href}/`);

  return (
    <>
      {me.unacknowledged_updates > 0 && !isActive("/updates") && (
        <UpdatesBanner count={me.unacknowledged_updates} />
      )}
      <header className="sticky top-0 z-30 flex h-12 items-center gap-2 border-b bg-sidebar px-2 md:px-4">
        <Button
          variant="ghost"
          size="icon-sm"
          onClick={toggleSidebar}
          aria-label={collapsed ? "Expand navigation" : "Collapse navigation"}
          aria-expanded={!collapsed}
          aria-controls="app-sidebar"
          aria-keyshortcuts="Control+B Meta+B"
          title={`${collapsed ? "Expand" : "Collapse"} navigation (Ctrl+B)`}
        >
          {collapsed ? <PanelLeftOpen /> : <PanelLeftClose />}
        </Button>
        <span className="flex items-center gap-2 font-semibold tracking-tight text-foreground">
          <BrandMark className="size-6" />
          Inbox Fairy
        </span>
        <span className="ml-auto text-xs text-muted-foreground">{ROLE_LABELS[currentOrg.role]}</span>
        <ThemeToggle />
        <UserMenu />
      </header>
      <div className="flex min-h-[calc(100dvh-3rem)] flex-col md:flex-row">
        <TooltipProvider delayDuration={150}>
        <aside
          id="app-sidebar"
          className={cn(
            "border-b bg-sidebar transition-[width] duration-200 ease-out md:sticky md:top-12 md:flex md:h-[calc(100dvh-3rem)] md:shrink-0 md:flex-col md:overflow-x-hidden md:overflow-y-auto md:border-r md:border-b-0",
            // No scrollbar: in the 64 px rail it squeezed the icons. Wheel, touch and Tab still scroll.
            "[scrollbar-width:none]",
            collapsed ? "md:w-16" : "md:w-60",
          )}
        >
          <div className="px-3 py-3">
            <OrgSwitcher collapsed={collapsed} />
          </div>
          <nav
            ref={navRef}
            aria-label="Main"
            className="relative flex gap-1 overflow-x-auto px-3 pb-3 md:flex-1 md:flex-col md:overflow-visible"
          >
            {/* Slides along the row on mobile and the column on desktop; on desktop its width
                tracks the collapsing nav frame by frame, so only top/height animate there. */}
            <span
              ref={pillRef}
              aria-hidden
              className="pointer-events-none absolute rounded-md bg-accent opacity-0 transition-[left,width,opacity] duration-300 ease-out md:transition-[top,height,opacity] md:before:absolute md:before:inset-y-1.5 md:before:left-0 md:before:w-0.5 md:before:rounded-full md:before:bg-primary"
            />
            <NavSection title="Mail" collapsed={collapsed}>
              <NavLink
                href="/inbox"
                label="Master inbox"
                icon={Mails}
                active={pathname === "/inbox"}
                collapsed={collapsed}
                count={me.inbox_unread}
              />
            </NavSection>
            <NavSection title="Monitor" collapsed={collapsed}>
              {MONITOR_NAV.map((item) => (
                <NavLink key={item.href} {...item} active={isActive(item.href)} collapsed={collapsed} />
              ))}
              {can.useAi(currentOrg.role) && (
                <NavLink
                  href="/ask"
                  label="Ask AI"
                  icon={MessageCircleQuestionMark}
                  active={isActive("/ask")}
                  collapsed={collapsed}
                />
              )}
            </NavSection>
            <NavSection title="Manage" collapsed={collapsed}>
              {MANAGE_NAV.map((item) => (
                <NavLink key={item.href} {...item} active={isActive(item.href)} collapsed={collapsed} />
              ))}
              <NavLink
                href="/updates"
                label="Updates"
                icon={Megaphone}
                active={isActive("/updates")}
                collapsed={collapsed}
                count={me.unacknowledged_updates}
              />
            </NavSection>
            <NavSection title="Settings" collapsed={collapsed}>
              {SETTINGS_NAV.map((item) => (
                <NavLink key={item.href} {...item} active={isActive(item.href)} collapsed={collapsed} />
              ))}
              {can.manageAi(currentOrg.role) &&
                ADMIN_NAV.map((item) => (
                  <NavLink key={item.href} {...item} active={isActive(item.href)} collapsed={collapsed} />
                ))}
              {currentOrg.role === "owner" &&
                OWNER_NAV.map((item) => (
                  <NavLink key={item.href} {...item} active={isActive(item.href)} collapsed={collapsed} />
                ))}
            </NavSection>
          </nav>
        </aside>
        </TooltipProvider>
        <main key={pathname} className="page-enter mx-auto w-full max-w-400 min-w-0 flex-1 space-y-6 p-4 md:p-8">
          {children}
        </main>
      </div>
      <SupportChat />
    </>
  );
}
