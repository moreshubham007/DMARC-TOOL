import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import PlatformLayout from "@/app/(platform)/platform/layout";
import PlatformOrganizationDetailPage from "@/app/(platform)/platform/organizations/[id]/page";
import PlatformOrganizationsPage from "@/app/(platform)/platform/organizations/page";
import PlatformUserDetailPage from "@/app/(platform)/platform/users/[id]/page";
import PlatformUsersPage from "@/app/(platform)/platform/users/page";
import { RequirePlatformAdmin } from "@/components/require-platform-admin";
import type { PlatformOrganization, PlatformOrganizationDetail, PlatformUser, PlatformUserDetail } from "@/lib/types";

import { fakeApi, me, navigation, renderWithAuth, resetNavigation } from "./utils";

beforeEach(() => resetNavigation("/platform/organizations"));

function admin() {
  return { ...me(), user: { ...me().user, is_platform_admin: true } };
}

// The layout always renders the page (for instant navigation); each page guards itself.
describe("platform admin layout gating", () => {
  it("sends anonymous visitors to login", async () => {
    fakeApi().on("GET", "/auth/me", { status: 401, json: {} });
    renderWithAuth(
      <PlatformLayout>
        <RequirePlatformAdmin>
          <p>secret</p>
        </RequirePlatformAdmin>
      </PlatformLayout>,
    );
    await waitFor(() =>
      expect(navigation.replace).toHaveBeenCalledWith(
        `/login?next=${encodeURIComponent("/platform/organizations")}`,
      ),
    );
  });

  it("blocks a regular (non-platform-admin) user, even an org owner", async () => {
    fakeApi().on("GET", "/auth/me", { json: me("owner") });
    renderWithAuth(
      <PlatformLayout>
        <RequirePlatformAdmin>
          <p>secret</p>
        </RequirePlatformAdmin>
      </PlatformLayout>,
    );
    expect(await screen.findByText("Not available")).toBeInTheDocument();
    expect(screen.queryByText("secret")).not.toBeInTheDocument();
  });

  it("shows the platform admin shell and nav for a platform admin", async () => {
    fakeApi().on("GET", "/auth/me", { json: admin() });
    renderWithAuth(
      <PlatformLayout>
        <RequirePlatformAdmin>
          <p>secret</p>
        </RequirePlatformAdmin>
      </PlatformLayout>,
    );
    expect(await screen.findByText("secret")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Organizations" })).toHaveAttribute(
      "aria-current",
      "page",
    );
    expect(screen.getByRole("link", { name: "Back to your organization" })).toBeInTheDocument();
  });
});

const orgSummary: PlatformOrganization = {
  id: "org-1",
  slug: "acme",
  name: "Acme",
  status: "active",
  created_at: "2026-12-01T00:00:00Z",
  member_count: 3,
  domain_count: 1,
  owner_email: "owner@acme.example",
};

describe("platform organizations", () => {
  it("lists organizations and creates one for an existing user", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/organizations", {
      json: { items: [orgSummary], total: 1, page: 1, page_size: 25 },
    });
    server.on("POST", "/platform/organizations", {
      status: 201,
      json: { ...orgSummary, id: "org-2", slug: "new-co", name: "New Co", domain_count: 0, member_count: 1 },
    });
    renderWithAuth(<PlatformOrganizationsPage />);

    expect(await screen.findByRole("link", { name: "Acme" })).toHaveAttribute(
      "href",
      "/platform/organizations/org-1",
    );
    expect(screen.getByText("owner@acme.example")).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Create organization" }));
    await user.type(screen.getByLabelText("Organization name"), "New Co");
    await user.type(screen.getByLabelText("Owner's email address"), "future@acme.example");
    await user.click(screen.getByRole("button", { name: "Create organization" }));

    await waitFor(() =>
      expect(server.calls.find((c) => c.method === "POST")?.body).toEqual({
        name: "New Co",
        owner_email: "future@acme.example",
      }),
    );
  });

  it("shows the backend's error when creation fails", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/organizations", { json: { items: [], total: 0, page: 1, page_size: 25 } });
    server.on("POST", "/platform/organizations", {
      status: 404,
      json: { detail: "No user with that email address exists yet." },
    });
    renderWithAuth(<PlatformOrganizationsPage />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Create organization" }));
    await user.type(screen.getByLabelText("Organization name"), "New Co");
    await user.type(screen.getByLabelText("Owner's email address"), "nobody@acme.example");
    await user.click(screen.getByRole("button", { name: "Create organization" }));
    expect(await screen.findByText("No user with that email address exists yet.")).toBeInTheDocument();
  });
});

const orgDetail: PlatformOrganizationDetail = {
  id: "org-1",
  slug: "acme",
  name: "Acme",
  status: "active",
  created_at: "2026-12-01T00:00:00Z",
  domain_count: 0,
  members: [{ id: "m1", email: "owner@acme.example", full_name: null, role: "owner" }],
  domain_names: [],
};

