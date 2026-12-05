import { screen, within } from "@testing-library/react";
import { beforeEach, describe, expect, it } from "vitest";

import DashboardPage from "@/app/(app)/dashboard/dashboard";

import { emptySummary, overview, trends } from "./fixtures";
import { fakeApi, me, renderWithAuth, resetNavigation } from "./utils";

beforeEach(() => resetNavigation("/dashboard"));

function serve(data: ReturnType<typeof overview>) {
  const server = fakeApi();
  server.on("GET", "/auth/me", { json: me() });
  server.on("GET", "/domains", { json: [] });
  server.on("GET", "/dashboard/overview", { json: data });
  server.on("GET", "/analytics/trends", { json: trends() });
  return server;
}

describe("dashboard", () => {
  it("guides new organizations to add a domain", async () => {
    serve(overview({ domains: [], summary: emptySummary, reports: 0, recent_reports: [], top_sources: [] }));
    renderWithAuth(<DashboardPage />);
    expect(await screen.findByText("Add your first domain")).toBeInTheDocument();
  });

  it("shows message-weighted results from the API", async () => {
    serve(overview());
    renderWithAuth(<DashboardPage />);
    const tiles = within(await screen.findByRole("region", { name: "Summary" }));
    expect(tiles.getByText("27")).toBeInTheDocument(); // messages, not record rows
    expect(tiles.getByText("66.7%")).toBeInTheDocument(); // pass rate
    expect(tiles.getByText("33.3%")).toBeInTheDocument(); // fail rate
    expect(tiles.getByText("18 messages passed")).toBeInTheDocument();
    expect(tiles.getByText("9")).toBeInTheDocument(); // 7 quarantined + 2 rejected
    // DNS state and report arrival are shown separately per domain.
    expect(screen.getByText("None received yet")).toBeInTheDocument();
    expect(screen.getByText(/Last 2 Dec 2026/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "192.0.2.1" })).toHaveAttribute("href", "/sources/192.0.2.1");
  });

  it("summarises health and lists what needs attention", async () => {
    serve(overview());
    renderWithAuth(<DashboardPage />);
    expect(await screen.findByText("At risk")).toBeInTheDocument(); // 66.7% pass
    expect(screen.getByRole("link", { name: /9 messages failed DMARC/ })).toHaveAttribute("href", "/sources");
    expect(screen.getByText("1 verified domain with no reports received so far.")).toBeInTheDocument();
    expect(screen.getByText(/1 domain not enforcing DMARC/)).toBeInTheDocument();
    expect(screen.getByText("1 of 2 domains enforce DMARC (from the last DNS check).")).toBeInTheDocument();
    expect(within(screen.getByRole("row", { name: /^acme\.example Verified/ })).getByText("p=reject")).toBeInTheDocument();
  });

  it("explains an empty period instead of drawing an empty chart", async () => {
    serve(overview({ summary: emptySummary, reports: 0, recent_reports: [], top_sources: [] }));
    renderWithAuth(<DashboardPage />);
    expect(await screen.findByText("No reports in this period")).toBeInTheDocument();
    expect(screen.queryByText("Top sending IPs")).not.toBeInTheDocument();
  });

  it("sends the shared filters from the URL to the API", async () => {
    resetNavigation("/dashboard", "days=7&domain=d1");
    const server = serve(overview());
    renderWithAuth(<DashboardPage />);
    await screen.findByRole("region", { name: "Summary" });
    const call = server.calls.find((c) => c.path === "/dashboard/overview");
    expect(call?.query.get("domain_id")).toBe("d1");
    const start = new Date(`${call?.query.get("start")}T00:00:00Z`);
    const end = new Date(`${call?.query.get("end")}T00:00:00Z`);
    expect((end.getTime() - start.getTime()) / 86_400_000).toBe(6); // 7 inclusive days
  });

  it("shows an error with a retry when the API fails", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me() });
    server.on("GET", "/domains", { json: [] });
    server.on("GET", "/dashboard/overview", { status: 500, json: {} });
    server.on("GET", "/analytics/trends", { status: 500, json: {} });
    renderWithAuth(<DashboardPage />);
    expect(await screen.findByText("The server had a problem. Please try again.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });
});
