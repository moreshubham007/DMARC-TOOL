// Mirrors backend/app/schemas/*.py. Keep in sync when the API changes.

export type Role = "owner" | "admin" | "analyst" | "viewer";
export type DmarcPolicy = "none" | "quarantine" | "reject";
export type DomainStatus = "pending" | "active" | "disabled";
export type DnsCheckStatus = "valid" | "missing" | "malformed" | "multiple" | "timeout" | "error";

export interface Page<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

// --- auth / organizations
export interface OrganizationSummary {
  slug: string;
  name: string;
  role: Role;
  status: "active" | "suspended";
}

export interface Me {
  user: {
    email: string;
    full_name: string | null;
    email_verified: boolean;
    is_platform_admin: boolean;
    time_zone: string | null; // the one the user keeps; null: the device's
  };
  organizations: OrganizationSummary[];
  current_organization: string | null;
  csrf_token: string;
  /** Updates from the platform admin this user has not acknowledged yet. */
  unacknowledged_updates: number;
  inbox_unread: number; // unread mail in the Inboxes this member may read
}

// --- platform admin (cross-tenant; is_platform_admin only)
export interface PlatformOrganization {
  id: string;
  slug: string;
  name: string;
  status: "active" | "suspended";
  created_at: string;
  member_count: number;
  domain_count: number;
  owner_email: string | null;
}

export interface PlatformOrgMember {
  id: string;
  email: string;
  full_name: string | null;
  role: Role;
}

export interface PlatformOrganizationDetail {
  id: string;
  slug: string;
  name: string;
  status: "active" | "suspended";
  created_at: string;
  domain_count: number;
  members: PlatformOrgMember[];
  domain_names: string[];
}

export interface PlatformUser {
  id: string;
  email: string;
  full_name: string | null;
  is_active: boolean;
  is_platform_admin: boolean;
  email_verified: boolean;
  created_at: string;
  organization_count: number;
}

export interface PlatformUserOrg {
  slug: string;
  name: string;
  role: Role;
}

export interface PlatformUserDetail {
  id: string;
  email: string;
  full_name: string | null;
  is_active: boolean;
  is_platform_admin: boolean;
  email_verified: boolean;
  created_at: string;
  organizations: PlatformUserOrg[];
}

export interface Member {
  id: string;
  email: string;
  full_name: string | null;
  role: Role;
  joined_at: string;
  is_you: boolean;
}

export interface Invitation {
  id: string;
  email: string;
  role: Role;
  invited_at: string;
  expires_at: string;
}

export interface AuditLogEntry {
  id: string;
  action: string;
  actor_email: string | null;
  target_type: string | null;
  target_id: string | null;
  details: Record<string, unknown> | null;
  created_at: string;
}

export interface Message {
  detail: string;
}

// --- domains
export interface Domain {
  id: string;
  domain_name: string;
  status: DomainStatus;
  dmarc_policy: DmarcPolicy | null;
  subdomain_policy: DmarcPolicy | null;
  pct: number | null;
  dns_checked_at: string | null;
  created_at: string;
}

export interface DnsRecordInstruction {
  record_type: string;
  name: string;
  value: string | null;
  publisher: "customer" | "platform";
  note: string;
}

/** Platform admin: the shared rua= address, and earlier ones still accepted (newest first). */
export interface ReportingAddressSettings {
  current: string;
  previous: string[];
}

export interface ReportingSetup {
  domain_name: string;
  reporting_address: string;
  dmarc_status: DnsCheckStatus | null;
  authorization_status: DnsCheckStatus | null;
  dmarc_record: DnsRecordInstruction;
  authorization_record: DnsRecordInstruction;
  tls_rpt_record: DnsRecordInstruction; // optional: asks senders for SMTP TLS reports
  dns_record_detected: boolean;
  verified: boolean;
  reports_received: boolean;
  last_checked_at: string | null;
}

export interface Finding {
  level: "error" | "warning";
  message: string;
}

export interface DnsCheck {
  check_type: "dmarc" | "report_authorization" | "spf" | "dkim";
  queried_name: string;
  status: DnsCheckStatus;
  value: string | null;
  detail: string | null;
  findings: Finding[]; // SPF and DKIM only
  checked_at: string;
}

/** The latest SPF check and the DKIM keys checked with it. */
export interface EmailHealth {
  spf: DnsCheck | null;
  dkim: DnsCheck[];
}

