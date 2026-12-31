import type { Metadata } from "next";
import Link from "next/link";

import { BrandMark } from "@/components/common";
import { ThemeToggle } from "@/components/theme-toggle";

// Public: outside the (app) and (auth) groups, so it needs no sign-in.
// Keep in step with the backend: cookie names and lifetimes (core/config.py, api/v1/auth.py),
// raw report retention (raw_report_retention_days), backups (deploy/backup, BACKUP_KEEP_DAYS),
// the log size cap (x-logging in docker-compose.prod.yml) and the 14 days of searchable logs
// (deploy/loki/loki.yml), the copied mail's history
// (inbox_history_days), the AI providers (backend/app/ai/providers.py) and what each AI feature
// sends (backend/app/inbox/ai.py, backend/app/services/insights_service.py).
const PRODUCT = "Inbox Fairy";
const CONTACT = "support@voltradix.com";
const UPDATED = "31 December 2026";

export const metadata: Metadata = {
  title: "Privacy and cookies",
  description: `How ${PRODUCT} collects, uses and protects your data, and the cookies it uses.`,
};

const COOKIES = [
  {
    name: "dmarc_session",
    kind: "Cookie",
    purpose: "Keeps you signed in. Your browser's scripts cannot read it.",
    lasts: "Up to 14 days, or until you sign out",
  },
  {
    name: "dmarc_csrf",
    kind: "Cookie",
    purpose: "Proves that requests to change your data come from this site, not from another one.",
    lasts: "Up to 14 days, or until you sign out",
  },
  {
    name: "theme",
    kind: "Local storage",
    purpose: "Remembers whether you chose the light or dark theme.",
    lasts: "Until you clear your browser data",
  },
  {
    name: "sidebar-hidden",
    kind: "Local storage",
    purpose: "Remembers whether you collapsed the sidebar.",
    lasts: "Until you clear your browser data",
  },
  {
    name: "inbox-layout",
    kind: "Local storage",
    purpose: "Remembers how you arranged the master inbox: pane sizes, where the reading pane goes, and the view.",
    lasts: "Until you clear your browser data",
  },
  {
    name: "inbox-draft:…",
    kind: "Local storage",
    purpose:
      "Keeps the recipients, subject and text of mail you are writing, so a reload doesn't lose it. Not the files you attach.",
    lasts: "Until you send or discard that mail",
  },
  {
    name: "ask-ai:…",
    kind: "Session storage",
    purpose: "Keeps your Ask AI conversation, so a reload doesn't lose it.",
    lasts: "Until you start a new conversation or close the tab",
  },
];

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <section className="space-y-3">
      <h2 className="text-lg font-semibold tracking-tight text-foreground">{title}</h2>
      {children}
    </section>
  );
}

const email = (
  <a href={`mailto:${CONTACT}`} className="text-foreground underline underline-offset-4">
    {CONTACT}
  </a>
);

