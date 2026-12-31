# Deployment

Production runs on **one Linux server** with Docker Compose
([docker-compose.prod.yml](docker-compose.prod.yml)):

| Service | What it does | Reachable from outside |
| ------- | ------------ | ---------------------- |
| `nginx` | HTTPS, security headers; `/api/` → `api`, everything else → `frontend` | ports 80 and 443 |
| `certbot` | Renews the Let's Encrypt certificate (checks twice a day) | no |
| `frontend` | Next.js server | no |
| `migrate` | Runs `alembic upgrade head`, then exits; `api` starts only if it succeeds | no |
| `api` | FastAPI | no |
| `worker`, `worker-parsing` | Celery workers (`default` and `parsing` queues) | no |
| `worker-mailsync` | Celery worker for the master inbox (`mailsync` queue): mailbox sync, AI reply summaries and the monthly AI summary emails (section 13) | no |
| `beat` | Celery beat (scheduled jobs) | no |
| `collector` | Reads the report mailbox over IMAP | no |
| `backup` | Daily database dump + raw report files into `./backups`, each test-restored | no |
| `prometheus`, `loki`, `alloy`, `grafana` | Monitoring: metrics and logs (section 7) | Grafana on the server's loopback only |
| `postgres`, `redis` | Data | no |

Every service has `restart: unless-stopped`, so they come back after a crash or a reboot.
Raw report files live in the `app_data` volume, the database in `postgres_data`.

## 1. Prepare the server

- A Linux server with Docker Engine and the Compose plugin (`docker compose version`).
- DNS: an `A` (and `AAAA`, if the server has IPv6) record for your app domain pointing at
  the server.
- Firewall: allow inbound 22, 80 and 443 only.
- Clone the repository on the server.

## 2. Configure

```bash
cp .env.production.example .env.production
chmod 600 .env.production
```

Fill in every value **before the first `up`**. The secrets can be generated in place; this
writes them into the file without printing them:

```bash
DB_PASS=$(openssl rand -hex 24)
sed -i \
  -e "s|^APP_SECRET_KEY=.*|APP_SECRET_KEY=$(openssl rand -hex 32)|" \
  -e "s|^REPORTING_TOKEN_SECRET=.*|REPORTING_TOKEN_SECRET=$(openssl rand -hex 32)|" \
  -e "s|^POSTGRES_PASSWORD=.*|POSTGRES_PASSWORD=$DB_PASS|" \
  -e "s|^DATABASE_URL=.*|DATABASE_URL=postgresql+psycopg://dmarc:$DB_PASS@postgres:5432/dmarc|" \
  -e "s|^GRAFANA_ADMIN_PASSWORD=.*|GRAFANA_ADMIN_PASSWORD=$(openssl rand -hex 16)|"   -e "s|^MAILBOX_ENCRYPTION_KEYS=.*|MAILBOX_ENCRYPTION_KEYS=$(openssl rand -base64 32 | tr '+/' '-_')|" \
  .env.production
```

Then edit the rest by hand (`nano .env.production`): `APP_DOMAIN`, `FRONTEND_BASE_URL`
(`https://` + your domain), `CORS_ORIGINS`, `REPORTING_DOMAIN`, `LETSENCRYPT_EMAIL`,
`ALERT_EMAIL`, the `SMTP_*` settings, and the Razorpay and mailbox settings. The master
inbox's optional Google, Microsoft and AI settings are in section 13.
Check that nothing is left unfilled; this should print nothing:

```bash
grep -nE "replace-me|^SMTP_HOST=$|example\.com" .env.production
```

- `REPORTING_LOCAL_PART` and `REPORTING_DOMAIN` only set the first reporting address. Once
  a platform admin saves one under Platform → Settings, that one is used and editing these
  two settings changes nothing. The new address must deliver to the same mailbox
  (`IMAP_*`).
- Use the same password in `POSTGRES_PASSWORD` and inside `DATABASE_URL`.
- **Postgres takes its password only once**, when the first `up` creates its volume.
  Changing `POSTGRES_PASSWORD` afterwards does not change the database's password. To change
  it later, set the new value in both places in the file, then run (with `DB_PASS` set to it):
  `$COMPOSE exec postgres psql -U dmarc -d dmarc -c "ALTER USER dmarc PASSWORD '$DB_PASS';"`
