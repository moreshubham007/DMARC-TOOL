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
| 2     | Authentication and SaaS tenancy      | Done (backend) | 2026-12-04 |
| 3     | Domain onboarding and DNS            | Done (backend) | 2026-12-04 |
| 4     | Central mailbox and ingestion        | Done (simulated mailbox) | 2026-12-04 |
| 5     | Parser and normalized report storage | Done        | 2026-12-04 |
| 6     | Analytics APIs                       | Done        | 2026-12-04 |
| 7     | Frontend dashboard                   | Done        | 2026-12-04 |
| 8     | Production hardening                 | Done        | 2026-12-06 |
| —     | Owner danger zone (additional, not a plan phase) | Done | 2026-12-04 |
| —     | Platform admin panel (additional, not a plan phase) | Done | 2026-12-04 |
| —     | Subscription plans, discounts and Razorpay payments (additional) | Done | 2026-12-05 |
| —     | SMTP TLS reports (additional) | Done | 2026-12-23 |
| —     | Reporting address set by the platform admin (additional) | Done | 2026-12-23 |
| —     | SPF and DKIM health, sender names, path to `p=reject` (additional) | Done | 2026-12-23 |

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
   - `NEXT_PUBLIC_API_BASE_URL`, used by the frontend. *Replaced in Phase 7* by
     `API_INTERNAL_URL`, the server-side proxy target.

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

**Status:** Done (2026-12-04). The service layer was built first. The HTTP endpoints were
added after Phase 2 (see *API endpoints* below).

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

- [x] **API endpoints:** done after Phase 2 (see *API endpoints* below).
- [ ] **Confirm decisions 1 and 2**, and update plan §6.1 and §6.3 to match.
- [ ] **Operations:** publish the wildcard authorization record for the real
  `REPORTING_DOMAIN`.
- [ ] **Domains without their own `_dmarc` record** fall back to their organizational
  domain's policy (RFC 7489 §6.6.3). We show them as "missing". Showing the inherited
  policy needs a Public Suffix List lookup. Not in v1 scope.
- [ ] **Permanent domain deletion** (purging report data) waits for the retention
  workflow. `DELETE` only disables, and there is no re-enable endpoint yet.

### API endpoints (added after Phase 2)

All are under `/api/v1/domains` ([api/v1/domains.py](backend/app/api/v1/domains.py)).
Each resolves the domain through the caller's current organization, so another tenant's
domain returns `404`, exactly like a missing one, and no DNS query is made for it.

| Method and path                              | Permission (roles)                  | Behaviour |
| -------------------------------------------- | ----------------------------------- | --------- |
| `POST /domains` `{domain}`                   | `domains:manage` (owner, admin)     | Adds the domain, commits, then runs the first DNS check in the request. Returns `201` with the domain and its setup instructions. A DNS timeout doesn't fail the request. |
| `GET /domains`                               | `domains:view` (all roles)          | Domains of the current organization. |
| `GET /domains/{id}`                          | `domains:view`                      | |
| `DELETE /domains/{id}`                       | `domains:manage`                    | **Disables** the domain (`204`). History is kept, the collector refuses its mail, and rotation is blocked (`409`). |
| `POST /domains/{id}/dns-check`               | `dns:check` (owner, admin, analyst) | Runs both checks in the request; returns the updated setup. Max 10 per domain per 15 min. |
| `GET /domains/{id}/dns-checks?limit=`        | `domains:view`                      | Check history, newest first (max 200). |
| `GET /domains/{id}/reporting-setup`          | `domains:view`                      | Address, the `_dmarc` record to publish (`value` is null when no safe suggestion exists), the authorization record (published by the platform), `dns_record_detected`, `verified`, `reports_received`. |
| `POST /domains/{id}/reporting-endpoint/rotate` | `domains:manage`                  | New address. The old one stops resolving and the domain returns to `pending`. |

**Decisions:**
- **DNS checks run inside the request**, not through Celery, so onboarding and the
  "check now" button get an immediate answer. At most two TXT lookups with a 5 s timeout
  each; the scheduled Celery recheck still runs every 6 h. The resolver is a FastAPI
  dependency (`get_resolver`), so tests replace it with a fake.
- **`DELETE` disables instead of deleting** (plan §5.3: no cascading deletion without a
  retention workflow).
- **Domain IDs (UUIDs) appear in URLs and responses.** These are resource IDs.
  Organization IDs and token hashes are never exposed.

**Verification:**
- [test_domains_api.py](backend/tests/test_domains_api.py), 10 tests:
  - onboarding with DNS discovery;
  - the suggestion keeps the existing policy and `rua`;
  - verification via `dns-check`;
  - a timeout still creates the domain;
  - rotation;
  - disable;
  - invalid input and duplicates;
  - role permissions per endpoint;
  - **another tenant gets `404` on all six domain routes, with no DNS lookups**;
  - rate limit;
  - unverified users blocked.
- **Mutation check:** removing the tenant filter from `get_domain` makes the
  cross-tenant test fail.
- **Live:** adding `Example.COM` through the running API used real DNS. It was
  normalized to `example.com`, read as valid with `p=reject`/`sp=reject`, and the
  suggestion kept `p=reject`. Authorization is `missing` for the placeholder reporting
  domain, as expected.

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

---

## Phase 2: Authentication and SaaS tenancy

**Status:** Done (2026-12-04), backend only. The login and registration screens are
Phase 7.

### Endpoints (all under `/api/v1`)

| Method and path                                   | Who                         | Notes |
| ------------------------------------------------- | --------------------------- | ----- |
| `POST /auth/register`                             | anyone                      | Creates the user and their organization (as owner). Always `202` with the same message. |
| `POST /auth/verify-email`                         | anyone with the link        | Single-use, expires after 48 h. |
| `POST /auth/resend-verification`                  | signed in                   | Earlier links stop working. |
| `POST /auth/login`                                | anyone                      | Sets the session and CSRF cookies; returns the user, their organizations and the CSRF token. |
| `POST /auth/logout`                               | signed in                   | Revokes the session. |
| `POST /auth/forgot-password`                      | anyone                      | Always `202`; emails only existing accounts. |
| `POST /auth/reset-password`                       | anyone with the link        | Single-use, 60 min. Signs the user out everywhere. |
| `GET /auth/me`                                    | signed in                   | Also works before email verification. |
| `GET /organizations`                              | verified                    | The user's own organizations only. |
| `POST /organizations/current` `{slug}`            | verified member             | Switch organization (not in plan §9; needed for multi-org users). |
| `GET /organizations/current`                      | any role                    | |
| `PATCH /organizations/current`                    | owner                       | Rename. |
| `GET /organizations/current/members`              | any role                    | |
| `POST /organizations/current/invitations`         | owner, admin                | Admins can't invite owners. |
| `PATCH /organizations/current/members/{id}`       | owner, admin                | Admins can't change owners or grant the owner role. |
| `DELETE /organizations/current/members/{id}`      | owner/admin, or yourself    | Any member may leave. |
| `POST /invitations/accept`                        | verified, matching email    | Not in plan §9; needed to complete invitations. |

### Roles ([services/permissions.py](backend/app/services/permissions.py))

| Permission                     | viewer | analyst | admin | owner |
| ------------------------------ | :----: | :-----: | :---: | :---: |
| View organization, members, domains, reports | ✓ | ✓ | ✓ | ✓ |
| Run a DNS check                |        | ✓       | ✓     | ✓     |
| Manage domains                 |        |         | ✓     | ✓     |
| Manage members (non-owners)    |        |         | ✓     | ✓     |
| Manage owners, rename organization |    |         |       | ✓     |
| View the audit log, transfer ownership |  |       |       | ✓     |
| Delete a domain permanently    |        |         |       | ✓     |

- `MemberRole.OWNER` is `frozenset(Permission)` — every permission, present and future —
  so an owner-only permission is created simply by never adding it to the other sets.
- Permissions are checked by route dependencies ([api/deps.py](backend/app/api/deps.py))
  **and** again inside the services.
- `users.is_platform_admin` is **not** a role: it is a per-user boolean, independent of
  any organization, and the only thing that opens `/platform/...` (see *Additional:
  Platform admin panel*). No HTTP endpoint can set it.
- An organization always keeps at least one owner. Demoting or removing the last owner
  returns `409`, and the check runs under row locks so two concurrent requests can't
  both succeed.

### How it works

- **Passwords:**
  - Argon2id (`argon2-cffi`, RFC 9106 low-memory profile). Hashes are upgraded on login
    if the parameters change.
  - 12 to 128 characters, and not the user's email address.
  - Logging in with an unknown email still checks a dummy hash, so response time doesn't
    reveal whether an account exists.
- **Sessions** ([models/auth.py](backend/app/database/models/auth.py)):
  - A random 256-bit token in an `HttpOnly`, `SameSite=Lax` cookie, `Secure` outside
    development. Only its SHA-256 is stored.
  - Sessions end after 72 h of inactivity or 14 days in total, both configurable.
  - Revoked on logout; a password reset revokes all of them.
- **CSRF:**
  - Every state-changing request with a session must send `X-CSRF-Token`.
  - Its value is `HMAC(APP_SECRET_KEY, session hash)`, delivered in the login response
    and in the readable `dmarc_csrf` cookie, and compared in constant time.
- **Email verification:**
  - Unverified users can sign in and call `/auth/me` and `/auth/resend-verification`,
    nothing else.
  - Every organization endpoint requires a verified email.
- **Organization context:**
  - The selected organization is stored on the session and re-checked against live
    membership on **every** request.
  - Removed members lose access immediately, and suspended organizations are refused.
  - Organizations appear in API responses by `slug` only; internal IDs are never exposed.
- **Account enumeration:**
  - `register` and `forgot-password` return identical responses whether or not the
    account exists.
  - Registering an existing address sends that address an "account already exists"
    notice instead of creating anything.
- **Rate limits** ([core/rate_limit.py](backend/app/core/rate_limit.py)):
  - Redis fixed windows; keys are hashed, so no emails or IPs are stored in clear.
  - Login: 10 per email and 30 per IP per 15 min. Register: 5 per email and
    10 per IP per hour.
    Forgot-password: 5 per email and 10 per IP per hour. Also verify, reset, resend and
    invite.
  - If Redis is down, requests are let through (see decisions).
