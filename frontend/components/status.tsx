// Status is never conveyed by color alone: every badge has an icon and a text label.
import {
  AlertTriangle,
  CheckCircle2,
  CircleSlash,
  Clock,
  HelpCircle,
  Info,
  MessageCircleReply,
  Sparkles,
  Wrench,
  XCircle,
  type LucideIcon,
} from "lucide-react";

import { Badge } from "@/components/ui/badge";
import type {
  AnnouncementKind,
  DnsCheckStatus,
  DomainStatus,
  MailboxStatus,
  SenderVerdict,
  SupportTicket,
} from "@/lib/types";

type Tone = "good" | "warning" | "critical" | "neutral";

const TONE_CLASS: Record<Tone, string> = {
  good: "text-status-good",
  warning: "text-status-warning",
  critical: "text-status-critical",
  neutral: "text-muted-foreground",
};

export function StatusBadge({
  tone,
  icon: Icon,
  children,
}: {
  tone: Tone;
  icon: LucideIcon;
  children: React.ReactNode;
}) {
  return (
    <Badge variant="outline" className="gap-1 font-normal">
      <Icon className={`size-3.5 ${TONE_CLASS[tone]}`} aria-hidden />
      {children}
    </Badge>
  );
}

const DOMAIN_STATUS: Record<DomainStatus, [Tone, LucideIcon, string]> = {
  active: ["good", CheckCircle2, "Verified"],
  pending: ["warning", Clock, "Setup pending"],
  disabled: ["neutral", CircleSlash, "Disabled"],
};

export function DomainStatusBadge({ status }: { status: DomainStatus }) {
  const [tone, icon, label] = DOMAIN_STATUS[status];
  return (
    <StatusBadge tone={tone} icon={icon}>
      {label}
    </StatusBadge>
  );
}

const MAILBOX_STATUS: Record<MailboxStatus, [Tone, LucideIcon, string]> = {
  syncing: ["neutral", Clock, "Copying mail"],
  active: ["good", CheckCircle2, "Connected"],
  auth_failed: ["critical", XCircle, "Sign-in failed"],
  error: ["warning", AlertTriangle, "Sync error"],
  paused: ["neutral", CircleSlash, "Paused"],
};

export function MailboxStatusBadge({ status }: { status: MailboxStatus }) {
  const [tone, icon, label] = MAILBOX_STATUS[status];
  return (
    <StatusBadge tone={tone} icon={icon}>
      {label}
    </StatusBadge>
  );
}

const DNS_STATUS: Record<DnsCheckStatus, [Tone, LucideIcon, string]> = {
  valid: ["good", CheckCircle2, "Found"],
  missing: ["warning", HelpCircle, "Not found"],
  malformed: ["critical", XCircle, "Invalid"],
  multiple: ["critical", AlertTriangle, "Multiple records"],
  timeout: ["warning", Clock, "Timed out"],
  error: ["warning", AlertTriangle, "DNS error"],
};

export function DnsStatusBadge({ status }: { status: DnsCheckStatus | null }) {
  if (status === null) {
    return (
      <StatusBadge tone="neutral" icon={Clock}>
        Not checked
      </StatusBadge>
    );
  }
  const [tone, icon, label] = DNS_STATUS[status];
  return (
    <StatusBadge tone={tone} icon={icon}>
      {label}
    </StatusBadge>
  );
}

export function PassFailBadge({ pass, label }: { pass: boolean | null; label?: string }) {
  if (pass === null) {
    return (
      <StatusBadge tone="neutral" icon={HelpCircle}>
        {label ? `${label} –` : "–"}
      </StatusBadge>
    );
  }
  return (
    <StatusBadge tone={pass ? "good" : "critical"} icon={pass ? CheckCircle2 : XCircle}>
      {label ? `${label} ` : ""}
      {pass ? "pass" : "fail"}
    </StatusBadge>
  );
}

export function YesNo({ value, yes, no }: { value: boolean; yes: string; no: string }) {
  return (
    <StatusBadge tone={value ? "good" : "neutral"} icon={value ? CheckCircle2 : Clock}>
      {value ? yes : no}
    </StatusBadge>
  );
}

export const ANNOUNCEMENT_KINDS: Record<AnnouncementKind, [Tone, LucideIcon, string]> = {
  info: ["neutral", Info, "Info"],
  feature: ["good", Sparkles, "New feature"],
  maintenance: ["warning", Wrench, "Maintenance"],
  incident: ["critical", AlertTriangle, "Incident"],
};

export function AnnouncementKindBadge({ kind }: { kind: AnnouncementKind }) {
  const [tone, icon, label] = ANNOUNCEMENT_KINDS[kind];
  return (
    <StatusBadge tone={tone} icon={icon}>
      {label}
    </StatusBadge>
  );
}

/** Where a support conversation stands, with "Overdue" once the reply time has passed. */
export function SupportStatusBadge({ ticket }: { ticket: Pick<SupportTicket, "status" | "overdue"> }) {
  if (ticket.overdue) {
    return (
      <StatusBadge tone="critical" icon={AlertTriangle}>
        Overdue
      </StatusBadge>
    );
  }
  if (ticket.status === "waiting") {
    return (
      <StatusBadge tone="warning" icon={Clock}>
        Waiting for support
      </StatusBadge>
    );
  }
  if (ticket.status === "answered") {
    return (
      <StatusBadge tone="good" icon={MessageCircleReply}>
        Support replied
      </StatusBadge>
    );
  }
  return (
    <StatusBadge tone="neutral" icon={CircleSlash}>
      Closed
    </StatusBadge>
  );
}

// The AI's verdict on a sending IP: a guess from the reports, worded as one.
const SENDER_VERDICTS: Record<SenderVerdict, [Tone, LucideIcon, string]> = {
  yours: ["good", CheckCircle2, "Probably yours"],
  forwarder: ["neutral", Info, "Probably a forwarder"],
  spoofing: ["critical", AlertTriangle, "Probably spoofing"],
  unclear: ["neutral", HelpCircle, "Unclear"],
};

export function SenderVerdictBadge({ verdict }: { verdict: SenderVerdict }) {
  const [tone, icon, label] = SENDER_VERDICTS[verdict];
  return (
    <StatusBadge tone={tone} icon={icon}>
      {label}
    </StatusBadge>
  );
}