- Compose expands `$` in every value, so a password such as `ab$cd` would arrive as `ab`.
  Put any value containing `$` in single quotes: `SMTP_PASSWORD='ab$cd'`. (Generated
  secrets never contain `$`.)
- `.env.production` is gitignored. It is the only place production secrets live; keep a
  copy in your password manager. Never commit it, paste it into tickets, or bake it into
  an image (both `.dockerignore` files exclude `.env*`).
- The API, workers and collector **refuse to start** with placeholder or short secrets,
  an `http://` `FRONTEND_BASE_URL`, or no `SMTP_HOST`. The error names the setting,
  never its value.

## 3. First start

```bash
export COMPOSE="docker compose -f docker-compose.prod.yml --env-file .env.production"
$COMPOSE build                       # builds dmarc-backend and dmarc-frontend:$APP_VERSION
sh deploy/init-letsencrypt.sh        # first certificate (try --staging first if unsure)
$COMPOSE up -d
$COMPOSE ps                          # everything "running" / "healthy"; migrate "exited (0)"
```

If `up` stops with `service "migrate" didn't complete successfully: exit 1` (and api, nginx
and backup "not started"), the reason is in its log:

```bash
$COMPOSE logs migrate | tail -5
```

| Log says | Fix |
|---|---|
| `Unsafe production settings: ...` | `.env.production` still has placeholders, short or identical secrets, `http://`, or no `SMTP_HOST`. Fix each named setting (section 2) and run `$COMPOSE up -d` again. |
| `password authentication failed` | The database kept the password from its first start. Run the `ALTER USER` command from section 2. |
| `could not translate host name` / `connection refused` | `DATABASE_URL` must use the host `postgres`, not `localhost`. |

### The first certificate

Nginx **will not start without a certificate** for `APP_DOMAIN`. Its log then repeats
`cannot load certificate "/etc/letsencrypt/live/<domain>/fullchain.pem"` and
`docker ps` shows it `Restarting`. The fix is `sh deploy/init-letsencrypt.sh`, which starts
Nginx on a temporary self-signed certificate, then asks Let's Encrypt for the real one.

Before running it, check from the server:

```bash
dig +short app.example.com        # your domain: must give the server's public IP
curl -sI http://app.example.com/.well-known/acme-challenge/test | head -1
```

Once Nginx is running, the `curl` must answer `404 Not Found` (that is Nginx; the file does not
exist). Let's Encrypt only uses port 80 for this check; 443 stays down until Nginx is up.

Get a test certificate first. Failed real requests are rate limited (5 per hour); test ones
are not:

```bash
sh deploy/init-letsencrypt.sh --staging     # must end with "Done: https://<domain>"
# then replace the test certificate with a real one:
$COMPOSE run --rm --entrypoint sh certbot -c \
  'rm -rf /etc/letsencrypt/live/app.example.com* /etc/letsencrypt/archive/app.example.com* /etc/letsencrypt/renewal/app.example.com*'
sh deploy/init-letsencrypt.sh
```

If the request fails, the script puts the temporary certificate back so Nginx keeps running.
Fix the cause and run it again.

| Error | Cause and fix |
|---|---|
| `Invalid response from http://<domain>/.well-known/acme-challenge/...: 503` (or a timeout) | Nothing on the server answered port 80, so the provider's network answered instead. Some providers give the server only a private IP and forward the public one to it, so `ip addr` won't show the public IP. Check that Nginx is `running`, and that port 80 is open in the provider's cloud firewall as well as `ufw`. |
| `live directory exists for <domain>` | A certificate folder is already there, often a temporary one. Remove it with the `rm -rf` command above, then run the script again. |
| Script output shows `...uesting the Let's Encrypt certificate` (start of the line overwritten) | `.env.production` has Windows (CRLF) line endings, usually from editing it on Windows. Run `sed -i 's/\r$//' .env.production`. (The script now strips them itself.) |
| `too many failed authorizations` | You hit the rate limit. Wait an hour, and use `--staging` until the test run works. |

After that, the `certbot` service renews the certificate, and Nginx reloads it every 6 hours.

### Behind a load balancer (Linode NodeBalancer)

