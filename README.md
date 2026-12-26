# Inbox Fairy

A multi-tenant SaaS for collecting and analysing DMARC aggregate (RUA) reports.

> **Read [PROJECT_PLAN.md](PROJECT_PLAN.md) first.** It is the source of truth for scope,
> architecture, security rules and the phase checklist.

**Current phase:** Phases 0-8 done; production has run since 2026-12-06.
Features added outside the phase sequence are listed below.
[DEVELOPMENT.md](DEVELOPMENT.md) records what has been built, decisions made and open follow-ups.
Production deployment (Docker Compose, Nginx, Let's Encrypt) is in [DEPLOYMENT.md](DEPLOYMENT.md).

## Features

**For customers** (each organization, by role):

- **Domains:** add a domain to get its reporting address and DNS instructions (with a
  suggested DMARC record for domains that have none), check DNS, disable and re-enable a
  domain, and delete one permanently (owner only).
- **Path to `p=reject`** (each domain's page): a step-by-step guide from `p=none` to
  `p=reject`. It suggests the next record to publish once there are 14 days of reports,
  98% of the domain's own senders' mail passes DMARC and the last policy change has had
  two weeks to settle. Until then it says what is missing and lists the senders to fix
  first.
- **SPF and DKIM health** (each domain's page): every DNS check also checks SPF (the
  10-lookup limit, `+all`, broken includes) and the DKIM key of every selector seen in the
  last 30 days of reports (missing, revoked, weak or test keys). Each problem comes with
  what to fix in plain words.
- **Dashboard:** an authentication health rating (healthy, needs attention or at risk)
  with the pass rate and its trend, and a "Things to look at" list linking to what
  needs fixing (failing mail, domains waiting for DNS setup or reports, domains not
  enforcing DMARC). Also message volume over time, DKIM/SPF alignment, what receivers did
  with the mail (delivered, quarantined, rejected), how many domains enforce a policy,
  each domain's DNS, policy and pass rate, the top sending IPs and the newest reports.
  Pages you have already opened show their last data at once while fresh data loads.
- **Reports and analytics:** aggregate reports, sending sources and the ingestion log.
  Each sending IP is named after the service that sent from it (for example Google or
  SendGrid), from its reverse DNS.
- **TLS reports:** SMTP TLS reports (TLS-RPT) from receivers such as Google and Microsoft:
  how many connections to your mail servers were encrypted and, when not, why, in plain
  English. Publish the optional `_smtp._tls` record from the domain's setup page to get
  them.
- **Master inbox:** connect the organization's own mailboxes (Google or Microsoft sign-in,
  or any IMAP server with an app password) and work in all of them from one inbox, laid out
  like Outlook: folders, a message list grouped by date, a reading pane on the right, at
  the bottom or off, and Outlook's keyboard shortcuts. Read, search, sort and filter; mark,
  flag, delete, archive, move and report junk (also by right-click or drag and drop), which
  changes the real mailbox; write new mail, reply and forward, with rich text, attachments
  and a signature per mailbox; and optionally show each conversation as one row. The last
  90 days of every folder are copied, or only mail from a chosen day or from the moment of
  connecting; attachments are fetched when downloaded and never stored. Whoever connects a
  mailbox, and owners and admins, choose which members can read it.
- **AI** (off until an owner or admin turns it on under Settings → AI, with a switch for
  each use). It runs on Inbox Fairy's key, where every use counts toward the plan's AI uses
  a month, or on the organization's own Anthropic, OpenAI, xAI or Groq key:
  - **Reply summaries:** each new reply in an Inbox gets a one or two sentence summary and
    a label such as Interested or Meeting request, and the inbox can be filtered by label.
  - **Explanations:** "Explain with AI" on a domain's page explains its last 30 days in
    plain English: each problem with its likely cause and fix, and the next policy step.
    On a sending source's page it says whether the sender is yours, a forwarder or
    spoofing, and what to do. Each explanation is saved for every member until someone
    asks again.
  - **Ask AI:** questions about the organization's domains, senders and reports, answered
    from its own data through read-only lookups. The conversation is kept only in the
    browser tab.
  - **Monthly summary email:** early each month, owners and admins get each domain's
    numbers for the month before, with a short AI summary and what to do next.

  Analysts, admins and owners can ask for explanations and use Ask AI (30 AI requests an
  hour each); viewers read saved explanations. For DMARC data the AI gets only figures
  the app has worked out, never report files.
- **Team:** invite members and give them a role (see *Roles and access*).
- **Billing** (Settings → Billing): see the current plan and usage, pick a plan, apply a
  discount code, and pay through Razorpay in **rupees or dollars**, whichever the customer
  chooses. Switching plans credits the unused time of the current period (same currency
  only).
- **Updates:** news from the platform admin appears as a full-width coloured bar at the top
  of every page (red incident, amber maintenance, green new feature, blue info) until the
  user acknowledges it. The Updates page shows them as a board with "New" and
  "Acknowledged" columns.
- **Support chat:** a chat bubble in the bottom-right corner. The customer picks a topic,
  which opens a request (`REQ-n`) or a case (`CASE-n`). Messages are emailed to the
  support inbox; the team answers by replying to the email, and the reply appears in the
  chat. Replies are promised within 4 hours.
- **Danger zone** (owner only): audit log and ownership transfer.
- **Layout:** a flat, light header bar across the top (also on the platform admin
  pages). The side navigation groups its links (Monitor, Manage, Settings), has an
  organization switcher at the top and a highlight that slides to the current page, and
  collapses to an icon rail with the header button or **Ctrl+B**; the browser remembers
  the choice.
- **Light, dark or system theme:** switch with the theme button in the header; "system"
  follows the operating system and the choice is remembered.

**For the platform admin** (`/platform/...`, across all tenants):

- **Organizations and users:** create, suspend, reactivate and delete them, and manage
  membership.
- **Billing:** create and edit plans with a price in ₹, $ or both and their limits
  (domains, members, mailboxes, AI uses a month, messages per month, history), create and edit discount codes, and
  assign or cancel a plan for any organization.
- **Updates:** post, edit and delete updates for all users, and see how many have
  acknowledged each one and who hasn't.
- **Support:** every request and case with its status and reply-due time; overdue ones
  are flagged and the team gets one reminder email. Read conversations and close them.
- **Settings:** change the reporting address every customer publishes in the `rua=` of
  their DMARC and TLS records. Earlier addresses stay accepted and keep verifying domains,
  so reports keep arriving while customers update their DNS; their setup page tells them
  about the change. `REPORTING_LOCAL_PART` and `REPORTING_DOMAIN` only set the first
  address. Set Inbox Fairy AI's provider, model and API key: the key is tried on a sample
  email before it is saved, is never shown again, and replaces `AI_PLATFORM_*` from the
  environment.

**Production and operations** (Phase 8; how-to in [DEPLOYMENT.md](DEPLOYMENT.md)):

- **Deployment:** one Linux server with Docker Compose. Nginx serves HTTPS with a Let's
  Encrypt certificate that renews itself; database migrations run before the API starts;
  every service restarts on its own after a crash or reboot. The app refuses to start with
  placeholder or weak production secrets.
- **Monitoring:** JSON logs from every service, with secrets redacted and a request ID that
  links the Nginx and API lines. Prometheus and Grafana show a dashboard of API traffic,
  mailbox polling, the processing queue and DNS checks, and email alerts when the API,
  database or Redis is down, the mailbox stops being polled, or jobs get stuck or fail.
- **Backups:** a daily database dump plus the raw report files, each test-restored into a
  scratch database before it counts, kept 14 days, and a one-command restore.
- **Data retention:** raw report files are deleted after `RAW_REPORT_RETENTION_DAYS`
  (default 90); parsed reports and analytics stay.
- **Job recovery:** jobs whose worker died are re-queued automatically; failed jobs can be
  listed and retried safely from the server (see *Operator commands*).
- **Security:** per-IP rate limits in Nginx on top of the app's own limits, a
  Content-Security-Policy and other security headers, and a tenant isolation test suite
  that checks every API route against another organization's data.
- **Performance:** load-tested with 65,000 report records. Several fixes, including
  storing per-record pass flags and running several API processes (`API_WORKERS`),
  made the dashboard about 3x faster under load. A database restart gives a short
  "try again" (`503`) instead of errors.

## Layout

```text
backend/    FastAPI API, IMAP collector and Celery workers - Python 3.11+
frontend/   Next.js 16 dashboard - React, TypeScript, Tailwind, shadcn/ui, Recharts
deploy/     Production config: Nginx, Let's Encrypt, Prometheus, Grafana, backup scripts
docker-compose.yml        Local PostgreSQL 16 and Redis 7 (development)
docker-compose.prod.yml   The production stack (see DEPLOYMENT.md)
.env.example              Development configuration template (copy to .env)
.env.production.example   Production configuration template
```

## Roles and access

Four roles live in `organization_members.role`. They are **per organization**, so the same
person can be an owner in one and a viewer in another.

| Role | Can do |
| ---- | ------ |
| `viewer`  | Read-only: dashboard, domains, reports, sending sources, and the mail of mailboxes shared with them. |
| `analyst` | Everything a viewer can, plus running a DNS check, connecting mailboxes, marking, moving, deleting, writing and replying to mail in the mailboxes they can read, and asking for AI explanations and using Ask AI. |
| `admin`   | Everything an analyst can, plus managing domains, members, who can read each mailbox, and AI settings - but never owners. |
| `owner`   | Everything: rename the organization, transfer ownership, view the audit log, delete a domain permanently. |

Two rules cut across all of them:

- Admins cannot grant, change or remove the owner role.
- An organization always keeps at least one owner; removing or demoting the last one
  returns `409`.

Roles are defined in [backend/app/services/permissions.py](backend/app/services/permissions.py)
and enforced on every request by the backend. The frontend copy in
[frontend/lib/permissions.ts](frontend/lib/permissions.ts) only hides controls - it is not
what protects anything.

**Platform admin is separate.** `users.is_platform_admin` is a boolean on the user, not a
role, and belongs to no organization. It grants `/platform/...`, which manages every
organization and user across all tenants. It can only be granted from a shell on the
server, never over HTTP:

```bash
python -m app.cli grant-platform-admin you@example.com
```

## Operator commands

Run from `backend/` with the venv active (in production:
`docker compose ... exec api python -m app.cli ...`):

| Command | What it does |
| ------- | ------------ |
| `grant-platform-admin EMAIL` / `revoke-platform-admin EMAIL` | Give or take platform admin access |
| `list-platform-admins` | List platform admins |
| `failed-jobs [--error-code CODE]` | Failed report-processing jobs, grouped by error, with the latest ones |
| `retry-jobs (--error-code CODE \| JOB_ID ...)` | Re-queue failed jobs; safe to repeat |
| `rotate-mailbox-keys` | Re-encrypt saved mailbox sign-ins and AI keys with the first `MAILBOX_ENCRYPTION_KEYS` key ([DEPLOYMENT.md](DEPLOYMENT.md), section 13) |

## Prerequisites

- Python 3.11+
- Node.js 22.12+ and npm (22.11 works, but some tooling warns; see DEVELOPMENT.md Phase 7)
- Docker Desktop (with Docker Compose v2)

## First-time setup

All commands run from the repository root. Windows examples use Git Bash; PowerShell
equivalents are noted where they differ.

### 1. Configuration

```bash
cp .env.example .env
```

Edit `.env` and replace every `replace-me` value. Use the **same** password in
`POSTGRES_PASSWORD` and in `DATABASE_URL`. Generate secrets with:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
```

`.env` is gitignored - never commit it.

**Support chat (optional):** set `SUPPORT_EMAIL_ADDRESS` (where the team gets messages)
and the `SUPPORT_IMAP_*` login for the mailbox replies go to (`SUPPORT_REPLY_ADDRESS`,
default the same). Email replies reach the chat only while the Celery worker **and** beat
are running (see *Background services*): beat checks the mailbox every minute and the
worker reads it. Only **unread** emails are picked up, so don't open a reply in that
mailbox before it has reached the chat (mark it unread again if you did). Reply from an
address other than `SMTP_FROM_ADDRESS`; mail from that address is treated as the app's
own notification and ignored.

**Online payments (optional):** set `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET` and
`RAZORPAY_WEBHOOK_SECRET`. Leave them empty to turn payments off: free plans and plans an
admin assigns still work. Use test keys in development. Payments in dollars need
**International payments** enabled on the Razorpay account. Webhook setup is in
[DEVELOPMENT.md](DEVELOPMENT.md) (*Razorpay payments*, Configuration).

**Master inbox (optional):** set `MAILBOX_ENCRYPTION_KEYS` (`.env.example` shows how to
make a key) so organizations can connect mailboxes. "Connect with Google" appears once a
client is saved under Platform → Settings → Google APIs or `GOOGLE_OAUTH_CLIENT_*` is set,
and "Connect with Microsoft" once an app is saved under Platform → Settings → Microsoft
Entra or `MICROSOFT_OAUTH_CLIENT_*` is set. App setup is in
[DEPLOYMENT.md](DEPLOYMENT.md) section 13; for development, register
`http://localhost:3000/api/v1/inbox/oauth/google/callback` (or `.../microsoft/callback`) as
the redirect URI. AI with Inbox Fairy's key needs a key saved under Platform →
Settings, or `AI_PLATFORM_API_KEY`; organizations' own keys work without either. Mail is copied only while the mailsync worker and
beat run (see *Background services*).

Keep `127.0.0.1` (not `localhost`) as the host in `DATABASE_URL` and `REDIS_URL`. On
Windows, `localhost` tries IPv6 first, and the connection hangs because the containers
only listen on IPv4.

### 2. Start PostgreSQL and Redis

```bash
docker compose up -d
docker compose ps        # both services should become "healthy"
```

### 3. Backend

```bash
cd backend
python -m venv .venv
source .venv/Scripts/activate     # PowerShell: .venv\Scripts\Activate.ps1   macOS/Linux: source .venv/bin/activate
pip install -e ".[dev]"
alembic upgrade head              # create/upgrade the database schema
uvicorn app.main:app --reload --port 8000
```

- Liveness: <http://localhost:8000/api/v1/health>
- Readiness (checks PostgreSQL + Redis): <http://localhost:8000/api/v1/health/ready>
- API docs (development only): <http://localhost:8000/docs>

**Trying the auth API locally:** `POST /api/v1/auth/register`, then open the newest file
in `data/outbox/` (development writes emails there when `SMTP_HOST` is empty). It's a
standard `.eml` file, so open it in a mail client or decode it. The body is
quoted-printable, so a raw `token=3D...` means the token starts after `3D`. Then call
`POST /api/v1/auth/verify-email` with the token and `POST /api/v1/auth/login`.
State-changing requests need the `X-CSRF-Token` header (value from the login response
or the `dmarc_csrf` cookie).

### 4. Frontend

In a second terminal:

```bash
cd frontend
npm install
npm run dev
```

Open <http://localhost:3000>, create an account and verify it with the link from
`data/outbox/` (see above). Signing in after that prompts you to name your organization
(registration no longer asks for one). Then add a domain to get its reporting address
and DNS instructions.

The browser only ever talks to the Next.js server. Next.js forwards `/api/*` to FastAPI,
so session cookies stay first-party and no CORS setup is needed. The target is
`API_INTERNAL_URL` (default `http://127.0.0.1:8000`). Next.js reads it from
`frontend/.env.local` or the environment, not from the root `.env`. In production, Nginx
sends `/api/*` straight to FastAPI instead.

### 5. Background services

Optional for most UI work, but **required** for the master inbox, support chat replies,
scheduled DNS rechecks, naming sending IPs, overdue-support reminders, re-sending stuck report jobs and
deleting expired raw files. Run each in its own terminal from `backend/` with the venv
active:

```bash
# Celery worker: DNS checks, naming sending IPs and re-sending undispatched jobs
celery -A app.workers.celery_app worker -Q default -l info -P solo   # -P solo is required on Windows

# Celery worker: report parsing (separate queue so parsing can be scaled on its own)
celery -A app.workers.celery_app worker -Q parsing -l info -P solo

# Celery worker: master inbox mailbox sync, flags, Sent copies, AI reply summaries and
# the monthly AI summary emails (production runs it with -P threads -c 8)
celery -A app.workers.celery_app worker -Q mailsync -l info -P solo

# Celery beat: the schedule (DNS rechecks, sender naming, job re-dispatch, support
# replies and reminders, mailbox syncs, monthly AI summaries, raw file and copied mail
# retention)
celery -A app.workers.celery_app beat -l info

# Mailbox collector: needs IMAP_HOST, IMAP_USERNAME and IMAP_PASSWORD in .env
python -m app.ingestion.collector
```

Run only one API dev server: on Windows a second `uvicorn --port 8000` can bind the same
port, and requests then reach either one at random (a stale one answers `404` for newer
routes). `netstat -ano | findstr :8000` shows who is listening.

Parse jobs go to the `parsing` queue. On Linux, drop `-P solo` so the parser time limit
(120 s) is enforced. `-P solo` is only needed on Windows, where time limits don't apply.

**Mailbox requirements** (production): a mailbox used *only* for reports (the collector
marks messages as read), IMAP over TLS on port 993, delivery of the reporting address into
it (and of earlier ones, including the `reports+<tag>@<REPORTING_DOMAIN>` addresses issued
before there was one shared address), and a provider that adds the envelope recipient in
the header named by `IMAP_RECIPIENT_HEADER`. Before changing the address under
Platform → Settings, make sure the new one delivers to this mailbox. Details are in
[DEVELOPMENT.md](DEVELOPMENT.md) under Phase 4.

## Database migrations

Every schema change goes through Alembic. Never use `Base.metadata.create_all()`.
Migrations live in `backend/app/database/migrations/versions/`. Run these from `backend/`:

```bash
alembic upgrade head                              # apply all migrations
alembic revision --autogenerate -m "describe change"   # after editing models; review the file!
alembic check                                     # fails if models and migrations differ
alembic downgrade -1                              # roll back one migration (development)
alembic current                                   # show the applied revision
```

`alembic.ini` contains no credentials. The database URL comes from `DATABASE_URL` in `.env`.

## Checks

Backend (from `backend/`, venv active):

```bash
pytest                 # tests (database tests need `docker compose up -d`)
ruff check .           # lint
ruff format --check .  # formatting
mypy app               # type check
```

The suite includes a tenant isolation check (`tests/test_tenant_isolation.py`) that calls
every API route as another organization; a new route that it can't cover makes it fail.

Database tests create a temporary `dmarc_test` database on the same server and drop it
afterwards. Your development database is never touched. If PostgreSQL isn't running,
those tests are skipped. Set `REQUIRE_DATABASE=1` (e.g. in CI) to make that a failure,
so a run can't look green just because the database was down:

```bash
REQUIRE_DATABASE=1 pytest
```

Live Razorpay payment test (from `backend/`, venv active). Unlike `pytest`, this one
uses your running dev stack and **dev database**: it creates a throwaway user,
organization and ₹1 plan, pays through Razorpay's real Checkout in test mode, checks the
result, and deletes everything it created. It needs the API and frontend running,
Razorpay **test** keys in `.env` (it refuses live keys), and the `agent-browser` CLI:

```bash
python -m scripts.razorpay_live_test   # 2-3 minutes; PASSED / FAILED + screenshot
```

Frontend (from `frontend/`):

```bash
npm test             # component tests (Vitest + Testing Library, API mocked)
npm run lint
npm run typecheck
npm run build
```

## Stopping

```bash
docker compose down        # keeps data volumes
docker compose down -v     # also deletes local database and Redis data
```