- **Sign-up check** ([services/turnstile.py](backend/app/services/turnstile.py), 2026-12-31):
  Cloudflare Turnstile, off until both `TURNSTILE_*` keys are set. `GET /auth/register` gives
  the form its site key; `POST` checks the token with Cloudflare before anything else but the
  IP limit. Cloudflare is asked even when the form has no token: an outage lets people through,
  a bot that sends none is refused. To try it locally, use Cloudflare's
  [test keys](https://developers.cloudflare.com/turnstile/troubleshooting/testing/).
- **Email** ([services/email.py](backend/app/services/email.py)):
  - SMTP with STARTTLS. In development without SMTP, emails go to
    `data/outbox/*.eml` (gitignored) and are never logged, because they contain tokens.
  - Emails are sent after the database commit, as a background task; a send failure is
    logged by type only.
- **Audit** events: `user.registered`, `user.email_verified`, `user.login`,
  `user.password_reset`, `organization.created`, `organization.updated`,
  `member.invited`, `member.joined`, `member.role_changed`, `member.removed`,
  `member.left`.

### Database

Migration `133b0f1f21f8` adds three tables:
- `user_sessions`;
- `user_tokens` (purpose: `email_verification` or `password_reset`);
- `organization_invitations`, with at most one open invitation per email per
  organization (partial unique index).

All tokens are stored as SHA-256 hashes with a format CHECK. Sessions and tokens are
deleted along with their user; invitations block deleting their organization.

### Decisions and deviations from the plan

1. **No `POST /auth/refresh`.** Plan §9 lists it as "if token-based". Sessions are
   server-side cookies with a sliding inactivity timeout, so there is nothing to refresh.
2. **Two endpoints added to plan §9:** `POST /organizations/current` (switch
   organization) and `POST /invitations/accept`. Without them, multi-organization users
   and invitations can't work.
3. **Unverified users can sign in but see no organization data.** This lets them resend
   the verification email, and avoids a separate "pending" login state.
4. **A password reset also marks the email as verified,** because using a link sent to
   the address proves the user controls it.
5. **The rate limiter fails open.** If Redis is down, auth requests are allowed (with a
   warning in the log) instead of locking every user out. The Argon2 hashing cost still
   slows brute-force attempts. Revisit in Phase 8 if stricter behaviour is wanted.
6. **Client IP** is `request.client.host`. Behind Nginx (Phase 8), uvicorn must run with
   `--proxy-headers` and a trusted `--forwarded-allow-ips`, or every user shares the
   proxy's IP for rate limiting.
7. **Email addresses are lowercased in full,** including the part before the `@`.
   That's standard for SaaS logins, and matches the Phase 1 CHECK constraint.

### Verification (2026-12-04)

| Check | Result |
| ----- | ------ |
| [test_auth_api.py](backend/tests/test_auth_api.py) (16 tests, real HTTP and PostgreSQL) | Register/verify/login flow, Argon2id hash, cookie flags, unverified users blocked from organization data, identical response for an existing email, invalid input, generic login errors, forged session, CSRF required, password reset (single-use, revokes sessions, old password rejected), expired links, resend invalidates the old link, idle and absolute expiry, rate limiting, **no passwords or tokens in logs or audit data** |
| [test_organizations_api.py](backend/tests/test_organizations_api.py) (12 tests) | Users see only their own organizations, can't switch into another tenant's organization, **cross-tenant member update and delete return 404**, no internal IDs in responses, suspended organization refused, invitation bound to the invited email and verified users, invitations single-use and replaced on resend, admins can't manage owners or settings, viewers are read-only but can leave, last-owner protection, removed member loses access immediately |
| Mutation check | Disabling the CSRF check, or removing the tenant filter on member lookups, makes the matching test fail |
| Live smoke test (dev API, dev database, real Redis, outbox email) | register → verify → login → members → logout with and without CSRF → rate limit `429` after 10 attempts: all as expected |
| Full suite | **171 passed**; ruff and strict mypy (62 files) clean; `alembic check` clean |

### Known issues and follow-ups

- [x] **Phase 3 API endpoints:** done (see Phase 3, *API endpoints*).
- [ ] **No way to list or revoke pending invitations.** Re-sending replaces the open one.
  Add list/revoke endpoints with the members UI (Phase 7).
- [ ] **No "change password while signed in" or "sign out other sessions".** Not
  required by the plan; consider for Phase 7.
- [ ] **No "create another organization" endpoint.** Users get one organization when
  they register, and more only by invitation. Not in plan §9.
- [ ] **Row-Level Security** (plan §4.3, defense in depth) is still not enabled. The
  organization context exists now, so it could be set per transaction in Phase 8.
- [ ] **The smoke test left a `smoke@example.com` account** ("Smoke Test Org") in the
  local dev database. Remove it with `docker compose down -v` if you want a clean start.

---

## Phase 5: Parser and normalized report storage

**Status:** Done (2026-12-04). Verified end to end through a real Redis and Celery
worker. (The mailbox in that run was simulated; Phase 4 hasn't met a real IMAP
provider yet.)

### What was built

| Area | Files | Notes |
| ---- | ----- | ----- |
| Parser package (plan §8.4) | [parser/adapter.py](backend/app/parser/adapter.py), [parsedmarc_adapter.py](backend/app/parser/parsedmarc_adapter.py), [normalizer.py](backend/app/parser/normalizer.py), [validator.py](backend/app/parser/validator.py), [schemas.py](backend/app/parser/schemas.py) | `ReportParser` interface and error codes; parsedmarc called offline; mapping to our own data model; data rules. |
| Re-validation of stored files | [ingestion/safety.py](backend/app/ingestion/safety.py) | New `extract_xml_documents()`: the same capped, in-memory decompression and checks as ingestion. Returns every XML document, so one ZIP can hold several reports. |
| Job processing | [services/report_processing.py](backend/app/services/report_processing.py) | Claim the job → re-check the tenant chain → read the file and check its SHA-256 → parse → validate → insert with deduplication → mark done. |
| Worker task | [workers/tasks.py](backend/app/workers/tasks.py) `parse_attachment` | `parsing` queue; 120 s soft and 180 s hard time limit; retries after 30 s, 2 min, 10 min and 30 min. |
| Migration | `a15cec3145f8` | `processing_jobs.error_code`. |
| Fixtures | [tests/fixtures/reports/](backend/tests/fixtures/reports/) | Synthetic reports modeled on Google, Microsoft, Yahoo and RFC 9990 (see the README there). |

### How a parse job runs

1. **Claim.** `UPDATE ... SET status='running' WHERE id=:job AND status='queued' RETURNING`.
   A second copy of the same queue message gets nothing and stops (`skipped`).
2. **Check the tenant chain.** One query joins job → attachment → email → endpoint →
   domain, matching `organization_id` at every step. The attachment must be `accepted`,
   `parsed` or `failed`. Rejected or quarantined files never reach the parser.
3. **Read the file and check its SHA-256** against the value stored at ingestion. A
   missing file is `storage_missing`; a changed one is `storage_corrupt`.
4. **Decompress again under the current limits,** then parse each XML document:
   - First with **defusedxml** (DTDs and entities forbidden). parsedmarc only ever sees
     documents that passed.
   - Then with parsedmarc: `offline=True`, `always_use_local_files=True`, no
     nameservers, and an empty local reverse-DNS map. A test blocks every socket while
     parsing all fixtures and asserts there were zero connection attempts.
5. **Validate** each report:
   - it is for the registered domain or a subdomain of it, otherwise `domain_mismatch`;
   - the period is plausible: ends after it begins, not before 2010, not more than
     2 days in the future, at most 31 days long;
   - counts, `pct` and domain lengths are in range;
   - at most 200,000 records.
6. **Store.** `INSERT ... ON CONFLICT ON CONSTRAINT uq_dmarc_reports_identity DO NOTHING
   RETURNING id`:
   - **A duplicate** (`id` comes back null) is counted and skipped.
   - **Otherwise** its records and auth results are bulk-inserted.

   Everything for the attachment commits in **one transaction**, together with
   attachment `parsed` and job `succeeded`.

### Failure classification ([adapter.py](backend/app/parser/adapter.py) `ParseErrorCode`)

| Kind | Codes | Behaviour |
| ---- | ----- | --------- |
| Permanent | `unsafe_xml`, `invalid_xml`, `invalid_report`, `validation_failed`, `domain_mismatch`, `attachment_rejected`, `storage_missing`, `storage_corrupt`, `context_invalid`, `parse_timeout`, `internal_error` | Job `failed` with `error_code` and a `last_error` diagnostic (max 1,000 chars). Attachment set to `failed`. Not retried automatically; nothing partial is stored. |
| Transient | database `OperationalError`, other `OSError` | Job goes back to `queued` with `error_code='transient'`, and Celery retries with backoff. After 5 attempts: `retries_exhausted`. |

An operator can re-queue any job (`status='queued'`). Re-processing is safe because
duplicates are dropped by the database.

### Decisions and deviations from the plan

1. **The report period comes from the XML's epoch seconds, not parsedmarc's dates.**
   parsedmarc 11.3 converts `date_range` into *local-time* strings. On this machine
   (UTC+5:30) a report starting `00:00 UTC` came back as `05:30`. Using those would have
   shifted every report by the server's UTC offset.
2. **A whole report is rejected if any record can't be parsed.** parsedmarc **silently
   drops** records it can't parse (for example an invalid source IP); it logs a warning
   and `errors` stays empty. Storing the rest would quietly undercount messages. The
   adapter compares the number of `<record>` elements in the XML with what parsedmarc
   returned, and fails with `validation_failed: N of M records could not be parsed`.
   This is strict on purpose (correct analytics over partial data). Revisit if real
   reporters often send one bad record.
3. **Our own DMARC result and alignment, separate from parsedmarc's.**
   - `derived_dmarc_pass` = the reporter's *aligned* `policy_evaluated` DKIM or SPF
     passed (plan §8.3). Raw `<auth_results>` passes never count as DMARC pass.
   - `auth_results.aligned` is our own check: relaxed = same organizational domain
     (Public Suffix List, bundled, offline); strict = exact match.
4. **The reverse-DNS map points to an empty local CSV.** We store raw source IPs only;
   GeoIP and reverse-DNS enrichment aren't part of v1. This also avoids a parsedmarc
   bug on Windows: its bundled CSV is read without an explicit encoding and fails with
   cp1252.
5. **parsedmarc normalizes `org_name`** (`Outlook.com` → `outlook.com`,
   `mail.receiver.example` → `receiver.example`). It does so consistently, so report
   identity and deduplication stay stable. Dashboards will show the normalized name.
6. **DKIM selector `"none"` is stored as NULL.** parsedmarc writes `"none"` when the
   selector is missing.
7. **Parsed and failed attachments can be re-processed.** Re-processing is safe;
   rejected or quarantined ones never can be.
8. **The parser time limit needs the prefork pool.** Celery time limits use signals, so
   on Windows (`-P solo`) the 120 s limit isn't enforced. In Linux containers (Phase 8)
   it is.

### Bug found and fixed during live verification (affected Phase 4)

**The bug.** The live run (dev database, real Redis and worker) failed in the
**collector** with a composite-FK violation. The attachment was inserted *before* the
ingestion row's new `organization_id` had been written.

**Why it happened.** We define no ORM relationships, so SQLAlchemy doesn't order
writes between those two tables. The production sessions use `autoflush=False`.

**Why the tests missed it.** The test fixture used SQLAlchemy's default
`autoflush=True`, so an earlier query happened to write the update first.

**Impact.** In production, every matched email would have failed and been retried
until `failed`. It failed safely: the transaction rolled back, nothing was stored
wrongly, and the message stayed unread.

**Fixes:**
- the collector flushes right after assigning the tenant;
- `record_audit` flushes its row;
- **the test sessions now use the same settings as production**
  (`autoflush=False, expire_on_commit=False`). With that change alone, 19 tests failed
  and reproduced the bug; all pass after the fix.

### Verification (2026-12-04)

| Check | Result |
| ----- | ------ |
| [test_parser.py](backend/tests/test_parser.py) (38 tests) | Each provider fixture's fields, including UTC dates and strict/relaxed alignment; all 4 fixtures × plain XML/GZIP/ZIP; a ZIP with two reports; **no network while parsing (sockets blocked)**; XXE refused before parsedmarc; error classes for malformed XML, a non-report, a bad IP (silent drop detected), a bad disposition, a bad date; domain mismatch in both directions; subdomain accepted; implausible periods; alignment table including Public Suffix List cases (`acme.co.uk` vs `other.co.uk`) |
| [test_report_processing.py](backend/tests/test_report_processing.py) (12 tests, real PostgreSQL, full collector → parser pipeline) | 4 providers stored (4 reports, 5 records, 9 auth results); **DMARC pass is message-weighted and alignment-based** (Microsoft's raw SPF pass counted as fail); same report in another email → duplicate, records not repeated; replayed job safe; **3 workers × 2 duplicate messages in parallel → exactly 1 report**; same report for two tenants stays separate; invalid report → `failed` with diagnostics and nothing partial stored; foreign domain rejected; tampered and missing files detected; transient retry then `retries_exhausted` then a successful manual retry; quarantined attachment never parsed |
| Mutation check | Removing `ON CONFLICT DO NOTHING` makes the 3 deduplication tests fail |
| Live run | email → collector → Redis → Celery worker (`parsing` queue) → report in the dev database in 0.9 s; dates UTC; DMARC results correct |
| Full suite | **231 passed** (`REQUIRE_DATABASE=1`, none skipped); ruff and strict mypy (71 files) clean; `alembic check` clean |

### Known issues and follow-ups

- [ ] **Raw attachments are kept forever.** Deleting them after `RAW_REPORT_RETENTION_DAYS`
  is Phase 8 (retention procedures). The files and their `attachment_id` links are
  already in place for that.
- [ ] **No operator tooling to re-queue failed jobs.** Today it's an SQL update. Add a
  command or admin endpoint in Phase 8 ("failed jobs can be diagnosed and retried
  safely").
- [ ] **Forged reports** are still possible: rua addresses are public, and the reporter
  isn't authenticated (see Phase 4). `reporter_org` and `reporter_email` are stored for
  later checks.
- [ ] **RFC 9990 fields not stored yet:** `np`, `testing`, `discovery_method`,
  `generator`. They're parsed but have no columns. Add them if Phase 6/7 needs them.
- [ ] **Leftover row from the first, failing live run.** The dev database has one
  `email_ingestion` row stuck in `received` (attempt 1, simulated mailbox, never
  retried). Harmless; `docker compose down -v` resets it.

---

## Phase 6: Analytics APIs

**Status:** Done (2026-12-04).

### Endpoints

All are under `/api/v1`, read-only, and open to every role (`reports:view`). Code:
[api/v1/analytics.py](backend/app/api/v1/analytics.py) →
[services/analytics_service.py](backend/app/services/analytics_service.py), with response
schemas in [schemas/analytics.py](backend/app/schemas/analytics.py).

| Endpoint | Returns |
| -------- | ------- |
| `GET /dashboard/overview` | Summary counts, report count, per-domain status (DNS state, `reports_received`, last report, messages and pass in the period), 5 recent reports, 5 top sources |
| `GET /analytics/trends?interval=day\|week` | Zero-filled time series: messages, DMARC pass and fail, DKIM and SPF aligned pass |
| `GET /reports` | Paginated report list with per-report message totals |
| `GET /reports/{id}` | Report metadata, published policy, summary, paginated records with all SPF and DKIM results |
| `GET /sources?only_failing=` | Paginated per-IP totals, sorted by messages |
| `GET /sources/{ip}` | Per-IP summary, breakdowns by From domain and by reporter, paginated records |
| `GET /ingestion/logs?status=` | Paginated report emails for the organization, with each attachment's status, job status, error code and reports created |

**Shared parameters:**
- `start` and `end`: inclusive UTC days. Default: the last 30 days; at most 366.
- `domain_id`: must belong to the caller's organization, otherwise `404`.
- `page` and `page_size`: `page_size` is at most 100. Lists are never unbounded.

### Counting rules (Phase 6 acceptance criteria)

- **Message counts, never row counts:** every figure is `SUM(message_count)`.
- **DMARC pass** = `derived_dmarc_pass` (aligned DKIM OR aligned SPF, decided at parse
  time). A message that passed both is counted **once**.
- **Aligned vs raw results:**
  - *Aligned* DKIM and SPF are the reporter's `policy_evaluated` results.
  - *Raw* pass means at least one `auth_results` pass for that method. It's computed
    with `EXISTS`, so a record with two DKIM passes counts its messages once.
  - Raw passes are shown separately and **never** count as DMARC pass.
- **Period:** a report belongs to the period when its `date_begin` falls inside it. Trend
  buckets are UTC days or ISO weeks starting Monday.

### Decisions

1. **Two-step queries for lists.** The page of reports is fetched first, then one grouped
   query aggregates records for just those report IDs. This avoids aggregating every
   record of the tenant on each page request.
2. **Ingestion logs only show mail that matched a tenant.** Unmatched mail has no
   organization and is never visible to customers. Operators see it in the database
   (and in Phase 8 monitoring).
3. **No sender "providers" or reverse DNS.** "Top sending IPs/providers" (plan §10) shows
   IPs only, because v1 stores no enrichment (Phase 5, decision 4).

### Verification (2026-12-04)

| Check | Result |
| ----- | ------ |
| [test_analytics_api.py](backend/tests/test_analytics_api.py) (10 tests, real PostgreSQL, exactly known seeded data) | Exact summary: 27 messages from 5 rows; the 10 "both aligned" messages counted once; raw SPF pass 20 vs aligned 13; dispositions. Period and domain filters, invalid ranges. Zero-filled daily and weekly trends. Pagination, ordering, `page_size` > 100 → 422. Report detail with auth results. Source grouping across reports, `only_failing`, IPv6, invalid IP → 400. Ingestion logs. **Another tenant sees zeros and empty lists everywhere, and gets 404 on the report and on a foreign `domain_id`.** Viewers can read; anonymous users get 401. |
| Mutation checks | Counting rows instead of messages: 6 tests fail. Treating raw SPF/DKIM pass as DMARC pass: 3 fail. Removing the tenant filter: 1 fails. |
| Full backend suite | **241 passed** (`REQUIRE_DATABASE=1`); ruff and strict mypy (74 files) clean |

---

## Phase 7: Frontend dashboard

**Status:** Done (2026-12-04).

### Pages

| Area | Routes |
| ---- | ------ |
| Public ([app/(auth)/](frontend/app/(auth)/)) | `/login`, `/register`, `/forgot-password`, `/verify-email`, `/reset-password`, `/accept-invitation` |
| Signed in ([app/(app)/](frontend/app/(app)/)) | `/dashboard`, `/domains`, `/domains/new`, `/domains/[id]`, `/domains/[id]/setup`, `/reports`, `/reports/[id]`, `/sources`, `/sources/[ip]`, `/ingestion`, `/settings/profile`, `/settings/organization`, `/settings/members` |

`/` redirects to `/dashboard`. Everything in plan §10 is covered. Four pages were added
because the backend flows need them: `/reset-password`, `/accept-invitation`,
`/sources/[ip]` and `/ingestion`.

### Architecture

- **Same-origin API.** [next.config.ts](frontend/next.config.ts) rewrites `/api/*` to
  `API_INTERNAL_URL`. The browser never talks to FastAPI directly, so:
  - the session and CSRF cookies are first-party;
  - no CORS is needed;
  - production can do the same with Nginx (Phase 8).
- **Data loads in the browser.** The server renders only the loading shell.
  - Every route that reads URL state sits inside a `<Suspense>` boundary, as Next.js 16
    Cache Components requires.
  - [hooks/use-api.ts](frontend/hooks/use-api.ts) is a small fetch hook that ignores
    stale responses. No extra data-fetching library was added.
- **Auth.** [components/auth-provider.tsx](frontend/components/auth-provider.tsx) loads
  `/auth/me`. [components/app-shell.tsx](frontend/components/app-shell.tsx) then shows
  one of four things:
  - **signed out:** redirects to `/login?next=<path and query>`;
  - **email not verified:** a verify notice with a resend button;
  - **no current organization:** an organization picker;
  - **otherwise:** the app.

  [lib/api.ts](frontend/lib/api.ts) adds `X-CSRF-Token` from the `dmarc_csrf` cookie to
  every state-changing request.
- **Security details:**
  - `?next=` only accepts same-site paths (`safeNext`), so it can't be used as an open
    redirect.
  - The verify-email page submits its single-use token once, even under React
    StrictMode.
  - Role-based hiding of buttons ([lib/permissions.ts](frontend/lib/permissions.ts)) is
    cosmetic. The backend enforces every permission.
- **Shared filters live in the URL** (`?days=7|30|90|365&domain=<id>&page=`), so the
  dashboard, reports and sources stay consistent and links keep the view
  ([lib/filters.ts](frontend/lib/filters.ts)).
- **UI kit:** shadcn/ui (Radix base, "nova" preset). The generated components live in
  [components/ui/](frontend/components/ui/). shadcn now ships its class merger as the
  `cn` package and its base CSS as the `shadcn` package; both are maintained by shadcn.

### Charts and data display

Built following the dataviz guidance:
- **Pass/fail colours** are categorical slots 1 and 2 (blue `#2a78d6` and orange
  `#eb6834`, with separate dark-mode steps). They were **run through the palette
  validator** and passed every check in light and dark mode: CVD ΔE 24.7 and 26.8;
  normal vision 33.6 and 31.8; contrast ≥ 3:1. The reserved status colours (good and
  critical) are not used for chart series.
- **Trend chart:**
  - stacked columns at most 24px wide, with 4px rounded tops and a 2px surface-coloured
    gap between segments;
  - hairline horizontal grid only, and a legend whose square keys match the bars;
  - a tooltip that leads with the values and uses line keys;
  - a "Show table" view with every value;
  - weekly buckets for ranges over 90 days.
- **Statuses** always pair an icon with a text label ([components/status.tsx](frontend/components/status.tsx)),
  so meaning never depends on colour alone.
- **"DNS record detected" and "Reports received" are shown separately** on the dashboard
  and on the setup page (plan §10).

### Decisions and deviations

1. **The org switcher and pages use organization slugs** from `/auth/me`. Domain,
   report and record UUIDs appear in URLs; organization IDs and token hashes never
   appear anywhere.
2. **Dark mode tokens exist, but there's no theme toggle yet.** The app follows the
   light theme.
3. **Fixed time-range presets** (7/30/90/365 days) instead of a custom date picker. The
   API accepts any range up to 366 days, so a picker can be added without backend work.
4. **The domain "delete" button is labelled "Disable domain",** matching the backend
   behaviour (history kept).
5. **Test tooling compatible with Node 22.11:**
   - `vitest@4.1` (5.x needs Node ≥ 22.12);
   - `jsdom@26` (27 needs `require(esm)`, which Node only enables from 22.12);
   - no `@vitejs/plugin-react` (its optional Babel peers conflict); Vitest's esbuild
     compiles JSX.

   **Recommendation:** upgrade Node to ≥ 22.13. Some ESLint packages already warn
   (`EBADENGINE`) on 22.11.
6. **npm 10.2.5 crashes resolving `vitest@4`** (`Cannot read properties of null
   (reading 'edgesOut')`, a bug in npm's resolver). The dev dependencies were installed
   with `npx npm@11`, which writes the same lockfile format. Plain `npm install` and
   `npm ci` work with the result.

### Bugs found during verification

- **Filters were lost at sign-in.** The redirect to `/login` kept only the path, so
  `/dashboard?days=7` came back as `/dashboard`. Found by the browser run; fixed, and the
  unit test now asserts the query string is kept.
- **Two header buttons failed WCAG 2.5.3 (label in name).** The organization switcher
  and account menu had `aria-label`s that replaced their visible text. Found by axe-core
  on every signed-in page. Fixed by keeping the visible text and adding the purpose as
  screen-reader-only text.

### Verification (2026-12-04)

| Check | Result |
| ----- | ------ |
| `npm test`: Vitest + Testing Library, 28 tests in [frontend/tests/](frontend/tests/) (API mocked) | Login (success, `next` with query kept, error shown), open-redirect guard, registration success and API validation errors, CSRF header only on state-changing requests. App shell: signed out → login with `next`, unverified blocked, roles shown, **organization switching through the real Radix menu**, no current organization. Domain onboarding (create → setup, conflict error). Setup page: "detected" vs "received" kept separate, no replacement record when DNS is unsafe, DNS check refreshes status, viewers can't run checks. Viewers don't see "Add domain"; API 403 messages shown. Dashboard: empty organization, populated message-weighted tiles, empty period, URL filters sent to the API (7 inclusive days), error with retry. Reports: domain filter and server pagination, empty state, detail with alignment, 404 shown. |
| Mutation checks | Removing the email-verification gate fails 1 test; not sending the CSRF header fails 1 test |
| `npm run lint` / `npm run typecheck` / `npm run build` | Clean; 21 routes build (static shells, dynamic routes partially prerendered) |
| Live run (production build on :3000 → proxy → API on :8000 → dev PostgreSQL) | `/` → 307 to `/dashboard`; pages 200; login through the proxy sets first-party cookies (session HttpOnly, CSRF readable); a POST without CSRF → 403 |
| Browser run (Playwright + Chromium, scratchpad only) | Signed out → login → back to `/dashboard?days=7`; dashboard, chart hover, report detail, domain setup and mobile (390px) screenshots reviewed by eye; no console errors except the expected 401 from the signed-out session check |
| Accessibility (axe-core, WCAG 2.0/2.1 A + AA rules) | **0 violations** on login, dashboard, reports, sources, domains, domain setup and members |

**Dev data:** to make the screenshots meaningful, 28 synthetic report emails (4 reporters
× 7 days, from the test fixtures, re-dated) were sent through the real collector and
parser into the **dev** database for `smoke@example.com` / `example.com`.
`docker compose down -v` removes them.

### Known issues and follow-ups

- [ ] **No end-to-end browser tests in the repo.** The Playwright run was a one-off
  verification from the scratchpad. Adding a Playwright suite to CI belongs with Phase 8
  (CI setup).
- [ ] **No list or revoke for pending invitations, and no "create another organization"
  page.** The backend endpoints don't exist yet (see Phase 2 follow-ups).
- [ ] **No theme toggle, and no custom date range picker** (decisions 2 and 3).
- [ ] **Mobile:** wide tables scroll horizontally inside their card instead of
  collapsing. That's usable, but a card layout for phones would read better.
- [ ] **Upgrade Node to ≥ 22.13** on developer machines and in CI images (decision 5).

---

## Additional: Owner danger zone

**Status:** Done (2026-12-04). This is not one of the plan's 8 phases — the product
owner asked for it directly, mid-sequence, as "an admin panel for the owner." Scoped
deliberately to stay inside the existing tenant-isolation model (see decision below):
owner-only settings *within their own organization*, not a new cross-tenant role.

### What was built

| Area | Files |
| ---- | ----- |
| Permissions | [services/permissions.py](backend/app/services/permissions.py): `Permission.AUDIT_LOG_VIEW`, `Permission.OWNERSHIP_TRANSFER`. Both granted only to `MemberRole.OWNER` (its permission set is `frozenset(Permission)` — every permission — so a new owner-only permission needs no change there; it's simply never added to the viewer/analyst/admin sets). |
| Service | [services/org_service.py](backend/app/services/org_service.py): `list_audit_log` (paginated, tenant-scoped read of the existing `AuditLog` table), `transfer_ownership` (promotes a target member to owner and demotes the caller to admin in one transaction and one audit entry). |
| API | [api/v1/organizations.py](backend/app/api/v1/organizations.py): `GET /organizations/current/audit-log`, `POST /organizations/current/transfer-ownership`. |
| Schemas | [schemas/organizations.py](backend/app/schemas/organizations.py): `AuditLogEntryOut`, `TransferOwnershipRequest`. Reuses the existing generic `Page[T]` from `schemas/analytics.py` rather than a second pagination type. |
| Frontend | [app/(app)/settings/danger-zone/page.tsx](frontend/app/\(app\)/settings/danger-zone/page.tsx): audit log table (paginated) and a transfer-ownership control with a confirm dialog. Nav item in [components/app-shell.tsx](frontend/components/app-shell.tsx), hidden unless `currentOrg.role === "owner"` (cosmetic only — the backend enforces it regardless). |

No migration: both features read/write existing tables (`audit_logs`, `organization_members`).

### Decisions

1. **Scope: owner-only settings in one organization, not a platform super-admin.**
   Asked the product owner directly, since "admin panel for owner" could reasonably
   mean either. A cross-tenant panel would need a new identity outside every
   organization — the opposite of the tenant-isolation boundary enforced everywhere
   else in this codebase (plan §4.3) — so it was called out explicitly rather than
   assumed. Confirmed: in-organization only.
2. **What "danger zone" means here:** the audit log (visibility into what happened) and
   ownership transfer (the one action that changes who holds the top role). Deleting or
   suspending the organization was deliberately left out — plan §5.3 already forbids
   destructive actions without an explicit retention workflow (Phase 8), and that
   applies here too.
3. **`transfer_ownership` is one new function, not two `change_member_role` calls.**
   Doing it as promote-then-demote from the API layer would need two separate
   requests, both able to fail independently (leaving two owners, or racing against
   the "keep at least one owner" check). The single service function always leaves
   the organization with exactly one owner at the end, and records one audit entry
   (`organization.ownership_transferred`) instead of two role-change entries.
4. **Reused the existing `Page[T]` and `_page_args`-style pagination** from
   `analytics_service.py` rather than inventing a second pattern, with its own
   `AUDIT_LOG_MAX_PAGE_SIZE = 100` constant (same ceiling as analytics).
5. **Frontend `humanize()` was extended to also split on `.`**, not just `_`
   (`"member.invited"` → "Member invited"). Audit actions use a dotted
   `resource.action` convention that the existing helper (built for `_`-separated
   status codes) didn't handle. Checked every other call site first — none pass a
   string where a literal dot matters.

### Verification (2026-12-04)

| Check | Result |
| ----- | ------ |
| [test_owner_danger_zone.py](backend/tests/test_owner_danger_zone.py) (7 tests, real PostgreSQL) | Owner sees their org's recorded actions, newest first, no secrets in the payload; **audit log is tenant-scoped** (another org's entries never appear) and paginated (`page_size` > 100 → 422); only owners can view it (admin and viewer get 403); ownership transfer promotes the target and demotes the caller, and the old owner immediately loses owner-only access; transferring to yourself or to an existing owner is rejected; admins/viewers can't transfer; **transferring to a member of another organization returns 404**, and that organization is untouched |
| Mutation checks | Removing the tenant filter from the audit-log query fails `test_audit_log_is_tenant_scoped_and_paginated`; removing the self-transfer guard fails `test_transfer_ownership_rejects_self_and_existing_owners` |
| Frontend: [tests/danger-zone.test.tsx](frontend/tests/danger-zone.test.tsx) (3 tests) + [tests/app-shell.test.tsx](frontend/tests/app-shell.test.tsx) (+1 test) | Audit log renders and ownership transfers through the real confirm dialog; "invite someone first" message when there's no one to transfer to; the backend's error (e.g. 409) is shown; **nav item shown only for the owner role** — removing that gate fails the test |
| Live check (dev API restarted with the new code, dev database) | `GET /organizations/current/audit-log` as the real `smoke@example.com` owner returned their organization's actual history (`reporting_endpoint.rotated`, `domain.created` ×2, `organization.created`, `user.registered`), newest first; `POST /transfer-ownership` to an unknown member → 404 |
| Browser screenshot (Playwright, scratchpad only) | The Danger Zone page, reached via the "Danger zone" nav link, shows the real audit table and correctly says "Invite another member before you can transfer ownership to them" because this dev organization has only one member |
| Full suite | Backend: **248 passed** (`REQUIRE_DATABASE=1`); ruff and strict mypy (74 files) clean; `alembic check` clean. Frontend: **32 passed**; lint, typecheck and build clean. |

### Known issues and follow-ups

- [ ] **No "delete organization" or "suspend organization" action.** Out of scope by
  design (decision 2) until Phase 8 defines a retention workflow.
- [ ] **The audit log has no filtering (by action type or date) or CSV export yet.**
  Pagination only. Add if the list grows unwieldy in practice.
- [ ] **No notification email when ownership transfers.** The new owner and the former
  owner both find out only by noticing the UI changed. Consider an email, similar to
  the invitation/reset emails, if this is used for real handoffs.

---

## Additional: Platform admin panel

**Status:** Done (2026-12-04). Also not one of the plan's 8 phases — asked for directly,
immediately after the owner danger zone above. That earlier addition deliberately
covered only the *in-organization* reading of "admin panel for the owner"; this one is
the other reading explicitly confirmed with the product owner beforehand: a
platform-wide operator identity that crosses every tenant, to manage every organization
and every user, including creation and deletion.

### What was built

| Area | Files |
| ---- | ----- |
| Identity | [database/models/tenancy.py](backend/app/database/models/tenancy.py): `User.is_platform_admin` (boolean, default false). **No HTTP endpoint can set it** — see *Granting access* below. |
| Schema fix (prerequisite) | Migration `dae99058189b`: `audit_logs.organization_id` / `audit_logs.actor_user_id` changed from `ON DELETE RESTRICT` to `ON DELETE SET NULL`. Without this, no organization or user that ever did anything (i.e. all of them, since creating either writes an audit entry) could ever be hard-deleted without destroying its own audit trail - see *A schema bug this surfaced* below. |
| Auth dependency | [api/deps.py](backend/app/api/deps.py): `PlatformAdmin`, independent of `OrgContext`/`Permission` (which are always scoped to one organization). A platform admin may belong to zero, one or many organizations; this check never looks at which one is selected. |
| Service | [services/platform_admin_service.py](backend/app/services/platform_admin_service.py): list/search/detail for organizations and users; create an organization for an existing verified user; suspend/reactivate/delete for both. |
| API | [api/v1/platform.py](backend/app/api/v1/platform.py), prefix `/platform`: `GET/POST /organizations`, `GET/POST…/{id}/suspend`, `…/reactivate`, `DELETE …/{id}`; the same four shapes under `/users`. |
| Schemas | [schemas/platform.py](backend/app/schemas/platform.py). Reuses the existing `Page[T]`. |
| Granting access | [app/cli.py](backend/app/cli.py): `python -m app.cli grant-platform-admin <email>` / `revoke-platform-admin` / `list-platform-admins`. Run from a shell on the server, never over HTTP. |
| Frontend | New route group [app/(platform)/platform/](frontend/app/\(platform\)/platform/) - organizations list + detail, users list + detail - with its **own layout**, independent of `AppShell` (see decision 2). Entry points: a "Platform admin" item in the user menu, and a fallback link on the "you have no organization" screen, both only when `me.user.is_platform_admin`. |

### Granting the first platform admin

```bash
cd backend && source .venv/Scripts/activate
python -m app.cli grant-platform-admin you@example.com
```

Deliberately **not** reachable from any API endpoint: there is no request an attacker
(or a bug) could ever send to create or escalate to a platform admin. Only someone with
shell access to the deployment can do it - the same trust boundary as `createsuperuser`
in other frameworks.

### Deletion rules (plan §5.3: no cascading deletion of historical data)

- **An organization can be hard-deleted only if it has zero domains - meaning none
  were ever added, not merely that they are all disabled.** Disabling a domain keeps
  its row (and its history) by design, so it never lowers this count. Because every
  tenant-owned table is reachable only through a domain (directly or through a
  reporting endpoint), zero domains transitively guarantees zero reports, records,
  attachments and ingestion history - there is nothing to lose. An organization that
  ever had a domain can only be suspended, never deleted, through this panel. In
  practice this makes "delete" a cleanup tool for empty/abandoned organizations, not
  a general-purpose one - which is the point.
- **A user can be hard-deleted only if none of their organizations would be left
  without an owner.** If they are the sole owner anywhere, deletion is blocked with
  the organization's name; the operator transfers ownership (plan addition: owner
  danger zone, above) or deletes that empty organization first.
- **Suspending** either is reversible and takes effect immediately:
  `authenticate_session` and `login` already check `User.is_active` and
  `Organization.status` on every request (this predates the panel - Phase 2/3 - the
  panel just gives an operator a way to flip them).

### A schema bug this surfaced

Building "delete an organization" exposed a design bug that was already lying latent
in the schema since Phase 2: `audit_logs.organization_id` and `audit_logs.actor_user_id`
were both `ON DELETE RESTRICT`. Since creating an organization (or a user doing
anything at all) always writes an audit log row, **no organization or user could ever
have been hard-deleted**, by any feature, present or future, without first destroying
its own audit trail - the exact opposite of what an audit trail is for. Changed both to
`ON DELETE SET NULL`: the historical record of *what happened* now survives deletion;
only the dangling link to *who/where* it happened to is cleared (already handled
gracefully - `AuditLogEntry.actor_email` was already nullable, for "system" actions).

### Decisions

1. **Scope confirmed before writing any code.** The previous addition (owner danger
   zone) had already surfaced this exact ambiguity and asked; this request named the
   other option explicitly, so no further question was needed, but the distinction
   stayed load-bearing in the design: this identity is intentionally outside
   `OrgContext`/`Permission` entirely, not a new value within them.
2. **Separate frontend route group, not nested in `AppShell`.** `AppShell` requires a
   `currentOrg` (plan §4.3's "pick an organization" gate); a pure operator account
   could have zero organizations and would be permanently stuck behind it. `(platform)`
   has its own layout and never asks for an organization.
3. **(Superseded 2026-12-05, see *Platform admin: users and membership* below.)**
   **Creating an organization still requires an existing, *verified* user as owner -
   never a new account.** Self-service registration stays the only way a new person
   joins the platform; this is onboarding for someone already on it, not a bypass.
4. **Fixed a misleading error message before it ever shipped** (caught while writing
   the first test, not after): "disable its domains first" would have told the
   operator to do something that can never actually unblock deletion, since disabling
   is deliberately non-destructive. Corrected to state plainly that an organization
   which ever had a domain can only be suspended.
5. **Button contrast:** the shared `Button` component's `variant="destructive"`
   (10%-opacity red fill, red text) fails WCAG contrast as a page action trigger -
   nothing else in the app had used that variant as a trigger before this (existing
   destructive actions use the default outline trigger with the dialog's *confirm*
   button carrying the destructive color, via `ConfirmButton`'s `destructive` prop).
   Followed that existing pattern instead of patching the shared primitive.

### Verification (2026-12-04)

| Check | Result |
| ----- | ------ |
| [test_platform_admin_api.py](backend/tests/test_platform_admin_api.py) (16 tests, real PostgreSQL) | A regular user - even an organization owner - gets 403 on every platform route; anonymous gets 401; list/search/detail for organizations and users with accurate member/domain/organization counts; create an organization for an existing verified user (404 for an unknown email, 400 for an unverified one); suspend locks every member out immediately and reactivate restores access; **an organization that ever had a domain cannot be deleted (409), even after that domain is disabled**; an empty organization can be deleted; suspending a user blocks login immediately (401, even with the correct password) and reactivating restores it; a platform admin cannot suspend or delete their own account; **deleting the sole owner of an organization is blocked (409) and leaves it untouched**; deleting a non-sole-owner works and revokes their sessions; **deleting a user preserves their past audit log entries, only clearing the actor link** |
| [test_cli.py](backend/tests/test_cli.py) (4 tests, run against the isolated test database via a monkeypatched `session_scope`, never the real one) | Grant then revoke; granting is idempotent and reports an unknown email distinctly; listing with none yet; the grant itself is audited with no actor (an operator action via shell access, not a session) |
| Mutation checks | Removing the `is_platform_admin` check, the sole-owner guard on user deletion, or the domain-count guard on organization deletion each makes its corresponding test fail |
| Frontend: [tests/platform-admin.test.tsx](frontend/tests/platform-admin.test.tsx) (12 tests) | Layout gating (anonymous redirected, non-admin blocked even as an org owner, admin sees the shell); organizations list + create (success and the backend's error shown); suspend, delete-when-empty, and the backend's refusal shown when deletion is blocked; users list; suspend; the backend's sole-owner refusal shown; **self-view hides Suspend/Delete entirely** |
| Mutation check (frontend) | Removing the platform-admin gate in the layout fails the corresponding test |
| Live check (CLI + dev API, real dev database) | `python -m app.cli grant-platform-admin smoke@example.com` → granted and listed; logged in as that account via the real API; `GET /platform/organizations` and `/platform/users` returned the real dev data (1 organization, 2 domains, 1 user); `DELETE` on the organization with domains correctly refused with 409 and the corrected message |
| Browser screenshots (Playwright, scratchpad only) | Organizations list (real counts), organization detail (real members and domain names), users list (real "Platform admin" badge), and the self-view correctly hiding Suspend/Delete with the explanatory line - all reviewed by eye |
| Accessibility (axe-core, WCAG A/AA) | First pass found **1 real violation** (the destructive-variant trigger button, decision 5); fixed; **0 violations** on all 4 pages after the fix |
| Full suite | Backend: **268 passed** (`REQUIRE_DATABASE=1`); ruff and strict mypy (79 files) clean; `alembic check` clean. Frontend: **44 passed**; lint, typecheck and build clean (routes `/platform`, `/platform/organizations[/…]`, `/platform/users[/…]` all present). |

### Known issues and follow-ups

- [ ] **No audit-log viewer for the platform admin's own actions across organizations.**
  Each affected organization's own "danger zone" audit log shows platform-initiated
  actions tagged `platform.*`, but there is no single cross-tenant feed of them yet.
- [ ] **No pagination guard against a very large `search=""` result for autocomplete-style
  typing on the frontend** (every keystroke re-queries). Fine at today's scale; add
  debouncing if it becomes a real list.
- [ ] **No notification to affected members when their organization is suspended or
  deleted**, or to a user when their account is suspended. They simply find out the
  next time they try to do anything (plan §10's "loading, empty, error" states already
  cover the 401/403 they'd see).
- [ ] **CLI has no `--yes`/non-interactive safety prompt.** It's intentionally a blunt,
  direct instrument; consider confirmation if it ever grows destructive subcommands.

## Additional: Re-enable a disabled domain

Disabling a domain (`DELETE /domains/{id}`) used to be a dead end: the domain could
not be turned back on, and adding it again failed with 409 because the row still exists.

- `POST /api/v1/domains/{id}/enable` (owner/admin, `domains.manage`): sets a disabled
  domain back to `pending`, writes a `domain.enabled` audit entry, then runs a DNS check
  straight away and returns the reporting setup. It shares the manual DNS-check rate
  limit (10 per 15 min per domain).
- The domain goes back to `pending`, not `active`: ownership is proved again by DNS
  before reports are accepted. The reporting endpoint is never revoked by disabling, so
  the address is unchanged. Report history was kept while it was disabled.
- UI: a disabled domain's detail page shows an "Enable domain" action to managers;
  after it succeeds the user lands on the setup page.

Verification (2026-12-05): `pytest tests/test_domains_api.py tests/test_domain_service.py`
21 passed (including the role and cross-tenant checks for the new endpoint); frontend
`npm test` 46 passed, `npm run lint` and `npm run typecheck` clean; `ruff check`,
`ruff format --check`, `mypy app` clean.

### Permanent deletion and bulk actions (2026-12-05)

Requested by the project owner, so this deliberately relaxes plan §5.3 ("no cascading
deletion of historical reports") for one explicit, owner-only action:

- `DELETE /api/v1/domains/{id}/permanent` needs the new owner-only
  `Permission.DOMAINS_DELETE` and a domain that is already **disabled** (409 otherwise),
  so deletion is always a deliberate second step and the collector has already stopped
  taking mail for it. In one transaction it removes, children first (every FK on the
  chain is `ON DELETE RESTRICT`): auth results, records, reports, processing jobs,
  attachments, email ingestion rows, reporting endpoints, DNS checks, then the domain.
  A `domain.deleted` audit entry is kept. The domain name can then be added again.
- Not removed: raw attachment files under the storage root
  (`shortcut:` comment in `delete_domain`). They stay until the Phase 8 retention job
  exists, which must also sweep files with no attachment row.
- A parse job already queued for a deleted attachment finds no job row and is skipped.
- Domains list: checkboxes (analyst and above) with bulk **Check DNS**, **Enable**,
  **Disable** (admin+) and **Delete permanently** (owner). Each action runs only on the
  selected domains it applies to (e.g. delete only on disabled ones, as the counts show)
  and calls the existing per-domain endpoints, so permissions, rate limits and audit are
  unchanged and a partial failure is reported per domain. No bulk API was added.
- Domain detail page: owners get "Delete permanently" on a disabled domain.

Verification: backend `pytest` 284 passed (`REQUIRE_DATABASE=1`), ruff, format and mypy
clean; frontend `npm test` 50 passed, lint, typecheck and build clean.

Note for Windows: run `npm test` from a path that starts with an uppercase `C:`. With a
lowercase `c:` working directory, Vitest loads its runner twice and every file fails with
"failed to find the current suite".

## Additional: Suggested record for domains without DMARC (2026-12-05)

Product-owner decision: when a domain has **no** DMARC record, the setup page suggests
`v=DMARC1; p=reject; pct=100; rua=mailto:<reporting address>; ri=86400; aspf=s; adkim=s`
(previously `p=none`). The note warns that strict alignment with `p=reject` rejects
unaligned mail, so SPF/DKIM must be in place first. `ruf=`/`fo=` were deliberately left
out: forensic reports are out of scope (plan §1.3) and the collector cannot use them.
Domains that already publish a record are unchanged: their policy is kept and only our
address is added to `rua=` (plan §6.2). Code: `suggest_dmarc_record` in
`backend/app/services/dns/instructions.py`.

## Additional: Platform admin: users and membership (2026-12-05)

Product-owner request: the platform admin can create users and add or remove any user
in any organization. This reverses decision 3 of the platform admin panel above.

- `POST /api/v1/platform/users` `{email, full_name?}`: creates the account with an
  unusable random password and emails a **set-password link** (a `PASSWORD_RESET`
  token valid 7 days, `ACCOUNT_SETUP_LINK_DAYS`). The admin never sets or sees a
  password. Completing the link verifies the email (existing `reset_password` rule).
  If the link expires, the user uses "Forgot password?". 409 if the email exists.
- `POST /api/v1/platform/organizations/{id}/members` `{email, role}`: adds an existing
  user directly, any role including owner (no invitation). 404 unknown email, 409
  already a member.
- `DELETE /api/v1/platform/organizations/{id}/members/{member_id}`: removes them; the
  last owner cannot be removed (409, same `ensure_another_owner` guard as the
  organization's own Members page). Their sessions lose that organization at once.
- `POST /platform/organizations` no longer requires a *verified* owner, so an admin
  can create a user and immediately make them owner of a new organization. An
  unverified owner still cannot use the app until they verify.
- Audit: `platform.user_created`, `platform.member_added`, `platform.member_removed`.
- `auth_service.issue_user_token` and `org_service.ensure_another_owner` were made public
  (renamed from `_`-prefixed) for reuse.
- UI: "Create user" dialog on Platform → Users; "Add member" form and a per-member
  "Remove" action on Platform → Organizations → (organization).

Verification: backend `pytest` 287 passed (`REQUIRE_DATABASE=1`), ruff, format and mypy
clean; frontend `npm test` 53 passed, lint and typecheck clean.

## Additional: Organization created after verification, not at signup (2026-12-05)

Product-owner request: `/register` no longer asks for an organization name. The user
verifies their email, signs in, and is prompted to name their organization from the app.

- `RegisterRequest.organization_name` removed; `auth_service.register` creates only the
  user (its `user.registered` audit entry now has `organization_id=None`). A user can
  exist with zero organizations - already possible before this (invitees, platform
  admins), so nothing downstream changed.
- New `POST /api/v1/organizations` `{name}` - any **verified** user; creates the
  organization, makes them its `owner`, and switches their session into it so the
  response is the new current organization. Rate limited to 5 per user per hour.
  Reuses `org_service.create_organization` (the same function registration used).
- UI: the "You are not a member of any organization" dead end in `AppShell`
  (`NoOrganization`) is now a **Name your organization** form. Users who *have*
  organizations but none selected still get the "Choose an organization" switcher.
  On success it calls `refresh()` and the page the user was heading to renders.
- `ApiHarness.signup()` now registers *and* creates an organization, so existing tests
  are unchanged; pass `organization=None` for a user with none.

Verification: backend `pytest` 292 passed (`REQUIRE_DATABASE=1`), ruff, format, mypy
clean; frontend `npm test` 55 passed, lint and typecheck clean. New backend tests cover
first-organization creation, a second one getting a distinct slug, unverified/anonymous
refusal (403/401), name validation and the rate limit; new frontend tests cover the
prompt, that it unblocks the requested page, and a backend error being shown.

## Additional: Subscription plans and discounts (2026-12-05)

Product-owner request: subscription plans and discount codes that the platform admin can
create, update and delete, with Razorpay as the payment gateway. Plan §1.3 listed
billing as out of scope; the product owner moved it into v1 (plan §1.2 updated).
Agreed order: **plans, limits and manual assignment first; Razorpay next.** Nothing in
this step needs payment keys.

### Data model (migration `93674ce1f71e`, `database/models/billing.py`)

- `plans` and `discounts` are platform-wide (no `organization_id`), listed in
  `GLOBAL_TABLES` in `test_model_conventions.py`. `subscriptions` is tenant-owned, one
  row per organization.
- **Money is an integer in minor units** (`price_inr_minor`, `price_usd_minor`, `amount_off_minor`: paise or cents).
  Percentages are basis points (`percent_off_bp`, 5000 = 50%). Discount maths uses
  integer floor division and never goes below zero. Not a single float in the path.
- Every limit is nullable, and **NULL means unlimited**.
- `subscriptions.plan_id` is `ON DELETE RESTRICT`: a plan with subscribers cannot be
  deleted (the API says "archive it instead"). Archived plans keep existing subscribers
  but are hidden from customers. Discount codes are stored uppercase (CHECK constraint)
  and their value must match their type (CHECK).

### Currencies: INR and USD (2026-12-05)

- **A plan has a price in INR, USD or both** (`plans.price_inr_minor`,
  `plans.price_usd_minor`; NULL = not sold in that currency, 0 = free), set separately in
  the plan form. The API takes and returns them as `prices`, e.g. `{"INR": 99900,
  "USD": 1200}`; any other currency is a 422. **There is no exchange-rate conversion**:
  ₹999 and $12 are two prices the operator chose. Migration `f0c79c4b3e38` (2026-12-05)
  replaced the single `price_minor` + `currency`, moving each price to its currency's
  column; free plans became free in both.
- **The customer chooses the currency.** Settings → Billing shows a ₹ INR / $ USD switch
  when plans are sold in both, starting on the currency of the current paid period.
  Cards show prices in that currency, plans not sold in it are hidden, and quote and
  checkout take `currency`, so the Razorpay order and the `payments` row are in it.
- Amounts are paise for INR and cents for USD. Both have two decimals, so the form's
  `× 100` conversion is the same for both.
- **A fixed discount has its own currency** (`discounts.currency`, NULL for percentage
  discounts) and is only redeemable on payments in that currency, so ₹100 off can never
  become $100 off. If its plan is sold in one currency the code takes it; otherwise the
  currency must be stated, and the plan must be sold in it (400 otherwise). The
  migration `5c1e7a9b2d40` set existing fixed discounts to INR, the only currency then.

### Limits (`services/billing_service.py`)

| Limit | Enforced where | Behaviour |
| ----- | -------------- | --------- |
| Domains | `domain_service.add_domain` | 409 at the limit. Disabled domains still count, because they can be re-enabled. |
| Members | `org_service` invite and `platform_admin_service.add_member` | 409 at the limit. Pending invitations don't hold a seat. |
| History retention | `analytics_service` period resolution | Older start dates are clamped to the window, not rejected, so old bookmarks still work. The clamp runs before the 366-day length check. |
| Messages per month | **Not enforced yet** | Stored and shown only. See follow-ups. |

**An organization with no plan, or a canceled one, has no limits** (the `DEFAULT_*`
constants are `None`). This was the product owner's choice: "unlimited until assigned",
so existing organizations keep working.

### API

- Tenant (any verified member): `GET /billing/plans` (active plans only),
  `GET /billing/subscription` (plan, status, usage against limits).
- Platform admin: `GET/POST /platform/billing/plans`, `PATCH/DELETE
  /platform/billing/plans/{id}`; the same four for `/platform/billing/discounts`;
  `GET/PUT/DELETE /platform/organizations/{id}/subscription` to view, assign or cancel
  an organization's plan.
- Both PATCH endpoints change only the fields sent. A discount's new code, type, value,
  currency or plan is checked with the same rules as a new discount (unique code, a
  fixed amount in its plan's currency). Payments keep the amount they were charged.
- Every write is audited: `platform.plan_*`, `platform.discount_*`,
  `platform.subscription_assigned` and `platform.subscription_canceled`.

### UI

- **Platform → Billing** (`app/(platform)/platform/billing/page.tsx`): plans and
  discount tables, "New plan" and "New discount" dialogs, plus activate, archive and
  delete. The form takes rupees and sends paise. **Edit** on each plan and code opens
  the same form filled with the saved values (also plan description, and a code's
  "Valid until" day, which runs to 23:59:59 UTC, and active state).
- **Platform → Organizations → (organization)**: a Subscription card showing usage
  against limits, with assign-plan and cancel actions.

### Verification (2026-12-05)

Backend `pytest` 307 passed (`REQUIRE_DATABASE=1`); ruff, format, mypy clean; migration
upgrade and downgrade tested, `alembic check` clean. Frontend `npm test` 65 passed
(`tests/billing.test.tsx`: rupees to paise, percent to basis points, empty limit sent as
null, archive, 409 on deleting a plan in use, subscription usage, assign and cancel);
lint and typecheck clean.

### Known issues and follow-ups

- [ ] **Messages per month is not enforced.** Enforcing it means a report over the
  quota is either *dropped*, which loses data the sender will never resend, or
  *deferred*, meaning it is stored but not processed until the plan is upgraded or the
  month rolls over. That choice belongs to the product owner.

## Additional: Razorpay payments and customer plan selection (2026-12-05)

Product-owner request: customers see their plan, choose one and switch plans, paying
through Razorpay. The owner manages billing (`Permission.BILLING_MANAGE`, owner only);
every member can see the plan and usage at **Settings → Billing**.

### Model: prepaid periods, not Razorpay Subscriptions

Each payment buys one period (a calendar month or year) of a plan, starting when it is
paid. There is **no automatic renewal**: when the period ends the page shows "expired"
and the owner pays again. Chosen because Razorpay's Subscriptions API needs plans
mirrored in Razorpay and card/UPI e-mandates (RBI rules for recurring charges). Orders
plus Checkout is one API call and two HMAC checks, and works with test keys today.
Auto-renewal can be added on top later.

### Flow

1. `GET /billing/quote?plan_id=&currency=&discount_code=` shows the price, the credit for unused
   time and what is due. Nothing is created.
2. `POST /billing/checkout` either **switches immediately** (free plan, or credit covers
   the price) or creates a Razorpay order **for the amount the server computed** and
   a `payments` row (`created`). The browser gets only the public key id and order id.
3. Razorpay Checkout runs in the browser. On success, `POST /billing/checkout/confirm`
   sends `razorpay_order_id|razorpay_payment_id` and its signature. The server checks
   `HMAC-SHA256(order|payment, key_secret)`, checks the order belongs to the caller's
   organization, and activates the plan.
4. `POST /billing/razorpay/webhook` (no session or CSRF; trusted only by
   `X-Razorpay-Signature` over the raw body with `RAZORPAY_WEBHOOK_SECRET`). On
   `payment.captured` / `order.paid` it activates the plan if the browser never
   confirmed, e.g. the customer closed the tab. The amount and currency must match the
   stored order. `payment.failed` marks the row `failed`; a later successful retry of
   the same order still activates it.
5. Activation is **idempotent** (row lock on the payment; already-paid is a no-op),
   because the browser and the webhook both report the same payment.

### Switching and proration (`services/payment_service.py`)

- credit = value of the current period × unused time ÷ period length (integer seconds,
  floored). Then due = new price after any discount − credit. A balance under ₹1 is
  waived (Razorpay's minimum order); the new period is then slightly shorter.
- **The new period's length is scaled by (amount paid + credit) ÷ price.** So a
  downgrade whose credit exceeds the new price gives a longer first period instead of
  losing the money, and paying twice by accident extends the period instead of
  wasting the first payment. Credit is recomputed when the payment lands, not at
  checkout.
- No credit across currencies (no exchange rates): `subscriptions.period_currency`
  records what the current period was paid in, and only a payment in the same currency
  is credited. The dialog warns when paying in the other one gives up paid time.
  Operator-assigned and free plans carry no credit (`period_value_minor` NULL). Switching to a free plan gives up
  unused paid time, and the dialog warns about it.
- A paid plan must cost at least 100 minor units (₹1 / $1); `0` is free.
- **A plan's billing interval is fixed once an organization is on it or a payment
  exists for it** (409, "create a new plan instead"): a pending payment activates for
  the plan's interval, so a month's payment could otherwise buy a year. Prices, limits
  and the rest stay editable; new prices apply from each customer's next payment.

### Data (migration `2fb7a6911fa1`)

- `payments` (tenant-owned): order id (unique), payment id (unique), plan, discount,
  price, amount, currency, status, paid_at. A CHECK requires `paid` ⇔ paid_at and
  payment id set. `organization_id` and `plan_id` are **RESTRICT**: payment history
  is a financial record. Deleting a plan or organization with payments now returns
  409 ("archive"/"suspend" instead).
- `subscriptions.current_period_start`, `subscriptions.period_value_minor` for proration.
- `discounts.times_redeemed` now increments when a code is used.

### Configuration

`.env`: `RAZORPAY_KEY_ID`, `RAZORPAY_KEY_SECRET`, `RAZORPAY_WEBHOOK_SECRET`. Empty keys
turn online payments off: free plans and manual assignment still work, and paying for
a plan answers 503 "Online payments are not set up yet". In the Razorpay Dashboard, add
a webhook to `https://<api-host>/api/v1/billing/razorpay/webhook` for `payment.captured`,
`order.paid` and `payment.failed`. Locally Razorpay cannot reach `localhost`, so the
browser confirmation does the work (or use a tunnel to test webhooks). Payments in USD need
**International payments** enabled on the Razorpay account.

- **Keep Payment Capture on automatic** (Dashboard → Account & Settings → Payment
  capture; this account is, as verified above). The plan activates when the
  signature is verified. If capture were manual, Razorpay would refund the
  uncaptured payment after a few days while the customer kept the plan.
- Checkout asks the customer for a mobile number (Razorpay requires one; we don't
  collect it). In test mode, use Razorpay's sample `9000090000`; it rejects obvious
  dummies like `9876543210`.
- The public key id reaches the browser in the `/billing/checkout` response, so
  there is no `NEXT_PUBLIC_RAZORPAY_KEY_ID`. The key secret never leaves the API.

### Verification (2026-12-05)

- Backend: `tests/test_payments_api.py`, 16 tests on real PostgreSQL with a fake order
  call and real HMACs. Covered: a forged signature is refused; only the owner can
  pay; another organization cannot confirm your order; the webhook rejects a bad
  signature, ignores mismatched amounts and unknown orders, and recovers after
  `payment.failed`; double reporting is idempotent; upgrade credit; a downgrade
  extending the period; no credit across currencies; discount and redemption count;
  deletion blocked by payment history; free plans need no keys; missing keys give
  503. **Mutation-checked**: removing the signature check, the organization check,
  the webhook amount check or the idempotency guard each fails a test.
- Frontend: `tests/customer-billing.test.tsx` (6), covering the Razorpay handler
  forwarding the signed fields, the switch-without-payment path, the discount code,
  the non-owner view and the expired badge.
- Live, in the browser against the dev API with no keys set: Settings → Billing lists
  the real catalogue, the quote dialog shows ₹1,000 due, and Pay shows "Online
  payments are not set up yet". Nothing is created.
- **Live against Razorpay (test mode, 2026-12-05)** with the product owner's test keys:
  a direct ₹1 order succeeded, then the full browser flow ran (Settings → Billing →
  Trial → Pay ₹1,000 → Checkout → Netbanking → mock bank "Success"). Our confirm
  endpoint accepted Razorpay's real signature, the page showed "Payment received" and
  the plan was active until 5 Jan 2027 with its limits applied. Razorpay's API
  reported the payment `captured: true`. The test payment and subscription were then
  removed from the dev database; the payment still shows in the Razorpay **test**
  Dashboard.

### Re-running the live test

The live check above is saved as `backend/scripts/razorpay_live_test.py`. Run it with
`python -m scripts.razorpay_live_test` from `backend/` (the README has prerequisites).
It needs no existing account or plan: it creates a throwaway owner, organization and
active ₹1 plan, buys the plan through the real Checkout (contact `9000090000`,
Netbanking, mock bank "Success"), then checks the page shows "Paid until", the
`payments` row is paid, the one-month period, and that Razorpay reports the payment
`captured`. A `finally` block deletes everything it created, pass or fail. It refuses
live keys and `APP_ENV=production`.

- Verified 2026-12-05: passed against the dev stack in about 2.5 minutes, leaving no
  rows behind. With signature checking deliberately broken in the running API it
  **failed** at "Paid until" and still cleaned up, so it does catch a broken
  integration.
- It drives Razorpay's own Checkout UI through the agent-browser CLI, which adds no
  project dependency. If Razorpay changes that UI (the "Mobile number" step, the
  "Netbanking" label, bank names, the mock bank's "Success" button), update the
  patterns in `pay_in_browser`. On failure it saves a screenshot to the system temp
  folder and prints the path.
- Each run leaves one ₹1 **test-mode** payment and order in the Razorpay Dashboard,
  and the temporary plan is visible on other dev accounts' Billing pages while it runs.

### Known issues and follow-ups

- [ ] **No automatic renewal or reminder emails.** After the period ends the plan's
  limits still apply (it does not drop to "unlimited") and the page asks the owner to
  renew. Whether to restrict features after a grace period is a product decision.
- [ ] **No invoices or payment history page** for customers. Payments are in the
  `payments` table and the audit log (`billing.payment_received`, `billing.plan_changed`).
- [ ] **No refunds** through the app. Use the Razorpay Dashboard.
- [ ] Platform admin pages (`/platform/*`) have the same Next.js "dropped segment"
  instant-navigation warning the main app had: `PlatformShell` renders its guards
  instead of `{children}`. The fix is the `RequireOrg` pattern used in `(app)`.

## Additional: Updates from the platform admin, with acknowledgement (2026-12-05)

A platform admin posts updates (new features, maintenance, incidents) to every user, and
each user acknowledges them. Called "announcements" in the code and API, "Updates" in the UI.

### Data (migration `fc244af5cd1e`, `database/models/announcement.py`)

- `announcements`: title, plain-text body, kind (`info`, `feature`, `maintenance`,
  `incident`). Platform-wide like plans: no `organization_id`.
- `announcement_acknowledgements`: one row per user per update (unique), `created_at` is
  when they acknowledged. Deleting an update or a user deletes its rows (CASCADE).
- **Audience:** every active, verified user whose account existed when the update was
  posted. Users who sign up later do not see older updates. The same rule drives the
  admin's "N of M acknowledged", so both sides agree. A suspended user drops out of both
  counts.

### API (`api/v1/announcements.py`)

- Users (any verified user, no organization needed): `GET /announcements` (newest first,
  with `acknowledged_at`) and `POST /announcements/{id}/acknowledge` (idempotent; 404 for
  an update posted before the user joined).
- Platform admin: `GET/POST /platform/announcements`, `PATCH/DELETE
  /platform/announcements/{id}`, `GET /platform/announcements/{id}/audience` (everyone it
  is for, with `acknowledged_at` or null). Each change is audited
  (`platform.announcement_created`, `_updated`, `_deleted`).
- `/auth/me` returns `unacknowledged_updates`, which drives the nav count.
- Editing keeps acknowledgements. For news everyone must see again, post a new update.

### UI

- **Platform → Updates:** post, edit and delete updates. Each row shows its type, a bar
  with "N of M (x%)" acknowledged, and a View dialog listing who has not acknowledged yet
  and who has (with the time).
- **Customers:** a full-width bar across the top of every page shows the newest update
  not yet acknowledged, coloured by type (info blue, new feature green, maintenance
  amber, incident red), with its own Acknowledge button and an "N more" link. It stays
  until every update is acknowledged. The sidebar has an Updates link with a count, and
  the Updates page is a board with "New" and "Acknowledged" columns.
- The body is rendered as text (`whitespace-pre-wrap`), never as HTML.

### Verification (2026-12-05)

- Backend: `tests/test_announcements_api.py` (access control, acknowledge and
  idempotency, ordering, late joiners, suspended users, edit/delete, validation).
- Frontend: `tests/updates.test.tsx` (board, nav count and banner, admin post, edit,
  delete, who acknowledged).
- Checked in the running app with a temporary admin and customer: post → banner and
  count for the customer → acknowledge → "1 of 6" and the name in the admin's View dialog
  → delete. Temporary data removed.

### Known issues and follow-ups

- [ ] **No email or live push.** Users see a new update on their next page load (the
  count comes from `/auth/me`). Emailing updates would use the existing mailer.
- [ ] Not targeted: every update goes to every user. Per-organization updates would need
  an optional `organization_id` on `announcements`.
- [ ] The admin list and the View dialog are not paginated (marked `shortcut:` in
  `announcement_service.py`).

## Additional: Support chat with email replies (2026-12-06)

A chat bubble in the bottom-right corner of every app page. The customer picks a topic and
writes; the support team gets it by email and answers by replying to that email.

### How it works (`services/support_service.py`)

- **Request or case:** the topic decides. Question, Feature request and Account change open
  a request (`REQ-n`); Something is broken, Billing problem and Reports missing open a case
  (`CASE-n`). One number sequence for both, starting at 1001.
- **Out:** every customer message is emailed to `SUPPORT_EMAIL_ADDRESS` with the subject
  `[CASE-1043 #<tag>] Billing problem` and Reply-To `SUPPORT_REPLY_ADDRESS` (default: the
  same address). The body has the customer, organization, reply-due time and message.
- **In:** Celery beat runs `read_support_replies` every minute. It reads unread mail in the
  reply mailbox over IMAP (`SUPPORT_IMAP_*`, reusing the reports collector's TLS IMAP
  client). An email whose subject carries a valid tag becomes a support message in the
  chat; quoted text below the reply (`> ...`, `On ... wrote:`, Outlook's `From:` block) is
  dropped, HTML is reduced to text. Everything read is marked read, ignored mail included.
- **Security:** the tag is an HMAC of the ticket id with `APP_SECRET_KEY`, so knowing or
  guessing a ticket number is not enough to post into a customer's chat. Our own
  notifications (From = `SMTP_FROM_ADDRESS`) are ignored if both addresses share a mailbox,
  and the same email read twice (same Message-ID) is added once. Bodies are plain text,
  never rendered as HTML. Opening and messaging are rate limited (10 and 60 per hour).
- **4-hour reply:** a customer message starts the clock (`reply_due_at` = now +
  `SUPPORT_REPLY_HOURS`) unless one is already running; a support reply stops it. The chat
  shows "We reply within 4 hours, by <time>". Past due, the ticket is **Overdue** in the
  chat and on Platform → Support, and `remind_overdue_support` (every 5 minutes) emails the
  team one reminder per wait (its subject carries the tag, so replying to it works too).

### Data (migration `2cff1f8637df`, `database/models/support.py`)

`support_tickets` (number, kind, topic, status waiting/answered/closed, requester email,
user and organization set NULL on delete so history survives, `reply_due_at`,
`reminder_sent_at`) and `support_messages` (author customer/support, body, unique
`email_message_id`).

### API and UI

- Customers (members of an organization): `GET/POST /support/tickets`,
  `GET /support/tickets/{id}`, `POST /support/tickets/{id}/messages`. The widget polls the
  list every minute (a red count on the bubble = conversations where support replied last)
  and an open conversation every 20 seconds.
- Platform admin: `GET /platform/support/tickets[?include_closed=true]` (overdue first),
  `GET /platform/support/tickets/{id}`, `POST .../{id}/close` (audited). Platform →
  Support lists them with Request/Case, requester, status and reply due; Open shows the
  conversation. Replies are sent by email, not from this page.

### Setup

Fill in the `SUPPORT_*` settings in `.env` and run Celery beat and the default worker
(README, *Background services*). Without `SUPPORT_EMAIL_ADDRESS` the chat still works but
nothing is emailed; without `SUPPORT_IMAP_HOST` replies are not read.

### Verification (2026-12-06)

- Backend `tests/test_support_api.py`: topic → request/case, 4-hour due time, the email
  and its tag, replies read from a fake mailbox (duplicates, wrong or guessed tags and our
  own copies ignored), clock restart, privacy between customers, overdue flag and single
  reminder, admin list and close, no email without an address, quote stripping.
- Frontend `tests/support.test.tsx`: opening a case from the widget, reply badge and
  conversation, admin page with overdue and close.
- Running app: a temporary customer opened CASE-1001 in the widget; a reply email passed
  through `record_reply` appeared in the chat with the quote stripped; the admin page
  listed it. Not tried against a real IMAP/SMTP server (no support mailbox configured).

### Known issues and follow-ups

- [ ] The red count shows conversations where support replied last, even after the
  customer read them; it clears when they write back or the case is closed.
- [ ] The customer is not emailed when support replies; they see it in the chat.
- [ ] Attachments in replies are dropped (text only); replies over 2 MB are skipped.
- [ ] The widget says "4 hours" from a frontend constant (`lib/support.ts`); change it
  with `SUPPORT_REPLY_HOURS`. The due times themselves come from the server.


## Phase 8, part 1: Docker images, Nginx with Let's Encrypt, production secrets (2026-12-06)

Decisions (user): one Linux server with Docker Compose; Let's Encrypt certificates renewed
automatically; Prometheus + Grafana for monitoring (later part); deployment work first.
How to deploy, update and roll back: [DEPLOYMENT.md](DEPLOYMENT.md).

### What was built

- `backend/Dockerfile`: one image for the API, Celery workers, beat, the collector and
  migrations (`command` picks the process). Non-root user; `/data` (raw reports) is the
  only writable path. Uvicorn trusts `X-Forwarded-For` (`--proxy-headers`), so rate limits
  see the client IP. That is safe because only Nginx can reach the API.
- `frontend/Dockerfile`: Next.js `output: "standalone"`, non-root, `X-Powered-By` off.
- `docker-compose.prod.yml`: only Nginx publishes ports. A one-shot `migrate` runs
  `alembic upgrade head` and the API starts only if it succeeds. Health checks on the API
  (`/health/ready`), frontend and Celery workers. `restart: unless-stopped` everywhere.
  Images are tagged `APP_VERSION`, so the previous version stays available for rollback.
- `deploy/nginx/app.conf.template`: HTTP → HTTPS redirect, TLS 1.2/1.3, HSTS and other
  security headers, `/api/` to FastAPI (Next.js no longer proxies the API in production),
  `/api/v1/metrics` blocked from outside. Upstreams are resolved through Docker's DNS on
  each request, because a restarted container gets a new IP and Nginx otherwise answers
  502 until it is restarted itself.
- `deploy/init-letsencrypt.sh`: first certificate (temporary self-signed cert so Nginx can
  start, then the real one); the `certbot` service renews twice a day and Nginx reloads
  every 6 hours.
- Secrets: `.env.production` on the server only (template `.env.production.example`,
  `chmod 600`, excluded from images). `Settings` refuses to start in production with
  placeholder or short (< 32 chars) or identical secrets, a placeholder database password,
  an `http://` `FRONTEND_BASE_URL`, insecure cookies, or no `SMTP_HOST` (without it,
  verification emails would silently go to a file). Messages name settings, never values.

### Verification

- `tests/test_production_settings.py` (9 tests), including that errors never echo a
  secret.
- Both images built; the full stack ran locally (project `dmarc-prodtest`, self-signed
  cert for `localhost`): migrations ran, every service healthy, HTTP redirected to HTTPS,
  the sign-in page and `/api/v1/health/ready` answered 200 through Nginx with the security
  headers, `/api/v1/metrics` answered 404. After `docker compose restart` (all services,
  then api + frontend alone) everything came back and Nginx kept routing. The test stack,
  its volumes and the throwaway `.env.production` were deleted.
- Not tried: a real Let's Encrypt certificate (needs a public domain and server).

### Known issues and follow-ups

- [ ] Without IMAP settings the collector exits with a clear error and Docker restarts it
  every few seconds. Harmless, but noisy until IMAP is configured.
- [ ] Redis has no password; it is reachable only on the internal Compose network.
- [ ] Next parts: health checks and structured logs with Prometheus/Grafana, backups and
  restore test, retention and failed-job retry, tenant isolation tests, rate limits,
  security review, load testing.

## Phase 8, part 2: structured logs, health checks, Prometheus and Grafana (2026-12-06)

How to use it on the server: [DEPLOYMENT.md](DEPLOYMENT.md), section 7 "Monitoring".

### What was built

- `app/core/logging.py`: one JSON object per line in production (`LOG_FORMAT=auto|json|text`,
  `LOG_LEVEL`). Fields whose names look secret (password, token, secret, cookie, api key,
  DSN, credential, authorization) are written as `[redacted]`, also inside nested dicts.
  Uvicorn's loggers go through the same handler; its access log is off because the API
  writes its own request line. Celery hooks in through the `setup_logging` signal; the
  collector calls it in `main()`.
- `app/api/observability.py`: request middleware. It keeps Nginx's `X-Request-ID` (when it
  looks like an ID) or makes one, returns it to the browser, records Prometheus counters and
  latency by route *template* (so IDs in paths don't create a series per object), and writes
  one `app.request` line with the path only, never the query string. Health and metrics
  paths are not logged.
- `app/services/metrics_service.py` + `GET /api/v1/metrics` (blocked by Nginx): HTTP
  metrics, plus pipeline state read from PostgreSQL and Redis at scrape time: mailbox last
  poll / last successful poll, ingestions, attachments and jobs by status, age of the oldest
  queued job, report count, DNS check failures (24 h), Celery queue lengths, and
  `dmarc_dependency_up`. Reading shared state at scrape time means every API process
  reports the same numbers and nothing resets on restart. Errors are logged by type only.
- Collector health check: the loop touches a heartbeat file every poll (also while backing
  off); Docker marks it unhealthy if the file is older than 20 minutes.
- Nginx writes JSON access lines (`$uri`, no query string) with `$request_id`, and passes
  that ID to the API, so the same ID appears in both logs and the response header.
- `prometheus` (30 days) and `grafana` (loopback port 3001 only; SSH tunnel). Grafana is
  provisioned from `deploy/grafana/`: Prometheus data source, the "DMARC Analyzer"
  dashboard (12 panels), an email contact point to `ALERT_EMAIL` via the app's SMTP
  settings, and 6 alert rules (API down, database/Redis unreachable, mailbox not polled,
  jobs stuck, jobs failed, 5xx rate).
- `.gitattributes`: LF endings for shell scripts, templates, YAML and Dockerfiles, so a
  Windows checkout still runs in Linux containers.

### Verification

- `tests/test_observability.py` (5 tests): redaction, request-ID header (kept / generated /
  rejected), one request line without the query, metrics with seeded data, database down.
- Full stack locally (project `dmarc-prodtest`): logs from API, workers, collector and Nginx
  are JSON. One request carried the same `request_id` in the Nginx line, the API line and
  the response header. A `?token=` value appeared in no log. Prometheus target `api` up,
  `dmarc_dependency_up` 1 for both. Grafana loaded the dashboard, the 6 rules and the
  contact point. Stopping the API moved "API is down" to pending, then
  firing about 2.5 minutes later.
- Grafana routed the alert to the "Operations email" contact point (sending failed only
  because the test stack had a fake SMTP host). Not tried: a real alert email.

### Known issues and follow-ups

- [ ] Grafana provisioning interpolates `$VAR`, so alert templates write `$$labels`.
- [ ] Docker Desktop on Windows sometimes resets connections to published ports; checks
  were run from inside the containers. Not an issue on Linux.
- [ ] The nginx image's own `default.conf` also names `localhost` and logs a harmless
  "conflicting server name" warning when testing with `APP_DOMAIN=localhost`.

## Phase 8, part 3: backups and restore (2026-12-06)

How to use it: [DEPLOYMENT.md](DEPLOYMENT.md), sections 8 "Backups" and 9 "Restore".

### What was built

- `backup` service (`postgres:16-alpine`, scripts in `deploy/backup/`): once a day at
  `BACKUP_HOUR` UTC, and at first start, `pg_dump -Fc` of the database plus a tarball of the
  `app_data` volume (raw report files) into `./backups` on the host (gitignored).
- Every dump is restored into a scratch database `restore_check` before it counts: same
  Alembic revision as the live database, main tables readable; the scratch database is
  always dropped. Files are written under a temporary name and renamed only after that
  check, so a failed or interrupted run never leaves something that looks like a good
  backup. Only then is `last-success` updated.
- Retention: backups older than `BACKUP_KEEP_DAYS` (14) are deleted.
- Health check: unhealthy when `last-success` is more than 26 hours old.
- `restore.sh <stamp>`: checks the archive, drops and recreates the database
  (`dropdb --force`, so leftovers from newer migrations can't survive), restores it, and
  replaces the raw files. Restoring into a fresh database is simpler and more correct than
  `pg_restore --clean`.
- DEPLOYMENT.md: back up before each deploy; copying backups off the server; restore,
  including onto a new server.

### Verification (local stack, project `dmarc-bktest`)

- First start backed up at once and the restore check passed (revision `6bf790421a7c`).
- Restore: after adding an organization, changing one raw file and adding another,
  `restore.sh` brought back exactly the backed-up state (extra row and file gone, file
  content and owner uid 10001 restored).
- With PostgreSQL stopped, a backup failed cleanly: no partial files, `last-success`
  unchanged. A backup dated a month ago was deleted by the next run. The health check
  command passed with a fresh `last-success`.
- Test stack, volumes, image, backups and the throwaway `.env.production` were deleted.

### Known issues and follow-ups

- [ ] Off-server copies are the operator's job (rsync example in DEPLOYMENT.md); the
  backups are not encrypted by the app.
- [ ] No Grafana alert for failed backups yet; the Docker health check shows it.
- [ ] Point-in-time recovery (WAL archiving) is not set up: at most a day of data can be
  lost.

## Phase 8, part 4: raw file retention, stuck and failed job recovery (2026-12-06)

How to use it: [DEPLOYMENT.md](DEPLOYMENT.md), sections 10 "Failed jobs" and 11 "Data
retention".

### What was built

- **Bug fixed: jobs stuck in `running`.** Celery redelivers a dead worker's task
  (`acks_late`), but the task only claims *queued* jobs, so the redelivery was skipped and
  the job stayed `running` forever. `release_stuck_jobs` (run by the 5-minute requeue beat
  task) re-queues parse jobs running for over 30 minutes (the hard limit is 180 s), with
  `error_code=worker_lost`. After 5 attempts they fail as `retries_exhausted` instead, so a
  file that kills the worker can't loop forever.
- **Operator retry:** `python -m app.cli failed-jobs [--error-code]` shows failed jobs by
  error code and the latest ones (organization, file name, last error, whether the raw
  file still exists). `retry-jobs (--error-code CODE | JOB_ID ...)` resets them to queued
  with fresh attempts and dispatches them. It refuses to run with no filter, and skips jobs
  whose raw file was deleted. Safe to repeat because parsing is idempotent.
- **Raw file retention:** a daily beat task deletes raw attachment files older than
  `RAW_REPORT_RETENTION_DAYS` (0 = keep forever), in batches. Never deleted: files not
  parsed yet (`accepted`) or with a job queued or running. The attachment row keeps its
  SHA-256, size and status; `storage_key` becomes NULL. The rows are committed before the
  files are deleted, so a crash leaves at most an unreferenced file, never a row pointing
  at a missing one. Files are content-addressed per organization, so a file still used by
  a newer attachment stays.

### Verification

- `tests/test_job_recovery.py` (7 tests): a stuck job is skipped by redelivery, released
  after 30 minutes and then parsed; one out of attempts fails; failed jobs are listed,
  retried (and a second retry changes nothing, one report stored); the CLI retries and
  dispatches; retention deletes only the expired parsed file (rows, hashes and reports
  kept; unparsed and recent files kept; 0 = no-op; second run does nothing); a shared file
  stays; a job whose file is gone is not retried.

### Known issues and follow-ups

- [ ] A same-content attachment saved between retention's "still used?" check and the
  delete would lose its file (it then fails as `storage_missing`). Rare, and the report
  would be a duplicate anyway; noted in the code.
- [ ] No organization or domain deletion workflow; parsed data is kept indefinitely.
- [ ] Failed jobs can only be retried from the server shell, not from the platform admin UI.

## Phase 8, part 5: tenant isolation suite, rate limits, security review, load and failure tests (2026-12-06)

### Tenant isolation suite (`tests/test_tenant_isolation.py`, 6 tests)

Routes are read from the app's OpenAPI schema, so new routes are covered automatically:

- every route with an object ID (14), called by another organization's owner with the
  victim's IDs: 403/404 and no victim data in the response, and nothing changed afterwards.
  `GET /sources/{ip}` is allowed (IPs belong to no one) but shows only the caller's data;
  the victim sees 10 messages for the same IP and period. A route with a new kind of ID fails
  `test_every_id_route_is_covered` until the suite knows how to make one;
- every list/summary read: the attacker's responses never mention the victim, while the
  victim's own responses (control) do;
- switching into the victim's organization and transferring ownership to its member fail;
- every `/platform/*` route answers 403 to a normal user; every non-public route answers
  401/403 to an anonymous request (the public list is explicit).

### Rate limiting

The API already limited sensitive actions per account/IP in Redis (fails open if Redis is
down). Added Nginx `limit_req` per client IP, independent of Redis: 20 API requests/s
(burst 100) and 2/s on `/api/v1/auth/` (burst 20), answering 429. Checked against a dummy
upstream: 130 sequential sign-in requests → 36 through, 94 × 429; 300 parallel API requests
→ 178 through, 122 × 429. The frontend already shows "Too many attempts" for any 429.

### Security review

| Area | Finding |
| ---- | ------- |
| Client IP for rate limits | OK: Nginx overwrites `X-Forwarded-For` with `$remote_addr`, so it can't be spoofed through uvicorn's `--forwarded-allow-ips *` (only Nginx reaches the API). |
| Sessions, CSRF | OK: HttpOnly + Secure + SameSite=Lax session cookie; CSRF token bound to the session, compared in constant time. |
| Passwords | OK: Argon2id. |
| Webhooks / reply tokens | OK: HMAC compared with `compare_digest`. |
| XML and archives | OK: defusedxml (no DTD/entities), size, ratio and member limits. |
| Redirects | OK: `next=` accepts same-site paths only (no `//` or `/\`). |
| Errors | OK: service errors return their message, others a generic one; database outages now 503 without traceback or DSN. |
| Dependencies | OK: `npm audit --omit=dev` 0 vulnerabilities; `pip-audit` on the 85 installed packages, none known. |
| Secrets in git | OK: history scanned for key patterns and `KEY=value` lines; only `.env.example` and `.env.production.example` are tracked. |
| **Content-Security-Policy** | **Was missing; added** in Nginx: only this site's scripts plus Razorpay Checkout, no framing, no plugins, `base-uri`/`form-action` self. `'unsafe-inline'` scripts remain (Next.js inline bootstrap; nonces would need per-request rendering). Checked in a browser: sign-in and dashboard load with no console errors. |

### Load and failure testing

Full production stack in Docker Desktop (12 cores, 3.5 GB VM), seeded with 3 domains ×
180 days × 6 reporters = 3,240 reports, 64,800 records, 129,600 auth results. A stdlib load
generator inside the API container: 10 users without pauses for 60 s, cycling through the
dashboard's six API calls. Fixes made along the way:

| Step | Requests/s | Overview p50 / p95 | Errors |
| ---- | ---------- | ------------------ | ------ |
| Start | 10.9-11.3 | 1.4 s / 3.6-7.3 s | 0 |
| + raw-pass flags stored on records | 15.6 | 0.93 s / 5.4 s | 0 |
| + 4 API worker processes | 18.9 | 0.42 s / 2.2 s | 1 dropped connection (worker killed) |
| + 30 s worker ping timeout | **34.3** | **0.56 s / 1.5 s** | **0** |

- **Raw-pass flags:** the summary counted raw DKIM/SPF passes with a correlated `EXISTS` on
  `auth_results` per record: ~90% of its time (210 vs 21 queries/s without it). New columns
  `dmarc_records.dkim_raw_pass` / `spf_raw_pass` are set at parse time; migration
  `2220ba4ff3b7` backfills them (65,000 records in under a minute). Tests: backfill via a real
  downgrade/upgrade, and parser flags match `auth_results` for four providers.
- **PostgreSQL JIT off** for app connections: JIT compiled the aggregate on every run (130 ms+
  compile; 1.3-2.5 s vs ~150 ms alone; +25% throughput under load).
- **API workers:** one uvicorn process was GIL-bound at one core. `API_WORKERS` (default 2)
  → `WEB_CONCURRENCY`; Prometheus HTTP metrics use multiprocess mode (files in a tmpfs) so
  every scrape sums all workers (checked: 40 requests counted on 6 scrapes in a row).
- **Worker ping timeout:** uvicorn killed busy workers that missed its 5 s ping, dropping
  their requests; now 30 s.
- A covering index on `auth_results` was tried and dropped: no gain once the flags existed.

Failure tests during load:

- PostgreSQL restarted: requests failed for ~4 s and recovered on their own. They were 500s
  with 204 tracebacks; now 503 + `Retry-After: 5` with one warning line each (107 × 503,
  0 tracebacks on the rerun).
- Redis stopped for 10 s: no failed page requests (readiness reported Redis down).
- Backup service on a fresh stack ran before migrations and failed for an hour; it now waits
  for `migrate`.
- Stuck and failed jobs: covered in part 4.

### Known issues and follow-ups

- [ ] The load test ran on a laptop's Docker Desktop, shared with other containers; repeat
  on the real server before launch. Nginx was bypassed (its per-IP limit would throttle a
  single-IP test).
- [ ] `'unsafe-inline'` scripts in the CSP; Razorpay Checkout under the CSP not tried (needs
  live keys).
- [ ] Celery workers default to one process per CPU core, each with its own database pool;
  on a large server set `--concurrency` to keep PostgreSQL connections in check.

---

## Additional: SMTP TLS reports (TLS-RPT) (2026-12-23)

Receivers such as Google and Microsoft send a daily JSON report (RFC 8460) on whether their
mail to a domain's MX servers was encrypted, and why not when it failed. These reports now
arrive in the same shared mailbox as DMARC reports. TLS-RPT moved into scope from
PROJECT_PLAN §1.3.

### What was built

- **Ingestion** (`ingestion/mime.py`, `ingestion/safety.py`): `application/tlsrpt+gzip` and
  `application/tlsrpt+json` attachments are accepted, with the same size and decompression
  limits as DMARC files. A JSON file without the RFC 8460 required fields is rejected as
  `not_tls_report`.
- **Parsing** (`parser/tls_report.py`): parsedmarc validates the JSON. Then the same domain,
  date and size rules as DMARC reports (`parser/validator.py`) apply, so a report is stored
  whole or not at all.
- **Owner:** the policy domain in the report picks the organization, and only domains
  already verified through their DMARC record are accepted (`ingestion/domain_owner.py`),
  as for DMARC reports.
- **Data** (migration `7719bba77631`, `models/report.py` `TlsReport`): `tls_reports`,
  unique on organization, domain, reporter and report ID, so a report sent twice is
  stored once. Failure details are kept as JSONB.
- **API** (`services/tls_report_service.py`): `GET /tls-reports/summary` and
  `GET /tls-reports` (paged), with the same period and domain filters as the other
  analytics.
- **UI:** Monitor → TLS reports shows connection totals, the most common failures with a
  plain-English reason and the MX host, and each report. The domain setup page lists the
  optional `_smtp._tls` TXT record with our address in `rua=`.

### Verification (2026-12-23)

- Backend `tests/test_tls_reports.py`, plus updated ingestion and parser tests. New fixture
  `tests/fixtures/reports/google-tlsrpt.json` (MTA-STS policy, three failure types).
- Frontend `tests/tls-reports.test.tsx`.

### Known issues and follow-ups

- [ ] The `_smtp._tls` record is not checked in DNS (it is optional).
- [ ] No hosted MTA-STS policy (PROJECT_PLAN §20.3).

---

## Additional: Reporting address set by the platform admin (2026-12-23)

Every customer publishes one shared address in `rua=`. Before the billing release each
domain had its own `reports+<token>@` address; those are still accepted. A platform admin
can now change the shared address from Platform → Settings, without a redeploy.

### What was built

- **Data** (migration `2e431b0f75fd`, `models/domain.py` `ReportingAddress`):
  `reporting_addresses` is a global table (not tenant-owned). It holds every address ever
  used, with exactly one marked current (partial unique index), all stored lowercase.
- **Rules** (`services/reporting_addresses.py`): until an admin sets one, the address is
  `REPORTING_LOCAL_PART@REPORTING_DOMAIN` from the environment. After a change, earlier
  addresses stay accepted: the collector takes reports sent to any of them, and a domain
  whose DMARC record still names an old one still verifies. Every change is audited
  (`platform.reporting_address_changed`).
- **Customers:** the setup page shows the current address in the DMARC and SMTP TLS
  records and in the authorization record name. If their record still has an old address,
  the page says "Our reporting address has changed".
- **API and UI:** `GET/PUT /platform/reporting-address`; Platform → Settings.

### Before changing the address

- The mailbox is still `IMAP_*` in the environment. The new address must deliver into it.
- If the new address is on another domain, publish the external reporting authorization
  record there too: `*._report._dmarc.<new domain> TXT "v=DMARC1"` (Phase 3).

### Verification (2026-12-23)

- Backend `tests/test_reporting_addresses.py`; frontend `tests/platform-settings.test.tsx`.
- The running API was checked with a temporary platform admin, and the existing
  addresses were restored afterwards.

### Known issues and follow-ups

- [ ] Old addresses are accepted for good; there is no way to retire one from the UI.

---

## Additional: SPF and DKIM health, sender names, path to `p=reject` (2026-12-23)

PROJECT_PLAN §20.2 items 1 to 3 (without the overall score or BIMI).

### SPF and DKIM health (`services/dns/spf.py`, `services/dns/dkim.py`)

- These run with every DNS check, both scheduled and "Check now". They are stored as
  `dns_checks` rows of type `spf` and `dkim`, with a new `findings` list (JSONB). They are
  information only: they never change a domain's verification or status.
- **SPF**, on the domain itself: follows `include` and `redirect` and counts DNS lookups
  against the limit of 10 (RFC 7208).
  - Problems: more than 10 lookups, `+all` or a bare `all`, a broken include, a loop, an
    unknown term, more than one SPF record.
  - Warnings: 8 to 10 lookups, `?all`, no `all`, `ptr`.
- **DKIM**, with no selectors to type in: the check takes the selectors that signed for the
  domain or its subdomains in the last 30 days of reports (`dkim_selectors_seen` in
  `domain_service.py`, up to 10, most mail first). It looks up
  `<selector>._domainkey.<signing domain>` and reads the key size with `cryptography`.
  - Problems: no key, a revoked key (empty `p=`), RSA under 1024 bits.
  - Warnings: 1024 to 2047 bits, testing mode (`t=y`), an unknown key type.
- **API:** `GET /domains/{id}/email-health` returns the latest SPF check and the DKIM
  checks run with it. Findings also appear in the DNS check history.

### Sender names (`services/sender_names.py`)

- An IP is named only from **forward-confirmed** reverse DNS: the PTR name must resolve back
  to the same IP, so a sender cannot pass itself off as someone else. The hostname is
  matched against parsedmarc's list of about 38,000 known services, which gives a name and
  a category such as "Email Provider". An unknown host is named by its base domain.
  Without a confirmed name the IP shows as "Not identified".
- **Data** (migration `7fcd3c4441a4`, `models/sender.py`): `sender_names` is global, one
  row per IP and not per tenant, because the name is public DNS data. Processing a report
  queues its new IPs. The Celery beat task `name_senders` names 25 a minute and refreshes
  each one every 30 days. The migration queued the IPs already in `dmarc_records`.
- **UI:** names show on Sending sources, a source's page and the dashboard's top IPs.
- parsedmarc's own loader for that list fails on Windows (it reads the file in the system
  code page), so the CSV is read directly as UTF-8.

### Path to `p=reject` (`services/policy_guide.py`)

- **Steps:** publish a record, `p=none`, `p=quarantine`, `p=reject`, then `sp=reject` for
  subdomains. A `pct` below 100 is raised to 100 before the next policy step.
- **Data used:** the last 30 days of reports, within the plan's history limit. "Your
  senders" are the senders with any DMARC-passing mail. The rest (spoofers, forwarders)
  are counted separately and don't hold the domain back.
- **When it suggests the next record:** only when all three of these hold:
  - at least 14 days with reports;
  - at least 98% of your own senders' mail passing;
  - 14 days since the current policy was first seen in the DNS check history.

  Otherwise it says which condition is missing and lists up to 5 senders to fix first.
- **The suggested record** changes only `p=` or `sp=` and drops `pct=`; every other tag is
  kept. We never change DNS.
- **API:** `GET /domains/{id}/policy-guide`, for any role that can view reports. The domain
  page's policy card is now this guide, followed by an SPF and DKIM card.

### Verification (2026-12-23)

- Backend:
  - `tests/test_email_health_units.py`: SPF counting and findings, DKIM key sizes and
    selector rules, sender naming.
  - `tests/test_deliverability.py`: names queued from a report, the beat task, the sources
    API, a DNS check with SPF and DKIM, every guide step, tenant scoping.
  - The full suite passed: 437 tests.
- Frontend `tests/deliverability.test.tsx`; the full suite passed: 102 tests.
- Live DNS:
  - SPF: google.com uses 1 lookup; github.com uses 10 (warning).
  - DKIM: a GitHub key read as RSA 2048.
  - Reverse DNS: 8.8.8.8 resolves to `dns.google`, which resolves back to the IP.
- In the browser: the domain page in each guide state, Sending sources and the dashboard,
  checked as a viewer. This found two display bugs, both fixed: DKIM rows in the history
  without their selector, and `sp`/`pct` values shown for a domain with no record.

### Known issues and follow-ups

- [ ] SPF is checked on the domain only, not on subdomains that send mail.
- [ ] The guide doesn't suggest a gradual `pct=` rollout; it moves to quarantine at 100%.
- [ ] Sending sources are listed per IP, with no grouping by sender.
- [ ] Naming 25 IPs a minute means a large backlog takes a while after the first deploy.
- [ ] No alert when a check finds a new problem (§20.2 item 5).

---

## Additional: Master inbox and AI reply summaries (2026-12-23)

Organizations connect their own mailboxes and read, search and reply to all their mail in
one inbox, with an optional AI summary and label on each new reply. This moved "customer
mailbox integrations" (§1.3) and part of §20.6 into scope (PROJECT_PLAN §1.2). Built in 8
phases on `feature/master-inbox`, one commit each.

### What was built

- **Foundations** (migrations `d9a1835a5e70`, `4407d21b7d3e`; `core/crypto.py`,
  `inbox/hosts.py`): mailbox passwords and sign-in tokens are encrypted with
  `MAILBOX_ENCRYPTION_KEYS` (MultiFernet: the first key encrypts, any key decrypts), and
  production refuses to start without a valid key. Customer-entered servers must use IMAP
  993 or SMTP 465/587 and resolve to public addresses only; the connection goes to the
  checked IP with the certificate checked against the host name. Plans get "Max
  mailboxes" (free tier 1, trial unlimited).
- **Sync** (`inbox/imap_client.py`, `inbox/sync.py`, `inbox/mime.py`): one IMAP engine for
  all three providers. Beat leases due mailboxes every minute, one sync per mailbox at a
  time, on the new `mailsync` queue. Folders are opened read-only. The last
  `INBOX_HISTORY_DAYS` (90) are copied newest first, 200 messages a run, the Inbox first.
  When connecting, a mailbox can instead start from a chosen day (midnight in the
  browser's time zone) or from now (`inbox_accounts.sync_from`). IMAP `SINCE` compares
  dates in the server's time zone, so the search starts a day early and messages that
  arrived before the start are dropped by their exact arrival time.
  New mail, flag changes (CONDSTORE where offered), deletions and renumbered folders
  follow the server. Messages are parsed with the standard library, HTML is sanitized with
  `nh3`, and attachments are not stored. Older copies are deleted daily.
- **Inbox** (`services/inbox_mail_service.py`, `app/(app)/inbox`): all Inboxes or any
  folder, search by word prefix, Unread and Flagged filters, read and flag changes copied
  back to the mailbox by a task. HTML shows in a sandboxed iframe with remote images
  blocked until "Show images". Access is per mailbox: without a grant the API answers 404.
  Grants are audited.
- **Replies** (`inbox/reply.py`, `inbox/send.py`): plain text with the original quoted, threaded, to
  recipients taken from the answered message's headers only, never from the request. Sent
  through the mailbox's SMTP server, the Gmail API or Microsoft Graph. A Sent copy is
  filed unless the server keeps one, and the original is marked `\Answered`. 60 replies an
  hour per mailbox; each one is audited without its text.
- **Google and Microsoft sign-in** (`inbox/oauth.py`): authorization code with PKCE. The
  state is encrypted, expires after 10 minutes and carries the PKCE verifier, so nothing is
  stored in between (the plan had Redis). IMAP signs in with XOAUTH2. Microsoft uses the
  `organizations` endpoint (work and school accounts) and gives one token per service, so
  the same refresh token makes one for IMAP and one for Graph. Its rotated refresh tokens
  are saved in their own transaction.
- **AI reply summaries** (migration `aa52842d1567`; `inbox/ai.py`,
  `services/ai_service.py`): new Inbox replies (`In-Reply-To` or `References`, not
  backfilled mail, not the mailbox's own) are queued to `summarize_reply`. The prompt has
  the sender, subject and new text only (quoted history removed, 8,000 characters at most,
  the email fenced as data). No tools are offered. The answer is checked with Pydantic (a
  summary of at most 300 characters and one of 8 labels) and retried once if invalid.
  - Anthropic through the official SDK (`beta.messages.parse`, effort low, server-side
    fallbacks); OpenAI, xAI and Groq through the `openai` SDK with fixed base URLs.
  - Inbox Fairy's key counts against `max_ai_summaries_per_month` (free tier 100, trial
    1,000), claimed atomically before each call and refunded when the provider is down.
  - An organization's own key is tried on a sample email before it is saved (10 tests an
    hour), stored encrypted with the mailbox keys, never returned, and limited to 2,000
    summaries an hour.
- **Release:** `worker-mailsync` in `docker-compose.prod.yml` (threads, 8),
  DEPLOYMENT.md section 13, README, and the privacy page (copied mail, AI providers,
  Google's Limited Use statement).

### Decisions

- IMAP reads all three providers, so there is one sync engine; only sending differs.
- The copied mail is a cache of the customer's mailbox, so removing a mailbox deletes it,
  unlike report history.
- AI providers: Anthropic, OpenAI, xAI and Groq, whose API terms say they don't train on
  API data. Gemini, Mistral, DeepSeek and OpenRouter were left out because their free tiers
  or default routing may. No custom base URLs (SSRF).

### Verification (2026-12-23)

- Backend: `tests/test_inbox_*.py` (foundations, IMAP parsing, MIME, sync, API, mail API,
  replies, Google, Microsoft, AI). Google, Microsoft, Anthropic and OpenAI are mocked with
  `httpx.MockTransport`. `tests/test_inbox_greenmail.py` runs the real IMAP client and
  SMTP send against GreenMail in Docker when it is up. The full suite passed: 556 tests.
- Frontend: `tests/inbox.test.tsx`, `tests/mailboxes.test.tsx`, `tests/ai-settings.test.tsx`;
  the full suite passed: 130 tests.
- In the browser, phase by phase: connecting, reading, flags, attachments, replies and
  access with GreenMail and throwaway organizations, removed afterwards. AI settings and
  labels were checked with results written to the database, so no provider was called.

### Known issues and follow-ups

- [ ] Linode blocks outgoing SMTP, so IMAP mailboxes can't reply from production until the
      block is lifted (DEPLOYMENT.md section 13).
- [ ] Google and Microsoft sign-in, and the AI providers, have only been tested against
      mocks. The first real sign-in needs the Google and Entra apps; the first real
      summary needs a key.
- [ ] Google: testing mode (100 test users, weekly reconnect) until app verification and
      the yearly CASA assessment.
- [ ] Existing paid plans have no AI summary limit, so they are unlimited on Inbox Fairy's
      key until one is set on Platform → Billing.
- [ ] Own AI keys: no usage dashboard or spending cap (§20.6).
- [x] No composing new mail or forwarding (v1 is read and reply). Done on 2026-12-24, see
      the next section.
- [ ] The privacy page promises to email account owners before a change in how data is
      used takes effect.

---

## Additional: Master inbox, Outlook-style (2026-12-24)

The master inbox now works like Outlook Classic, in Inbox Fairy's own style: a three-pane
layout, actions that change the real mailbox, new mail and forwarding with attachments,
rich text and signatures, and conversations. This reverses v1's "replies only" decision
(PROJECT_PLAN §1.2). Built in 4 phases on `feature/master-inbox`, one commit each.

### What was built

- **Layout and reading** (`components/inbox/`):
  - A toolbar, and a folder pane with Favorites (All inboxes, Unread, Flagged) and a group
    per mailbox. Folders are in Outlook's order, form a tree split on "/" and show unread
    counts.
  - A message list with filter pills, four sorts, date groups and infinite scroll.
  - A reading pane on the right, at the bottom or off, and a status bar.
  - Outlook's shortcuts. N and Ctrl+Shift+F stand in for Ctrl+N and Ctrl+F, which the
    browser keeps.
  - Pane sizes and the view are saved in `localStorage` (`inbox-layout`).
  - The list API gained `sort`, `order`, `scope=all`, `has_attachments` and a cursor.
    Sorted by date, the cursor is `(received_at, id)`, so new mail never shifts the pages.
  - `POST /inbox/accounts/sync` syncs now. It takes the same lease as beat's runs and is
    limited to 6 a minute per user.
- **Mail actions** (`inbox/imap_client.py`, `inbox_mail_service.apply_action`,
  `POST /inbox/messages/actions`, at most 200 ids):
  - Read, flag, delete, archive, junk and not junk, and move within a mailbox.
  - Delete moves mail to Trash. In Trash it deletes forever, after a confirmation.
  - Archive uses the Archive folder, or Gmail's All Mail.
  - A move is a `UID MOVE` with the new UIDs from `COPYUID`; without it, `COPY`, then
    `\Deleted`, then `UID EXPUNGE`. Our rows move with their new UIDs, or are removed and
    the destination is synced again.
  - Actions need the reply permission, so viewers stay read-only. Deletes are audited
    (count and folder).
  - In the list: selection with click, Ctrl, Shift and Ctrl+A, a right-click menu, and drag
    and drop onto folders. Rows leave at once; on an error a toast shows and the list
    reloads.
- **Writing mail** (migration `4681f7ff93b8`; `inbox/reply.build_mail`,
  `inbox_mail_service.send_mail`, `POST /inbox/send`, `components/inbox/composer.tsx` and
  `editor.tsx`):
  - New mail, reply, reply all and forward. A forward's original attachments are fetched
    from the mailbox when it is sent.
  - TipTap writes the HTML, which is sanitized and sent with a plain-text part. Bcc goes
    only to the envelope.
  - Attachments are uploaded with the message (multipart, so `python-multipart` was
    added): 25 MB in all, 2 MB from Microsoft mailboxes.
  - Each member has a signature per mailbox (`inbox_signatures`). It is added when writing
    starts and swapped when From changes.
  - Addresses are suggested from senders and Sent recipients (`GET /inbox/contacts`).
  - Gmail sends through its upload endpoint.
  - The Sent copy is filed, and the original marked `\Answered` or `$Forwarded`.
  - Unsent mail stays in `localStorage` (`inbox-draft:*`, without its files), and leaving
    the page asks first.
  - Limits: 1-50 recipients and 60 sends an hour per mailbox. Each send is audited without
    its text.
- **Conversations** (migration `2f6cb208519f`):
  - `inbox_messages.thread_key` is the first Message-ID in References, else In-Reply-To,
    else the message's own. The migration fills it with SQL.
  - View → Show as conversations lists each conversation's newest message per folder, found
    with a window function. A row is unread until all of its messages are read, and shows
    their number and senders across the whole mailbox.
  - `GET /inbox/messages/{id}/thread` returns the conversation from every folder, newest
    first, 50 at most. The reading pane shows it with the other messages collapsed; each
    expands in place.
  - Actions with `whole_threads` also take the rest of each conversation in the same
    folder.

### Decisions

- Actions change the real mailbox, as in Outlook. There is no undo; deleted mail goes to
  Trash first.
- Moving between mailboxes is refused: it would mean downloading and uploading the message.
- Microsoft mailboxes attach 2 MB, not the planned 3 MB: Graph takes 4 MB per message,
  counted after base64 encoding.
- A conversation row names its senders, never "you": a shared mailbox has several members.
- The status bar's "Items" still counts messages, as Outlook does.
- The reading pane opens the clicked message, not the conversation's newest one (the plan
  said newest); the others expand in place.

### Verification (2026-12-24)

- Backend: tests for every part above, including:
  - MOVE with COPYUID and the COPY/EXPUNGE fallback, a changed UIDVALIDITY, and refused
    moves and viewers;
  - `build_mail`'s structure, Bcc and header injection;
  - `send_mail`'s caps and rate limit, and Gmail's upload request;
  - conversations and the thread route.

  The tenant isolation suite covers the new routes. `tests/test_inbox_greenmail.py` moves
  mail and sends it with attachments through GreenMail. The full suite passed: 576 tests.
- Frontend: the full suite passed: 154 tests.
- In the browser, each phase was checked against GreenMail in a throwaway organization:
  moves, deletes and sends reached the server, and Sent copies matched what was sent.
- Against a real mailbox (GoDaddy, through a throwaway organization):
  - A message moved to Trash and back with `UID MOVE`, keeping its read mark, and our
    copy followed it.
  - New mail with bold text, a link, a list and an attachment arrived intact. GoDaddy
    keeps no Sent copy of SMTP mail, so ours was filed, identical.
  - A forward carried the original attachment, was filed in Sent, and the original got
    `$Forwarded` (GoDaddy stores it lower-cased).

  The check found two bugs, fixed the same day: text typed at a link's end joined the
  link, and mail went out without a sender name (see below).

### Known issues and follow-ups

- [x] Only checked against GreenMail, not yet a real provider's mailbox. Checked against
      GoDaddy on 2026-12-24 (above); Gmail and Microsoft 365 are still only mocked.
- [x] Mail goes out without a display name when the mailbox has no Sent message with one
      (the name comes from its newest Sent message). Fixed on 2026-12-24: the mailbox's
      name from the Mailboxes page is used then.
- [x] Two syncs of one mailbox could run at once: when the sync queue was slow, a lease
      ran out before its run started and the mailbox was queued again. Fixed on
      2026-12-24: a run holds a PostgreSQL advisory lock on the mailbox, and a second run
      skips it. Needs direct database connections (not PgBouncer in transaction mode).
- [ ] The plain-text part of sent mail loses link addresses and list markers. Mail apps
      show the HTML part.
- [ ] Microsoft attachments over 2 MB need the Mail.ReadWrite permission and upload
      sessions.
- [ ] Conversations rank all the view's mail for each page; keep a table of conversations
      if folders grow past about 100,000 messages.
- [ ] A reply naming only its parent (In-Reply-To, no References) joins the conversation
      only when that parent started it.
- [ ] Phones can't turn conversations on: the View menu is hidden there.
- [ ] A sent message reaches the worker that files it in Sent through Redis (up to 35 MB).
- [ ] Not built: server-side drafts, undo, rules, categories, snooze, desktop alerts, and
      inline images in mail you write.

## Additional: Inbox Fairy AI's key in the platform admin panel (2026-12-25)

Platform admins set Inbox Fairy AI's provider, model and API key under Platform → Settings,
instead of only `AI_PLATFORM_*` in the server's environment.

### What was built

- **Storage** (migration `003b92659616`): `platform_ai_settings`, one row at most. The key
  is encrypted with `MAILBOX_ENCRYPTION_KEYS` like organizations' own keys, never returned,
  and re-encrypted by `rotate-mailbox-keys`.
- **Which key is used** (`ai_service.platform_key`): the saved one, else the environment's,
  else none (organizations can then only use their own keys). Workers read it for each
  summary, so a change applies without a restart.
- **API** (`/api/v1/platform/ai`, platform admins only): GET, PUT, DELETE, and POST `/test`.
  A new key, provider or model is tried on the sample email before it is saved; Test tries
  one without saving. Both count toward the 10 key tries an hour, shared by all platform
  admins. Saving and removing are audited (`platform.ai_settings_updated`,
  `platform.ai_settings_removed`), without the key.
- **Page**: an "Inbox Fairy AI" card under the reporting address, saying which key is in
  use, with Save, Test and Remove saved key.
- **Docs**: README, DEPLOYMENT.md, the `.env` examples and the privacy page, which no
  longer says Inbox Fairy AI always uses Anthropic.

### Verification (2026-12-25)

- Backend: 580 tests pass, with new ones for the panel without an environment key, the
  saved key staying with its provider, summaries using the saved key, key rotation, and
  platform-only access. The database refuses a second settings row.
- Frontend: 159 tests pass, with new ones for saving over the environment's key, removing
  it, trying a key and a refused key. Browser check of the card in light and dark
  themes; no key was saved, so no AI call was made.

## Additional: AI for DMARC data (2026-12-25)

AI now explains DMARC data, not only inbox replies: "Explain with AI" on a domain's page and
on a sending source's page, an Ask AI page, and a monthly summary email. The product owner
chose all four and one shared allowance on 2026-12-25 (PROJECT_PLAN §1.2 and §20.6).

### What was built

- **Providers** (`app/ai/providers.py`, moved out of `inbox/ai.py`): each client has
  `complete(system, prompt, output_model)` for answers in a Pydantic shape (nested shapes
  are written out inline for the OpenAI-compatible providers) and `chat(...)` for Ask AI.
  `chat` is a manual tool loop: Anthropic `messages.create` with tools, the assistant turn
  sent back unchanged with `tool_result` blocks, and `tool_calls` with `role: "tool"`
  messages for OpenAI, xAI and Groq. At most 6 rounds of lookups and 90 seconds in all.
  `inbox/ai.py` keeps only the reply summary prompt.
- **Settings** (migration `c79b8f9f0cad`): `ai_settings` gets a switch for each use:
  `reply_summaries` (on, so organizations that already use AI keep their summaries),
  `insights` (explanations and Ask AI) and `monthly_summary` (both off). `enabled` stays
  the master switch. Settings → AI shows them as "Use it for" checkboxes.
- **Allowance** (`services/ai_service.py`): `run_for_organization` picks the key, claims
  one use of `max_ai_summaries_per_month` (labelled "AI uses a month" everywhere),
  refunds it when the provider is busy, and maps AI errors to API errors.
  `run_for_member` adds the switch check and a limit of 30 AI requests an hour per person.
  Making an explanation or asking needs the new `ai:use` permission (analysts and up).
  Settings → Billing and the platform admin's organization page show this month's AI uses
  against the limit (`ai_used`, `ai_limit` in the subscription's usage), and their trial
  and free tier texts say that AI uses are limited (1,000 a month in the trial, 100 after).
- **Facts** (`services/insights_service.py`): the AI gets figures the app has worked out,
  as compact JSON between `<data>` tags, never report files. A domain's: its DNS checks,
  the `policy_guide` steps (whose "ready" the AI must not contradict), this 30 days and
  the 30 before, the 15 busiest senders, which domains signed DKIM and passed SPF for each
  failing sender (new `analytics_service.auth_breakdown`), and TLS failures. A sender's:
  its name, totals, From domains, reporters, DKIM and SPF results, and the SPF records of
  the domains it sends as.
- **Explanations** (`app/ai/insights.py`, table `ai_explanations`, `api/v1/ai.py`): a
  domain gets a summary, up to 5 problems with their likely cause and fix, and the next
  policy step; a sender gets a verdict (yours, forwarder, spoofing or unclear), a summary
  and up to 4 steps. One saved per domain and per IP, replaced by "Explain again", and
  deleted with its domain. The card (`components/ai-explanation.tsx`) is on the domain
  page under the policy guide and at the top of the source page.
- **Monthly summary email** (`send_monthly_summaries`, an hourly beat job on the
  `mailsync` queue): in the first three days of a month, up to 20 organizations a run with
  the switch on get one AI call for the month before (its 25 busiest domains). Owners and
  admins get each domain's numbers, worked out by the app, with the AI's sentences below
  them and up to 5 things to do. A busy provider is tried again each hour until the 3rd;
  then, or after any other AI error or with no uses left, the numbers go alone with a
  note. Domain names the AI invents are dropped. Organizations without reports get no
  email. One run at a time: `one_run` (a PostgreSQL advisory lock) moved from
  `inbox/sync.py` to `database/session.py` for both.
- **Ask AI** (`POST /ai/ask`, page `/ask`, "Ask AI" in the menu): 7 read-only lookups
  (domains, summary, trends, senders, one sender, domain health, TLS), always in the
  session's organization. Domains are named and looked up there; dates go through
  `make_scope`, so plan history limits hold; each result is cut at 8,000 characters; a
  wrong domain or date comes back as an error the AI can correct. A conversation has at
  most 20 turns and 2,000 characters a question; one question is one AI use. Nothing is
  stored: the page keeps the conversation in the tab's sessionStorage, per organization.
- **Release:** Nginx gives `/api/v1/ai/` 120 seconds; README, DEPLOYMENT.md (section 13),
  PROJECT_PLAN and the privacy page (what each feature sends, what is kept, the
  `ask-ai:…` session storage key).

### Decisions

- One shared allowance for every use of Inbox Fairy's key (product owner).
- Report data holds text outsiders control (sending, DKIM and reporter domains, host
  names). The prompts treat it as data, explanations get no tools, Ask AI's lookups are
  read-only and scoped by the session, and answers show as plain text, so nothing the AI
  writes becomes a link. The monthly email leaves out senders' host names, as no one reads
  it before it is sent.
- Viewers read saved explanations but can't make new ones, so clients given viewer access
  don't spend an agency's allowance.
- Ask AI doesn't fall back to other models: a refusal answers "The AI model declined to
  answer."

### Verification (2026-12-25)

- Backend: 600 tests pass. New in `tests/test_ai_insights.py`: output shapes
  and lengths, the tool loops for both kinds of provider (with the round cap and a
  refusal), the facts, the switch, viewers, the allowance and its refund, own keys,
  explanations replaced and deleted with their domain, other tenants, the monthly email
  (once, owners and admins only, numbers alone, skipped when off, without reports or
  suspended), Ask AI's lookups on real data with another tenant's domain and bad input,
  conversation checks, and the migration's defaults.
- Frontend: 170 tests pass, with new ones for every state of the explanation card, the
  Ask AI page (a suggested and a typed question, an error, keeping the conversation, off,
  viewers), the settings checkboxes and the "Ask AI" menu item.
- In the browser, phase by phase, with a throwaway organization and seeded reports, in
  light and dark themes: the cards, Settings → AI, billing labels and Ask AI. The dev
  server has no AI key, so every state but a real answer was checked; the monthly job ran
  against the dev database with its email kept in memory.
- The billing follow-up: the billing, AI and platform admin tests (87) and the frontend
  suite (171) pass; both pages were checked in the browser with throwaway organizations.

### Known issues and follow-ups

- [ ] Explanations, Ask AI and the monthly email have only been tested against mocks.
      The first real answers need a key.
- [ ] The monthly job reaches about 1,400 organizations in its three days (20 a run, each
      hour). Past that, run it more often or take more a run.
- [ ] Not built: saved Ask AI conversations, opting one person out of the monthly email,
      explaining a single report, explanations on alerts, drafting DNS-change requests.
- [ ] Paid plans without an "AI uses / month" limit are unlimited on Inbox Fairy's key.

## Additional: Billing walkthrough fixes, and instant navigation on the platform pages (2026-12-25)

An end-to-end pass through billing with a throwaway platform admin and customer: creating a
plan and a discount, the customer's plan cards in both currencies, a quote with the code, a
paid checkout, switching to a free plan, assigning and cancelling a plan from the platform
pages, then archiving and deleting. It found the problems below, now fixed.

### What changed

- **Discount codes on free plans** (`billing_service.quote`): a plan that costs nothing
  ignores the code. Switching to one no longer uses up one of the code's redemptions, and
  the quote no longer says "(code …)".
- **Plan limits** (`lib/format.ts`): `formatLimit` takes the unit's singular ("1 mailbox",
  not "1 mailboxes"), and the new `limitLine` says what is unlimited ("Unlimited members"),
  where the platform plan list showed a bare "Unlimited".
- **Texts**: the switch dialog for a free plan says it starts as soon as you switch, not
  that it starts once paid for; a cancelled plan on Settings → Billing shows the free
  tier's limits instead of "This plan has no end date"; the platform's cancel dialog says
  the organization drops to the free tier, not that its limits stop applying.
- **Cancelled subscriptions** (`billing_service.ON_PLAN`): they no longer count as
  subscribers in the platform plan list, and no longer stop a plan's billing interval from
  changing or the plan from being deleted. Deleting a plan removes the cancelled
  subscriptions that still point at it (the audit entry says how many). Their
  organizations stay on the free tier: an unexpired trial is ended, not restarted.
- **Instant navigation on the platform pages**: the platform layout no longer holds back
  the page while it checks the account, which Next.js flagged in development
  ("instant-unrendered-segment"). The layout always renders the page, and each of the 9
  platform pages wraps itself in the new `RequirePlatformAdmin`
  (`components/require-platform-admin.tsx`), as organization pages do with `RequireOrg`.

### Verification (2026-12-25)

- Backend: 601 tests pass. The free plan test now enters a code and checks that it isn't
  used up; the plan deletion test cancels the subscription, then changes the interval,
  deletes the plan and checks the organization stays on the free tier.
- Frontend: 172 tests pass, with new ones for the limit wording, the free plan dialog, the
  cancelled plan and the cancel dialog.
- Browser: the whole walkthrough above, then the throwaway users, organization, plan and
  discount were deleted. Next.js reported no errors or compile issues.
- Paying through Razorpay Checkout was not checked: Razorpay refuses the dev `.env` test
  keys (401 "Authentication failed") before any order is made, so the customer sees "The
  payment provider refused the request" and nothing changes.

### Known issues and follow-ups

- [ ] Regenerate the Razorpay test keys (Dashboard → Test mode → API Keys), put them in
      `.env`, then run `python -m scripts.razorpay_live_test`.

## Additional: Google APIs page for platform admins, and Workspace admin steps (2026-12-26)

Customers on Google Workspace often can't connect a mailbox until their Workspace admin
trusts Inbox Fairy, and the only way to set Google's OAuth client was the server's
environment.

### What changed

- **Platform → Google APIs** (`app/(platform)/platform/google/page.tsx`): the OAuth client
  that Google mailboxes sign in with. It shows which client is in use (saved here, or
  `GOOGLE_OAUTH_*` from the environment) and how many Google mailboxes are connected. It
  takes a client ID and secret, and lists the Google Cloud steps (Gmail API, Branding,
  Audience, Data access, Clients, Verification) with the values to paste: home page,
  privacy policy, authorized domain, scope and redirect URI.
- **Saved client** (`platform_google_settings`, one row; `services/google_sign_in.py`): it
  replaces the environment's. The secret is encrypted with `MAILBOX_ENCRYPTION_KEYS`, never
  returned, and re-encrypted by `rotate-mailbox-keys`. Before saving, a made-up code is sent
  to Google's token endpoint with the client: `invalid_grant` means Google knows the client
  and secret, `invalid_client` means it doesn't. At most 10 checks an hour. Saving and
  removing are audited (`platform.google_settings_updated` / `_removed`).
- **Changing the client**: the page asks first when Google mailboxes are connected. Google
  then answers their token refreshes with `unauthorized_client`, which now counts as a
  refused sign-in, so the mailboxes show Reconnect instead of retrying.
- **Connect mailbox → Google**: "Using Google Workspace? Your admin may need to allow Inbox
  Fairy" opens the Admin console steps to trust the app (Security → API controls → Manage
  Third-Party App Access → Configure new app → Trusted), and to check that IMAP is on. It
  shows the client ID (`GET /inbox/oauth/google/client`), with buttons to copy it and the
  steps. The "blocked" sign-in outcome now points there.

### Verification (2026-12-26)

- Backend: 595 tests pass (8 skipped), with new ones for saving, checking, keeping and
  removing the client, what customers see before and after, a client change that makes a
  mailbox reconnect, and the key rotation.
- Frontend: 177 tests pass, with new ones for the platform page (steps, saving, confirming
  a client change, a refused client, off) and for the Workspace steps and their copied text.
- Browser, with a throwaway platform admin (deleted afterwards): the page in light and dark;
  a made-up client sent to Google's real token endpoint came back `invalid_client` and was
  not saved; with a client row put in the dev database by hand, the page showed it as saved,
  the Connect mailbox dialog showed the Workspace steps with its client ID, and Remove put
  the page back to off. Next.js reported no errors or compile issues.
- Not checked: a real sign-in, which needs a Google Cloud OAuth client.


## Additional: Microsoft Entra page for platform admins, and Microsoft 365 admin steps (2026-12-26)

Microsoft's app could only be set in the server's environment, and customers whose
organization lets only its admin approve apps had no way to ask for that approval.

### What changed

- **Platform → Microsoft Entra** (`app/(platform)/platform/microsoft/page.tsx`): the app
  registration Microsoft mailboxes sign in with, beside Google APIs. Both pages use one form
  (`components/platform-sign-in.tsx`): which client is in use, how many mailboxes, the ID and
  secret, and a question before a new client ID signs mailboxes out. The Entra steps:
  register (multitenant, Web redirect URI), Branding & properties (home page, privacy
  statement), API permissions (Microsoft Graph delegated `offline_access`,
  `IMAP.AccessAsUser.All`, `Mail.Send`, `User.Read`), Certificates & secrets (the Value, not
  the Secret ID; 24 months at most) and publisher verification.
- **One table for saved clients**: `platform_google_settings` became
  `platform_oauth_clients`, one row per provider. The migration moves a saved Google client
  across, and back on downgrade. `services/google_sign_in.py` became
  `services/sign_in_clients.py`, which takes the provider. The platform API is
  `GET/PUT/DELETE /platform/sign-in/{google|microsoft}` (was `/platform/google`), audited as
  `platform.oauth_client_updated` / `_removed` with the provider in the details, and
  `rotate-mailbox-keys` re-encrypts every saved client secret.
- **Checking a Microsoft app before it's saved**: Microsoft reads the code before the
  client, so Google's check (a made-up code) can't work. Microsoft is asked for a token of
  the app's own instead (`client_credentials` at `/organizations`). A wrong or expired
  secret, or the Secret ID pasted instead of the Value, comes back `invalid_client` and isn't
  saved. An unknown client ID comes back like a blocked request, so it passes and shows at
  the first sign-in (a `shortcut:` comment in `oauth.check_client`).
- **Connect mailbox → Microsoft**: "Using Microsoft 365 at work? Your admin may need to
  approve Inbox Fairy" gives the steps for their Microsoft 365 admin: open Microsoft's admin
  consent page and select Accept, then check that IMAP is on (Exchange admin center →
  Recipients → Mailboxes → Manage email apps settings). The link comes from
  `GET /inbox/oauth/{provider}/client`, which now also returns `admin_consent_url`. One
  component shows these steps and the Google Workspace ones.
- **Where the admin lands**: Microsoft sends them back to the sign-in callback with
  `state=admin-consent`. The callback handles that before asking for a session, since the
  admin often has no Inbox Fairy account, and sends them to a new public page,
  `/admin-consent`, which says whether it was approved, cancelled or failed (only its own
  texts).
- **Platform header**: it wraps instead of running off the screen, now that it has eight
  items.

### Verification (2026-12-26)

- Backend: 597 tests pass (8 skipped), with new tests for saving a Microsoft app (a wrong ID
  format, the Secret ID pasted, saved, used to sign in, the approval link, removed), the
  admin landing without an account, and both providers' secrets in key rotation.
- Migration: on the dev database, a saved Google client moved to the new table, back on
  downgrade and across again, unchanged.
- Frontend: 183 tests pass, with new ones for the Microsoft Entra page, the Microsoft 365
  admin steps and their copied text, and the landing page.
- Browser, with a throwaway platform admin (deleted afterwards): Microsoft's real token
  endpoint refused a known app ID with a made-up secret (`invalid_client`: shown, not
  saved). A made-up app ID was accepted, as the shortcut says; the Connect mailbox dialog
  then showed the Microsoft sign-in and the admin steps with the approval link, and Remove
  put the page back to off. Signed out, the callback with `admin_consent=True` and with
  `access_denied` landed on the approved and cancelled texts; signed in, the page links back
  to Mailboxes. Light and dark; Next.js reported no errors or compile issues.
- Not checked: a real Microsoft sign-in or admin consent, which need a registered Entra app.

## Additional: the mailbox sign-in pages moved into platform Settings (2026-12-26)

- **Google APIs** and **Microsoft Entra** left the platform menu: they are now
  `/platform/settings/google` and `/platform/settings/microsoft`
  (`app/(platform)/platform/settings/{google,microsoft}/page.tsx`), opened from a new
  "Mailbox sign-in" card on the Settings page. Settings stays highlighted in the menu on
  them, and the menu is back to six items.
- The old addresses (`/platform/google`, `/platform/microsoft`) now show the 404 page, with
  no redirect: only platform admins used them, for one day.
- Docs, `.env` examples and code comments now say Platform → Settings → Google APIs or
  Microsoft Entra.

### Verification (2026-12-26)

- Frontend: 184 tests pass (a new one for the Settings card's links); tsc and eslint clean.
- Backend: only comments changed; ruff clean, and the 15 Google and Microsoft sign-in tests
  pass.
- Browser, with a throwaway platform admin (deleted afterwards): the card's two links open
  the moved pages with Settings highlighted, the old address shows the 404 page, and the
  card looks right in light and dark. Next.js reported no errors or compile issues.

## Additional: Google and Microsoft sign-in in a popup (2026-12-26)

- **Connect mailbox → Continue to Google / Microsoft**, and **Reconnect** on a Google or
  Microsoft mailbox, open the provider's sign-in page in a popup centered on the page instead
  of leaving it. The dialog says "Finish signing in in the Google window" while the popup is
  open. Once the mailbox connects, the popup closes itself, the dialog closes and the list
  updates, with the same messages as before.
- **How the outcome comes back**: the API's callback now sends the browser to a new page,
  `/mailbox-sign-in?oauth=<outcome>`, which posts the outcome on a `BroadcastChannel` and
  closes the window. Not through `window.opener`: Google's error pages send
  `Cross-Origin-Opener-Policy: same-origin`, which cuts it (its other pages, and Microsoft's,
  send it report-only for now).
- **Popups blocked**: the whole page goes to the provider as before. `/mailbox-sign-in` can't
  close a tab the user opened, so it goes on to the Mailboxes page with `?oauth=`.
- The popup opens before the start request, while the click still allows one: Safari blocks a
  popup opened after an `await`.

### Verification (2026-12-26)

- Frontend: 187 tests pass (the popup, a blocked popup, the landing page closing or going on);
  tsc and eslint clean.
- Backend: the sign-in and tenant isolation tests pass (22) with the new callback target; ruff
  clean.
- Browser, with a throwaway admin (deleted afterwards): Continue to Google opened a popup on
  Google's real sign-in page, and the dialog showed the waiting line. The popup kept its name
  through Google's pages. Sent through the callback with `access_denied`, it closed itself and
  the page said "The sign-in was cancelled." with the dialog still open. Opened as a whole
  page, `/mailbox-sign-in` went on to Mailboxes with the same message. Next.js reported no
  errors or compile issues.
- Not checked: a completed Google or Microsoft sign-in (needs a real account), Safari and
  Firefox.

## Additional: inbox search covers recipients and file names, typos and best match (2026-12-31)

- **What is searched** (`inbox_messages.search`): also To and Cc names and addresses, and
  attachment file names, both whole and split into words ("q3-report_final.pdf" is found by
  "final"). Attachment contents are not searched.
- **Typos**: a search that finds nothing is tried again with `pg_trgm`, on the subject and
  sender only (`search_fuzzy`). Words under 4 letters, numbers and addresses must still match.
  The threshold is 0.35, because swapped letters score low, so loosely similar words can show.
- **Best match**: `sort=relevance` (`ts_rank`), offered in the sort menu while searching. The
  subject counts most, then the sender, then To, Cc and file names, then the text. Date stays
  the default.
- **Migration `8e1f4c7a2b90`** enables `pg_trgm` and rebuilds the search columns, which locks
  `inbox_messages` meanwhile: 11 s for 10,000 made-up messages on a busy dev machine. Deploy
  at a quiet time.

## Additional: Gmail-style touches in the master inbox (2026-12-31)

- **One-line rows** when View → Reading pane is Off: sender, mailbox, label, subject, preview,
  icons and date. The same markup stacks as before beside a reading pane and on phones
  (`wide` in `message-list.tsx`). There a click opens the message; checkboxes, Ctrl+click,
  Shift+click and a right-click only select it.
- **Browser Back** returns from a message to the list, with its scroll position, when the message
  covers the list (reading pane off, or a phone): opening it adds a history entry.
- **Search** is larger and centered in the toolbar's first row; the message actions moved to a
  second row.
- **AI labels are tabs** above the list instead of a dropdown, still only once replies have
  labels. They scroll sideways where the list is narrow.

## Additional: send later and undo send in the master inbox (2026-12-31)

- **Send later**: the arrow next to Send offers tomorrow and Monday at 8:00 or any time up to a
  year ahead, in the device's time zone or another one the user picks. "Always use this time
  zone", or Profile → Time zone, keeps it on the account (`users.time_zone`, migration
  `3b7e9d2c5a14`, `PATCH /auth/me`); times of scheduled mail then show in it. Other times in the
  app stay in the device's. The server only
  gets the moment, in UTC. The mail is checked and built when it is scheduled, and
  kept whole with its attachments in `inbox_scheduled_mail` (migration `1717968b4b03`), 50 per
  member at most. So a reply or forward still goes out if the original is deleted meanwhile.
- **Sending**: beat runs `send_due_scheduled_mail` every minute, which queues one
  `send_scheduled_mail` per mail on `mailsync`. It checks again that the writer is active, may
  send and may read the mailbox. Removing the member or the mailbox deletes the mail.
- **Never twice**: a worker marks the mail `sending` and commits before it sends. If the
  connection breaks while sending, or the worker dies (`sending` for 15 minutes), it becomes
  `unsure`, "Check before resending". Other failures become `failed` with the reason. Nothing is
  retried by itself, except mail over the mailbox's hourly limit, which waits.
- **Scheduled** in the folder pane (`?scheduled=1`) lists the user's own mail: send now, change
  the time, cancel. A bar above the inbox says when one needs attention. Cancelling deletes the
  text; it does not go back to a draft.
- **Undo send** is in the browser (`outbox.tsx`): Send holds the mail for 10 seconds, then calls
  `POST /inbox/send`. Leaving the inbox or hiding the tab sends it at once, without Undo.
- **Deploy**: run the migrations, restart the API, workers and beat, and reload nginx: its 30 MB
  upload limit now covers `/api/v1/inbox/scheduled` too.