If every line in `$COMPOSE logs nginx` shows the same private `client_ip` (e.g. `10.0.0.4`), a
load balancer is in front. Fix it before launch. Otherwise every visitor shares one IP, and
the rate limits apply to all of them together. Sign-up allows 10 per hour per IP, so that
would be 10 sign-ups per hour in total.

Use this NodeBalancer setup. TLS stays on this server, so Let's Encrypt keeps working:

| Port | Protocol | Proxy Protocol | Backend |
|---|---|---|---|
| 80 | HTTP | – | server port 80 (sends `X-Forwarded-For`) |
| 443 | **TCP** | **v1** | server port 443 |

Switch it on in this order. Steps 3 and 4 must follow each other quickly. Until both are
done, HTTPS fails, because Nginx and the NodeBalancer disagree about the Proxy Protocol.

1. Make sure the server has the current code (`git pull`). Older versions of
   `deploy/nginx/app.conf.template` and `docker-compose.prod.yml` ignore the settings below.
2. Add to `.env.production` the private range that holds the NodeBalancer's address. It is
   shown on the Linode VPC page.

   ```bash
   TRUSTED_PROXY=10.0.0.0/24
   NGINX_PROXY_PROTOCOL=proxy_protocol
   ```

3. Run `$COMPOSE up -d nginx`. It must say **Recreated**. If it says "Running", Nginx did not
   pick up the change (see step 1).
4. NodeBalancer, port 443: set **Proxy Protocol** to **v1**. Keep the protocol as TCP. Its
   health check must be a TCP connection, not HTTP.
5. Check that `client_ip` now shows real public addresses:

   ```bash
   $COMPOSE logs --tail 5 nginx
   ```

| Symptom | Cause and fix |
|---|---|
| `client_ip` is still `10.0.0.4` and `up -d nginx` said "Running" | The server has old files. `git pull`, then run `$COMPOSE up -d nginx` again. |
| HTTPS fails with an SSL error, and Nginx logs no `broken header` | Proxy Protocol is on at the NodeBalancer but not in Nginx (steps 1–3 not done). Set it back to **None** until Nginx is ready. |
| HTTPS fails, and Nginx logs `broken header` | Nginx expects Proxy Protocol but the NodeBalancer doesn't send it. Do step 4, or remove `NGINX_PROXY_PROTOCOL` and re-run step 3. |
| Port 80 lines still show `10.0.0.4` | `TRUSTED_PROXY` doesn't cover the NodeBalancer's address. Use the subnet from the VPC page. |

To switch it off: set Proxy Protocol back to **None** at the NodeBalancer, empty both
settings in `.env.production`, and run `$COMPOSE up -d nginx`.

Never set `TRUSTED_PROXY` wider than your private network: a trusted address can claim
to be any client.

Then create the platform admin account: register in the browser, verify the email, and
run:

```bash
$COMPOSE exec api python -m app.cli grant-platform-admin you@example.com
```

## 4. Deploy a new version

Tag images with the commit, so the previous version stays on the server for rollback:

```bash
$COMPOSE exec backup sh /scripts/backup.sh   # a fresh backup to go back to
git pull
sed -i "s/^APP_VERSION=.*/APP_VERSION=$(git rev-parse --short HEAD)/" .env.production
$COMPOSE build
$COMPOSE up -d                       # runs migrations, then replaces the containers
$COMPOSE ps
```

## 5. Roll back

1. Find the previous tag: `docker image ls dmarc-backend`.
2. If the new version added a migration, undo it **before** switching back, using the new
   image (it is the one that knows the migration):
   `$COMPOSE run --rm migrate alembic downgrade <previous revision>`.
   `alembic history` lists revisions. Skip this if no migration was added.
3. Set `APP_VERSION=<previous tag>` in `.env.production` and run `$COMPOSE up -d`.

## 6. Day to day

```bash
$COMPOSE logs -f api                 # or worker, collector, nginx, ...
$COMPOSE restart worker
$COMPOSE exec postgres psql -U "$POSTGRES_USER" "$POSTGRES_DB"
```

Certificates renew on their own; Nginx reloads every 6 hours to pick them up.

## 7. Monitoring

Prometheus scrapes the API's `/api/v1/metrics` every 30 seconds (internal network only;
Nginx answers 404 to that path from outside) and keeps 30 days. Grafana shows the
**DMARC Analyzer** dashboard and emails alerts to `ALERT_EMAIL` through your SMTP server.

