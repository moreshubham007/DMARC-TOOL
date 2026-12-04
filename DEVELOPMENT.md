# Development Log

Record of what has been built, per phase, and the decisions made along the way.

- [PROJECT_PLAN.md](PROJECT_PLAN.md) is the source of truth for scope and requirements.
- [README.md](README.md) explains how to run the project.
- This file records *what was actually done*: implementation notes, deviations from the
  plan, verification results and open follow-ups. Add a section when a phase is completed
  or materially changed.

## Phase status

| Phase | Name                                 | Status      | Completed  |
| ----- | ------------------------------------ | ----------- | ---------- |
| 0     | Repository and local environment     | Done        | 2026-12-04 |
| 1     | Database foundation                  | Done        | 2026-12-04 |
| 2     | Authentication and SaaS tenancy      | Next        |            |
| 3     | Domain onboarding and DNS            | Services done; API waits for Phase 2 | 2026-12-04 |
| 4     | Central mailbox and ingestion        | Done (simulated mailbox) | 2026-12-04 |
| 5     | Parser and normalized report storage | Not started |            |
| 6     | Analytics APIs                       | Not started |            |
| 7     | Frontend dashboard                   | Not started |            |
| 8     | Production hardening                 | Not started |            |

---

## Phase 0: Repository and local environment

**Status:** Done (2026-12-04)

### What was built

| Area           | Files                                                                                          | Notes                                                                                                                               |
| -------------- | ---------------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------------------------------------------------- |
| Git            | `.git/`, [.gitignore](.gitignore)                                                              | Repo rooted at `DMARC-TOOL/`, default branch `main`. Ignores `.env*` (except `.env.example`), venvs, `node_modules`, build output, `data/`, `storage/`, `*.eml`. |
| Configuration  | [.env.example](.env.example)                                                                   | Placeholders only. Local `.env` holds random development secrets and is gitignored.                                                |
| Infrastructure | [docker-compose.yml](docker-compose.yml)                                                       | PostgreSQL 16 and Redis 7 (append-only persistence), health checks, named volumes, ports bound to `127.0.0.1` only.                 |
| Backend        | [backend/pyproject.toml](backend/pyproject.toml), [backend/app/](backend/app/)                 | FastAPI app factory, pydantic-settings config, SQLAlchemy engine and session dependency, versioned router under `/api/v1`.          |
| Health checks  | [backend/app/api/v1/health.py](backend/app/api/v1/health.py)                                   | `GET /api/v1/health` (liveness, no dependencies) and `GET /api/v1/health/ready` (PostgreSQL and Redis; returns 503 if either fails). |
| Backend tests  | [backend/tests/test_health.py](backend/tests/test_health.py)                                   | Liveness, readiness success, readiness failure → 503.                                                                               |
| Frontend       | [frontend/](frontend/)                                                                         | Next.js 16 App Router, TypeScript, Tailwind 4. Placeholder home page that shows whether the API is reachable.                       |
| Docs           | [README.md](README.md), this file                                                              | Setup, run, check and stop commands.                                                                                                |

The empty backend packages from plan §11 exist as placeholders: `schemas/`, `services/`,
`ingestion/`, `parser/`, `workers/` and `database/models/`. The frontend has `components/`,
`features/` and `hooks/` folders (kept in Git with `.gitkeep`) plus `lib/api.ts`.

### Tooling and versions

| Component           | Version      |
| ------------------- | ------------ |
| Python              | 3.11.9       |
| FastAPI             | 0.165.1      |
| Uvicorn             | 0.55.0       |
| Pydantic / settings | 2.14.4 / 2.16.4 |
| SQLAlchemy          | 2.1.9        |
| Alembic             | 1.20.1 (installed, not configured until Phase 1) |
| psycopg             | 3.3.9        |
| redis-py            | 8.2.0        |
| pytest / ruff / mypy | 9.2.0 / 0.17.6 / 2.4.1 |
| Node.js / npm       | 22.11.0 / 10.2.5 |
| Next.js / React     | 16.5.0 / 19.3.1 |
| TypeScript          | 5.9.3        |
| Tailwind CSS        | 4.3.3        |
| PostgreSQL (image)  | 16.16        |
| Redis (image)       | 7.4.12       |

**Linting and type checks**

- Backend:
  - ruff with rule sets `E`, `F`, `I`, `B`, `UP`, `S` (bandit security rules) and `ASYNC`.
  - `ruff format` for formatting.
  - mypy in strict mode with the pydantic plugin.