export interface SenderStat {
  name: string; // sender name, or the IP when it has none
  messages: number;
  passed: number;
}

/** Where a domain is on the way to p=reject, and whether it can take the next step. */
export interface PolicyGuide {
  step: "setup" | "monitor" | "quarantine" | "reject" | "protected";
  policy: DmarcPolicy | null;
  subdomain_policy: DmarcPolicy | null;
  pct: number | null;
  policy_since: string | null;
  window_days: number;
  min_days: number;
  pass_target: number;
  days_with_data: number;
  messages: number;
  own_messages: number;
  own_passed: number;
  other_failing: number;
  to_fix: SenderStat[];
  ready: boolean;
  next_step: string | null;
  next_record: string | null;
  message: string;
}

// --- analytics
export interface Period {
  start: string;
  end: string;
}

export interface MessageSummary {
  messages: number;
  dmarc_pass: number;
  dmarc_fail: number;
  dmarc_pass_rate: number | null;
  dkim_aligned_pass: number;
  spf_aligned_pass: number;
  both_aligned_pass: number;
  dkim_raw_pass: number;
  spf_raw_pass: number;
  disposition_none: number;
  disposition_quarantine: number;
  disposition_reject: number;
}

export interface DomainReportingStatus {
  id: string;
  domain_name: string;
  status: DomainStatus;
  dmarc_policy: DmarcPolicy | null;
  dns_checked_at: string | null;
  reports_received: boolean;
  last_report_at: string | null;
  messages: number;
  dmarc_pass: number;
}

/** SMTP TLS reports (TLS-RPT). Counts are SMTP sessions (connection attempts). */
export interface TlsFailure {
  result_type: string; // e.g. certificate-expired, starttls-not-supported
  receiving_mx_hostname: string | null;
  sessions: number;
}

export interface TlsSummary {
  period: Period;
  reports: number;
  successful_sessions: number;
  failed_sessions: number;
  failures: TlsFailure[]; // largest first, at most 20
}

export interface TlsReportListItem {
  id: string;
  domain_id: string;
  domain_name: string;
  reporter_org: string;
  external_report_id: string;
  date_begin: string;
  date_end: string;
  policy_types: string[]; // sts, tlsa, no-policy-found
  successful_sessions: number;
  failed_sessions: number;
}

export interface ReportListItem {
  id: string;
  domain_id: string;
  domain_name: string;
  reporter_org: string;
  external_report_id: string;
  date_begin: string;
  date_end: string;
  policy_p: DmarcPolicy;
  records: number;
  messages: number;
  dmarc_pass: number;
  dmarc_fail: number;
}

/** Who sends from an IP, from forward-confirmed reverse DNS; all null until named. */
export interface Sender {
  name: string | null;
  category: string | null;
  hostname: string | null;
}

export interface SourceSummary {
  source_ip: string;
  sender: Sender;
  messages: number;
  dmarc_pass: number;
  dmarc_fail: number;
  dmarc_pass_rate: number | null;
  dkim_aligned_pass: number;
  spf_aligned_pass: number;
  reports: number;
  first_seen: string;
  last_seen: string;
}

export interface Overview {
  period: Period;
  domain_id: string | null;
  summary: MessageSummary;
  reports: number;
  domains: DomainReportingStatus[];
  recent_reports: ReportListItem[];
  top_sources: SourceSummary[];
}

export interface TrendPoint {
  date: string;
  messages: number;
  dmarc_pass: number;
  dmarc_fail: number;
  dkim_aligned_pass: number;
  spf_aligned_pass: number;
}

export interface Trends {
  period: Period;
  interval: "day" | "week";
  points: TrendPoint[];
}

export interface AuthResult {
  method: "spf" | "dkim";
  domain: string;
  result: string;
  selector: string | null;
  scope: string | null;
  human_result: string | null;
  aligned: boolean | null;
}

export interface DmarcRecord {
  id: string;
  source_ip: string;
  message_count: number;
  header_from: string;
  envelope_from: string | null;
  envelope_to: string | null;
  disposition: "none" | "quarantine" | "reject";
  eval_dkim: "pass" | "fail" | null;
  eval_spf: "pass" | "fail" | null;
  dmarc_pass: boolean;
  override_reasons: { type: string; comment: string }[];
  auth_results: AuthResult[];
}