Grafana listens on the server's loopback only. Open it through an SSH tunnel:

```bash
ssh -L 3001:127.0.0.1:3001 you@your-server
# then browse to http://localhost:3001 and sign in as admin / GRAFANA_ADMIN_PASSWORD
```

Alerts (Grafana → Alerting; defined in `deploy/grafana/provisioning/alerting/rules.yml`):

| Alert | Fires when |
| ----- | ---------- |
| API is down | Prometheus can't scrape the API for 2 minutes |
| Database or Redis unreachable | the API can't reach one of them for 2 minutes |
| Report mailbox not polled | no successful poll for 15 minutes |
| Processing jobs are stuck | a job has been queued for 15 minutes |
| Processing jobs failed | any job failed in the last hour |
| API returning server errors | 5xx answers for 10 minutes |

Logs: in Grafana, open **Explore** and pick **Loki**. Alloy sends it every service's log, kept
14 days. Useful searches (type them in **Code** mode):

| Search | Shows |
| ------ | ----- |
| `{service="api"}` | one service: `nginx`, `worker`, `worker-mailsync`, `collector`, ... |
| `{service=~".+"} \| detected_level="error"` | errors from every service |
| `{service="api"} \|= "Turnstile"` | lines with a word in them |
| `{service=~"api\|nginx"} \|= "<request id>"` | one request, from Nginx to the API |
| `{service="nginx"} \| json \| status >= 500` | requests that failed |

The first deploy with Loki recreates every container, PostgreSQL and Redis included, because
their log settings changed: a minute or so of downtime. Logs from before it aren't in Loki.
Loki keeps 14 days however much is logged; see what that takes with
`docker system df -v | grep loki_data`. If Grafana has no new logs, look at
`$COMPOSE logs --tail 20 alloy loki`.

Without Grafana: every service writes JSON lines to its container log (`$COMPOSE logs -f api`). The
API and Nginx lines carry the same `request_id`, which is also returned to the browser as
`X-Request-ID`, so one failing request can be followed end to end. Secret-looking fields
are written as `[redacted]`, and query strings are never logged.

Each service keeps at most 50 MB of logs (5 files of 10 MB, `x-logging` in
`docker-compose.prod.yml`); Docker deletes the oldest file as a new one starts. The API and
Nginx logs hold visitors' IP addresses, and the app's privacy page promises they are not
kept forever, so keep this cap and Loki's 14 days (`deploy/loki/loki.yml`). A change to it applies when containers are recreated:
`$COMPOSE up -d` does that for every service whose settings changed, and deletes the old
containers' logs with them.

Health checks: `api` (database and Redis reachable), `frontend`, the three Celery workers
(`inspect ping`), and `collector` (its loop has run in the last 20 minutes). `$COMPOSE ps`
shows each one's state.

## 8. Backups

The `backup` service runs once a day at `BACKUP_HOUR` (UTC, default 2), and right away the
first time it starts. Each run writes to `./backups` on the server:

- `db-<stamp>.dump`: the whole database (`pg_dump` custom format);
- `files-<stamp>.tar.gz`: the raw report files from the `app_data` volume.

Before a backup counts, its dump is restored into a scratch database and checked (same
migration revision as the live database, tables readable); the scratch copy is dropped.
Only then are the files given their final names and `backups/last-success` updated. Backups
older than `BACKUP_KEEP_DAYS` (default 14) are deleted. `$COMPOSE ps` shows `backup` as
unhealthy if the last good backup is more than 26 hours old. Its log:
`$COMPOSE logs backup`.

Back up now (for example before a risky deploy):

```bash
$COMPOSE exec backup sh /scripts/backup.sh
```

**Copy backups off the server.** A backup on the same disk does not survive losing the
server. Copy `./backups` somewhere else every day, for example with a cron job on another
machine:

```bash
rsync -a --delete you@your-server:/path/to/DMARC-TOOL/backups/ /srv/dmarc-backups/
```

The files contain every customer's data: keep the copy encrypted and access-restricted.
`.env.production` is not in the backup; keep it in your password manager (section 2).

## 9. Restore from a backup

This replaces the database and raw report files with the backup. Everything written since
that backup is lost.