export default function PrivacyPage() {
  return (
    <div className="min-h-screen bg-[radial-gradient(ellipse_at_top,var(--accent),var(--background)_40%)] px-4 py-10">
      <div className="mx-auto max-w-3xl">
        <header className="mb-8 flex items-center justify-between">
          <Link href="/" className="flex items-center gap-2.5">
            <BrandMark className="size-9 rounded-lg" />
            <span className="text-lg font-semibold tracking-tight">{PRODUCT}</span>
          </Link>
          <ThemeToggle />
        </header>

        <article className="space-y-8 rounded-xl border bg-card p-6 text-sm leading-relaxed text-muted-foreground shadow-lg shadow-primary/5 sm:p-10 [&_li]:ml-5 [&_li]:list-disc [&_li]:pl-1 [&_strong]:text-foreground [&_ul]:space-y-2">
          <div className="space-y-2">
            <h1 className="text-2xl font-semibold tracking-tight text-foreground">Privacy and cookies</h1>
            <p>Last updated {UPDATED}</p>
            <p>
              {PRODUCT} (app.voltradix.com) helps organizations check that the email sent from their domains is
              authenticated, and read and answer the mail of their own mailboxes in one inbox. This page explains what we collect, why we need it, how long we keep it, and the
              cookies we use. If you have a question, email {email}.
            </p>
          </div>

          <Section title="What we collect">
            <ul>
              <li>
                <strong>Your account.</strong> Your email address and, if you give it, your name. We store your
                password only as a one-way hash, so nobody can read it, including us. We also keep your
                organization&apos;s name, its members and their roles, and the email addresses of people you
                invite.
              </li>
              <li>
                <strong>Your domains and their DMARC reports.</strong> The domains you add, and the aggregate
                reports that mail providers send about mail that uses those domains. These reports list sending IP
                addresses, domain names, message counts and the results of SPF, DKIM and DMARC checks. They do not
                contain the content of any email or the addresses of its recipients.
              </li>
              <li>
                <strong>Mailboxes you connect to the master inbox.</strong> The mailbox&apos;s address and server
                settings, and what we need to sign in to it: an app password, or a sign-in token from Google or
                Microsoft. We keep a copy of the mail in all of its folders from the last 90 days, or from a later
                start you choose: senders,
                recipients, subjects, dates, the text of each message, and the names and sizes of attachments. We
                don&apos;t keep the attachments themselves; we fetch one from your mailbox when you download it.
              </li>
              <li>
                <strong>Mail you write in the master inbox.</strong> It is sent from your mailbox, through its own
                server or Google or Microsoft, and filed in its Sent folder, where we copy it like the rest of your
                mail. We don&apos;t keep the files you attach once the message is sent. We also keep the signature you
                set for each mailbox.
              </li>
              <li>
                <strong>AI features, if your organization turns them on.</strong> A short summary and a label for
                each new reply, the latest AI explanation of each domain and sending source, and your
                organization&apos;s own AI provider key if it uses one. We don&apos;t keep Ask AI conversations or
                the monthly summary emails.
              </li>
              <li>
                <strong>Support conversations.</strong> What you write to our support team, our replies, and the
                email address you write from.
              </li>
              <li>
                <strong>Billing.</strong> Your plan, the amounts paid and Razorpay&apos;s order and payment
                references. You enter card, UPI or bank details on Razorpay&apos;s checkout, and they never reach
                our servers.
              </li>
              <li>
                <strong>Activity and security records.</strong> A log of actions taken in your organization (for
                example, who added a domain, and when), which your organization&apos;s owner can see. Our servers
                also record each request&apos;s IP address, the page or address requested and when, and we use IP
                addresses to limit repeated sign-in attempts.
              </li>
            </ul>
          </Section>

          <Section title="Why we use it">
            <ul>
              <li>To provide the service you signed up for: your dashboard, reports and support.</li>
              <li>
                To show the mail of the mailboxes you connect, make the changes you ask for (such as moving or
                deleting a message), send the mail you write and, if your organization turns them on, summarize new
                replies.
              </li>
              <li>
                If your organization turns them on, to explain your DMARC data in plain English, answer the
                questions you ask about it, and email its owners and admins a monthly summary.
              </li>
              <li>
                To send the emails the service needs: email verification, password resets, invitations, notices
                that your trial is ending, and replies to your support requests.
              </li>
              <li>To keep accounts secure, prevent abuse and fix problems.</li>
              <li>To take payments and keep the billing records that tax law requires.</li>
            </ul>
            <p>
              We do not sell your data, show advertising or track you across other websites. We only email you
              about your account and the service.
            </p>
          </Section>

          <Section title="Who else handles it">
            <ul>
              <li>
                <strong>Linode (Akamai Cloud)</strong> hosts our servers and database.
              </li>
              <li>
                <strong>Razorpay</strong> processes payments. When you pay, our billing page loads Razorpay&apos;s
                checkout, which may set its own cookies.{" "}
                <a
                  href="https://razorpay.com/privacy/"
                  className="text-foreground underline underline-offset-4"
                  target="_blank"
                  rel="noreferrer"
                >
                  Razorpay&apos;s privacy policy
                </a>{" "}
                applies to what you enter there.
              </li>
              <li>
                <strong>Cloudflare</strong> checks that whoever fills in our sign-up form is a person, with
                Cloudflare Turnstile. The check runs only on the sign-up page, and Cloudflare receives your IP address and
                technical details of your browser. We don&apos;t send it your name, email address or password.{" "}
                <a
                  href="https://www.cloudflare.com/turnstile-privacy-policy/"
                  className="text-foreground underline underline-offset-4"
                  target="_blank"
                  rel="noreferrer"
                >
                  Cloudflare&apos;s Turnstile privacy policy
                </a>{" "}
                applies to it.
              </li>
              <li>
                <strong>Our email delivery service</strong> sends our emails to you.
              </li>
              <li>
                <strong>AI providers</strong>, only for the AI features your organization turns on. For AI reply
                summaries, the provider receives each new reply&apos;s sender, subject and new text (not the earlier
                messages quoted below it) and sends back the summary. For AI explanations, Ask AI and the monthly
                summary email, it receives figures worked out from your DMARC and TLS reports, such as message
                counts, pass rates, sending IP addresses and sender and domain names, and your domains&apos; DNS
                records, never the report files or any email. Ask AI also sends the questions you type and the
                conversation so far. With Inbox Fairy AI it is the provider we use; with your
                organization&apos;s own key, the one you chose. Either way it is Anthropic, OpenAI, xAI or Groq, and
                each of them says in its API terms that it does not use data sent through its API to train its
                models.
              </li>
              <li>
                <strong>Google and Microsoft</strong>, when you connect a Gmail, Google Workspace or Microsoft 365
                mailbox by signing in with them. We use that access only to copy the mailbox&apos;s mail, make the
                changes you ask for (read and flag marks, moving and deleting), and send the mail you write. You can end it at any time by removing
                the mailbox here, or in your Google or Microsoft account settings.
              </li>
              <li>
                <strong>Our own support staff</strong> can see your account and organization data when they need
                to, for example to answer a support request. They do not read the mail in your connected mailboxes
                unless you ask them to, it is needed for security, or the law requires it.
              </li>
            </ul>
            <p>We share data with others only when the law requires it.</p>
          </Section>

          <Section title="Data from Google accounts">
            <p>
              {PRODUCT}&apos;s use and transfer to any other app of information received from Google APIs will adhere
              to the{" "}
              <a
                href="https://developers.google.com/terms/api-services-user-data-policy"
                className="text-foreground underline underline-offset-4"
                target="_blank"
                rel="noreferrer"
              >
                Google API Services User Data Policy
              </a>
              , including the Limited Use requirements. We use mail from Google accounts only to show it to you,
              make the changes you ask for, send the mail you write and, if your organization turns them on, make AI reply summaries. We never use it
              to develop, improve or train AI or machine learning models, never sell it, and never use it for
              advertising.
            </p>
          </Section>

          <Section title="How long we keep it">
            <ul>
              <li>
                Your account, domains and parsed report data: for as long as your account is open. Your plan sets
                how much report history you can view.
              </li>
              <li>The original report files that mail providers send: 90 days, then they are deleted.</li>
              <li>
                Mail copied from your mailboxes: 90 days after it arrived, then it is deleted. Removing a mailbox
                deletes its copy and its sign-in details at once.
              </li>
              <li>AI reply summaries: as long as the message they summarize.</li>
              <li>AI explanations: until someone asks for a new one, or the domain they explain is deleted.</li>
              <li>Signatures: until you change them, the mailbox is removed, or you leave the organization.</li>
              <li>Sign-in sessions: they end after 72 hours without use, and after 14 days at most.</li>
              <li>
                Links we email you: email verification links expire after 48 hours, password reset links after 1
                hour, and invitations after 7 days.
              </li>
              <li>Payment records: as long as tax and accounting law requires.</li>
              <li>Backups: 14 days, after which each backup is deleted.</li>
              <li>
                Server logs, which include IP addresses: we keep a searchable copy for 14 days. The original log
                files have a fixed amount of space, and their oldest entries are deleted automatically as new ones
                are written.
              </li>
            </ul>
            <p>
              To delete your account or organization, email {email}. We will delete its data within 30 days,
              except the payment records we must keep by law. Copies in backups are deleted as those backups
              expire.
            </p>
          </Section>

          <Section title="Your rights">
            <p>
              You can ask us for a copy of your data, or ask us to correct it, delete it or stop using it. You can
              reset your password yourself from Settings. For anything else, email {email} and we will reply
              within 30 days. You can also complain to your data protection authority.
            </p>
          </Section>

          <Section title="How we protect it">
            <p>
              All traffic uses HTTPS. Your password and the sign-in tokens we issue are stored only as one-way
              hashes. Mailbox passwords, Google and Microsoft sign-in tokens and AI provider keys are encrypted,
              because we need them to connect for you, and they are never shown again. Each organization sees
              only its own data, member roles control what each person can change, and the mail of a connected
              mailbox is visible only to the members it is shared with. Email is cleaned of scripts before it is
              shown, and images from the web stay blocked until you choose to show them.
            </p>
          </Section>

          <Section title="Cookies and browser storage">
            <p>
              We use two cookies, both needed to sign you in securely, and keep your display preferences, the
              mail you are still writing and your Ask AI conversation in your browser. We use no analytics, advertising or tracking cookies. Cookies this necessary do not need
              your consent, so we do not show a cookie banner.
            </p>
            <div className="divide-y rounded-lg border">
              {COOKIES.map((c) => (
                <div key={c.name} className="grid gap-1 p-4 sm:grid-cols-[11rem_1fr] sm:gap-4">
                  <div>
                    <div className="font-mono text-xs text-foreground">{c.name}</div>
                    <div className="text-xs">{c.kind}</div>
                  </div>
                  <div>
                    <p>{c.purpose}</p>
                    <p className="text-xs">Lasts: {c.lasts}</p>
                  </div>
                </div>
              ))}
            </div>
            <p>
              If you block cookies for this site in your browser, you will not be able to sign in. The payment
              cookies Razorpay may set are covered under &ldquo;Who else handles it&rdquo; above.
            </p>
          </Section>

          <Section title="Children">
            <p>{PRODUCT} is a service for businesses and is not meant for anyone under 18.</p>
          </Section>

          <Section title="Changes to this page">
            <p>
              When we change this page we update the date at the top. If a change affects how we use your data,
              we will email account owners before it takes effect.
            </p>
          </Section>
        </article>
      </div>
    </div>
  );
}
