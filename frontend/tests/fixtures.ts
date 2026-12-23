import type { Overview, ReportingSetup, Trends } from "@/lib/types";

const summary = {
  messages: 27,
  dmarc_pass: 18,
  dmarc_fail: 9,
  dmarc_pass_rate: 0.6667,
  dkim_aligned_pass: 15,
  spf_aligned_pass: 13,
  both_aligned_pass: 10,
  dkim_raw_pass: 15,
  spf_raw_pass: 20,
  disposition_none: 18,
  disposition_quarantine: 7,
  disposition_reject: 2,
};

export function overview(partial: Partial<Overview> = {}): Overview {
  return {
    period: { start: "2026-11-05", end: "2026-12-04" },
    domain_id: null,
    summary,
    reports: 3,
    domains: [
      {
        id: "d1",
        domain_name: "acme.example",
        status: "active",
        dmarc_policy: "reject",
        dns_checked_at: "2026-12-01T00:00:00Z",
        reports_received: true,
        last_report_at: "2026-12-02T23:59:59Z",
        messages: 27,
        dmarc_pass: 18,
      },
      {
        id: "d2",
        domain_name: "new.example",
        status: "active",
        dmarc_policy: "none",
        dns_checked_at: "2026-12-01T00:00:00Z",
        reports_received: false,
        last_report_at: null,
        messages: 0,
        dmarc_pass: 0,
      },
    ],
    recent_reports: [
      {
        id: "r1",
        domain_id: "d1",
        domain_name: "acme.example",
        reporter_org: "google.com",
        external_report_id: "9001",
        date_begin: "2026-12-02T00:00:00Z",
        date_end: "2026-12-02T23:59:59Z",
        policy_p: "reject",
        records: 5,
        messages: 27,
        dmarc_pass: 18,
        dmarc_fail: 9,
      },
    ],
    top_sources: [
      {
        source_ip: "192.0.2.1",
        sender: { name: "Twilio SendGrid", category: "Marketing", hostname: "o1.ptr1.sendgrid.net" },
        messages: 10,
        dmarc_pass: 10,
        dmarc_fail: 0,
        dmarc_pass_rate: 1,
        dkim_aligned_pass: 10,
        spf_aligned_pass: 10,
        reports: 1,
        first_seen: "2026-12-02T00:00:00Z",
        last_seen: "2026-12-02T23:59:59Z",
      },
    ],
    ...partial,
  };
}

export const emptySummary = Object.fromEntries(
  Object.keys(summary).map((k) => [k, k === "dmarc_pass_rate" ? null : 0]),
) as unknown as Overview["summary"];

export function trends(): Trends {
  return {
    period: { start: "2026-12-01", end: "2026-12-03" },
    interval: "day",
    points: ["2026-12-01", "2026-12-02", "2026-12-03"].map((date, i) => ({
      date,
      messages: i === 1 ? 27 : 0,
      dmarc_pass: i === 1 ? 18 : 0,
      dmarc_fail: i === 1 ? 9 : 0,
      dkim_aligned_pass: 0,
      spf_aligned_pass: 0,
    })),
  };
}

export function setup(partial: Partial<ReportingSetup> = {}): ReportingSetup {
  const address = "reports+abcdefghijklmnopqrstuvwxyz234567@reports.example-saas.com";
  return {
    domain_name: "acme.example",
    reporting_address: address,
    dmarc_status: "valid",
    authorization_status: "valid",
    dmarc_record: {
      record_type: "TXT",
      name: "_dmarc.acme.example",
      value: `v=DMARC1; p=reject; rua=mailto:sec@acme.example,mailto:${address}`,
      publisher: "customer",
      note: "Replace your current DMARC record with this value.",
    },
    authorization_record: {
      record_type: "TXT",
      name: "acme.example._report._dmarc.reports.example-saas.com",
      value: "v=DMARC1",
      publisher: "platform",
      note: "Authorization record is published.",
    },
    tls_rpt_record: {
      record_type: "TXT",
      name: "_smtp._tls.acme.example",
      value: `v=TLSRPTv1; rua=mailto:${address}`,
      publisher: "customer",
      note: "Optional.",
    },
    dns_record_detected: false,
    verified: false,
    reports_received: false,
    last_checked_at: "2026-12-04T08:00:00Z",
    ...partial,
  };
}