```bash
ls backups/                                   # pick a stamp, e.g. 20261206T020000Z
$COMPOSE stop nginx api worker worker-parsing worker-mailsync beat collector
$COMPOSE exec backup sh /scripts/restore.sh 20261206T020000Z
$COMPOSE up -d                                # migrate brings an older schema up to date
```

If the backup is from a newer version than the images now running, set `APP_VERSION` to
that version first (section 5).

On a new server: set up as in sections 1-3 (same `.env.production`), copy the whole backup
folder (with `last-success`) into `./backups`, start only `postgres` and `backup`
(`$COMPOSE up -d postgres backup`), then run the restore command above and `$COMPOSE up -d`.

## 10. Failed jobs

Each report attachment is parsed by a job. Jobs retry transient errors on their own
(4 retries over about 40 minutes). A job whose worker died mid-way (crash, out of memory,
a deploy) is re-queued automatically after 30 minutes, and marked failed after 5 attempts
so one bad file can't loop forever. The "Processing jobs failed" alert fires when any job
ends up failed.

See what failed and why:

```bash
$COMPOSE exec api python -m app.cli failed-jobs
$COMPOSE exec api python -m app.cli failed-jobs --error-code retries_exhausted
```

Once the cause is fixed (an outage is over, or a parser fix is deployed), retry:

```bash
$COMPOSE exec api python -m app.cli retry-jobs --error-code retries_exhausted
$COMPOSE exec api python -m app.cli retry-jobs <job id> <job id>
```

Retrying is safe to repeat: a report that was already stored is never stored twice. Error
codes such as `invalid_xml` or `domain_mismatch` mean the file itself is bad; retrying
them fails again. Jobs whose raw file was already deleted (section 11) are skipped.

## 11. Data retention