- Frontend:
  - ESLint (`eslint-config-next`).
  - `npm run typecheck` runs `tsc --noEmit`.

### Verification results (2026-12-04)

| Check                                    | Result                                             |
| ---------------------------------------- | -------------------------------------------------- |
| `pytest`                                 | 3 passed                                           |
| `ruff check .` / `ruff format --check .` | Clean                                              |
| `mypy app` (strict)                      | No issues in 16 files                              |
| `npm run lint` / `npm run typecheck`     | Clean                                              |
| `npm run build`                          | Success; `/` is partially prerendered              |
| `docker compose up -d --wait`            | `postgres` and `redis` both healthy                |
| `GET /api/v1/health`                     | `200 {"status":"ok"}`                              |
| `GET /api/v1/health/ready`               | `200 {"status":"ok","database":"ok","redis":"ok"}` |
| Frontend `GET /`                         | `200`, renders "API: reachable"                    |
| `git add --dry-run`                      | No `.env`, `.venv`, `node_modules` or `.next`      |

### Decisions and deviations from the plan

None of these change the architecture. They are recorded so later phases don't undo them
by accident.

1. **Repository root.** Plan §11 shows a top folder named `dmarc-analyzer/`. The existing
   `DMARC-TOOL/` folder is the monorepo root instead of nesting another folder.
2. **`DATABASE_URL` host.** Plan §15 uses host `postgres`, which only resolves inside
   Docker. In Phase 0 the API runs on the host, so `.env.example` uses `127.0.0.1`. Use
   `postgres` and `redis` as hosts once the API runs in a container (Phase 8).
   *Changed in Phase 1:* this was originally `localhost`. On this Windows machine
   `localhost` tries IPv6 `::1` first, and that attempt hangs until timeout because the
   containers only listen on IPv4.
3. **Extra environment variables.** The plan's variables are kept and these are added:
   - `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_DB`, used by Docker Compose.
   - `NEXT_PUBLIC_API_BASE_URL`, used by the frontend.

   Compose refuses to start if the `POSTGRES_*` values are missing, so there are no
   built-in default credentials.
4. **Two health endpoints.** Plan §19 asks for a health endpoint and a database
   connectivity check. They are split into liveness (`/health`) and readiness
   (`/health/ready`), so container orchestration can tell "process up" apart from
   "dependencies reachable".
5. **Dependencies added only when needed.** Celery, parsedmarc, dnspython, Argon2,
   shadcn/ui and Recharts are not installed yet. Each is added in the phase that first
   uses it (plan §16: "Do not add unnecessary dependencies").
6. **Next.js 16 Cache Components.** The scaffold enables `cacheComponents`, which forbids
   route options like `export const dynamic`. Data needed at request time must be fetched
   inside a `<Suspense>` boundary. The home page shows the pattern. Read
   `frontend/node_modules/next/dist/docs/` before writing Next.js code, as the generated
   [frontend/AGENTS.md](frontend/AGENTS.md) advises.
7. **`turbopack.root` is pinned** in [frontend/next.config.ts](frontend/next.config.ts).
   Without it, Next.js picked up an unrelated `package-lock.json` from the user's home
   folder.
8. **Production hardening already in place:**
   - API docs (`/docs`, `/openapi.json`) are turned off when `APP_ENV=production`.
   - CORS only allows the origins configured in `cors_origins` (default
     `http://localhost:3000`).
   - Readiness-check failures are logged without exception details, because database
     connection errors can include the connection string.

### Known issues and follow-ups

- [ ] **No commit yet.** Phase 0 files are untracked (Phase 1 was built on top without a
  commit; see Phase 1 follow-ups).
- [ ] **Stray Git repository in `C:\Users\Shubham`.** It sits above this project. It
  doesn't affect this repo, but it should be checked and removed if it wasn't created on
  purpose.
- [ ] **Test-client warning.** Starlette warns that using `httpx` with its test client is
  deprecated. The tests still pass. Revisit when upgrading test dependencies.
- [ ] **No Prettier in the frontend.** Only ESLint is set up. Decide whether to add
  Prettier when real UI work starts (Phase 7).
- [ ] **No CI pipeline.** The checks run locally only. Consider adding CI before the
  codebase grows.
- [ ] **Phase 0 Docker scope.** Only PostgreSQL and Redis run in Docker. Images for the
  API, collector, workers and frontend are Phase 8 work.

