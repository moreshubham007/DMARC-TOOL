import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import InboxPage from "@/app/(app)/inbox/page";
import { AppShell } from "@/components/app-shell";
import type { MailFolder, Mailbox, MailMessage, MailSummary, Role } from "@/lib/types";

import { fakeApi, me, navigation, renderWithAuth, resetNavigation } from "./utils";

beforeEach(() => resetNavigation("/inbox"));

const MAILBOX: Mailbox = {
  id: "m1",
  provider: "imap",
  email_address: "sales@acme.example",
  display_name: "Sales",
  imap_host: "mail.acme.example",
  imap_port: 993,
  smtp_host: "smtp.acme.example",
  smtp_port: 465,
  username: "sales",
  status: "active",
  last_error: null,
  last_synced_at: "2026-12-23T10:00:00Z",
  created_at: "2026-12-01T10:00:00Z",
  connected_by: "owner@acme.example",
  has_access: true,
  can_manage: true,
};

const FOLDERS: MailFolder[] = [
  { id: "f1", account_id: "m1", name: "INBOX", role: "inbox", unread: 2 },
  { id: "f2", account_id: "m1", name: "Sent", role: "sent", unread: 0 },
];

function summary(overrides: Partial<MailSummary> = {}): MailSummary {
  return {
    id: "msg1",
    account_id: "m1",
    mailbox: "Sales",
    folder_id: "f1",
    from_name: "Priya Patel",
    from_address: "priya@client.example",
    subject: "Invoice 42",
    snippet: "Please find the invoice attached.",
    received_at: "2026-12-20T09:30:00Z",
    seen: false,
    flagged: false,
    answered: false,
    has_attachments: true,
    ...overrides,
  };
}

function message(overrides: Partial<MailMessage> = {}): MailMessage {
  return {
    ...summary(),
    folder: "INBOX",
    to: [{ name: "Sales", address: "sales@acme.example" }],
    cc: [],
    reply_to: [],
    sent_at: "2026-12-20T09:29:00Z",
    body_text: "Please find the invoice attached.",
    body_html: '<p>Please find the invoice attached.</p><img src="https://track.example/open.gif">',
    attachments: [{ part: "2", filename: "invoice.pdf", content_type: "application/pdf", size: 2048 }],
    ...overrides,
  };
}

/** One readable mailbox; msg1 is `opened`, and PATCH changes it. */
function inboxApi(role: Role = "analyst", opened: MailMessage = message()) {
  const server = fakeApi();
  let current = opened;
  server.on("GET", "/auth/me", { json: { ...me(role), inbox_unread: 5 } });
  server.on("GET", "/inbox/accounts", { json: [MAILBOX] });
  server.on("GET", "/inbox/folders", { json: FOLDERS });
  server.on("GET", "/inbox/messages", () => ({
    json: {
      items: [
        summary({ seen: current.seen, flagged: current.flagged }),
        summary({ id: "msg2", from_name: "Ben", subject: "Lunch?", seen: true, flagged: true, has_attachments: false }),
      ],
      total: 2,
      page: 1,
      page_size: 50,
    },
  }));
  server.on("GET", "/inbox/messages/msg1", () => ({ json: current }));
  server.on("PATCH", "/inbox/messages/msg1", (body) => {
    current = { ...current, ...(body as Partial<MailMessage>) };
    return { json: current };
  });
  return server;
}

const patches = (server: ReturnType<typeof fakeApi>) =>
  server.calls.filter((c) => c.method === "PATCH").map((c) => c.body);