| Data | Kept |
| ---- | ---- |
| Raw report files (attachments) | `RAW_REPORT_RETENTION_DAYS` (default 90; 0 = forever), then deleted by a daily job |
| Parsed reports, records and analytics | indefinitely (a plan's history limit only hides older data; there is no organization deletion yet) |
| Attachment rows (hash, size, status) | with the reports, so a deleted file is still accounted for |
| Full report emails | never stored; only their attachments |
| Mail copied from customers' mailboxes (master inbox) | `INBOX_HISTORY_DAYS` (default 90) after it arrived, then deleted by a daily job. Removing a mailbox deletes its copy and saved sign-in at once |
| Attachments of that mail | never stored; fetched from the mailbox on each download |
| AI reply summaries | with the message they summarize |
| AI explanations of a domain or sending source | until someone asks for a new one, or their domain is deleted |
| Ask AI conversations, monthly AI summary emails | never stored |
| Backups | `BACKUP_KEEP_DAYS` (section 8), so a deleted raw file stays in backups that long |

Files not parsed yet, or with a job queued or running, are never deleted. To keep raw
files longer, raise `RAW_REPORT_RETENTION_DAYS` and run `$COMPOSE up -d`.

## 12. Capacity, rate limits and security headers

- **API workers:** `API_WORKERS` (default 2) sets the number of API processes. Use about one
  per CPU core: one Python process can only use one core. Each process keeps up to 15
  database connections, so stay well under PostgreSQL's 100 (for example 4 workers = 60).
- **Measured** (Phase 8 load test: 3 domains, 6 months, 3,240 reports, 65,000 records; 10
  users clicking without pause; Docker Desktop on a 12-core laptop): with 4 workers the API
  served 34 requests/s with no errors; dashboard summary p50 0.56 s / p95 1.5 s, other
  pages p50 0.08-0.3 s. Ten users with no pauses is the load of many more real users.
- **Rate limits, two layers:** the API limits sign-in, sign-up, password reset, domain,
  invitation and AI actions per account or IP (stored in Redis; if Redis is down these allow
  requests rather than lock everyone out). Nginx also limits every client IP to 20 API
  requests/s (bursts of 100) and 2 sign-in-type requests/s (bursts of 20), answering
  `429`. Users behind one office NAT share an IP; raise the Nginx rates if they hit it.
- **Sign-up check (optional):** Cloudflare Turnstile keeps bots off the sign-up form. In the
  Cloudflare dashboard, Turnstile → Add widget: mode Managed, hostname your `APP_DOMAIN` (the
  domain doesn't have to be on Cloudflare). Put both keys in `.env.production` as
  `TURNSTILE_SITE_KEY` and `TURNSTILE_SECRET_KEY`, recreate the API and reload Nginx, then sign
  up once to try it. If Cloudflare can't answer, or the secret key is wrong, sign-ups are let
  through and the API logs `Turnstile`. Empty both keys to turn it off.
- **Outages:** if PostgreSQL restarts, requests during the gap get `503` with
  `Retry-After` and the API reconnects on its own. If Redis is down, pages keep working;
  new report jobs wait in the database and are sent once Redis is back.
- **Security headers** (Nginx): HSTS, `X-Frame-Options: DENY`, `nosniff`, a referrer and
  permissions policy, and a Content-Security-Policy that allows only this site plus
  Razorpay Checkout and Cloudflare Turnstile. Adding a third-party script or font means adding its origin there.

## 13. Master inbox

Customers connect their own mailboxes and read, organize, reply to, forward and write mail
in one inbox. The `worker-mailsync` service copies their mail, files Sent copies of what
they send, and makes the AI reply summaries.

### Turning it on

1. **Ask Linode to lift its block on outgoing mail ports** (a support ticket). Mailboxes
   connected over IMAP send mail through their own SMTP server on port 465 or 587, and
   Linode blocks those ports by default. Google and Microsoft mailboxes send over HTTPS and
   don't need it.
2. On a server set up before the master inbox, add the encryption key (new servers get it
   in section 2):

   ```bash
   grep -q '^MAILBOX_ENCRYPTION_KEYS=' .env.production ||
     printf '
MAILBOX_ENCRYPTION_KEYS=%s
' "$(openssl rand -base64 32 | tr '+/' '-_')" >> .env.production
   ```

   It encrypts every saved mailbox password, sign-in token and AI key. **Keep a copy in your
   password manager.** Without it, every customer must reconnect their mailboxes and enter
   their AI keys again. The API refuses to start without a valid key.
3. Copy the rest of the master inbox block from `.env.production.example`:
   `INBOX_HISTORY_DAYS` and the Google, Microsoft and AI settings below. Empty ones switch
   that part off.
4. Deploy (section 4). `$COMPOSE up -d` also starts `worker-mailsync`.

### Attachments

Mail written in the inbox can carry 25 MB of attachments in all, or 2 MB from a Microsoft
mailbox: Microsoft Graph takes at most 4 MB per message, counted after base64 encoding,
and more needs its upload sessions. Nginx lets only `POST /api/v1/inbox/send` through
with up to 30 MB (`deploy/nginx/app.conf.template`); every other request keeps the 2 MB
limit.

Nginx reads its template only when its container starts, so after the first deploy that
brings this route (or any later change to the template), run `$COMPOSE restart nginx`.
Until then, mail with more than about 2 MB of attachments is refused with `413`.

### Google sign-in (optional)

The platform admin panel's **Settings → Google APIs** page lists these steps with the values
to paste and copy buttons. In the Google Cloud console, in a project of your own:

1. Enable the **Gmail API**. Mail from Google mailboxes is sent through it.
2. Set up the OAuth consent screen: an external app with your support email, the privacy
   page `https://<APP_DOMAIN>/privacy`, your domain as an authorized domain, and the scope
   `https://mail.google.com/`.
3. Create an OAuth client ID of type "Web application" with the authorized redirect URI
   `https://<APP_DOMAIN>/api/v1/inbox/oauth/google/callback`. Save its ID and secret on the
   **Google APIs** page: Google is asked whether it knows them before they're saved, and
   the secret is stored encrypted. Or put them in `GOOGLE_OAUTH_CLIENT_ID` and
   `GOOGLE_OAUTH_CLIENT_SECRET`, then run `$COMPOSE up -d`; a client saved on the page
   replaces them.

Google ties every mailbox's sign-in to the client it was made with. After the client ID
changes, each Google mailbox stops syncing within an hour and must be reconnected. A new
secret for the same client keeps them connected.

`https://mail.google.com/` is a **restricted** scope:

- Until Google verifies the app, it stays in testing mode. Only the test users you add (at
  most 100) can connect, and their sign-in expires after 7 days, so they must reconnect
  every week.
- Opening it to every customer needs Google's app verification plus a yearly paid security
  assessment (CASA). Allow several weeks.
- Google requires the privacy page's "Limited Use" statement. It is already there.
- Customers on Google Workspace can connect before verification if their Workspace admin
  marks Inbox Fairy as trusted. The Connect mailbox dialog gives their admin the steps and
  the client ID.

### Microsoft sign-in (optional)

For work and school accounts (Microsoft 365). The platform admin panel's **Settings →
Microsoft Entra** page lists these steps with the values to paste and copy buttons. In the
Microsoft Entra admin center, under App registrations, create a new registration:

1. Supported account types: **accounts in any organizational directory** (multitenant).
   Redirect URI: platform **Web**,
   `https://<APP_DOMAIN>/api/v1/inbox/oauth/microsoft/callback`.
2. Branding & properties: the logo, the home page `https://<APP_DOMAIN>` and the privacy
   statement `https://<APP_DOMAIN>/privacy`. People see them when Microsoft asks them to
   allow the app.
3. API permissions: add the Microsoft Graph delegated permissions `offline_access`,
   `IMAP.AccessAsUser.All`, `Mail.Send` and `User.Read`.
4. Certificates & secrets: create a client secret. Save the application (client) ID and the
   secret's **Value** (not its Secret ID) on the **Microsoft Entra** page: Microsoft is asked
   whether it accepts the secret before it's saved (a mistyped client ID shows only at the
   first sign-in), and the secret is stored encrypted. Or put them in
   `MICROSOFT_OAUTH_CLIENT_ID` and `MICROSOFT_OAUTH_CLIENT_SECRET`, then run
   `$COMPOSE up -d`; an app saved on the page replaces them. A secret lasts 24 months at
   most: put a reminder in your calendar to add a new one and save it before then.
5. Optional: publisher verification (with a free Microsoft partner ID) removes the
   "unverified" warning at sign-in.

Microsoft ties every mailbox's sign-in to the app it was made with: after the client ID
changes, each Microsoft mailbox must be reconnected. A new secret for the same app keeps
them connected.

Some organizations let only their admin approve apps, and unverified apps often need it.
The Connect mailbox dialog gives customers a link for their Microsoft 365 admin: Microsoft's
admin consent page, which approves Inbox Fairy for the whole organization and comes back to
a page of ours that says how it went (no Inbox Fairy account needed). IMAP must also be on
for the mailbox. If it is off, the mailbox shows a sign-in error that says to ask their
Microsoft 365 admin.

### AI (optional)

Organizations turn AI on under Settings → AI, with their own key or with Inbox Fairy's,
and choose what it is used for: reply summaries, explanations and Ask AI, and the monthly
summary email. Set ours in the platform admin panel under Settings → Inbox Fairy AI: the
provider, the model and the API key, which is tried on a sample email before it is saved
and is stored encrypted. Until one is saved there, `AI_PLATFORM_API_KEY` is used: an
Anthropic API key from the Claude Console, with `AI_PLATFORM_MODEL` (default
`claude-sonnet-5-5`). With neither, only organizations' own keys are offered.

**Before you set the key, give every paid plan an "AI uses / month" limit** on Platform →
Billing. Every summary, explanation, question and monthly email made with your key counts
once. A plan without one gets unlimited uses on your key. Organizations without a plan get
100 a month, and 1,000 during the trial.

Explanations and Ask AI answers wait for the AI provider, so Nginx gives `/api/v1/ai/` 120
seconds instead of 60 (`deploy/nginx/app.conf.template`). After the first deploy that
brings this route, run `$COMPOSE restart nginx`; until then a slow answer ends in `504`.

The monthly summary emails are sent by an hourly `beat` job on the `mailsync` queue during
the first three days of each month, to at most 20 organizations a run. When the AI provider
is busy, an organization is tried again the next hour until the 3rd, when its email goes
out with the numbers alone, as it does at once after any other AI error.

### Changing the encryption key

1. Put a new key first in `MAILBOX_ENCRYPTION_KEYS`, followed by the old one, with a comma
   between them. Run `$COMPOSE up -d`.
2. Run `$COMPOSE exec api python -m app.cli rotate-mailbox-keys`, which re-encrypts
   everything with the new key.
3. Remove the old key and run `$COMPOSE up -d` again.