export interface ReportDetail {
  id: string;
  domain_id: string;
  domain_name: string;
  reporter_org: string;
  reporter_email: string | null;
  external_report_id: string;
  date_begin: string;
  date_end: string;
  received_at: string;
  policy: {
    domain: string;
    p: DmarcPolicy;
    sp: DmarcPolicy | null;
    pct: number | null;
    adkim: "r" | "s" | null;
    aspf: "r" | "s" | null;
    fo: string | null;
  };
  summary: MessageSummary;
  records: Page<DmarcRecord>;
}

export interface SourceRecord extends DmarcRecord {
  report_id: string;
  reporter_org: string;
  domain_name: string;
  date_begin: string;
  date_end: string;
}

export interface Breakdown {
  key: string;
  messages: number;
  dmarc_pass: number;
  dmarc_fail: number;
}

export interface SourceDetail {
  source_ip: string;
  sender: Sender;
  period: Period;
  summary: MessageSummary;
  header_from: Breakdown[];
  reporters: Breakdown[];
  records: Page<SourceRecord>;
}

export interface IngestionAttachment {
  filename: string | null;
  size_bytes: number;
  detected_type: string | null;
  status: string;
  rejection_reason: string | null;
  job_status: string | null;
  job_error_code: string | null;
  reports: number;
}

export interface IngestionLog {
  id: string;
  received_at: string;
  message_date: string | null;
  sender: string | null;
  domain_name: string | null;
  status: string;
  error_code: string | null;
  attachments: IngestionAttachment[];
}

export type BillingInterval = "monthly" | "yearly";
export type PlanStatus = "draft" | "active" | "archived";
export type DiscountType = "percentage" | "fixed";
export type Currency = "INR" | "USD";
export type SubscriptionStatus = "active" | "past_due" | "canceled";

export interface Plan {
  id: string;
  slug: string;
  name: string;
  description: string | null;
  /** Minor units (paise, cents) for each currency the plan is sold in. 0 = free. Never a float. */
  prices: Partial<Record<Currency, number>>;
  interval: BillingInterval;
  status: PlanStatus;
  /** null means unlimited, for every limit below. */
  max_domains: number | null;
  max_members: number | null;
  max_mailboxes: number | null;
  max_ai_summaries_per_month: number | null;
  max_messages_per_month: number | null;
  history_retention_days: number | null;
  sort_order: number;
  subscriber_count: number;
}

export interface Discount {
  id: string;
  code: string;
  description: string | null;
  type: DiscountType;
  /** Basis points: 1000 = 10%. */
  percent_off_bp: number | null;
  amount_off_minor: number | null;
  currency: Currency | null; // fixed discounts only
  plan_id: string | null;
  max_redemptions: number | null;
  times_redeemed: number;
  expires_at: string | null;
  is_active: boolean;
}

export interface PlanUsage {
  domains_used: number;
  domains_limit: number | null;
  members_used: number;
  members_limit: number | null;
  mailboxes_used: number;
  mailboxes_limit: number | null;
  ai_used: number; // AI uses with Inbox Fairy's key this month; an own key's aren't counted
  ai_limit: number | null;
  max_messages_per_month: number | null;
  history_retention_days: number | null;
}

export interface SubscriptionInfo {
  plan: Plan | null;
  status: SubscriptionStatus | null;
  current_period_end: string | null;
  /** End of the free trial; null when there is no trial running. */
  trial_ends_at: string | null;
  /** The currency the current period was paid in; null when nothing was paid. */
  currency: Currency | null;
  usage: PlanUsage;
}

/** What switching to a plan costs right now. Minor units of `currency`. */
export interface Quote {
  plan_id: string;
  plan_name: string;
  currency: Currency;
  price_minor: number;
  credit_minor: number;
  due_minor: number; // 0 = switch without paying
  discount_code: string | null;
}

export interface CheckoutResult {
  status: "switched" | "payment_required";
  quote: Quote;
  order: { key_id: string; order_id: string; amount_minor: number; currency: Currency } | null;
}

// --- updates (posted by the platform admin; "announcements" in the API)
export type AnnouncementKind = "info" | "feature" | "maintenance" | "incident";

/** An update as the signed-in user sees it. */
export interface Announcement {
  id: string;
  title: string;
  body: string;
  kind: AnnouncementKind;
  created_at: string;
  acknowledged_at: string | null;
}