describe("master inbox", () => {
  it("lists every inbox, and searches and filters through the URL", async () => {
    const server = inboxApi();
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    const rows = within(await screen.findByRole("list", { name: "Messages" })).getAllByRole("button");
    expect(rows[0]).toHaveTextContent("Unread: Priya Patel");
    expect(within(rows[0]).getByRole("img", { name: "Has attachments" })).toBeInTheDocument();
    expect(rows[1]).not.toHaveTextContent("Unread");
    expect(within(rows[1]).getByRole("img", { name: "Flagged" })).toBeInTheDocument();
    expect(server.calls.find((c) => c.path === "/inbox/messages")?.query.toString()).toBe("");

    const folders = screen.getByRole("navigation", { name: "Folders" });
    expect(within(folders).getByRole("button", { name: "All inboxes 2 unread" })).toHaveAttribute(
      "aria-current",
      "true",
    );
    await user.click(within(folders).getByRole("button", { name: "Sent" }));
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?folder=f2", { scroll: false });
    await user.type(screen.getByRole("searchbox", { name: "Search mail" }), "invoice{Enter}");
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?q=invoice", { scroll: false });
    await user.click(screen.getByRole("button", { name: "Unread" }));
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?unread=1", { scroll: false });
    await user.click(rows[1]);
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?message=msg2", { scroll: false });
  });

  it("asks the API for the folder, search and filters in the URL", async () => {
    resetNavigation("/inbox", "folder=f1&q=invoice&unread=1&flagged=1&page=2");
    const server = inboxApi();
    renderWithAuth(<InboxPage />);

    expect(await screen.findByRole("list", { name: "Messages" })).toBeInTheDocument();
    const query = server.calls.find((c) => c.path === "/inbox/messages")?.query;
    expect(Object.fromEntries(query ?? [])).toEqual({
      folder_id: "f1",
      q: "invoice",
      unread: "true",
      flagged: "true",
      page: "2",
    });
    expect(screen.getByRole("searchbox", { name: "Search mail" })).toHaveValue("invoice");
    expect(screen.getByRole("button", { name: "Unread" })).toHaveAttribute("aria-pressed", "true");
  });

  it("marks a message read on opening, and shows its HTML sandboxed without remote images", async () => {
    resetNavigation("/inbox", "message=msg1");
    const server = inboxApi("analyst");
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    expect(await screen.findByRole("heading", { name: "Invoice 42" })).toBeInTheDocument();
    await waitFor(() => expect(patches(server)).toEqual([{ seen: true }]));
    expect(await screen.findByRole("button", { name: "Mark unread" })).toBeInTheDocument();

    const frame = screen.getByTitle("Message");
    expect(frame).toHaveAttribute("sandbox", "allow-popups allow-popups-to-escape-sandbox");
    expect(frame.getAttribute("srcdoc")).toContain("img-src data:;");
    await user.click(screen.getByRole("button", { name: "Show images" }));
    expect(screen.getByTitle("Message").getAttribute("srcdoc")).toContain("img-src data: https: http:;");

    // Marking it unread sticks: it is not marked read again.
    await user.click(screen.getByRole("button", { name: "Mark unread" }));
    expect(await screen.findByRole("button", { name: "Mark read" })).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Flag" }));
    expect(await screen.findByRole("button", { name: "Unflag" })).toHaveAttribute("aria-pressed", "true");
    expect(patches(server)).toEqual([{ seen: true }, { seen: false }, { flagged: true }]);
  });

  it("lets viewers read without marking or changing anything", async () => {
    resetNavigation("/inbox", "message=msg1");
    const server = inboxApi("viewer", message({ body_html: null, body_text: "Plain words." }));
    renderWithAuth(<InboxPage />);

    expect(await screen.findByText("Plain words.")).toBeInTheDocument();
    expect(screen.queryByTitle("Message")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Mark read" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Flag" })).not.toBeInTheDocument();
    expect(patches(server)).toEqual([]);
  });

  it("downloads an attachment, and shows why one can't be", async () => {
    resetNavigation("/inbox", "message=msg1");
    const server = inboxApi("viewer", message({ seen: true }));
    server.on("GET", "/inbox/messages/msg1/attachments/2", { json: {} });
    Object.assign(URL, { createObjectURL: vi.fn(() => "blob:mail"), revokeObjectURL: vi.fn() });
    const click = vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => undefined);
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: /invoice\.pdf 2\.0 KB/ }));
    await waitFor(() => expect(click).toHaveBeenCalledOnce());
    expect(click.mock.contexts[0]).toMatchObject({ href: "blob:mail", download: "invoice.pdf" });

    server.on("GET", "/inbox/messages/msg1/attachments/2", {
      status: 400,
      json: { detail: "This attachment is too large to download here. Use your mail app." },
    });
    await user.click(screen.getByRole("button", { name: /invoice\.pdf/ }));
    expect(await screen.findByText(/too large to download here/)).toBeInTheDocument();
    expect(click).toHaveBeenCalledOnce();
  });

  it("explains an empty inbox", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("viewer") });
    server.on("GET", "/inbox/accounts", { json: [{ ...MAILBOX, has_access: false, can_manage: false }] });
    server.on("GET", "/inbox/folders", { json: [] });
    server.on("GET", "/inbox/messages", { json: { items: [], total: 0, page: 1, page_size: 50 } });
    renderWithAuth(<InboxPage />);

    expect(await screen.findByText("No mailbox is shared with you")).toBeInTheDocument();
    expect(screen.getAllByRole("link", { name: "Mailboxes" })[0]).toHaveAttribute("href", "/inbox/accounts");
  });

  it("shows the unread count in the navigation, kept in step with the inbox", async () => {
    inboxApi();
    renderWithAuth(
      <AppShell>
        <InboxPage />
      </AppShell>,
    );

    // 5 when the session loaded; the inbox then counts 2.
    const link = await screen.findByRole("link", { name: "Master inbox 2 new" });
    expect(link).toHaveAttribute("href", "/inbox");
    expect(link).toHaveAttribute("aria-current", "page");
    const nav = screen.getByRole("navigation", { name: "Main" });
    expect(within(nav).getByRole("link", { name: "Mailboxes" })).not.toHaveAttribute("aria-current");
  });
});
