import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import DomainDetailPage from "@/app/(app)/domains/[id]/page";
import DomainSetupPage from "@/app/(app)/domains/[id]/setup/page";
import NewDomainPage from "@/app/(app)/domains/new/page";
import DomainsPage from "@/app/(app)/domains/page";

import { setup } from "./fixtures";
import { fakeApi, me, navigation, renderWithAuth, resetNavigation } from "./utils";

beforeEach(() => resetNavigation("/domains"));

describe("domain onboarding", () => {
  it("adds a domain and opens its setup instructions", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me() });
    server.on("POST", "/domains", { status: 201, json: { domain: { id: "d1" } } });
    renderWithAuth(<NewDomainPage />);
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Domain name"), "Acme.Example");
    await user.click(screen.getByRole("button", { name: "Add domain" }));

    await waitFor(() => expect(navigation.push).toHaveBeenCalledWith("/domains/d1/setup"));
    expect(server.calls.find((c) => c.method === "POST")?.body).toEqual({ domain: "Acme.Example" });
  });

  it("shows API validation errors", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me() });
    server.on("POST", "/domains", { status: 409, json: { detail: "acme.example is already added to this organization." } });
    renderWithAuth(<NewDomainPage />);
    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Domain name"), "acme.example");
    await user.click(screen.getByRole("button", { name: "Add domain" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("already added");
    expect(navigation.push).not.toHaveBeenCalled();
  });
});

describe("DNS setup status", () => {
  beforeEach(() => resetNavigation("/domains/d1/setup", "", { id: "d1" }));

  it("keeps 'DNS record detected' separate from 'reports received'", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me() });
    server.on("GET", "/domains/d1/reporting-setup", {
      json: setup({ dns_record_detected: true, verified: true, reports_received: false }),
    });
    renderWithAuth(<DomainSetupPage />);

    const status = await screen.findByRole("list");
    expect(within(status).getByText("Detected in DNS")).toBeInTheDocument();
    expect(within(status).getByText("None received yet")).toBeInTheDocument();
    expect(screen.getByText(/first ones normally arrive within 24–48 hours/)).toBeInTheDocument();
    expect(screen.getAllByText(/reports\+abcdefghijklmnopqrstuvwxyz234567@/).length).toBeGreaterThan(0);
    expect(screen.getByText("We publish this")).toBeInTheDocument();
  });

  it("offers no replacement record when DNS could not be read safely", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me() });
    server.on("GET", "/domains/d1/reporting-setup", {
      json: setup({
        dmarc_status: "multiple",
        dmarc_record: {
          record_type: "TXT",
          name: "_dmarc.acme.example",
          value: null,
          publisher: "customer",
          note: "Your current DMARC record is invalid or duplicated.",
        },
      }),
    });
    renderWithAuth(<DomainSetupPage />);
    expect(await screen.findByText("Multiple records")).toBeInTheDocument();
    expect(screen.getByText(/invalid or duplicated/)).toBeInTheDocument();
    // Authorization and TLS reporting only: none for the DMARC record.
    expect(screen.getAllByRole("button", { name: "Copy value" })).toHaveLength(2);
  });

  it("runs a DNS check on request and refreshes the status", async () => {
    const server = fakeApi();
    let detected = false;
    server.on("GET", "/auth/me", { json: me("analyst") });
    server.on("GET", "/domains/d1/reporting-setup", () => ({ json: setup({ dns_record_detected: detected }) }));
    server.on("POST", "/domains/d1/dns-check", () => {
      detected = true;
      return { json: setup({ dns_record_detected: true }) };
    });
    renderWithAuth(<DomainSetupPage />);
    expect(await screen.findByText("Not detected yet")).toBeInTheDocument();
    await userEvent.setup().click(screen.getByRole("button", { name: "Check DNS now" }));
    expect(await screen.findByText("Detected in DNS")).toBeInTheDocument();
  });

  it("hides the DNS check from viewers", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("viewer") });
    server.on("GET", "/domains/d1/reporting-setup", { json: setup() });
    renderWithAuth(<DomainSetupPage />);
    await screen.findByText("Your reporting address");
    expect(screen.queryByRole("button", { name: "Check DNS now" })).not.toBeInTheDocument();
  });
});

