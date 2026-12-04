import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import DangerZonePage from "@/app/(app)/settings/danger-zone/page";
import type { AuditLogEntry, Member } from "@/lib/types";

import { fakeApi, me, navigation, renderWithAuth, resetNavigation } from "./utils";

beforeEach(() => resetNavigation("/settings/danger-zone"));

const members: Member[] = [
  { id: "m-owner", email: "owner@acme.example", full_name: "Olivia Owner", role: "owner", joined_at: "2026-01-01T00:00:00Z", is_you: true },
  { id: "m-alice", email: "alice@acme.example", full_name: "Alice Admin", role: "admin", joined_at: "2026-01-02T00:00:00Z", is_you: false },
];

const auditEntries: AuditLogEntry[] = [
  {
    id: "a1",
    action: "member.invited",
    actor_email: "owner@acme.example",
    target_type: "organization_invitation",
    target_id: null,
    details: { email: "alice@acme.example", role: "admin" },
    created_at: "2026-12-02T10:00:00Z",
  },
  {
    id: "a2",
    action: "organization.created",
    actor_email: "owner@acme.example",
    target_type: "organization",
    target_id: "org-1",
    details: null,
    created_at: "2026-12-01T09:00:00Z",
  },
];

describe("danger zone", () => {
  it("shows the audit log and transfers ownership to another member", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("owner") });
    server.on("GET", "/organizations/current/members", { json: members });
    server.on("GET", "/organizations/current/audit-log", {
      json: { items: auditEntries, total: 2, page: 1, page_size: 50 },
    });
    server.on("POST", "/organizations/current/transfer-ownership", {
      json: { detail: "Ownership transferred. You are now an admin." },
    });
    renderWithAuth(<DangerZonePage />);

    expect(await screen.findByText("Member invited")).toBeInTheDocument();
    expect(screen.getByText("Organization created")).toBeInTheDocument();
    expect(screen.getByText(/alice@acme.example/)).toBeInTheDocument();

    await userEvent.setup().click(screen.getByRole("button", { name: "Transfer ownership" }));
    await userEvent
      .setup()
      .click(await screen.findByRole("button", { name: "Transfer ownership" }));

    await waitFor(() => expect(navigation.push).toHaveBeenCalledWith("/dashboard"));
    const call = server.calls.find((c) => c.path === "/organizations/current/transfer-ownership");
    expect(call?.body).toEqual({ member_id: "m-alice" });
  });

  it("tells the owner to invite someone first when there is no one to transfer to", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("owner") });
    server.on("GET", "/organizations/current/members", { json: [members[0]] });
    server.on("GET", "/organizations/current/audit-log", {
      json: { items: [], total: 0, page: 1, page_size: 50 },
    });
    renderWithAuth(<DangerZonePage />);

    expect(
      await screen.findByText("Invite another member before you can transfer ownership to them."),
    ).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Transfer ownership" })).not.toBeInTheDocument();
    expect(await screen.findByText("Nothing recorded yet")).toBeInTheDocument();
  });

  it("shows the backend's error if a transfer is refused", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("owner") });
    server.on("GET", "/organizations/current/members", { json: members });
    server.on("GET", "/organizations/current/audit-log", {
      json: { items: [], total: 0, page: 1, page_size: 50 },
    });
    server.on("POST", "/organizations/current/transfer-ownership", {
      status: 409,
      json: { detail: "This member is already an owner." },
    });
    renderWithAuth(<DangerZonePage />);

    await userEvent.setup().click(await screen.findByRole("button", { name: "Transfer ownership" }));
    await userEvent
      .setup()
      .click(await screen.findByRole("button", { name: "Transfer ownership" }));

    expect(await screen.findByText("This member is already an owner.")).toBeInTheDocument();
    expect(navigation.push).not.toHaveBeenCalled();
  });
});
