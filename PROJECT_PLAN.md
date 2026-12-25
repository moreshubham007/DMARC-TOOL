# Inbox Fairy SaaS --- Project Plan

> **Purpose:** Build a multi-tenant DMARC aggregate report (RUA)
> analyzer SaaS, initially focused on centralized email ingestion,
> reliable report parsing, and customer-facing analytics.
>
> **Audience:** Developers and AI coding agents working in this
> repository.
>
> **Project status:** Phases 0-8 complete (2026-12-06). Next: the first
> deployment to a real server (DEPLOYMENT.md). See
> `DEVELOPMENT.md` for the implementation log.
>
> **Working rule:** Treat this document as the source of truth. Read it
> before making changes. Implement incrementally, run tests, update the
> checklist, and document any proposed architectural deviation before
> applying it.

------------------------------------------------------------------------

## 1. Product scope

### 1.1 MVP objective

Deliver a secure SaaS application where customers can:

1.  Register and verify an account.
2.  Create and access an organization.
3.  Add one or more domains.
4.  Automatically discover and inspect the domain's DMARC DNS record.
5.  Receive the shared reporting address to publish.
6.  Configure their DMARC `rua` destination and external reporting
    authorization.
7.  Have aggregate DMARC reports automatically collected from one
    centralized mailbox.
8.  View normalized report data and useful DMARC analytics in a web
    dashboard.

### 1.2 In scope for v1

-   Multi-tenant organizations and membership roles.
-   Managed email/password authentication.
-   Domain onboarding and DNS discovery.
-   One shared reporting address; reports are attributed by the domain
    inside each report, gated on DNS-verified ownership. The platform
    admin can change the address; earlier ones stay accepted.
-   Centralized inbound mailbox using IMAP polling initially.
-   Email attachment extraction for XML, ZIP and GZIP.
-   Safe report processing with `parsedmarc`.
-   PostgreSQL persistence and deduplication.
-   Background processing using Celery and Redis.
-   Dashboard overview, domains, reports, sending sources and report
    details.
-   Basic audit and operational logs.
-   Subscription plans and discount codes, managed by the platform
    admin, with per-plan limits (domains, members, messages per month,
    history retention). Plans are assigned manually first; Razorpay
    payments follow. (Moved in from §1.3 by the product owner,
    2026-12-05.)
-   SMTP TLS report (TLS-RPT) ingestion and analysis. (Moved in from
    §1.3 by the product owner, 2026-12-23.)
-   SPF and DKIM health checks, sending IPs named from reverse DNS, and
    a step-by-step guide to `p=reject`. (Moved in from §20.2 by the
    product owner, 2026-12-23.)
-   Master inbox: organizations connect their own mailboxes (IMAP with
    an app password, Google or Microsoft sign-in) and read, search and
    reply to the last 90 days of their mail in one inbox. (Moved in
    from §1.3 by the product owner, 2026-12-23.) Since 2026-12-24 it
    works like Outlook: delete, archive, move and junk change the real
    mailbox, and members can write new mail and forward, with
    attachments, rich text and signatures, at most 50 recipients and 60
    sends an hour per mailbox. (Product owner, 2026-12-24; v1 allowed
    replies only.)
-   AI reply summaries in the master inbox: a short summary and a label
    for each new reply, off until an organization turns them on, with
    the platform's key (a monthly limit per plan) or the organization's
    own key. (Moved in from §20.6 by the product owner, 2026-12-23.)
-   AI for DMARC data: plain-English explanations of a domain and of a
    sending source, Ask AI (questions answered from the organization's
    own data through read-only lookups), and a monthly summary email to
    owners and admins. Each is off until an organization turns it on,
    and every AI use with the platform's key counts toward one monthly
    allowance per plan. (Moved in from §20.6 by the product owner,
    2026-12-25.)
-   Docker-based local development and initial deployment.

### 1.3 Explicitly out of scope for v1

Do not implement these unless the product owner explicitly changes
scope:

-   DMARC forensic/failure reports (RUF).
-   SPF flattening or SPF management.
-   DKIM key generation or rotation.
-   BIMI management.
-   MTA-STS (hosted policies). TLS-RPT moved to §1.2 on 2026-12-23.
-   AI-based threat detection.
-   Kubernetes or microservices.
-   ClickHouse, Kafka or Elasticsearch.
-   Collecting DMARC reports from customer-owned mailboxes (Gmail,
    Microsoft Graph or IMAP): reports still arrive only at the shared
    address. Customers' own mailboxes are connected for the master
    inbox only (§1.2, 2026-12-23).
-   Automated DNS record changes at customer registrars.

Keep the architecture extensible, but do not build speculative features.

------------------------------------------------------------------------

## 2. Technology decisions

Use these technologies unless a documented technical blocker requires a
change.

  -----------------------------------------------------------------------
  Layer                   Technology              Responsibility
  ----------------------- ----------------------- -----------------------
  Frontend                Next.js + React +       SaaS web application
                          TypeScript              

  UI                      Tailwind CSS +          Components and styling
                          shadcn/ui               

  Charts                  Recharts                DMARC trends and
                                                  analytics

  Backend                 Python + FastAPI        REST API and business
                                                  logic

  ORM                     SQLAlchemy 2.x          Database models and
                                                  queries

  Migrations              Alembic                 Versioned database
                                                  schema

  Validation              Pydantic v2             API schemas and
                                                  settings

  Database                PostgreSQL              Tenants, domains,
                                                  reports and analytics

  Queue                   Celery + Redis          Background jobs

  DMARC parser            parsedmarc              Aggregate report
                                                  parsing

  DNS                     dnspython               DMARC DNS discovery and
                                                  validation

  Authentication          Managed email/password  Argon2id password
                                                  hashing and secure
                                                  sessions

  Deployment              Docker Compose + Nginx  Initial deployment

  Tests                   pytest + frontend test  Automated quality
                          tooling                 checks
  -----------------------------------------------------------------------

### Architecture style

Use a **modular monolith with background workers**:

-   One backend codebase.
-   One frontend codebase.
-   Separate API, IMAP collector and Celery worker processes.
-   PostgreSQL as the source of truth.
-   Redis as the task broker/cache where appropriate.
-   No microservices for v1.

------------------------------------------------------------------------

## 3. High-level architecture

``` text
Customer browser
      |
      v
Next.js frontend
      |
      v
FastAPI REST API
      |
      +------ PostgreSQL
      |
      +------ Redis / Celery
                    |
                    v
              Celery workers
                    |
                    +---- DNS discovery
                    |
                    +---- Report parsing / normalization
                    |
                    +---- Analytics jobs

Central reporting mailbox
      |
      v
IMAP collector (polling)
      |
      v
Report domain -> verified owner
      |
      v
Email and attachment extraction
      |
      v
Safe file validation and hashing
      |
      v
Redis / Celery queue
      |
      v
parsedmarc
      |
      v
Normalization and deduplication
      |
      v
PostgreSQL
      |
      v
Dashboard APIs
```

### Important architectural rules

1.  The browser must never connect directly to IMAP or PostgreSQL.
2.  The IMAP collector must not trust the email `To` header as proof of
    the actual recipient. Prefer trusted envelope-recipient data or
    trusted delivery headers from the mail provider.
3.  Resolve the domain named in the report to the organization with
    DNS-verified ownership of it; refuse anything unattributable.
4.  Never trust an `organization_id`, `domain_id` or report ID supplied
    by the client without checking authorization.
5.  The database is the source of truth; Redis is not the permanent
    store for report data.
6.  Parsing must be asynchronous and idempotent.
7.  Preserve original SPF/DKIM results and alignment details. Calculate
    DMARC pass from aligned SPF or aligned DKIM, not from raw SPF/DKIM
    pass alone.
8.  Keep raw attachment retention configurable. Do not retain full email
    bodies indefinitely without a clear operational need.

------------------------------------------------------------------------

## 4. Multi-tenant model and authorization

### 4.1 Tenant model

-   An `Organization` represents one SaaS customer.
-   A `User` can belong to one or more organizations.
-   `OrganizationMember` connects users to organizations and defines
    their role.
-   Every customer-owned record must be associated with an organization
    directly or through a tenant-safe parent relationship.
-   Every query for tenant-owned data must be scoped to the
    authenticated organization context.

### 4.2 Roles

Implement these roles:

  Role      Permissions
  --------- ---------------------------------------------------
  owner     Full organization access, membership and settings
  admin     Manage domains and members; view reports
  analyst   View and analyze domains and reports
  viewer    Read-only access

Do not rely only on frontend route hiding. Enforce permissions in
backend dependencies/services.

### 4.3 Tenant isolation requirements

-   Use `organization_id` on tenant-owned tables where appropriate.
-   Use composite foreign keys to ensure a child row's organization and
    parent belong together.
-   Add indexes for tenant-scoped lookups.
-   Consider PostgreSQL Row-Level Security as defense in depth, but do
    not treat it as a substitute for application authorization.
-   Add automated tests proving Organization A cannot read, update or
    delete Organization B's records.
-   Background jobs must carry trusted tenant and record identifiers and
    revalidate relationships before processing.

------------------------------------------------------------------------

## 5. Database design

Use UUID primary keys and timezone-aware timestamps. Use
PostgreSQL-native `INET` for source IPs, `JSONB` only where flexible
parser metadata is genuinely needed, and explicit relational columns for
commonly queried data.

### 5.1 Core tables

  --------------------------------------------------------------------------
  Table                    Purpose                 Important fields
  ------------------------ ----------------------- -------------------------
  `organizations`          SaaS customer           `id`, `name`, `slug`,
                                                   `status`, timestamps

  `users`                  Login identity          `id`, normalized unique
                                                   `email`, `password_hash`,
                                                   `full_name`, `is_active`,
                                                   `email_verified_at`

  `organization_members`   User-to-organization    `id`, `organization_id`,
                           membership              `user_id`, `role`; unique
                                                   organization/user pair

  `domains`                Customer domains        `id`, `organization_id`,
                                                   `domain_name`, `status`,
                                                   `dmarc_policy`,
                                                   `subdomain_policy`,
                                                   `pct`, `dns_checked_at`

  `reporting_endpoints`    Per-domain endpoint     `id`, `organization_id`,
                           behind the shared       `domain_id`,
                           address                 `recipient_token_hash`,
                                                   `status`, timestamps

  `mailbox_accounts`       Central mailbox         `id`, `name`, `provider`,
                           configuration           encrypted credential
                                                   reference, status

  `email_ingestion`        Received email tracking `id`,
                                                   `mailbox_account_id`,
                                                   endpoint match, provider
                                                   UID, message ID, sender,
                                                   received time, status

  `attachments`            Attachment tracking     `id`, `ingestion_id`,
                                                   filename, SHA-256, size,
                                                   MIME type, storage key,
                                                   status

  `dmarc_reports`          Aggregate report        `id`, `organization_id`,
                           metadata                `domain_id`,
                                                   `attachment_id`,
                                                   `report_id`,
                                                   `reporter_org`,
                                                   `date_begin`, `date_end`,
                                                   `policy_domain`

  `dmarc_records`          Source-IP record groups `id`, `organization_id`,
                                                   `report_id`, `source_ip`,
                                                   `message_count`,
                                                   `disposition`, evaluated
                                                   DMARC result

  `auth_results`           SPF/DKIM results        `id`, `record_id`,
                                                   method, domain, result,
                                                   alignment, selector

  `dns_checks`             DNS history             `id`, `organization_id`,
                                                   `domain_id`, record type,
                                                   queried name, value,
                                                   status, checked time

  `processing_jobs`        Processing state and    `id`, `organization_id`,
                           retries                 `ingestion_id` or
                                                   attachment ID, task type,
                                                   status, attempts, error,
                                                   timestamps

  `audit_logs`             Security-relevant       `id`, `organization_id`,
                           actions                 actor user, action,
                                                   target type/id, safe
                                                   metadata, timestamp
  --------------------------------------------------------------------------

