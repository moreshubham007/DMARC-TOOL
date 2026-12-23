import { screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import TlsReportsPage from "@/app/(app)/tls-reports/page";
import type { TlsReportListItem, TlsSummary } from "@/lib/types";

import { fakeApi, me, renderWithAuth, resetNavigation } from "./utils";

const period = { start: "2026-11-24", end: "2026-12-23" };

const summary: TlsSummary = {
  period,
  reports: 2,
  successful_sessions: 9_700,
  failed_sessions: 300,
  failures: [
    { result_type: "starttls-not-supported", receiving_mx_hostname: "mx2.acme.example", sessions: 200 },
    { result_type: "some-new-type", receiving_mx_hostname: null, sessions: 100 },
  ],
};

const report: TlsReportListItem = {
  id: "t1",
  domain_id: "d1",
  domain_name: "acme.example",
  reporter_org: "Google Inc.",
  external_report_id: "2026-12-02T00:00:00Z_acme.example",
  date_begin: "2026-12-02T00:00:00Z",
  date_end: "2026-12-02T23:59:59Z",
  policy_types: ["no-policy-found", "sts"],
  successful_sessions: 4_850,
  failed_sessions: 150,
};

describe("TLS reports", () => {
  beforeEach(() => resetNavigation("/tls-reports", "domain=d1"));

  it("shows the success rate, explains failures and lists reports for the filters", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me() });
    server.on("GET", "/domains", { json: [] });
    server.on("GET", "/tls-reports/summary", { json: summary });
    server.on("GET", "/tls-reports", { json: { items: [report], total: 1, page: 1, page_size: 25 } });
    renderWithAuth(<TlsReportsPage />);

    expect(await screen.findByText("97.0%")).toBeInTheDocument();
    expect(screen.getByText("Your mail server did not offer encryption (STARTTLS).")).toBeInTheDocument();
    expect(screen.getByText("some-new-type")).toBeInTheDocument(); // unknown codes still shown
    const row = screen.getByText("Google Inc.").closest("tr")!;
    expect(within(row).getByText("No policy, MTA-STS")).toBeInTheDocument();
    expect(within(row).getByText("5,000")).toBeInTheDocument();
    expect(server.calls.find((c) => c.path === "/tls-reports/summary")?.query.get("domain_id")).toBe("d1");
  });

  it("explains how to start receiving reports when there are none", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me() });
    server.on("GET", "/domains", { json: [] });
    server.on("GET", "/tls-reports/summary", {
      json: { ...summary, reports: 0, successful_sessions: 0, failed_sessions: 0, failures: [] },
    });
    server.on("GET", "/tls-reports", { json: { items: [], total: 0, page: 1, page_size: 25 } });
    renderWithAuth(<TlsReportsPage />);
    expect(await screen.findByText("No TLS reports in this period")).toBeInTheDocument();
  });
});
