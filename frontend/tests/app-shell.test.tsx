import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { AppShell } from "@/components/app-shell";

import { fakeApi, me, navigation, renderWithAuth, resetNavigation } from "./utils";

beforeEach(() => resetNavigation("/reports", "days=7&domain=d1"));

const page = <p>secret page content</p>;

describe("app shell", () => {
  it("sends anonymous users to login and remembers where they were", async () => {
    fakeApi().on("GET", "/auth/me", { status: 401, json: { detail: "Sign in to continue." } });
    renderWithAuth(<AppShell>{page}</AppShell>);
    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith(
        `/login?next=${encodeURIComponent("/reports?days=7&domain=d1")}`,
      ),);
    expect(screen.queryByText("secret page content")).not.toBeInTheDocument();
  });

  it("blocks unverified users until they verify", async () => {
    fakeApi().on("GET", "/auth/me", { json: me("owner", { email_verified: false }) });
    renderWithAuth(<AppShell>{page}</AppShell>);
    expect(await screen.findByText("Verify your email address")).toBeInTheDocument();
    expect(screen.queryByText("secret page content")).not.toBeInTheDocument();
  });

  it("shows the app with navigation and the user's role", async () => {
    fakeApi().on("GET", "/auth/me", { json: me("analyst") });
    renderWithAuth(<AppShell>{page}</AppShell>);
    expect(await screen.findByText("secret page content")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Reports" })).toHaveAttribute("aria-current", "page");
    expect(screen.getByText("Analyst")).toBeInTheDocument();
    // Owner-only nav item hidden for everyone else (cosmetic; the backend enforces it).
    expect(screen.queryByRole("link", { name: "Danger zone" })).not.toBeInTheDocument();
  });

  it("only shows Danger zone in the nav for owners", async () => {
    fakeApi().on("GET", "/auth/me", { json: me("owner") });
    renderWithAuth(<AppShell>{page}</AppShell>);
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
    renderWithAuth(<AppShell>{page}</AppShell>);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: /switch organization/i }));
    await user.click(await screen.findByRole("menuitem", { name: /Beta/ }));

    await waitFor(() => expect(navigation.push).toHaveBeenCalledWith("/dashboard"));
    expect(server.calls.find((c) => c.method === "POST")?.body).toEqual({ slug: "beta" });
    expect(await screen.findByRole("button", { name: /switch organization/i })).toHaveTextContent("Beta");
  });

  it("asks to pick an organization when the session has none", async () => {
    fakeApi().on("GET", "/auth/me", { json: { ...me(), current_organization: null } });
    renderWithAuth(<AppShell>{page}</AppShell>);
    expect(await screen.findByText("Choose an organization")).toBeInTheDocument();
    expect(screen.queryByText("secret page content")).not.toBeInTheDocument();
  });
});