### 5.2 Relationships

-   Organization 1:N OrganizationMember.
-   User 1:N OrganizationMember.
-   Organization 1:N Domain.
-   Domain 1:N ReportingEndpoint over time; enforce at most one active
    endpoint per domain.
-   MailboxAccount 1:N EmailIngestion.
-   ReportingEndpoint 1:N EmailIngestion.
-   EmailIngestion 1:N Attachment.
-   Attachment 1:N DmarcReport where a file can contain multiple
    reports.
-   DmarcReport 1:N DmarcRecord.
-   DmarcRecord 1:N AuthResult.
-   Domain 1:N DnsCheck.
-   EmailIngestion/Attachment 1:N ProcessingJob.
-   Organization 1:N AuditLog.

### 5.3 Database implementation requirements

-   Use SQLAlchemy 2.x `Mapped` and `mapped_column`.
-   Use a shared declarative `Base`.
-   Use `uuid.UUID` consistently in Python for UUID columns; do not mix
    UUID values and string-typed foreign keys.
-   Use explicit `ForeignKey` constraints.
-   Use composite foreign keys for tenant-safe parent-child
    associations, for example `(organization_id, domain_id)`.
-   Normalize domains to lowercase IDNA form before storing.
-   Normalize email addresses consistently.
-   Use unique constraints and indexes for idempotency and common
    filters.
-   Use Alembic for every schema change; do not rely on `create_all()`
    in production.
-   Use migrations that can be applied to an empty database and upgraded
    safely.
-   Define deletion/retention behavior deliberately. Avoid cascading
    deletion of historical reports without an explicit retention
    workflow.

### 5.4 Report identity and deduplication

A DMARC report's identity should be derived from trusted report
metadata, including:

-   Tenant/domain association.
-   Reporting organization.
-   External report ID.
-   Reporting period.

Enforce a database unique constraint for the chosen report identity. Do
not rely on a pre-insert query alone; concurrent workers can race.

For attachments:

-   Calculate SHA-256.
-   Store attachment metadata.
-   Avoid processing the same attachment repeatedly for the same
    ingestion context.
-   Do not assume every attachment contains exactly one report.
-   A repeated report delivered in a different email must still be
    deduplicated at the report level.

------------------------------------------------------------------------

## 6. Domain onboarding and DNS workflow

### 6.1 Onboarding sequence

1.  Authenticated customer submits a domain.
2.  Validate and normalize the domain name.
3.  Check whether the domain already exists for that organization.
4.  Query `_dmarc.<domain>` TXT records.
5.  Parse and validate the DMARC record.
6.  Preserve and display the customer's existing policy and reporting
    destinations.
7.  Generate a cryptographically random reporting token.
8.  Store only a secure hash of the token.
9.  Show the shared reporting address, for example
    `reports@reports.example-saas.com`.
10. Display the required DMARC `rua` configuration.
11. Display external reporting authorization DNS instructions.
12. Periodically verify the DMARC and authorization records.
13. Mark reporting configuration as verified/ready only when the
    relevant checks pass.

### 6.2 DNS safety rules

-   Never overwrite or downgrade a customer's existing DMARC policy
    automatically.
-   Preserve existing `rua` destinations when suggesting a record
    update.
-   Do not change `p=reject` to `p=none`.
-   Explain that DNS changes are made by the customer unless a future
    DNS-provider integration is explicitly added.
-   Handle missing, malformed, multiple, timed-out and transient DNS
    responses distinctly.
-   Support DNS TTL and propagation delays.
-   Do not claim that reports will arrive immediately after a DNS
    change.
-   Verify external destination authorization as required by DMARC.
-   Do not assume SPF or DKIM DNS checks can discover every selector or
    sending source automatically.

### 6.3 External reporting authorization

When the customer's DMARC record sends reports to a different
organizational domain, the reporting destination may need an
authorization TXT record.

Example customer domain: `example.com`\
Reporting domain: `reports.example-saas.com`

The authorization lookup name is:

``` text
example.com._report._dmarc.reports.example-saas.com
```

The customer may need to publish:

``` text
v=DMARC1
```

Implement the exact authorization checks based on the applicable DMARC
specification. Keep the authorization state and last-check result
visible in the domain onboarding UI.

------------------------------------------------------------------------

## 7. Central email ingestion design

### 7.1 Initial approach

Use one centralized inbound reporting mailbox and an IMAP polling
collector for the first release.

Do not create a separate mailbox per customer.