describe("disabled domain", () => {
  const disabled = {
    id: "d1",
    domain_name: "acme.example",
    status: "disabled",
    dmarc_policy: "reject",
    subdomain_policy: null,
    pct: null,
    dns_checked_at: null,
    created_at: "2026-12-01T00:00:00Z",
  };

  it("can be enabled again by a manager", async () => {
    resetNavigation("/domains/d1", "", { id: "d1" });
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("admin") });
    server.on("GET", "/domains/d1", { json: disabled });
    server.on("GET", "/domains/d1/dns-checks", { json: [] });
    server.on("POST", "/domains/d1/enable", { json: setup() });
    renderWithAuth(<DomainDetailPage />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Enable domain" }));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Enable domain" }));
    await waitFor(() => expect(navigation.push).toHaveBeenCalledWith("/domains/d1/setup"));
    expect(server.calls.some((c) => c.method === "POST" && c.path === "/domains/d1/enable")).toBe(true);
  });

  it("lets only the owner delete it permanently", async () => {
    resetNavigation("/domains/d1", "", { id: "d1" });
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("owner") });
    server.on("GET", "/domains/d1", { json: disabled });
    server.on("GET", "/domains/d1/dns-checks", { json: [] });
    server.on("DELETE", "/domains/d1/permanent", { status: 204 });
    renderWithAuth(<DomainDetailPage />);
    await userEvent.setup().click(await screen.findByRole("button", { name: "Delete permanently" }));
    await userEvent.setup().click(await screen.findByRole("button", { name: "Delete permanently" }));
    await waitFor(() => expect(navigation.push).toHaveBeenCalledWith("/domains"));
  });

  it("offers no enable action to analysts", async () => {
    resetNavigation("/domains/d1", "", { id: "d1" });
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("analyst") });
    server.on("GET", "/domains/d1", { json: disabled });
    server.on("GET", "/domains/d1/dns-checks", { json: [] });
    renderWithAuth(<DomainDetailPage />);
    await screen.findByText("acme.example");
    expect(screen.queryByRole("button", { name: "Enable domain" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete permanently" })).not.toBeInTheDocument();
  });
});

describe("bulk actions", () => {
  const domain = (id: string, status: string) => ({
    id,
    domain_name: `${id}.example`,
    status,
    dmarc_policy: null,
    subdomain_policy: null,
    pct: null,
    dns_checked_at: null,
    created_at: "2026-12-01T00:00:00Z",
  });

  it("runs an action only on the selected domains it applies to and reports failures", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("admin") });
    server.on("GET", "/domains", { json: [domain("a", "active"), domain("b", "pending"), domain("c", "disabled")] });
    server.on("POST", "/domains/a/dns-check", { json: setup() });
    server.on("POST", "/domains/b/dns-check", { status: 429, json: { detail: "Too many requests." } });
    renderWithAuth(<DomainsPage />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("checkbox", { name: "Select all domains" }));
    expect(screen.getByText("3 selected")).toBeInTheDocument();
    // admins can disable/enable but not delete permanently
    expect(screen.getByRole("button", { name: "Enable (1)" })).toBeEnabled();
    expect(screen.queryByRole("button", { name: /Delete permanently/ })).not.toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Check DNS (2)" }));
    await waitFor(() =>
      expect(server.calls.filter((c) => c.method === "POST").map((c) => c.path).sort()).toEqual([
        "/domains/a/dns-check",
        "/domains/b/dns-check",
      ]),
    );
    expect(await screen.findByText(/b\.example: Too many requests\./)).toBeInTheDocument();
  });

  it("owners can delete selected disabled domains after confirming", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("owner") });
    server.on("GET", "/domains", { json: [domain("a", "active"), domain("c", "disabled")] });
    server.on("DELETE", "/domains/c/permanent", { status: 204 });
    renderWithAuth(<DomainsPage />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("checkbox", { name: "Select all domains" }));
    await user.click(screen.getByRole("button", { name: "Delete permanently (1)" }));
    await user.click(await screen.findByRole("button", { name: "Delete permanently" }));
    await waitFor(() =>
      expect(server.calls.some((c) => c.method === "DELETE" && c.path === "/domains/c/permanent")).toBe(true),
    );
    expect(server.calls.some((c) => c.path === "/domains/a/permanent")).toBe(false);
  });

  it("viewers cannot select domains", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("viewer") });
    server.on("GET", "/domains", { json: [domain("a", "active")] });
    renderWithAuth(<DomainsPage />);
    await screen.findByText("a.example");
    expect(screen.queryByRole("checkbox")).not.toBeInTheDocument();
  });
});

describe("authorization in the UI", () => {
  it("viewers do not get the 'Add domain' action", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("viewer") });
    server.on("GET", "/domains", { json: [] });
    renderWithAuth(<DomainsPage />);
    expect(await screen.findByText("No domains yet")).toBeInTheDocument();
    expect(screen.getByText("An owner or admin can add domains.")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Add domain/ })).not.toBeInTheDocument();
  });

  it("shows the backend's refusal when a request is not allowed", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me() });
    server.on("GET", "/domains", { status: 403, json: { detail: "You do not have permission to do this." } });
    renderWithAuth(<DomainsPage />);
    expect(await screen.findByText("You do not have permission to do this.")).toBeInTheDocument();
  });
});