---

## Phase 1: Database foundation

**Status:** Done (2026-12-04)

### What was built

| Area             | Files                                                                                         | Notes                                                                                                         |
| ---------------- | --------------------------------------------------------------------------------------------- | ------------------------------------------------------------------------------------------------------------- |
| Base and mixins  | [models/base.py](backend/app/database/models/base.py)                                         | Shared `Base`; constraint naming convention; `str_enum()` helper; mixins for UUID primary key, `created_at`/`updated_at` and tenant (`organization_id`). |
| Enums            | [models/enums.py](backend/app/database/models/enums.py)                                       | All status/role/result values as `StrEnum`.                                                                   |
| Tenancy          | [models/tenancy.py](backend/app/database/models/tenancy.py)                                   | `organizations`, `users`, `organization_members`.                                                             |
| Domains and DNS  | [models/domain.py](backend/app/database/models/domain.py)                                     | `domains`, `reporting_endpoints`, `dns_checks`.                                                               |
| Ingestion        | [models/ingestion.py](backend/app/database/models/ingestion.py)                               | `mailbox_accounts`, `email_ingestion`, `attachments`, `processing_jobs`.                                      |
| Reports          | [models/report.py](backend/app/database/models/report.py)                                     | `dmarc_reports`, `dmarc_records`, `auth_results`.                                                             |
| Audit            | [models/audit.py](backend/app/database/models/audit.py)                                       | `audit_logs`.                                                                                                 |
| Sessions         | [database/session.py](backend/app/database/session.py)                                        | `get_db()` FastAPI dependency; `session_scope()` commit/rollback context for workers and scripts.             |
| Alembic          | [alembic.ini](backend/alembic.ini), [migrations/env.py](backend/app/database/migrations/env.py) | URL comes from settings, never from the ini file. Types are compared during autogenerate. Migration files are date-prefixed. Ruff formats and lints each generated file. |
| Initial migration | [versions/…_initial_schema.py](backend/app/database/migrations/versions/2026_12_04_0642-a4a5646ac91c_initial_schema.py) | Revision `a4a5646ac91c`: all 14 tables. Autogenerated, then reviewed by hand.                                 |
| Tests            | [tests/conftest.py](backend/tests/conftest.py), [test_migrations.py](backend/tests/test_migrations.py), [test_schema_constraints.py](backend/tests/test_schema_constraints.py), [test_model_conventions.py](backend/tests/test_model_conventions.py) | See *Verification* below.                                                                                     |

### How tenant isolation is enforced in the schema

- Every customer-owned table has `organization_id`. The exceptions:
  - `organizations`, `users` and `mailbox_accounts` are global.
  - `organization_members` links users to organizations.
- Each table that other tenant rows point at declares `UNIQUE (organization_id, id)`.
  These parents are `domains`, `reporting_endpoints`, `email_ingestion`, `attachments`,
  `dmarc_reports` and `dmarc_records`.
- A child row references its parent through a **composite** foreign key on
  `(organization_id, parent_id)`. So the database itself rejects, for example:
  - a reporting endpoint for another tenant's domain;
  - a record attached to another tenant's report.
- A static test fails if a future table links two tenant tables without such a composite
  FK.
- All foreign keys are `ON DELETE RESTRICT`. Deleting an organization or domain that still
  has data fails, so history can't be lost through cascading deletes. Deletion will be an
  explicit retention workflow later (plan §5.3).

### Key constraints

| Purpose                     | Constraint                                                                                                |
| --------------------------- | --------------------------------------------------------------------------------------------------------- |
| Report deduplication (§5.4) | `uq_dmarc_reports_identity` on (organization, domain, reporter_org, external_report_id, date_begin, date_end). The attachment isn't part of the key, so the same report arriving in a different email is still a duplicate. |
| IMAP idempotency            | Unique (mailbox, folder, UIDVALIDITY, UID) on `email_ingestion`.                                          |
| Attachment idempotency      | Unique (ingestion_id, sha256).                                                                            |
| One active reporting address | Partial unique index on `reporting_endpoints(domain_id) WHERE status = 'active'`. Rotated addresses stay as `revoked`, and `revoked_at` is required exactly when the status is `revoked`. |
| Token storage               | `recipient_token_hash` must be 64 lowercase hex characters and is unique. A raw token can't be stored by mistake. |
| Normalization               | `domains.domain_name` and `users.email` must be lowercase.                                                |
| Ranges and shapes           | `pct` between 0 and 100; `message_count >= 0`; `date_end >= date_begin`; IMAP port range; DKIM-only `selector` and SPF-only `scope`. |
| Enums                       | Stored as VARCHAR with a named CHECK constraint (e.g. `ck_organization_members_role`).                    |