Every customer publishes the same address. The collector checks that the
trusted actual recipient is that address, then reads the domain from the
report itself and resolves it to the organization that has proved DNS
ownership of it (our address published in the domain's own `_dmarc` TXT
record, which only the domain's DNS operator can do).

The domain inside a report is sender-controlled, so verified ownership is
what authorizes it. A report naming a domain no organization has verified
is recorded as `unmatched` and stored for nobody. A domain is unique per
organization, so if two have both verified the same name there is no
tie-break left and the report is refused rather than guessed at.

### 7.2 Collector workflow

1.  Connect to the configured mailbox over TLS.
2.  Fetch messages using IMAP UID and mailbox identity.
3.  Record ingestion idempotently.
4.  Determine actual envelope recipient from trusted provider delivery
    metadata.
5.  Confirm the recipient is our shared reporting address.
6.  Read the report's policy domain and resolve its DNS-verified owner;
    reject or quarantine anything unattributable.
7.  Extract eligible attachments.
8.  Enforce file count, size, MIME and decompression limits.
9.  Calculate SHA-256 and store attachment metadata.
10. Queue processing jobs.
11. Mark the IMAP message as processed only after durable ingestion
    state is recorded.
12. Make retries safe.

### 7.3 Email and attachment safety

Incoming messages and attachments are untrusted.

-   Do not execute attachments.
-   Do not render arbitrary HTML from emails in the dashboard.
-   Limit email size, attachment count and individual attachment size.
-   Protect against ZIP bombs and extreme compression ratios.
-   Protect against archive path traversal.
-   Validate actual file signatures as well as extensions/MIME types.
-   Reject unsupported or malformed content safely.
-   Disable XML external entity resolution and external network access.
-   Apply parser timeouts and resource limits.
-   Avoid logging full email bodies, credentials or raw recipient
    tokens.
-   Quarantine suspicious attachments and expose a safe error state.

### 7.4 Future ingestion adapter

Define an ingestion interface so IMAP can later be replaced or
supplemented by an inbound email provider webhook (for example, Amazon
SES inbound email).

Do not implement webhook ingestion in v1 unless required.

------------------------------------------------------------------------

## 8. DMARC parsing and normalization

Use `parsedmarc` as the parsing engine, but create an application-owned
normalized data model. Do not make dashboard queries depend directly on
parser-specific internal output.

### 8.1 Supported v1 inputs

-   XML aggregate reports.
-   ZIP files containing report XML.
-   GZIP-compressed report XML.

### 8.2 Data to retain

At report level:

-   Reporting organization.
-   External report ID.
-   Report date range.
-   Policy domain.
-   Published DMARC policy and relevant policy options.
-   Source attachment and ingestion reference.

At record level:

-   Source IP.
-   Message count.
-   Disposition.
-   Header From domain.
-   Evaluated SPF/DKIM policy results.
-   All SPF authentication result details.
-   All DKIM authentication result details.
-   Alignment information where available
-   Relevant reason/override details.

Preserve multiple SPF and DKIM results; do not assume exactly one result
per method.

### 8.3 DMARC evaluation

A message group passes DMARC if at least one of these is true:

-   SPF passes and the SPF-authenticated domain aligns with the
    RFC5322.From domain.
-   DKIM passes and the DKIM signing domain aligns with the RFC5322.From
    domain.

Do not calculate DMARC pass by adding SPF pass and DKIM pass counts. One
message may pass both, and raw authentication pass without alignment is
insufficient.

Keep source/evaluated results and application-derived analytics
distinguishable.

### 8.4 Parser adapter

Create an application service such as:

``` text
backend/app/parser/
    adapter.py
    parsedmarc_adapter.py
    normalizer.py
    validator.py
    schemas.py
```

Responsibilities:

-   `adapter.py`: parser interface.
-   `parsedmarc_adapter.py`: calls parsedmarc and handles its output.
-   `normalizer.py`: maps parser output to application-owned normalized
    objects.
-   `validator.py`: checks required fields, dates, IPs, counts and
    supported structure.
-   `schemas.py`: typed internal data contracts.

Write parser fixture tests using sanitized sample reports from multiple
reporting organizations.

------------------------------------------------------------------------

## 9. Backend API plan

Prefix APIs with `/api/v1`.

### Authentication

  Method   Endpoint                  Purpose
  -------- ------------------------- --------------------------------------
  POST     `/auth/register`          Create user and initial organization
  POST     `/auth/login`             Authenticate
  POST     `/auth/logout`            End session
  POST     `/auth/refresh`           Refresh session if token-based
  POST     `/auth/verify-email`      Verify email
  POST     `/auth/forgot-password`   Start password reset
  POST     `/auth/reset-password`    Complete password reset
  GET      `/auth/me`                Current user

### Organizations and membership

  Method   Endpoint                                Purpose
  -------- --------------------------------------- ---------------------------------
  GET      `/organizations`                        Organizations available to user
  GET      `/organizations/current`                Current organization
  PATCH    `/organizations/current`                Update organization
  GET      `/organizations/current/members`        List members
  POST     `/organizations/current/invitations`    Invite member
  PATCH    `/organizations/current/members/{id}`   Change role
  DELETE   `/organizations/current/members/{id}`   Remove member

### Domains and DNS

  --------------------------------------------------------------------------------------------------
  Method                  Endpoint                                           Purpose
  ----------------------- -------------------------------------------------- -----------------------
  POST                    `/domains`                                         Add domain and start
                                                                             discovery

  GET                     `/domains`                                         List domains

  GET                     `/domains/{domain_id}`                             Domain detail

  DELETE                  `/domains/{domain_id}`                             Disable/remove domain
                                                                             according to retention
                                                                             rules

  POST                    `/domains/{domain_id}/dns-check`                   Trigger DNS check

  GET                     `/domains/{domain_id}/dns-checks`                  DNS history

  GET                     `/domains/{domain_id}/reporting-setup`             Reporting instructions

  POST                    `/domains/{domain_id}/reporting-endpoint/rotate`   Rotate reporting
                                                                             address
  --------------------------------------------------------------------------------------------------

### Reports and analytics

  Method   Endpoint                 Purpose
  -------- ------------------------ -------------------------------
  GET      `/dashboard/overview`    Organization/domain summary
  GET      `/reports`               Paginated report list
  GET      `/reports/{report_id}`   Report detail
  GET      `/sources`               Sending-source summary
  GET      `/sources/{ip}`          Source IP detail
  GET      `/analytics/trends`      Time-series data
  GET      `/ingestion/logs`        Ingestion status and failures

Use pagination and validated filters. Never return unbounded report or
record collections.

------------------------------------------------------------------------

## 10. Frontend pages

Build a clean, responsive SaaS dashboard.

### Public pages

-   `/login`
-   `/register`
-   `/forgot-password`
-   `/verify-email`

### Authenticated pages

-   `/dashboard`
-   `/domains`
-   `/domains/new`
-   `/domains/[id]`
-   `/domains/[id]/setup`
-   `/reports`
-   `/reports/[id]`
-   `/sources`
-   `/settings/profile`
-   `/settings/organization`
-   `/settings/members`

### Dashboard overview

Show:

-   Total messages evaluated.
-   DMARC pass percentage.
-   DMARC fail percentage.
-   SPF pass/alignment summary.
-   DKIM pass/alignment summary.
-   Message volume over time.
-   Top sending IPs/providers.
-   Recent reports.
-   Domain reporting status.

All statistics must be calculated by backend queries and returned
through analytics APIs.

### Report detail

Show:

-   Reporting organization and period.
-   Report ID.
-   Policy published by the domain.
-   Source IP and message count.
-   Disposition.
-   Header From domain.
-   SPF and DKIM results and alignment.
-   DMARC result.
-   Relevant failure/override details.

### UX requirements

-   Display loading, empty, error and success states.
-   Make time range and domain filters consistent.
-   Use server-side pagination for large lists.
-   Do not expose internal tenant IDs or recipient token hashes.
-   Show actionable DNS setup instructions.
-   Clearly distinguish "DNS record detected" from "reports successfully
    received."

------------------------------------------------------------------------

## 11. Repository structure

Use a monorepo:

``` text
dmarc-analyzer/
├── frontend/
│   ├── app/
│   ├── components/
│   ├── features/
│   ├── hooks/
│   ├── lib/
│   └── package.json
│
├── backend/
│   ├── app/
│   │   ├── api/
│   │   │   └── v1/
│   │   ├── core/
│   │   ├── database/
│   │   │   ├── models/
│   │   │   └── migrations/
│   │   ├── schemas/
│   │   ├── services/
│   │   ├── ingestion/
│   │   ├── parser/
│   │   ├── workers/
│   │   └── main.py
│   ├── tests/
│   ├── alembic.ini
│   └── pyproject.toml
│
├── deployment/
│   ├── nginx/
│   └── scripts/
│
├── docs/
│   ├── architecture.md
│   ├── database.md
│   └── operations.md
│
├── .env.example
├── .gitignore
├── docker-compose.yml
└── README.md
```

Keep API routes thin. Put business logic in services. Put parser and
ingestion concerns in their own modules. Avoid circular imports.

------------------------------------------------------------------------

## 12. Development phases and acceptance criteria

Work in the following order. Do not skip ahead when a phase's acceptance
criteria are failing.

### Phase 0 --- Repository and local environment

**Status:** Complete (2026-12-04). Implementation notes, deviations and
follow-ups: `DEVELOPMENT.md` → Phase 0.

Tasks:

-   [x] Initialize monorepo and Git.
-   [x] Add README and this project plan.
-   [x] Add `.gitignore` and `.env.example`.
-   [x] Add Docker Compose services for PostgreSQL and Redis.
-   [x] Add FastAPI health endpoint.
-   [x] Add Next.js starter application.
-   [x] Add basic linting and formatting.
-   [x] Document local startup commands.

Acceptance criteria:

-   [x] All services start locally.
-   [x] API health endpoint works.
-   [x] Frontend loads.
-   [x] Secrets are not committed.
-   [x] A new developer/AI agent can follow README to run the project.

### Phase 1 --- Database foundation

**Status:** Complete (2026-12-04). Implementation notes, deviations and
follow-ups: `DEVELOPMENT.md` → Phase 1.

Tasks:

-   [x] Implement SQLAlchemy base and UUID/timestamp mixins.
-   [x] Implement all initial database models.
-   [x] Implement tenant-safe composite constraints.
-   [x] Add indexes and uniqueness constraints.
-   [x] Configure Alembic.
-   [x] Create initial migration.
-   [x] Add database session/dependency management.
-   [x] Add migration test against an empty database.

Acceptance criteria:

-   [x] Migration upgrades an empty database successfully.
-   [x] Migration downgrade works in development.
-   [x] Foreign keys and unique constraints are enforced.
-   [x] UUID typing is consistent.
-   [x] No production schema creation through
    `Base.metadata.create_all()`.

### Phase 2 --- Authentication and SaaS tenancy

**Status:** Complete (2026-12-04), backend only (screens are Phase 7). See
`DEVELOPMENT.md` → Phase 2.

Tasks:

-   [x] Registration.
-   [x] Email verification.
-   [x] Argon2id password hashing.
-   [x] Secure login/logout/session handling.
-   [x] Password reset flow.
-   [x] Organization creation.
-   [x] Organization membership and roles.
-   [x] Current organization selection.
-   [x] Backend authorization dependencies.
-   [x] Tenant isolation tests.

Acceptance criteria:

-   [x] A user can register and create an organization.
-   [x] A user can access only organizations they belong to.
-   [x] Role permissions are enforced by the backend.
-   [x] Cross-tenant read/update/delete attempts fail.
-   [x] Passwords and session secrets are never logged.

### Phase 3 --- Domain onboarding and DNS

**Status:** Complete (2026-12-04): services and the §9 "Domains and DNS"
endpoints. See `DEVELOPMENT.md` → Phase 3.

Tasks:

-   [x] Domain input validation and normalization.
-   [x] Duplicate-domain checks.
-   [x] DMARC TXT lookup.
-   [x] DMARC syntax parsing and validation.
-   [x] Extract current policy and `rua` destinations.
-   [x] Generate unique reporting token.
-   [x] Store only token hash.
-   [x] Build reporting address.
-   [x] Generate DNS instructions.
-   [x] Check external reporting authorization.
-   [x] Persist DNS check history.
-   [x] Add scheduled rechecks.

Acceptance criteria:

-   [x] Domain is linked to the correct organization.
-   [x] Existing policy is preserved.
-   [x] No DNS record is modified automatically.
-   [x] Reports are only accepted for DNS-verified domains.
-   [x] Rotation returns the domain to PENDING until it reverifies.
-   [x] DNS failure and propagation states are clear.

### Phase 4 --- Central mailbox and ingestion

**Status:** Complete (2026-12-04). Verified with a simulated mailbox; not yet
run against a real IMAP provider. See `DEVELOPMENT.md` → Phase 4.

Tasks:

-   [x] Add mailbox account configuration.
-   [x] Store mailbox secrets securely.
-   [x] Implement IMAP TLS connection.
-   [x] Implement UID-based message polling.
-   [x] Capture trusted envelope recipient.
-   [x] Resolve the report's domain to its verified owner.
-   [x] Store ingestion record idempotently.
-   [x] Extract attachments.
-   [x] Validate type, size and archive limits.
-   [x] Calculate SHA-256.
-   [x] Store attachment metadata.
-   [x] Queue processing jobs.
-   [x] Add retry and failure handling.

Acceptance criteria:

-   [x] One central mailbox can receive reports for multiple domains.
-   [x] Correct recipient resolves to the correct tenant/domain.
-   [x] Unknown recipients are quarantined or rejected safely.
-   [x] Duplicate email delivery does not create duplicate ingestion.
-   [x] Worker restart does not lose durable ingestion state.
-   [x] Malicious or oversized attachments are rejected safely.

### Phase 5 --- Parser and normalized report storage

**Status:** Complete (2026-12-04). Raw-file retention *deletion* is Phase 8.
See `DEVELOPMENT.md` → Phase 5.

Tasks:

-   [x] Integrate parsedmarc behind an adapter.
-   [x] Add XML/ZIP/GZIP fixtures.
-   [x] Normalize report metadata.
-   [x] Normalize source records.
-   [x] Preserve multiple SPF and DKIM results.
-   [x] Preserve alignment and disposition information.
-   [x] Validate report dates, IPs and counts.
-   [x] Implement report identity and unique constraint.
-   [x] Save report and records transactionally.
-   [x] Add parser error classification.
-   [x] Add replay-safe processing.

Acceptance criteria:

-   [x] Valid reports from multiple providers parse successfully.
-   [x] Invalid reports fail with useful internal diagnostics.
-   [x] Duplicate reports do not duplicate analytics.
-   [x] Every report is linked to the correct tenant/domain.
-   [x] DMARC pass calculation respects SPF/DKIM alignment.
-   [x] Raw report data needed for audit/troubleshooting is preserved
    according to retention policy.

### Phase 6 --- Analytics APIs

**Status:** Complete (2026-12-04). See `DEVELOPMENT.md` → Phase 6.

Tasks:

-   [x] Overview summary endpoint.
-   [x] Domain-specific analytics.
-   [x] Report list and detail.
-   [x] Sending source aggregation.
-   [x] SPF/DKIM alignment summaries.
-   [x] DMARC pass/fail trends.
-   [x] Date and domain filters.
-   [x] Pagination and query optimization.

Acceptance criteria:

-   [x] Counts are based on message counts, not merely record row
    counts.
-   [x] A message passing both SPF and DKIM is not double-counted.
-   [x] DMARC pass is based on aligned SPF or aligned DKIM.
-   [x] All queries are tenant-scoped.
-   [x] Large result sets are paginated.
-   [x] API responses have documented schemas.

### Phase 7 --- Frontend dashboard

**Status:** Complete (2026-12-04). See `DEVELOPMENT.md` → Phase 7.

Tasks:

-   [x] Authentication screens.
-   [x] Organization selection.
-   [x] Dashboard layout and navigation.
-   [x] Domain list and onboarding flow.
-   [x] DNS setup instructions.
-   [x] Report list and detail pages.
-   [x] Sending sources table.
-   [x] Charts and date filters.
-   [x] Settings and member management.
-   [x] Loading/empty/error states.

Acceptance criteria:

-   [x] Customer can complete onboarding without developer assistance.
-   [x] Dashboard reflects persisted backend data.
-   [x] Filters and pagination work.
-   [x] UI never leaks another tenant's information.
-   [x] Dashboard is responsive and accessible.

### Phase 8 --- Production hardening

**Status:** Complete (2026-12-06). See `DEVELOPMENT.md` → Phase 8, parts 1-5, and
`DEPLOYMENT.md`.

Tasks:

-   [x] Docker images for frontend, API, collector and workers.
-   [x] Nginx reverse proxy and TLS.
-   [x] Production secrets configuration.
-   [x] Database backup and restore test.
-   [x] Structured logs and health checks.
-   [x] Error monitoring and alerting.
-   [x] Rate limiting.
-   [x] Security review.
-   [x] Tenant isolation test suite.
-   [x] Load and failure testing.
-   [x] Retention and deletion procedures.

Acceptance criteria:

-   [x] Services recover after restart.
-   [x] Database can be restored from backup.
-   [x] Failed jobs can be diagnosed and retried safely.
-   [x] No secrets are in source control or logs.
-   [ ] Tenant isolation tests pass.
-   [ ] Deployment and rollback steps are documented.

------------------------------------------------------------------------

## 13. Testing strategy

### Backend tests

Use pytest.

Required test groups:

-   Authentication and password handling.
-   Organization membership and role authorization.
-   Tenant isolation.
-   Domain normalization and validation.
-   DNS response handling.
-   Reporting token generation and lookup.
-   External reporting authorization.
-   IMAP UID and duplicate ingestion behavior.
-   MIME and attachment extraction.
-   ZIP/GZIP safety limits.
-   XML parser security.
-   parsedmarc adapter fixtures.
-   Report deduplication under concurrent processing.
-   DMARC alignment and aggregation correctness.
-   API pagination and filtering.

### Integration fixtures

Create sanitized test fixtures for reports from:

-   Google.
-   Microsoft.
-   Yahoo.
-   At least one other reporting implementation.

Do not commit real customer reports or personal email data.

### Frontend tests

Test:

-   Login and registration flows.
-   Organization switching.
-   Domain onboarding.
-   DNS status display.
-   Dashboard empty and populated states.
-   Report filtering and detail views.
-   Authorization failures.

------------------------------------------------------------------------

## 14. Security requirements

Security is part of the MVP, not a later enhancement.

-   Hash passwords with Argon2id.
-   Use secure, HttpOnly, SameSite cookies for browser sessions where
    practical.
-   Apply CSRF protection when using cookie-based authentication.
-   Rotate and revoke sessions securely.
-   Rate-limit authentication and sensitive endpoints.
-   Encrypt mailbox credentials at rest; use a secret manager or
    deployment secret mechanism where possible.
-   Never store raw reporting tokens; store token hashes.
-   Use TLS for database and mailbox connections in production.
-   Restrict database privileges.
-   Validate and normalize all input.
-   Protect against SQL injection through parameterized ORM queries.
-   Protect against XML external entity attacks.
-   Protect against archive bombs and path traversal.
-   Do not execute uploaded or emailed files.
-   Avoid storing unnecessary email bodies or sensitive headers.
-   Redact tokens, credentials and personal data from logs.
-   Enforce tenant authorization on every resource access.
-   Audit organization membership, domain and security-setting changes.

------------------------------------------------------------------------

## 15. Operational requirements

### Environment variables

Maintain `.env.example` with placeholders only:

``` dotenv
APP_ENV=development
APP_SECRET_KEY=replace-me
DATABASE_URL=postgresql+psycopg://app:app@postgres:5432/dmarc
REDIS_URL=redis://redis:6379/0

IMAP_HOST=
IMAP_PORT=993
IMAP_USERNAME=
IMAP_PASSWORD=

REPORTING_DOMAIN=reports.example-saas.com
REPORTING_FROM_ADDRESS=

MAILBOX_POLL_INTERVAL_SECONDS=60
MAX_EMAIL_SIZE_MB=25
MAX_ATTACHMENT_SIZE_MB=15
MAX_ATTACHMENTS_PER_EMAIL=20

RAW_REPORT_RETENTION_DAYS=90
```

Use a separate production secret store. Never use these example values
in production.

### Monitoring

Track at least:

-   Last successful mailbox poll.
-   Mailbox connection failures.
-   Emails received.
-   Unknown recipient count.
-   Attachments extracted.
-   Reports parsed.
-   Duplicate reports.
-   Parser failures.
-   Queue depth and oldest queued job.
-   Worker health.
-   Database connection health.
-   DNS check failures.

### Backup

-   Automated encrypted PostgreSQL backups.
-   Defined retention policy.
-   Periodic restore tests.
-   Back up raw report objects if retention requires them.
-   Document recovery point and recovery time objectives before
    production launch.

------------------------------------------------------------------------

## 16. AI coding agent instructions

Any AI coding agent working in this repository must follow these
instructions.

### Before coding

1.  Read this `PROJECT_PLAN.md` completely.
2.  Read `README.md` and relevant architecture documentation.
3.  Inspect the existing repository before creating or overwriting
    files.
4.  Identify the current implementation phase.
5.  Check existing models, migrations, tests and conventions.
6.  State a short implementation plan for the requested task.

### While coding

1.  Work only on the requested phase or task.
2.  Prefer small, reviewable changes.
3.  Follow the technology decisions in this document.
4.  Do not silently change the architecture.
5.  Do not add unnecessary dependencies.
6.  Do not invent business requirements.
7.  Add or update tests for every meaningful behavior.
8.  Use Alembic for schema changes.
9.  Keep API routes thin and business logic in services.
10. Maintain strict tenant isolation.
11. Do not put secrets in source code.
12. Do not use fake data in production code.
13. Do not silently swallow exceptions.
14. Do not mark a task complete unless its tests/checks pass.

### After coding

1.  Run relevant tests.
2.  Run linting and type checks available in the repository.
3.  Verify migrations.
4.  Summarize files changed.
5.  Report commands run and their results.
6.  List known limitations or follow-up tasks.
7.  Update the project checklist in this document.
8.  Update README or architecture documentation if behavior or setup
    changed.

### When blocked

-   Explain the blocker and its impact.
-   Ask only for information that is genuinely required.
-   Do not guess credentials, DNS values, provider behavior or
    production settings.
-   Do not replace a required security control with a placeholder
    implementation without clearly documenting it.

### Architecture change process

If a change to this plan is necessary:

1.  Explain the reason.
2.  Describe alternatives.
3.  Describe migration and compatibility impact.
4.  Update this document only after the change is approved by the
    project owner.

------------------------------------------------------------------------

## 17. Definition of MVP complete

The MVP is complete when a real customer can:

1.  Register and verify their account.
2.  Create an organization.
3.  Add a domain.
4.  See the existing DMARC DNS configuration.
5.  Receive the shared reporting address and DNS instructions.
6.  Publish the required reporting configuration.
7.  Have aggregate reports delivered to the centralized mailbox.
8.  See those reports processed and stored correctly.
9.  View message-weighted DMARC, SPF and DKIM analytics.
10. Inspect sending IPs and report details.
11. Be securely isolated from every other customer.

A dashboard populated only with sample data does not count as a
completed MVP.

------------------------------------------------------------------------

## 18. Reference documentation

Use official or upstream documentation when implementing:

-   FastAPI: https://fastapi.tiangolo.com/
-   SQLAlchemy 2.x: https://docs.sqlalchemy.org/en/20/
-   Alembic: https://alembic.sqlalchemy.org/
-   PostgreSQL: https://www.postgresql.org/docs/
-   Celery: https://docs.celeryq.dev/
-   Redis: https://redis.io/docs/
-   parsedmarc: https://github.com/domainaware/parsedmarc
-   dnspython: https://dnspython.readthedocs.io/
-   DMARC RFC 7489: https://www.rfc-editor.org/rfc/rfc7489.html
-   DMARC aggregate reporting RFC 9990:
    https://www.rfc-editor.org/rfc/rfc9990.html

------------------------------------------------------------------------

## 19. First task for the AI coding agent

Start with **Phase 0 and Phase 1 only**.

Your first assignment:

1.  Inspect the repository.
2.  Create the monorepo structure.
3.  Set up FastAPI and Next.js starter applications.
4.  Add Docker Compose for PostgreSQL and Redis.
5.  Configure SQLAlchemy 2.x and Alembic.
6.  Implement the initial database models and tenant-safe relationships.
7.  Generate and test the initial Alembic migration.
8.  Add a health endpoint and a database connectivity check.
9.  Add setup instructions to README.
10. Run all available checks and report the results.

Do not implement email ingestion, the parser, analytics or the full
dashboard until the foundation and database migration are working.

**Expected result:** A locally runnable project with a working frontend,
FastAPI backend, PostgreSQL, Redis, complete initial schema migration
and documented developer setup.

------------------------------------------------------------------------

## 20. Future roadmap (not in v1 scope)

Ideas agreed for later. Nothing here is approved for implementation:
each item needs the product owner to move it into scope (§1.2/§1.3)
first, following §16 "Architecture change process". Items already
listed as out of scope in §1.3 are marked (§1.3).

### 20.1 Positioning

Deliverability monitoring for email-marketing agencies: many client
domains, white-label reports, priced per client domain with public
prices.

### 20.2 Deliverability --- builds on data already collected

1.  Authentication health score per domain: SPF (including the
    10-lookup limit), DKIM key strength, DMARC, BIMI readiness (§1.3
    for BIMI). *SPF and DKIM checks done 2026-12-23; no overall score
    or BIMI yet.*
2.  Sender inventory: name each sending service from report IPs and
    DKIM selectors, marked aligned or not aligned. *Naming from report
    IPs done 2026-12-23; not from DKIM selectors, no aligned marking.*
3.  Path to `p=reject`: a step-by-step policy advisor showing what
    blocks the next step. *Done 2026-12-23.*
4.  Bulk-sender compliance check (Google, Yahoo, Microsoft) with a PDF
    report.
5.  Alerts: authentication breaks, a new unknown sender, a DNS record
    changed or removed; delivered by email and webhook.

### 20.3 Deliverability --- new data sources

6.  Blocklist monitoring of sending IPs and domains (DNS-based lists),
    daily, with alerts.
7.  Gmail spam rate from Google Postmaster Tools v2 per domain; alert
    above 0.1% (Gmail's limit is 0.3%).
8.  Microsoft SNDS IP reputation.
9.  TLS-RPT ingestion and hosted MTA-STS policies (§1.3). *TLS-RPT
    ingestion done 2026-12-23; hosted MTA-STS not.*

### 20.4 Active testing (later, or through a partner)

10. Inbox placement (seed) tests. Expensive to run and maintain;
    partner rather than build.
11. Pre-send content check: spam score, links, one-click unsubscribe
    headers.

### 20.5 Agency and platform features

-   Agency workspace: one login over many client organizations,
    white-label monthly client reports, view-only client portal.
-   Onboarding audit for any domain, plus a shareable "send to IT"
    DNS-change link that confirms itself when the records go live.
-   Pre-send readiness check (`GET /domains/{id}/send-readiness`).
-   API keys per organization, outbound webhooks, CSV export, MCP
    server.

Further agency features, in priority order. Items 12 to 14 use data
the platform already stores; 15 is the main differentiator.

12. All clients on one screen: every client domain across the
    organizations a user belongs to, sorted by what needs action
    (falling pass rate, stuck at `p=none`, broken DNS record, new
    unknown sender). Today the app shows one organization at a time.
13. Forwarding noise filter: show failures that receivers reported as
    forwarded or sent through a mailing list (the stored
    `override_reasons`) apart from real failures, so agencies do not
    chase false alarms or report spoofing that is not there.
14. Bulk onboarding: import client domains from a CSV, generate each
    domain's DMARC record, and track each domain on a progress board
    (record published, domain verified, reports arriving).
15. Fix instructions per sending service: recognise the email service
    behind a failing source from its IPs and DKIM selectors (builds on
    the sender inventory, item 2) and show the exact records to add,
    for example the CNAMEs and custom sending domain for Klaviyo.
    Needs a maintained catalog of email services.
16. Stream separation advisor: detect marketing and transactional mail
    sharing one domain and recommend a marketing subdomain (for example
    `news.example.com`), so a bad campaign cannot hurt invoices or
    password resets.
17. Notes on the pass-rate chart: agencies mark campaign sends and
    changes of email service; DNS changes are marked automatically.
    The notes explain dips in client reports.
18. Volume alerts: a sudden drop (the email service stopped sending or
    suspended the account) or a spike from new IPs (a likely spoofing
    campaign).
19. Account managers and client notes: assign an account manager to
    each client organization, keep notes per client (IT contact, email
    services used, policy stage), and filter by "my clients".
20. Re-billing support: usage per client organization, exportable so
    agencies can bill their clients, and a reseller price tier.
21. Lookalike domain monitoring: watch for newly registered domains
    that imitate a client's domain. Needs a new data source.

### 20.6 AI features

§1.3 lists "AI-based threat detection" as out of scope; these need
approval too.

-   Plain-English monthly client summary; chat over the organization's
    own data; root-cause explanations on alerts; drafting DNS-change
    requests. *The monthly summary, chat (Ask AI) and explanations of a
    domain and of a sending source were done 2026-12-25 (§1.2).
    Explanations on alerts and drafting DNS-change requests are not.*
-   Bring-your-own AI key per organization: encrypted at rest
    (reversible encryption, unlike the hashed secrets used elsewhere),
    never returned by the API, with a per-organization usage dashboard
    and spending cap. *Done for AI reply summaries 2026-12-23 (§1.2):
    encrypted with the mailbox keys, never returned, tested before it is
    saved, with an hourly safety limit. No usage dashboard or spending
    cap yet.*

### 20.7 Email transport

-   Outgoing: Linode blocks outbound SMTP ports 25, 465 and 587. Send
    through an HTTPS email API (recommended: Postmark) behind the
    existing `EmailSender` protocol in `backend/app/services/email.py`;
    keep SMTP as a fallback setting. The master inbox's IMAP mailboxes
    also send through their own SMTP servers on 465 or 587, so they
    need the block lifted (a Linode ticket; DEPLOYMENT.md section 13).
    Google and Microsoft mailboxes send over HTTPS.
-   Incoming: IMAP (port 993) is not blocked and stays for now. Later,
    replace it with the provider's inbound webhook through the
    `MailSource` interface (§7.4). This needs a provider-message-ID
    claim key in `email_ingestions`, and support replies move to the
    same webhook.

### 20.8 Services

Done-for-you DMARC setup and deliverability incident response, sold as
one-off work.