export interface PlatformAnnouncement {
  id: string;
  title: string;
  body: string;
  kind: AnnouncementKind;
  created_at: string;
  acknowledged_count: number;
  /** Active, verified users who had an account when it was posted. */
  audience_count: number;
}

export interface AudienceMember {
  email: string;
  full_name: string | null;
  acknowledged_at: string | null;
}

// --- support chat
export type SupportTopic =
  | "question"
  | "feature_request"
  | "account_change"
  | "something_broken"
  | "billing_problem"
  | "reports_missing";
export type SupportStatus = "waiting" | "answered" | "closed";

export interface SupportMessage {
  author: "customer" | "support";
  body: string;
  created_at: string;
}

export interface SupportTicket {
  id: string;
  /** REQ-1042 or CASE-1043 */
  reference: string;
  kind: "request" | "case";
  topic: SupportTopic;
  status: SupportStatus;
  created_at: string;
  updated_at: string;
  /** Set while waiting on support. */
  reply_due_at: string | null;
  overdue: boolean;
}

export interface SupportTicketDetail extends SupportTicket {
  messages: SupportMessage[];
}

export interface PlatformSupportTicket extends SupportTicket {
  requester_email: string;
  organization_name: string | null;
}

export interface PlatformSupportTicketDetail extends PlatformSupportTicket {
  messages: SupportMessage[];
}

export type MailboxStatus = "syncing" | "active" | "auth_failed" | "error" | "paused";

/** A customer mailbox connected to the master inbox (GET /inbox/accounts). */
export interface Mailbox {
  id: string;
  provider: "imap" | "google" | "microsoft";
  email_address: string;
  display_name: string | null;
  imap_host: string;
  imap_port: number;
  smtp_host: string | null;
  smtp_port: number | null;
  username: string;
  status: MailboxStatus;
  last_error: string | null;
  last_synced_at: string | null;
  created_at: string;
  connected_by: string | null;
  sync_from: string | null; // mail that arrived earlier isn't copied; null: the last 90 days
  has_access: boolean; // may read its mail
  can_manage: boolean; // may pause, reconnect or remove it
}

/** One member of the organization, and whether they may read a mailbox. */
export interface MailboxMember {
  user_id: string;
  email: string;
  full_name: string | null;
  role: Role;
  has_access: boolean;
}

export type MailFolderRole = "inbox" | "sent" | "drafts" | "trash" | "junk" | "archive" | "other";

export interface MailFolder {
  id: string;
  account_id: string;
  name: string;
  role: MailFolderRole;
  unread: number;
  total: number;
}

export interface MailAddress {
  name: string | null;
  address: string | null;
}

export interface MailAttachment {
  part: string;
  filename: string | null;
  content_type: string;
  size: number | null;
  content_id?: string | null;
}

export interface MailSummary {
  id: string;
  account_id: string;
  mailbox: string;
  folder_id: string;
  from_name: string | null;
  from_address: string | null;
  subject: string | null;
  snippet: string;
  received_at: string;
  seen: boolean;
  flagged: boolean;
  answered: boolean;
  forwarded: boolean;
  has_attachments: boolean;
  ai_label: AiLabel | null;
  size: number; // bytes
  to_preview: MailAddress[]; // the first To addresses, shown in place of the sender in Sent and Drafts
  to_count: number;
  // Listed as conversations: its messages in the mailbox, and who wrote them, first to last
  thread_count: number;
  participants: MailAddress[];
}

/**
 * POST /inbox/messages/actions, as Outlook's buttons: delete moves to Trash, archive to Archive
 * (or Gmail's All Mail), junk to Junk, not_junk back to the Inbox, move to a chosen folder.
 */
export type MailAction =
  | "read"
  | "unread"
  | "flag"
  | "unflag"
  | "delete"
  | "delete_forever"
  | "archive"
  | "junk"
  | "not_junk"
  | "move";

/** One page of GET /inbox/messages; `next_cursor` asks for the page after it. */
export interface MessagePage {
  items: MailSummary[];
  total: number;
  next_cursor: string | null;
}

export interface MailRecipients {
  to: MailAddress[];
  cc: MailAddress[];
}