### Decisions and deviations from the plan

1. **Enums use VARCHAR plus CHECK, not PostgreSQL `ENUM` types.** Adding a value later is
   then a simple constraint change in a migration, and constraint names stay predictable.
2. **The external report ID column is `dmarc_reports.external_report_id`.** Plan §5.1
   calls both this column and `dmarc_records`' parent reference `report_id`. To avoid that
   clash, `dmarc_records.report_id` is the FK to `dmarc_reports.id`.
3. **`email_ingestion.organization_id` and `reporting_endpoint_id` can be null.** Until the
   recipient token is matched, the tenant is unknown. A CHECK requires both to be null or
   both set, and a composite FK ties them together.
4. **Attachments always belong to a tenant** (`organization_id` NOT NULL). Unmatched mail
   is quarantined at ingestion level (plan §7.2, step 6) before attachments are
   extracted. The composite FK prevents attachment rows on unmatched ingestions.
5. **The raw recipient address is not stored**, because it contains the token. Only the
   matched `reporting_endpoint_id` is kept.
6. **`organization_id` was added to `auth_results`.** Plan §5.1 doesn't list it there. It
   was added so the whole report → record → auth result chain is tenant-checked by the
   database.
7. **Reporter results and our own analysis are kept separate (§8.3).**
   - `eval_dkim` and `eval_spf` store what the reporter put in `<policy_evaluated>`.
   - `derived_dmarc_pass` and `auth_results.aligned` are worked out by the app.
8. **`mailbox_accounts.credential_ref` holds only a reference** to a secret, for example
   an environment variable or secret-store key, never the credential. Encrypting
   credentials at rest is Phase 4 work.
9. **Audit logs:** `organization_id` is null for account-level events, `actor_user_id` is
   null for system actions, and context goes in `details` (JSONB). The name `metadata` is
   reserved by SQLAlchemy.
10. **No ORM `relationship()`s yet.** Queries will use explicit, tenant-scoped joins.
    Relationships will be added in the phase that needs them, with `foreign_keys` set
    explicitly because of the composite FKs.
11. **Domain IDNA normalization isn't implemented yet.** The database only enforces
    lowercase. Full IDNA normalization belongs to Phase 3 (domain input validation), and
    email normalization to Phase 2.

### Verification results (2026-12-04)

| Check                                    | Result                                                    |
| ---------------------------------------- | --------------------------------------------------------- |
| `pytest`                                 | 35 passed: 3 health, 3 migration, 6 convention and 23 database constraint tests |
| Migration: empty → head → base → head    | Pass (`test_upgrade_downgrade_roundtrip`)                 |
| Models vs migration                      | No differences (`test_models_match_migrations`, `alembic check`) |
| Cross-tenant FK rejection                | Pass: endpoint→domain, report→domain, record→report, ingestion→endpoint, attachment→unmatched ingestion |
| `ruff check .` / `ruff format --check .` | Clean                                                     |
| `mypy app` (strict)                      | No issues in 25 files                                     |
| Dev database                             | `alembic current` = `a4a5646ac91c (head)`, 14 tables      |

### Known issues and follow-ups

- [ ] **Nothing is committed yet** (Phase 0 and Phase 1 files).
- [ ] **Row-Level Security (plan §4.3, defense in depth) isn't enabled.** Consider it once
  Phase 2 defines how the current organization is passed to the database session.
- [ ] **Plan §11 lists `docs/database.md`, which doesn't exist yet.** This section covers
  the schema for now. Split it out when the `docs/` folder is created.
- [ ] **Audit logs can still be updated or deleted by the app's database role.** A trigger
  or separate privileges to make them append-only belong to Phase 8 (restrict database
  privileges).

---

## Phase 3: Domain onboarding and DNS

