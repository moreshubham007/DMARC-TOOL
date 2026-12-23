import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import MailboxesPage from "@/app/(app)/inbox/accounts/page";
import type { Mailbox } from "@/lib/types";

import { fakeApi, me, renderWithAuth, resetNavigation } from "./utils";

beforeEach(() => resetNavigation("/inbox/accounts"));

function mailbox(overrides: Partial<Mailbox> = {}): Mailbox {
  return {
    id: "m1",
    provider: "imap",
    email_address: "sales@acme.example",
    display_name: "Sales",
    imap_host: "mail.acme.example",
    imap_port: 993,
    smtp_host: "smtp.acme.example",
    smtp_port: 587,
    username: "sales",
    status: "active",
    last_error: null,
    last_synced_at: "2026-12-23T10:00:00Z",
    created_at: "2026-12-01T10:00:00Z",
    connected_by: "owner@acme.example",
    has_access: true,
    can_manage: true,
    ...overrides,
  };
}

describe("mailboxes", () => {
  it("connects a Gmail mailbox with its preset servers", async () => {
    const server = fakeApi();
    let list: Mailbox[] = [];
    server.on("GET", "/auth/me", { json: me("analyst") });
    server.on("GET", "/inbox/accounts", () => ({ json: list }));
    server.on("POST", "/inbox/accounts", () => {
      list = [mailbox({ status: "syncing" })];
      return { status: 201, json: list[0] };
    });
    renderWithAuth(<MailboxesPage />);
    const user = userEvent.setup();

    expect(await screen.findByText("No mailboxes yet")).toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: "Connect mailbox" })[0]);
    await user.type(await screen.findByLabelText("Email address"), "sales@acme.example");
    await user.type(screen.getByLabelText("Password"), "app-pass");
    expect(screen.getByText(/2-Step Verification/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Connect" }));

    expect(await screen.findByText("Mailbox connected. Its mail is being copied now.")).toBeInTheDocument();
    expect(server.calls.find((c) => c.method === "POST")?.body).toEqual({
      email_address: "sales@acme.example",
      display_name: null,
      imap_host: "imap.gmail.com",
      imap_port: 993,
      smtp_host: "smtp.gmail.com",
      smtp_port: 465,
      username: null,
      password: "app-pass",
    });
    expect(await screen.findByText("Copying mail")).toBeInTheDocument();
  });

  it("sends the typed servers for Other and shows a refused sign-in", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("analyst") });
    server.on("GET", "/inbox/accounts", { json: [] });
    server.on("POST", "/inbox/accounts", {
      status: 400,
      json: { detail: "mail.acme.example refused the sign-in. Check the username and the app password." },
    });
    renderWithAuth(<MailboxesPage />);
    const user = userEvent.setup();

    await user.click((await screen.findAllByRole("button", { name: "Connect mailbox" }))[0]);
    await user.type(await screen.findByLabelText("Email address"), "sales@acme.example");
    await user.click(screen.getByRole("combobox", { name: "Provider" }));
    await user.click(await screen.findByRole("option", { name: "Other (IMAP)" }));
    await user.type(screen.getByLabelText("IMAP server"), "mail.acme.example");
    await user.type(screen.getByLabelText("Password"), "secret");
    await user.click(screen.getByRole("button", { name: "Connect" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("refused the sign-in");
    expect(server.calls.find((c) => c.method === "POST")?.body).toMatchObject({
      imap_host: "mail.acme.example",
      imap_port: 993,
      smtp_host: null,
      smtp_port: 465,
      username: null,
    });
    expect(screen.getByRole("dialog")).toBeInTheDocument();
  });

  it("reconnects, pauses and removes a mailbox", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("analyst") });
    server.on("GET", "/inbox/accounts", {
      json: [mailbox({ status: "auth_failed", last_error: "mail.acme.example refused the sign-in." })],
    });
    server.on("POST", "/inbox/accounts/m1/reconnect", { json: mailbox() });
    server.on("PATCH", "/inbox/accounts/m1", { json: mailbox({ status: "paused" }) });
    server.on("DELETE", "/inbox/accounts/m1", { status: 204 });
    renderWithAuth(<MailboxesPage />);
    const user = userEvent.setup();

    const row = (await screen.findByText("Sales")).closest("tr") as HTMLElement;
    expect(within(row).getByText("Sign-in failed")).toBeInTheDocument();
    expect(within(row).getByText("mail.acme.example refused the sign-in.")).toBeInTheDocument();

    await user.click(within(row).getByRole("button", { name: "Reconnect sales@acme.example" }));
    const dialog = await screen.findByRole("dialog");
    expect(within(dialog).getByLabelText("IMAP server")).toHaveValue("mail.acme.example");
    expect(within(dialog).queryByLabelText("Email address")).not.toBeInTheDocument();
    await user.type(within(dialog).getByLabelText("Password"), "new-pass");
    await user.click(within(dialog).getByRole("button", { name: "Reconnect" }));
    await waitFor(() =>
      expect(server.calls.find((c) => c.path === "/inbox/accounts/m1/reconnect")?.body).toEqual({
        imap_host: "mail.acme.example",
        imap_port: 993,
        smtp_host: "smtp.acme.example",
        smtp_port: 587,
        username: "sales",
        password: "new-pass",
      }),
    );

    await user.click(within(row).getByRole("button", { name: "Pause sales@acme.example" }));
    await waitFor(() =>
      expect(server.calls.find((c) => c.method === "PATCH")?.body).toEqual({ paused: true }),
    );

    await user.click(within(row).getByRole("button", { name: "Remove sales@acme.example" }));
    await user.click(await screen.findByRole("button", { name: "Remove mailbox" }));
    await waitFor(() => expect(server.calls.some((c) => c.method === "DELETE")).toBe(true));
  });

  it("chooses which members can read a mailbox", async () => {
    const server = fakeApi();
    const members = [
      { user_id: "u1", email: "owner@acme.example", full_name: "Olivia Owner", role: "owner", has_access: true },
      { user_id: "u2", email: "viewer@acme.example", full_name: null, role: "viewer", has_access: false },
    ];
    server.on("GET", "/auth/me", { json: me("analyst") });
    server.on("GET", "/inbox/accounts", { json: [mailbox()] });
    server.on("GET", "/inbox/accounts/m1/access", { json: members });
    server.on("PUT", "/inbox/accounts/m1/access", { json: members });
    renderWithAuth(<MailboxesPage />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Access sales@acme.example" }));
    const dialog = await screen.findByRole("dialog");
    const owner = await within(dialog).findByRole("checkbox", { name: /Olivia Owner/ });
    expect(owner).toBeChecked();
    await user.click(owner);
    await user.click(within(dialog).getByRole("checkbox", { name: /viewer@acme\.example/ }));
    await user.click(within(dialog).getByRole("button", { name: "Save" }));

    expect(await screen.findByText("Access saved.")).toBeInTheDocument();
    expect(server.calls.find((c) => c.method === "PUT")?.body).toEqual({ user_ids: ["u2"] });
  });

  it("shows viewers the mailboxes without any controls", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("viewer") });
    server.on("GET", "/inbox/accounts", {
      // Resumed after an error: the old error stays in the data until the next run.
      json: [mailbox({ can_manage: false, status: "syncing", last_error: "An earlier error." })],
    });
    renderWithAuth(<MailboxesPage />);

    expect(await screen.findByText("Copying mail")).toBeInTheDocument();
    expect(screen.queryByText("An earlier error.")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Connect mailbox" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Pause/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /^Remove/ })).not.toBeInTheDocument();
  });
});