describe("platform organization detail", () => {
  beforeEach(() => resetNavigation("/platform/organizations/org-1", "", { id: "org-1" }));

  it("suspends an organization through the confirm dialog", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/organizations/org-1", { json: orgDetail });
    server.on("POST", "/platform/organizations/org-1/suspend", { json: { detail: "Organization suspended." } });
    renderWithAuth(<PlatformOrganizationDetailPage />);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Suspend" }));
    await user.click(await screen.findByRole("button", { name: "Suspend organization" }));

    await waitFor(() =>
      expect(server.calls.some((c) => c.path === "/platform/organizations/org-1/suspend")).toBe(true),
    );
  });

  it("deletes an empty organization and returns to the list", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/organizations/org-1", { json: orgDetail });
    server.on("DELETE", "/platform/organizations/org-1", { status: 204 });
    renderWithAuth(<PlatformOrganizationDetailPage />);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Delete" }));
    await user.click(await screen.findByRole("button", { name: "Delete organization" }));

    await waitFor(() => expect(navigation.push).toHaveBeenCalledWith("/platform/organizations"));
    expect(server.calls.some((c) => c.method === "DELETE")).toBe(true);
  });

  it("shows the backend's refusal when deletion is blocked", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/organizations/org-1", { json: { ...orgDetail, domain_count: 2, domain_names: ["acme.example", "beta.example"] } });
    server.on("DELETE", "/platform/organizations/org-1", {
      status: 409,
      json: { detail: "This organization has added domains and may have historical reports attached to them. It can only be suspended, not deleted." },
    });
    renderWithAuth(<PlatformOrganizationDetailPage />);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Delete" }));
    await user.click(await screen.findByRole("button", { name: "Delete organization" }));

    expect(await screen.findByText(/can only be suspended, not deleted/)).toBeInTheDocument();
    expect(navigation.push).not.toHaveBeenCalled();
  });
  it("adds an existing user as a member", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/organizations/org-1", { json: orgDetail });
    server.on("POST", "/platform/organizations/org-1/members", {
      status: 201,
      json: { id: "m2", email: "bob@acme.example", full_name: null, role: "viewer" },
    });
    renderWithAuth(<PlatformOrganizationDetailPage />);

    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("User's email address"), "bob@acme.example");
    await user.click(screen.getByRole("button", { name: "Add member" }));

    await waitFor(() =>
      expect(server.calls.find((c) => c.method === "POST")?.body).toEqual({
        email: "bob@acme.example",
        role: "viewer",
      }),
    );
  });

  it("shows the backend's refusal when removing the last owner", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/organizations/org-1", { json: orgDetail });
    server.on("DELETE", "/platform/organizations/org-1/members/m1", {
      status: 409,
      json: { detail: "An organization must keep at least one owner." },
    });
    renderWithAuth(<PlatformOrganizationDetailPage />);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Remove" }));
    await user.click(await screen.findByRole("button", { name: "Remove member" }));

    expect(await screen.findByText("An organization must keep at least one owner.")).toBeInTheDocument();
  });
});

const platformUser: PlatformUser = {
  id: "u1",
  email: "victor@acme.example",
  full_name: null,
  is_active: true,
  is_platform_admin: false,
  email_verified: true,
  created_at: "2026-11-01T00:00:00Z",
  organization_count: 1,
};

describe("platform users", () => {
  it("lists users with their status", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/users", { json: { items: [platformUser], total: 1, page: 1, page_size: 25 } });
    renderWithAuth(<PlatformUsersPage />);
    expect(await screen.findByRole("link", { name: "victor@acme.example" })).toHaveAttribute(
      "href",
      "/platform/users/u1",
    );
    expect(screen.getByText("Verified")).toBeInTheDocument();
  });
  it("creates a user", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/users", { json: { items: [], total: 0, page: 1, page_size: 25 } });
    server.on("POST", "/platform/users", { status: 201, json: { ...platformUser, id: "u2", email: "new@acme.example" } });
    renderWithAuth(<PlatformUsersPage />);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Create user" }));
    await user.type(await screen.findByLabelText("Email address"), "new@acme.example");
    await user.click(screen.getAllByRole("button", { name: "Create user" }).at(-1)!);

    await waitFor(() =>
      expect(server.calls.find((c) => c.method === "POST")?.body).toEqual({
        email: "new@acme.example",
        full_name: null,
      }),
    );
  });
});

describe("platform user detail", () => {
  beforeEach(() => resetNavigation("/platform/users/u1", "", { id: "u1" }));

  const userDetail: PlatformUserDetail = {
    id: "u1",
    email: "victor@acme.example",
    full_name: null,
    is_active: true,
    is_platform_admin: false,
    email_verified: true,
    created_at: "2026-11-01T00:00:00Z",
    organizations: [{ slug: "acme", name: "Acme", role: "viewer" }],
  };

  it("suspends a user", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/users/u1", { json: userDetail });
    server.on("POST", "/platform/users/u1/suspend", { json: { detail: "User suspended." } });
    renderWithAuth(<PlatformUserDetailPage />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Suspend" }));
    await user.click(await screen.findByRole("button", { name: "Suspend user" }));
    await waitFor(() => expect(server.calls.some((c) => c.path === "/platform/users/u1/suspend")).toBe(true));
  });

  it("blocks deleting the sole owner of an organization with the backend's message", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/users/u1", { json: userDetail });
    server.on("DELETE", "/platform/users/u1", {
      status: 409,
      json: { detail: "victor@acme.example is the sole owner of 'Acme'. Transfer ownership there first, or delete that organization." },
    });
    renderWithAuth(<PlatformUserDetailPage />);
    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Delete" }));
    await user.click(await screen.findByRole("button", { name: "Delete user" }));
    expect(await screen.findByText(/sole owner of 'Acme'/)).toBeInTheDocument();
  });

  it("hides suspend/delete when viewing your own account", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/users/u1", { json: { ...userDetail, email: admin().user.email } });
    renderWithAuth(<PlatformUserDetailPage />);
    expect(
      await screen.findByText("You cannot suspend or delete your own account from here."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Suspend" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Delete" })).not.toBeInTheDocument();
  });
});
