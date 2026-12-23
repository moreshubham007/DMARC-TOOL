import { screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import DomainDetailPage from "@/app/(app)/domains/[id]/page";
import SourcesPage from "@/app/(app)/sources/page";
import type { DnsCheck, EmailHealth, PolicyGuide, SourceSummary } from "@/lib/types";

import { fakeApi, me, renderWithAuth, resetNavigation } from "./utils";

const source = (ip: string, name: string | null): SourceSummary => ({
  source_ip: ip,
  sender: { name, category: name ? "Marketing" : null, hostname: name ? "o1.ptr1.sendgrid.net" : null },
  messages: 10,
  dmarc_pass: 9,
  dmarc_fail: 1,
  dmarc_pass_rate: 0.9,
  dkim_aligned_pass: 9,
  spf_aligned_pass: 9,
  reports: 2,
  first_seen: "2026-12-01T00:00:00Z",
  last_seen: "2026-12-02T00:00:00Z",
});

describe("sending sources", () => {
  beforeEach(() => resetNavigation("/sources"));

  it("names each sender, and says so when an IP has no trustworthy name", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me() });
    server.on("GET", "/sources", {
      json: { items: [source("198.51.100.7", "Twilio SendGrid"), source("192.0.2.9", null)], total: 2, page: 1, page_size: 25 },
    });
    renderWithAuth(<SourcesPage />);

    const named = (await screen.findByText("198.51.100.7")).closest("tr")!;
    expect(within(named).getByText("Twilio SendGrid")).toHaveAttribute("title", "o1.ptr1.sendgrid.net");
    expect(within(named).getByText("Marketing")).toBeInTheDocument();
    const unnamed = screen.getByText("192.0.2.9").closest("tr")!;
    expect(within(unnamed).getByText("Not identified")).toBeInTheDocument();
  });
});

const domain = {
  id: "d1",
  domain_name: "acme.example",
  status: "active",
  dmarc_policy: "none",
  subdomain_policy: null,
  pct: null,
  dns_checked_at: "2026-12-20T00:00:00Z",
  created_at: "2026-12-01T00:00:00Z",
};

const guide = (overrides: Partial<PolicyGuide> = {}): PolicyGuide => ({
  step: "monitor",
  policy: "none",
  subdomain_policy: null,
  pct: null,
  policy_since: "2026-11-01T00:00:00Z",
  window_days: 30,
  min_days: 14,
  pass_target: 0.98,
  days_with_data: 20,
  messages: 1500,
  own_messages: 1400,
  own_passed: 1344,
  other_failing: 100,
  to_fix: [{ name: "Intuit Mailchimp", messages: 140, passed: 84 }],
  ready: false,
  next_step: "p=quarantine",
  next_record: null,
  message: "Only 96.0% of mail from your own senders passes DMARC; aim for 98%.",
  ...overrides,
});

const check = (overrides: Partial<DnsCheck>): DnsCheck => ({
  check_type: "spf",
  queried_name: "acme.example",
  status: "valid",
  value: "v=spf1 include:_spf.google.com ~all",
  detail: "Uses 1 of 10 DNS lookups.",
  findings: [],
  checked_at: "2026-12-20T00:00:00Z",
  ...overrides,
});

function openDomain(policy: PolicyGuide, health: EmailHealth) {
  resetNavigation("/domains/d1", "", { id: "d1" });
  const server = fakeApi();
  server.on("GET", "/auth/me", { json: me("analyst") });
  server.on("GET", "/domains/d1", { json: domain });
  server.on("GET", "/domains/d1/dns-checks", { json: [] });
  server.on("GET", "/domains/d1/policy-guide", { json: policy });
  server.on("GET", "/domains/d1/email-health", { json: health });
  renderWithAuth(<DomainDetailPage />);
}

describe("domain policy guide", () => {
  it("shows the current step and the senders to fix before moving on", async () => {
    openDomain(guide(), { spf: null, dkim: [] });

    expect(await screen.findByText(/Only 96.0% of mail/)).toBeInTheDocument();
    const steps = screen.getByRole("list", { name: "Path to p=reject" });
    expect(within(steps).getByText("Monitor (p=none)").closest("li")).toHaveAttribute("aria-current", "step");
    expect(within(steps).getByText("(done)")).toBeInTheDocument(); // "Publish a record"
    expect(screen.getByText("Intuit Mailchimp")).toBeInTheDocument();
    expect(screen.getByText("56 of 140 failed")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Copy record" })).not.toBeInTheDocument();
  });

  it("offers the next record to copy once ready", async () => {
    const record = "v=DMARC1; p=quarantine; rua=mailto:dmarc@acme.example";
    openDomain(guide({ ready: true, to_fix: [], next_record: record, message: "Ready: 99.5% passed." }), {
      spf: null,
      dkim: [],
    });

    expect(await screen.findByText(record)).toBeInTheDocument();
    expect(screen.getByText("_dmarc.acme.example")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Copy record" })).toBeInTheDocument();
  });
});

describe("SPF and DKIM health", () => {
  it("shows each check with a verdict and what to fix", async () => {
    openDomain(guide(), {
      spf: check({
        findings: [{ level: "warning", message: "Your record uses 9 of 10 DNS lookups." }],
      }),
      dkim: [
        check({ check_type: "dkim", queried_name: "s1._domainkey.acme.example", value: "v=DKIM1; p=x", detail: "RSA 2048-bit key" }),
        check({
          check_type: "dkim",
          queried_name: "old._domainkey.acme.example",
          value: "v=DKIM1; p=",
          detail: "Revoked key",
          findings: [{ level: "error", message: 'The key for "old" is revoked.' }],
        }),
        check({ check_type: "dkim", queried_name: "gone._domainkey.acme.example", status: "missing", value: null, detail: "No DKIM key." }),
      ],
    });

    const row = async (title: string) => (await screen.findByText(title)).closest("li")!;
    expect(within(await row("SPF")).getByText("Needs attention")).toBeInTheDocument();
    expect(within(await row("SPF")).getByText("Warning:", { exact: false })).toBeInTheDocument();
    expect(within(await row("DKIM: s1")).getByText("OK")).toBeInTheDocument();
    expect(within(await row("DKIM: old")).getByText("Problem")).toBeInTheDocument();
    expect(within(await row("DKIM: gone")).getByText("Not found")).toBeInTheDocument();
  });

  it("explains an empty DKIM list instead of showing nothing", async () => {
    openDomain(guide(), { spf: check({}), dkim: [] });
    expect(await screen.findByText(/no signatures for this domain/)).toBeInTheDocument();
  });
});
