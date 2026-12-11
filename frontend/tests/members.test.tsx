import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import MembersPage from "@/app/(app)/settings/members/page";
import type { Invitation, Member } from "@/lib/types";

import { fakeApi, me, renderWithAuth, resetNavigation } from "./utils";

beforeEach(() => resetNavigation("/settings/members"));

const members: Member[] = [
  { id: "m-owner", email: "owner@acme.example", full_name: "Olivia Owner", role: "owner", joined_at: "2026-01-01T00:00:00Z", is_you: true },
  { id: "m-alice", email: "alice@acme.example", full_name: null, role: "analyst", joined_at: "2026-01-02T00:00:00Z", is_you: false },
];

const pending: Invitation[] = [
  { id: "inv-bob", email: "bob@acme.example", role: "viewer", invited_at: "2026-12-10T00:00:00Z", expires_at: "2026-12-17T00:00:00Z" },
];

describe("members", () => {
  it("lists pending invitations apart from members, and cancels one", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("owner") });
    server.on("GET", "/organizations/current/members", { json: members });
    let open = pending;
    server.on("GET", "/organizations/current/invitations", () => ({ json: open }));
    server.on("DELETE", "/organizations/current/invitations/inv-bob", () => {
      open = [];
      return { status: 204 };
    });
    renderWithAuth(<MembersPage />);

    const card = (await screen.findByText("Pending invitations")).closest("[data-slot=card]") as HTMLElement;
    expect(within(card).getByText("bob@acme.example")).toBeInTheDocument();
    // The invitee is not listed as a member.
    const memberTable = screen.getAllByRole("table").find((t) => within(t).queryByText("alice@acme.example"))!;
    expect(within(memberTable).queryByText("bob@acme.example")).not.toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(within(card).getByRole("button", { name: "Cancel invitation" }));
    await user.click(await screen.findByRole("button", { name: "Cancel invitation" }));

    await waitFor(() => expect(server.calls.some((c) => c.method === "DELETE" && c.path === "/organizations/current/invitations/inv-bob")).toBe(true));
    await waitFor(() => expect(screen.queryByText("Pending invitations")).not.toBeInTheDocument());
  });

  it("revokes a member's access", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("owner") });
    server.on("GET", "/organizations/current/members", { json: members });
    server.on("GET", "/organizations/current/invitations", { json: [] });
    server.on("DELETE", "/organizations/current/members/m-alice", { status: 204 });
    renderWithAuth(<MembersPage />);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Revoke access" }));
    await user.click(await screen.findByRole("button", { name: "Revoke access" }));
    await waitFor(() => expect(server.calls.some((c) => c.method === "DELETE" && c.path === "/organizations/current/members/m-alice")).toBe(true));
    expect(screen.queryByText("Pending invitations")).not.toBeInTheDocument(); // none open
  });

  it("does not load invitations for people who cannot manage members", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("viewer") });
    server.on("GET", "/organizations/current/members", { json: members });
    renderWithAuth(<MembersPage />);

    expect(await screen.findByText("alice@acme.example")).toBeInTheDocument();
    expect(server.calls.some((c) => c.path === "/organizations/current/invitations")).toBe(false);
    expect(screen.queryByRole("button", { name: "Revoke access" })).not.toBeInTheDocument();
  });
});
