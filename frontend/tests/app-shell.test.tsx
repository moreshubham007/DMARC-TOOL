import { act, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { AppShell, RequireOrg } from "@/components/app-shell";

import { fakeApi, me, navigation, renderWithAuth, resetNavigation } from "./utils";

beforeEach(() => resetNavigation("/reports", "days=7&domain=d1"));

const page = <p>secret page content</p>;

describe("app shell", () => {
  it("sends anonymous users to login and remembers where they were", async () => {
    fakeApi().on("GET", "/auth/me", { status: 401, json: { detail: "Sign in to continue." } });
    renderWithAuth(<AppShell><RequireOrg>{page}</RequireOrg></AppShell>);
    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith(
        `/login?next=${encodeURIComponent("/reports?days=7&domain=d1")}`,
      ),);
    expect(screen.queryByText("secret page content")).not.toBeInTheDocument();
  });

  it("blocks unverified users until they verify", async () => {
    fakeApi().on("GET", "/auth/me", { json: me("owner", { email_verified: false }) });
    renderWithAuth(<AppShell><RequireOrg>{page}</RequireOrg></AppShell>);
    expect(await screen.findByText("Verify your email address")).toBeInTheDocument();
    expect(screen.queryByText("secret page content")).not.toBeInTheDocument();
  });

  it("shows the app with navigation and the user's role", async () => {
    fakeApi().on("GET", "/auth/me", { json: me("analyst") });
    renderWithAuth(<AppShell><RequireOrg>{page}</RequireOrg></AppShell>);
    expect(await screen.findByText("secret page content")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Reports" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByRole("link", { name: "Ask AI" })).toHaveAttribute("href", "/ask");
    expect(within(screen.getByRole("banner")).getByText("Analyst")).toBeInTheDocument();
    // Owner-only nav item hidden for everyone else (cosmetic; the backend enforces it).
    expect(screen.queryByRole("link", { name: "Danger zone" })).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "AI" })).not.toBeInTheDocument();
  });

  it("shows AI settings in the nav to admins", async () => {
    fakeApi().on("GET", "/auth/me", { json: me("admin") });
    renderWithAuth(<AppShell><RequireOrg>{page}</RequireOrg></AppShell>);
    expect(await screen.findByRole("link", { name: "AI" })).toHaveAttribute("href", "/settings/ai");
    expect(screen.queryByRole("link", { name: "Danger zone" })).not.toBeInTheDocument();
  });

  it("collapses the side navigation to icons, and remembers the choice", async () => {
    localStorage.clear();
    fakeApi().on("GET", "/auth/me", { json: me("owner") });
    const { unmount } = renderWithAuth(<AppShell><RequireOrg>{page}</RequireOrg></AppShell>);
    const user = userEvent.setup();

    expect(await screen.findByText("Reports")).not.toHaveClass("md:opacity-0");
    await user.click(screen.getByRole("button", { name: "Collapse navigation" }));
    // Labels fade out but stay in the DOM (and as tooltips), so links keep their names.
    expect(screen.getByRole("link", { name: "Reports" })).toBeInTheDocument();
    expect(screen.getByText("Reports")).toHaveClass("md:opacity-0");
    expect(screen.getByText("secret page content")).toBeInTheDocument();
    unmount();

    renderWithAuth(<AppShell><RequireOrg>{page}</RequireOrg></AppShell>);
    expect(await screen.findByRole("button", { name: "Expand navigation" })).toBeInTheDocument();
    await user.keyboard("{Control>}b{/Control}");
    expect(screen.getByRole("button", { name: "Collapse navigation" })).toBeInTheDocument();
    expect(localStorage.getItem("sidebar-hidden")).toBe("0");
  });

  it("shows only the current link's tooltip in the icon rail", async () => {
    localStorage.clear();
    fakeApi().on("GET", "/auth/me", { json: me("owner") });
    renderWithAuth(<AppShell><RequireOrg>{page}</RequireOrg></AppShell>);
    const user = userEvent.setup();

    // Links used while the nav is expanded must not leave their tooltips open for the rail.
    const reports = await screen.findByRole("link", { name: "Reports" });
    await user.hover(reports);
    await waitFor(() => expect(reports).toHaveAttribute("data-state", "delayed-open"));
    await user.unhover(reports);
    act(() => screen.getByRole("link", { name: "Domains" }).focus());
    await user.click(screen.getByRole("button", { name: "Collapse navigation" }));
    expect(screen.queryAllByRole("tooltip")).toHaveLength(0);

    await user.hover(reports);
    expect(await screen.findByRole("tooltip")).toHaveTextContent("Reports");
    expect(screen.getAllByRole("tooltip")).toHaveLength(1);
  });

  it("only shows Danger zone in the nav for owners", async () => {
    fakeApi().on("GET", "/auth/me", { json: me("owner") });
    renderWithAuth(<AppShell><RequireOrg>{page}</RequireOrg></AppShell>);
    expect(await screen.findByRole("link", { name: "Danger zone" })).toHaveAttribute(
      "href",
      "/settings/danger-zone",
    );
  });

  it("switches organization through the API", async () => {
    const server = fakeApi();
    let current = "acme";
    server.on("GET", "/auth/me", () => ({ json: { ...me(), current_organization: current } }));
    server.on("POST", "/organizations/current", (body) => {
      current = (body as { slug: string }).slug;
      return { json: { slug: current, name: "Beta", status: "active", role: "viewer" } };
    });
    renderWithAuth(<AppShell><RequireOrg>{page}</RequireOrg></AppShell>);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: /switch organization/i }));
    await user.click(await screen.findByRole("menuitem", { name: /Beta/ }));

    await waitFor(() => expect(navigation.push).toHaveBeenCalledWith("/dashboard"));
    expect(server.calls.find((c) => c.method === "POST")?.body).toEqual({ slug: "beta" });
    expect(await screen.findByRole("button", { name: /switch organization/i })).toHaveTextContent("Beta");
    expect(screen.queryByRole("link", { name: "Ask AI" })).not.toBeInTheDocument(); // a viewer there
  });

  it("asks to pick an organization when the session has none selected", async () => {
    fakeApi().on("GET", "/auth/me", { json: { ...me(), current_organization: null } });
    renderWithAuth(<AppShell><RequireOrg>{page}</RequireOrg></AppShell>);
    expect(await screen.findByText("Choose an organization")).toBeInTheDocument();
    expect(screen.queryByText("secret page content")).not.toBeInTheDocument();
  });

  it("prompts a newly verified user with no organizations to name one", async () => {
    const server = fakeApi();
    const fresh = { ...me(), organizations: [], current_organization: null };
    let created = false;
    server.on("GET", "/auth/me", () => ({ json: created ? me() : fresh }));
    server.on("POST", "/organizations", () => {
      created = true;
      return { status: 201, json: { slug: "acme", name: "Acme", role: "owner", status: "active" } };
    });
    renderWithAuth(<AppShell><RequireOrg>{page}</RequireOrg></AppShell>);

    expect(await screen.findByText("Name your organization")).toBeInTheDocument();
    expect(screen.queryByText("secret page content")).not.toBeInTheDocument();
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Organization name"), "Acme");
    await user.click(screen.getByRole("button", { name: "Create organization" }));

    // Created, made current, and the page it was blocking renders.
    expect(await screen.findByText("secret page content")).toBeInTheDocument();
    expect(server.calls.find((c) => c.method === "POST")?.body).toEqual({ name: "Acme" });
  });

  it("shows the backend's error if creating the organization fails", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: { ...me(), organizations: [], current_organization: null } });
    server.on("POST", "/organizations", { status: 429, json: { detail: "Too many requests." } });
    renderWithAuth(<AppShell><RequireOrg>{page}</RequireOrg></AppShell>);

    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Organization name"), "Acme");
    await user.click(screen.getByRole("button", { name: "Create organization" }));
    expect(await screen.findByText("Too many requests.")).toBeInTheDocument();
  });
});
