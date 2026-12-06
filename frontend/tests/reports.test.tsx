import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import ReportDetailPage from "@/app/(app)/reports/[id]/page";
import ReportsPage from "@/app/(app)/reports/page";
import type { ReportDetail } from "@/lib/types";

import { overview } from "./fixtures";
import { fakeApi, me, navigation, renderWithAuth, resetNavigation } from "./utils";

describe("reports list", () => {
  beforeEach(() => resetNavigation("/reports", "domain=d1&page=2"));

  it("filters by domain, paginates on the server and links to details", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me() });
    server.on("GET", "/domains", { json: [] });
    server.on("GET", "/reports", {
      json: { items: overview().recent_reports, total: 30, page: 2, page_size: 25 },
    });
    renderWithAuth(<ReportsPage />);

    expect(await screen.findByRole("link", { name: "google.com" })).toHaveAttribute("href", "/reports/r1");
    const call = server.calls.find((c) => c.path === "/reports");
    expect(call?.query.get("domain_id")).toBe("d1");
    expect(call?.query.get("page")).toBe("2");
    expect(screen.getByText("26–30 of 30")).toBeInTheDocument();

    await userEvent.setup().click(screen.getByRole("button", { name: "Previous page" }));
    expect(navigation.replace).toHaveBeenCalledWith("/reports?domain=d1", { scroll: false });
  });

  it("shows an empty state for a period without reports", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me() });
    server.on("GET", "/domains", { json: [] });
    server.on("GET", "/reports", { json: { items: [], total: 0, page: 1, page_size: 25 } });
    renderWithAuth(<ReportsPage />);
    expect(await screen.findByText("No reports in this period")).toBeInTheDocument();
  });
});

describe("report detail", () => {
  beforeEach(() => resetNavigation("/reports/r1", "", { id: "r1" }));

  const detail: ReportDetail = {
    id: "r1",
    domain_id: "d1",
    domain_name: "acme.example",
    reporter_org: "outlook.com",
    reporter_email: "dmarcreport@microsoft.com",
    external_report_id: "abc123",
    date_begin: "2026-12-02T00:00:00Z",
    date_end: "2026-12-02T23:59:59Z",
    received_at: "2026-12-03T06:00:00Z",
    policy: { domain: "acme.example", p: "quarantine", sp: null, pct: 100, adkim: "r", aspf: "s", fo: null },
    summary: overview().summary,
    records: {
      items: [
        {
          id: "rec1",
          source_ip: "203.0.113.25",
          message_count: 4,
          header_from: "acme.example",
          envelope_from: "bulk-mailer.example",
          envelope_to: null,
          disposition: "quarantine",
          eval_dkim: "fail",
          eval_spf: "fail",
          dmarc_pass: false,
          override_reasons: [],
          auth_results: [
            { method: "spf", domain: "bulk-mailer.example", result: "pass", selector: null, scope: "mfrom", human_result: null, aligned: false },
          ],
        },
      ],
      total: 1,
      page: 1,
      page_size: 50,
    },
  };

  it("shows policy, records, alignment and the DMARC result", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me() });
    server.on("GET", "/reports/r1", { json: detail });
    renderWithAuth(<ReportDetailPage />);

    expect(await screen.findByText("Report from outlook.com")).toBeInTheDocument();
    expect(screen.getByText("abc123")).toBeInTheDocument();
    expect(screen.getByText("strict")).toBeInTheDocument(); // aspf=s
    expect(screen.getByRole("link", { name: "203.0.113.25" })).toBeInTheDocument();
    // Raw SPF pass for an unaligned domain is shown, but DMARC fails.
    expect(screen.getByText("not aligned")).toBeInTheDocument();
    expect(screen.getByText("fail", { selector: "span" })).toBeInTheDocument();
  });

  it("shows not-found errors from the API (e.g. another tenant's report)", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me() });
    server.on("GET", "/reports/r1", { status: 404, json: { detail: "Report not found." } });
    renderWithAuth(<ReportDetailPage />);
    expect(await screen.findByText("Report not found.")).toBeInTheDocument();
  });
});