**Status:** Service layer done (2026-12-04). The HTTP endpoints in plan §9 ("Domains and
DNS") wait for Phase 2.

### Why the API endpoints are not built yet

Phase 3 was started before Phase 2, at the product owner's request. Every Phase 3
endpoint needs an authenticated user and a current organization, and the plan forbids
placeholder security controls. So this phase delivers the complete, tenant-scoped
**service layer** with tests. The routes become thin wrappers once Phase 2 exists:

| Planned endpoint                                   | Service function                                |
| -------------------------------------------------- | ----------------------------------------------- |
| `POST /domains`                                    | `domain_service.add_domain`, then queue `dns_check_domain` |
| `GET /domains`, `GET /domains/{id}`                | `list_domains`, `get_domain`                    |
| `POST /domains/{id}/dns-check`                     | queue `dns_check_domain` (Celery)               |
| `GET /domains/{id}/dns-checks`                     | `list_dns_checks`                               |
| `GET /domains/{id}/reporting-setup`                | `get_reporting_setup`                           |
| `POST /domains/{id}/reporting-endpoint/rotate`     | `rotate_reporting_endpoint`                     |
| `DELETE /domains/{id}`                             | not built: needs the retention workflow (§5.3)  |

### What was built

| Area                | Files                                                                          | Notes |
| ------------------- | ------------------------------------------------------------------------------ | ----- |
| Domain names        | [services/domain_names.py](backend/app/services/domain_names.py)               | Trims input, removes a trailing dot, converts IDN names to lowercase IDNA A-labels, checks label syntax. Rejects URLs, email addresses, wildcards, `_` labels, IP addresses, single-label and numeric-TLD names. |
| Reporting tokens    | [services/reporting_tokens.py](backend/app/services/reporting_tokens.py)       | 160-bit token; address `reports+<token>@<REPORTING_DOMAIN>`; only the SHA-256 is stored. |
| DMARC records       | [services/dns/dmarc_record.py](backend/app/services/dns/dmarc_record.py)       | RFC 7489 parser: tags, rua/ruf URIs with size limits, missing `p` with valid `rua` treated as `p=none`, duplicate tags and invalid values rejected, unknown tags kept as warnings. |
| DNS lookups         | [services/dns/resolver.py](backend/app/services/dns/resolver.py)               | dnspython, read-only. Missing (NXDOMAIN or no answer), timeout and server failure are reported separately. |
| DNS checks          | [services/dns/checks.py](backend/app/services/dns/checks.py)                   | `_dmarc` result: valid, missing, malformed, multiple, timeout or error. Also the external reporting authorization check. |
| Setup instructions  | [services/dns/instructions.py](backend/app/services/dns/instructions.py)       | Suggested record that never touches the policy (see below). |
| Domain service      | [services/domain_service.py](backend/app/services/domain_service.py)           | Add, rotate, DNS check (writes history and updates domain state), setup data, recheck list. |
| Audit               | [services/audit.py](backend/app/services/audit.py)                             | `domain.created`, `reporting_endpoint.rotated`. |
| Scheduled rechecks  | [workers/tasks.py](backend/app/workers/tasks.py), [workers/celery_app.py](backend/app/workers/celery_app.py) | Celery beat runs `schedule_dns_rechecks` every `DNS_RECHECK_INTERVAL_MINUTES` (default 6 h), which queues one `dns_check_domain` per domain that isn't disabled. |

### Domain status rules

- `pending` → `active` when **all** of these hold:
  - exactly one valid DMARC record is published;
  - its `rua` contains the domain's *current* reporting address;
  - the authorization record resolves.
- A **definite** failure sets the domain back to `pending`: record missing, malformed,
  duplicated, or our address not in it.
- A **timeout or DNS server error** changes nothing. The last observed policy and the
  status are kept, so a DNS hiccup never makes a working domain look broken.
- Rotating the address sets an `active` domain back to `pending`, because DNS still holds
  the old address.
- The setup data separates **"DNS record detected"** from **"reports received"** (at
  least one email for the domain was accepted), as plan §10 requires.

### DNS safety (plan §6.2)

- **Nothing writes to DNS.** The resolver is read-only, and the only output is an
  instruction for the customer.
- **The suggested record keeps every existing tag exactly as written** (`p`, `sp`, `pct`,
  `adkim`, ...). It only changes `rua`: existing destinations stay, and our address is
  added. Old addresses of ours from before a rotation are replaced.
- **No full record is suggested when:**
  - the current record is malformed or there are several of them, because a generated
    replacement could quietly weaken the policy the customer intended;
  - DNS couldn't be read.

  In those cases the instruction explains what to fix.
- **When no record exists**, the suggestion is `v=DMARC1; p=none; rua=mailto:...`.
  That's monitoring only; nothing is downgraded because there was no policy.
- **Timing:** instructions mention DNS caching (TTL) and that reports arrive about a day
  later. They never promise immediate results.

### Decisions and deviations from the plan

1. **Tokens are derived, not stored. ⚠ Please confirm.** The plan says to store *only* a
   hash of the token (§6.1). It also requires showing the address again later
   (`GET /reporting-setup`). With only a hash, the address could never be shown again.
   - **How it works:** token = `HMAC-SHA256(REPORTING_TOKEN_SECRET, endpoint_id)`,
     truncated to 160 bits and encoded as lowercase base32. The database still holds
     only `SHA-256(token)`.
   - **Rotation:** a new endpoint ID gives an unrelated token, and the old endpoint is
     revoked.
   - **Trade-offs:**
     - Anyone with `REPORTING_TOKEN_SECRET` and database read access can compute every
       address, so the secret must be stored like other production secrets.
     - Changing the secret changes every displayed address. Already-published addresses
       keep resolving, because lookup goes by stored hash, but the UI would show new ones.
   - **Alternative:** show the address only once, like an API key. That's simpler, but
     customers come back to the setup page often.
   - **Security note:** each address is published in the customer's public DMARC record
     anyway. The token's job is to make addresses unguessable *before* they are
     published, and to route mail. It isn't a secret once DNS is set up.
2. **Who publishes the authorization record. ⚠ This corrects plan §6.3.** The plan says
   "the customer may need to publish" `example.com._report._dmarc.reports.example-saas.com`.
   Under RFC 7489 §7.1 that record lives in the **report destination's** zone, which is
   *our* reporting domain. Customers can't publish it.
   - **What the code does:** the instructions mark it as published by the platform.
   - **Recommended operation:** publish one wildcard record,
     `*._report._dmarc.<REPORTING_DOMAIN> TXT "v=DMARC1"`, which authorizes every
     customer domain at once.
   - **Plan text:** §6.3 still has the old wording. Change it if you agree.
3. **The token is base32, not mixed-case base64.** Some mail systems change the case of
   the local part, and base32 survives that.
4. **Scheduled checks receive only (organization_id, domain_id).** The task re-checks
   that the pair belongs together before doing any DNS work (`NotFoundError`, then skip).
5. **Domains of other tenants look missing.** Accessing another tenant's domain raises
   `NotFoundError`, exactly like a missing one, so other tenants' domains aren't revealed.

### Verification (2026-12-04)

| Check                                          | Result |
| ---------------------------------------------- | ------ |
| Unit tests: [test_phase3_units.py](backend/tests/test_phase3_units.py) | Normalization (19 cases), tokens, DMARC parser (12 cases), DNS outcome classification, dnspython exception mapping, suggestion safety rules |
| Database tests: [test_domain_service.py](backend/tests/test_domain_service.py) | Tenant link, duplicates, rotation, cross-tenant access → NotFound (no DNS work done), verification, policy kept, timeout keeps state, record removal, re-verification after rotation |
| Live DNS smoke test                            | `google.com` and `example.com`: valid, `p=reject`. Nonexistent domain: missing. Authorization for the placeholder reporting domain: missing (expected) |

### Known issues and follow-ups

- [ ] **API endpoints:** add them in or right after Phase 2. They're thin wrappers over
  the service functions above.
- [ ] **Confirm decisions 1 and 2**, and update plan §6.1 and §6.3 to match.
- [ ] **Operations:** publish the wildcard authorization record for the real
  `REPORTING_DOMAIN`.
- [ ] **Domains without their own `_dmarc` record** fall back to their organizational
  domain's policy (RFC 7489 §6.6.3). We show them as "missing". Showing the inherited
  policy needs a Public Suffix List lookup. Not in v1 scope.
- [ ] **Domain deletion/disable (`DELETE /domains/{id}`)** waits for the retention
  workflow.

---

## Phase 4: Central mailbox and ingestion

**Status:** Done (2026-12-04) and verified against a simulated mailbox. **Not yet run
against a real IMAP provider.**

### What was built

| Area               | Files                                                                         | Notes |
| ------------------ | ----------------------------------------------------------------------------- | ----- |
| Source interface   | [ingestion/source.py](backend/app/ingestion/source.py)                        | `MailSource` protocol (§7.4), so an inbound webhook can replace IMAP later. |
| IMAP               | [ingestion/imap_source.py](backend/app/ingestion/imap_source.py)              | TLS only, with certificate and hostname checked. Messages are found with `UID SEARCH UNSEEN` and read with `BODY.PEEK[]`, which doesn't mark them read. Size is checked before download. Processed messages are flagged `\Seen`. |
| Mailbox config     | [ingestion/mailbox.py](backend/app/ingestion/mailbox.py)                      | `mailbox_accounts` row created from settings. Stores only `credential_ref` (`setting:IMAP_PASSWORD`), resolved from an allow-list. |
| Trusted recipient  | [ingestion/recipient.py](backend/app/ingestion/recipient.py)                  | Reads the **topmost** provider delivery header (`IMAP_RECIPIENT_HEADER`). `To:` is never used. |
| MIME extraction    | [ingestion/mime.py](backend/app/ingestion/mime.py)                            | Report-type parts only, count limit, filenames cleaned for display only. |
| Attachment safety  | [ingestion/safety.py](backend/app/ingestion/safety.py)                        | See below. |
| Storage            | [ingestion/storage.py](backend/app/ingestion/storage.py)                      | Content-addressed key `attachments/<org>/<sha[:2]>/<sha256>`, atomic write. The email's filename is never part of the path. |
| Collector          | [ingestion/collector.py](backend/app/ingestion/collector.py)                  | Polling loop with backoff (max 15 min) and clean SIGINT/SIGTERM shutdown. `python -m app.ingestion.collector`. |
| Job dispatch       | [workers/jobs.py](backend/app/workers/jobs.py), [workers/tasks.py](backend/app/workers/tasks.py) | Outbox pattern: jobs are committed first, then dispatched. `requeue_undispatched_jobs` runs every 5 min. |
| Migration          | [versions/…_ingestion_attempts_and_job_dispatch_.py](backend/app/database/migrations/versions/2026_12_04_0700-54d75095a70f_ingestion_attempts_and_job_dispatch_.py) | Adds `email_ingestion.attempts`, a new `duplicate` status and `processing_jobs.dispatched_at`. The CHECK constraint changes are written by hand. |

### Message lifecycle and failure handling

1. **Claim.** The row for (mailbox, folder, UIDVALIDITY, UID) is created with
   `INSERT ... ON CONFLICT DO NOTHING`, then locked with `SELECT ... FOR UPDATE SKIP LOCKED`.
   So a re-poll never creates a second row, and two collectors never process the same
   message.
2. **Check the email size** before downloading anything.
3. **Find the tenant** from the trusted recipient: token → hash → *active* endpoint of a
   domain that isn't disabled.
   - **Unknown recipient** → `unmatched`. No attachments are extracted and no tenant is
     set; this is the quarantine.
4. **Skip duplicate deliveries.** The same Message-ID already extracted for this endpoint
   → `duplicate`.
5. **Handle each attachment:**
   - validate it;
   - store it, if accepted;
   - write its `attachments` row with status accepted, rejected or quarantined, plus a
     reason;
   - create a parse job for each accepted one.
6. **Commit.** After that, send the jobs to the queue and mark the IMAP message `\Seen`.

| Failure                                   | Behaviour |
| ----------------------------------------- | --------- |
| Bug or bad data while processing a message | Transaction rolled back; `attempts` +1; message left unread and retried next poll. After `MAX_INGESTION_ATTEMPTS` → `failed` and marked read. |
| IMAP or database connection lost          | Poll aborted and no attempt counted. Mailbox status set to `error`; retried with backoff. |
| Crash after commit, before marking `\Seen` | Next poll finds the row already final and only marks the message. |
| Queue (Redis) unavailable at dispatch     | Job stays `queued` with `dispatched_at = NULL`. Re-sent after 2 min, or after 6 h if dispatched but never picked up. |

### Attachment safety (plan §7.3)

- **Detection:** type is identified from the file's signature: ZIP `PK\x03\x04`, GZIP
  `\x1f\x8b`, or XML (`<`, with an optional BOM). The filename and declared MIME type are
  ignored.
- **Limits:**
  - attachment size;
  - decompressed size, checked on the bytes actually read, not the size the archive
    declares;
  - compression ratio;
  - number of ZIP members.
- **Quarantined** (looks malicious):
  - ZIP or GZIP bombs;
  - path traversal or absolute member names;
  - nested archives;
  - multi-member GZIP;
  - XML with `<!DOCTYPE` or `<!ENTITY` (XXE);
  - too many members.
- **Rejected** (unsupported or broken): unknown file type, corrupt or encrypted archives,
  XML that isn't a DMARC report.
- **In-memory only:** archives are never unpacked to disk. Only accepted, original
  attachment bytes are stored.

### Decisions and deviations from the plan

1. **A new `duplicate` ingestion status** for the same Message-ID arriving twice for the
   same endpoint, which is how mail providers redeliver. Without a Message-ID, Phase 5's
   report-level deduplication still applies.
2. **Unmatched mail creates an ingestion row** (`unmatched`, no tenant) so it can be
   monitored ("unknown recipient count", §15). Its attachments are never extracted.
3. **The raw recipient address is never stored or logged**, because it contains the
   token. Logs carry ingestion, endpoint and job IDs only.
4. **`received_at` comes from the message's `Date:` header** and is set by the sender.
   The time we received the message is `created_at`.
5. **`\Seen` is the "processed" marker,** so the mailbox must be dedicated to reports.
   Opening it in a mail client would hide messages from the collector.
6. **Parse jobs go to a separate `parsing` queue.** Until Phase 5 adds a consumer they
   wait there. The Phase 5 task must claim jobs atomically (`queued` → `running`),
   because re-sending can deliver the same job twice.
7. **Storage is the local filesystem** (`STORAGE_DIR`, default `<repo>/data/storage`,
   gitignored), behind a `AttachmentStorage` protocol so object storage can replace it.
   Attachments are stored in their original compressed form.

### Verification (2026-12-04)

| Check | Result |
| ----- | ------ |
| [test_ingestion_units.py](backend/tests/test_ingestion_units.py) | Every safety rule (bombs, traversal, XXE, nested, encrypted, corrupt, ratio, member count), MIME extraction and limits, filename cleaning, topmost-header trust, IMAP size parsing, storage key safety |
| [test_collector.py](backend/tests/test_collector.py) (real PostgreSQL, simulated mailbox) | All six Phase 4 acceptance criteria, plus: revoked address doesn't resolve, forged `Delivered-To` and `To:` ignored, retry then `failed`, mailbox outage uses no attempts, failed dispatch picked up by the requeue query |
| Celery worker smoke test | Starts on Windows (`-P solo`), registers 3 tasks, connects to Redis |
| Collector without IMAP settings | Exits with code 2 and a clear message |
| Full suite | **143 passed**; ruff and strict mypy clean; `alembic check` clean |

### Before using a real mailbox (operator checklist)

- [ ] **Delivery:** route every `reports+*@<REPORTING_DOMAIN>` address into one mailbox.
  That means plus-addressing or catch-all.
- [ ] **Trusted header:** confirm the provider *always* adds the envelope recipient in
  `IMAP_RECIPIENT_HEADER` (e.g. `Delivered-To`, `X-Original-To`) as the topmost
  instance. If it doesn't, a sender could forge the header and choose which domain a
  message is filed under.
- [ ] **Dedicated mailbox:** nobody reads it in a mail client.
- [ ] **Authorization record:** publish `*._report._dmarc.<REPORTING_DOMAIN> TXT "v=DMARC1"`
  (Phase 3, decision 2).
- [ ] **End-to-end test:** run the collector against the real provider with a test domain.

### Known issues and follow-ups

- [ ] **Forged reports are possible.** Reporting addresses are public once published in
  DNS, so anyone can send fake "reports" to them. Phase 5 should store the reporter's
  identity, and a later phase could require the reporter's DKIM to align with the
  report's `org_name` domain. Not in the plan; noted as a risk.
- [ ] **Raw attachments are never deleted.** `RAW_REPORT_RETENTION_DAYS` cleanup isn't
  built yet (Phase 8, retention procedures).
- [ ] **Monitoring:** counts exist in the database (unknown recipients, rejected and
  quarantined attachments, queue age via `processing_jobs`) but aren't exposed as
  metrics. That's Phase 8.
- [ ] **No real IMAP test.** `ImapMailSource` itself is only covered at the
  response-parsing level. Add an integration test against a local IMAP server (e.g.
  GreenMail in Docker) when convenient.
- [ ] **Encrypting the mailbox password at rest** relies on the deployment's secret
  mechanism. The database never holds it. Revisit if credentials ever have to be stored
  in the database (customer mailboxes are out of scope for v1).