/** Mail the user wrote to go out later, or that couldn't (GET /inbox/scheduled). */
export interface ScheduledMail {
  id: string;
  mailbox: string;
  recipients: string[];
  subject: string;
  body_text: string;
  attachments: number;
  send_at: string;
  status: "waiting" | "sending" | "failed" | "unsure" | "partly";
  error: string | null;
}

/** The member's own signature for one mailbox they can send from (GET /inbox/signatures). */
export interface MailSignature {
  account_id: string;
  html: string; // sanitized by the server; empty for none
}

export interface MailMessage extends MailSummary {
  folder: string;
  to: MailAddress[];
  cc: MailAddress[];
  reply_to: MailAddress[];
  reply_recipients: MailRecipients; // who Reply and Reply all would send to
  reply_all_recipients: MailRecipients;
  sent_at: string | null;
  body_text: string | null;
  body_html: string | null; // sanitized by the server
  attachments: MailAttachment[];
  ai_status: AiStatus | null;
  ai_summary: string | null; // model output: show as plain text, possibly inaccurate
}

export type AiLabel =
  | "interested"
  | "not_interested"
  | "meeting_request"
  | "question"
  | "out_of_office"
  | "unsubscribe"
  | "auto_reply"
  | "other";
export type AiStatus = "pending" | "done" | "skipped" | "over_quota" | "failed";
export type AiMode = "platform" | "own";
export type AiProvider = "anthropic" | "openai" | "xai" | "groq";

export interface AiSettings {
  enabled: boolean; // AI is on; each use also needs its own switch
  reply_summaries: boolean; // summarize new replies in the master inbox
  insights: boolean; // explain DMARC data, and answer questions about it
  monthly_summary: boolean; // email owners and admins a summary of each month
  mode: AiMode;
  provider: AiProvider | null; // own key only
  model: string | null;
  has_key: boolean; // the key itself is never sent back
  platform_available: boolean; // Inbox Fairy AI is set up on this server
  used_this_month: number; // AI answers with Inbox Fairy AI, every use together
  monthly_limit: number | null; // null = unlimited
  resets_at: string;
}

export interface AiInsightsStatus {
  insights: boolean; // AI explanations and questions are on
}

export interface ChatMessage {
  role: "user" | "assistant";
  content: string;
}

export interface AskAnswer {
  answer: string; // plain text, written by AI
}

export interface ExplanationIssue {
  problem: string;
  cause: string;
  fix: string;
}

export interface DomainExplanation {
  summary: string;
  issues: ExplanationIssue[];
  next_step: string;
}

export type SenderVerdict = "yours" | "forwarder" | "spoofing" | "unclear";

export interface SenderExplanation {
  verdict: SenderVerdict;
  summary: string;
  steps: string[];
}

// Written by AI: plain text, possibly inaccurate.
export interface Explanation<T = DomainExplanation | SenderExplanation> {
  content: T;
  period: { start: string; end: string };
  provider: AiProvider;
  model: string;
  created_at: string;
  created_by: string | null;
}

export interface AiTestResult {
  summary: string;
  label: AiLabel;
}

/** Inbox Fairy AI's own key, for platform admins. The key itself is never returned. */
export interface PlatformAiSettings {
  saved: boolean; // set in the admin panel: replaces AI_PLATFORM_* from the server's environment
  environment_key: boolean; // the environment has a key, used while none is saved
  provider: AiProvider | null; // in use; null when neither has a key
  model: string | null;
  updated_at: string | null; // when it was saved
}

/** Google or Microsoft sign-in for mailboxes, for platform admins. The secret is never returned. */
export interface PlatformSignInSettings {
  saved: boolean; // set in the admin panel: replaces *_OAUTH_* from the server's environment
  environment_client: boolean; // the environment has a client, used while none is saved
  client_id: string | null; // in use; null while this sign-in is off
  redirect_uri: string; // to add to the OAuth client (Google) or app registration (Microsoft)
  scope: string; // what mailboxes sign in with: Google's Data access page lists it
  app_url: string; // the home page and privacy policy the provider asks for
  mailboxes: number; // connected with this provider: a new client ID signs them all out
  updated_at: string | null; // when it was saved
}

/** Our OAuth client, for a customer's admin to allow it. Null: no such sign-in on this server. */
export interface SignInClient {
  client_id: string | null; // what a Google Workspace admin trusts
  admin_consent_url: string | null; // Microsoft: where a Microsoft 365 admin approves Inbox Fairy
}
