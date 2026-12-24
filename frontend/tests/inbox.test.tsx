import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import InboxPage from "@/app/(app)/inbox/page";
import { AppShell } from "@/components/app-shell";
import { mailActions, moving } from "@/components/inbox/mail-actions";
import { dateGroup } from "@/components/inbox/message-list";
import type { MailFolder, Mailbox, MailMessage, MailSummary, Role } from "@/lib/types";

import { fakeApi, me, navigation, renderWithAuth, resetNavigation } from "./utils";

beforeEach(() => {
  resetNavigation("/inbox");
  localStorage.clear(); // the inbox keeps its layout there
});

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
  sync_from: null,
  has_access: true,
  can_manage: true,
};

const FOLDERS: MailFolder[] = [
  { id: "f1", account_id: "m1", name: "Inbox", role: "inbox", unread: 2, total: 3 },
  { id: "f2", account_id: "m1", name: "Sent", role: "sent", unread: 0, total: 1 },
];
const ALL_FOLDERS: MailFolder[] = [
  ...FOLDERS,
  { id: "f7", account_id: "m1", name: "Trash", role: "trash", unread: 0, total: 0 },
  { id: "f8", account_id: "m1", name: "Archive", role: "archive", unread: 0, total: 0 },
  { id: "f9", account_id: "m1", name: "Junk", role: "junk", unread: 0, total: 0 },
];

const PRIYA = { name: "Priya Patel", address: "priya@client.example" };
const BEN = { name: "Ben", address: "ben@client.example" };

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
    ai_label: null,
    size: 4096,
    to_preview: [{ name: "Sales", address: "sales@acme.example" }],
    to_count: 1,
    ...overrides,
  };
}

function message(overrides: Partial<MailMessage> = {}): MailMessage {
  return {
    ...summary(),
    folder: "Inbox",
    to: [{ name: "Sales", address: "sales@acme.example" }],
    cc: [],
    reply_to: [],
    reply_recipients: { to: [PRIYA], cc: [] },
    reply_all_recipients: { to: [PRIYA], cc: [BEN] },
    sent_at: "2026-12-20T09:29:00Z",
    body_text: "Please find the invoice attached.",
    body_html: '<p>Please find the invoice attached.</p><img src="https://track.example/open.gif">',
    attachments: [{ part: "2", filename: "invoice.pdf", content_type: "application/pdf", size: 2048 }],
    ai_status: null,
    ai_summary: null,
    ...overrides,
  };
}

const MARKS: Record<string, Partial<MailMessage>> = {
  read: { seen: true },
  unread: { seen: false },
  flag: { flagged: true },
  unflag: { flagged: false },
};

/**
 * One readable mailbox; msg1 is `opened`, PATCH and marks change it, a reply marks it answered,
 * and mail moved or deleted leaves the list.
 */
function inboxApi(role: Role = "analyst", opened: MailMessage = message(), mailbox: Mailbox = MAILBOX) {
  const server = fakeApi();
  let current = opened;
  const gone = new Set<string>();
  server.on("GET", "/auth/me", { json: { ...me(role), inbox_unread: 5 } });
  server.on("GET", "/inbox/accounts", { json: [mailbox] });
  server.on("GET", "/inbox/folders", { json: FOLDERS });
  server.on("GET", "/inbox/messages", () => {
    const items = [
      summary({ seen: current.seen, flagged: current.flagged, answered: current.answered }),
      summary({ id: "msg2", from_name: "Ben", subject: "Lunch?", seen: true, flagged: true, has_attachments: false }),
    ].filter((m) => !gone.has(m.id));
    return { json: { items, total: items.length, next_cursor: null } };
  });
  server.on("GET", "/inbox/messages/msg1", () => ({ json: current }));
  server.on("PATCH", "/inbox/messages/msg1", (body) => {
    current = { ...current, ...(body as Partial<MailMessage>) };
    return { json: current };
  });
  server.on("POST", "/inbox/messages/actions", (body) => {
    const { ids, action } = body as { ids: string[]; action: string };
    if (!MARKS[action]) ids.forEach((id) => gone.add(id));
    else if (ids.includes(current.id)) current = { ...current, ...MARKS[action] };
    return { json: { changed: ids.length } };
  });
  server.on("POST", "/inbox/messages/msg1/reply", () => {
    current = { ...current, answered: true };
    return { json: { refused: [] } };
  });
  return server;
}

const patches = (server: ReturnType<typeof fakeApi>) =>
  server.calls.filter((c) => c.method === "PATCH").map((c) => c.body);
const replies = (server: ReturnType<typeof fakeApi>) =>
  server.calls.filter((c) => c.path.endsWith("/reply")).map((c) => c.body);
const actions = (server: ReturnType<typeof fakeApi>) =>
  server.calls.filter((c) => c.path === "/inbox/messages/actions").map((c) => c.body);
/** A message's row in the list, found by its text. */
const findRow = async (name: RegExp) =>
  within(await screen.findByRole("list", { name: "Messages" })).getByRole("button", { name });
const messageActions = () => screen.getByRole("group", { name: "Message actions" });
const layout = () => JSON.parse(localStorage.getItem("inbox-layout") ?? "{}") as Record<string, unknown>;

describe("master inbox", () => {
  it("lists every inbox, and searches and filters through the URL", async () => {
    const server = inboxApi();
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    const invoice = await findRow(/Invoice 42/);
    expect(invoice).toHaveTextContent("Unread: Priya Patel");
    expect(within(invoice).getByRole("img", { name: "Has attachments" })).toBeInTheDocument();
    const lunch = await findRow(/Lunch\?/);
    expect(lunch).not.toHaveTextContent("Unread");
    expect(within(lunch).getByRole("img", { name: "Flagged" })).toBeInTheDocument();
    expect(server.calls.find((c) => c.path === "/inbox/messages")?.query.toString()).toBe("");
    expect(screen.getByText("Items: 2 · Unread: 2")).toBeInTheDocument();
    expect(screen.getByText("All mailboxes up to date")).toBeInTheDocument();

    const folders = screen.getByRole("navigation", { name: "Folders" });
    expect(within(folders).getByRole("button", { name: "All inboxes 2 unread" })).toHaveAttribute(
      "aria-current",
      "true",
    );
    await user.click(within(folders).getByRole("button", { name: "Sent" }));
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?folder=f2", { scroll: false });
    await user.type(screen.getByRole("searchbox", { name: "Search mail" }), "invoice{Enter}");
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?q=invoice", { scroll: false });
    await user.click(within(screen.getByRole("group", { name: "Show" })).getByRole("button", { name: "Unread" }));
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?unread=1", { scroll: false });
    await user.click(lunch);
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?message=msg2", { scroll: false });
    // No reply has an AI label, so there is nothing to filter by.
    expect(screen.queryByRole("combobox", { name: "AI label" })).not.toBeInTheDocument();
  });

  it("shows each mailbox's folders as a tree in Outlook's order, below the favorites", async () => {
    const server = inboxApi();
    server.on("GET", "/inbox/accounts", {
      json: [
        MAILBOX,
        { ...MAILBOX, id: "m2", display_name: "Support", email_address: "support@acme.example", status: "auth_failed" },
      ],
    });
    server.on("GET", "/inbox/folders", {
      json: [
        ...FOLDERS,
        { id: "f3", account_id: "m1", name: "Projects/Alpha", role: "other", unread: 1, total: 4 },
        { id: "f4", account_id: "m1", name: "Projects", role: "other", unread: 0, total: 0 },
        { id: "f5", account_id: "m1", name: "Drafts", role: "drafts", unread: 0, total: 2 },
        { id: "f6", account_id: "m2", name: "Inbox", role: "inbox", unread: 3, total: 3 },
      ],
    });
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    const sales = await screen.findByRole("group", { name: "Sales" });
    await waitFor(() =>
      expect(within(sales).getAllByRole("button").map((b) => b.textContent)).toEqual([
        "Sales",
        "Inbox2 unread",
        "Drafts2 items",
        "Sent",
        "Projects",
        "Alpha1 unread",
      ]),
    );
    // Two mailboxes: each row says which one it is in.
    expect(await findRow(/Invoice 42/)).toHaveTextContent("Sales");

    // A mailbox that can't sign in is marked, and its folders fold away, and stay folded.
    const support = screen.getByRole("group", { name: /Support/ });
    expect(within(support).getByRole("img", { name: "Can't sign in" })).toBeInTheDocument();
    expect(screen.getByText("Support can't sign in")).toBeInTheDocument();
    await user.click(within(support).getByRole("button", { name: /Support/ }));
    expect(within(support).queryByRole("button", { name: /Inbox/ })).not.toBeInTheDocument();
    expect(layout().closed).toEqual(["m2"]);

    // Favorites: unread mail in every inbox, and flagged mail in every folder.
    const nav = screen.getByRole("navigation", { name: "Folders" });
    await user.click(within(nav).getByRole("button", { name: /^Unread/ }));
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?unread=1", { scroll: false });
    await user.click(within(nav).getByRole("button", { name: "Flagged" }));
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?scope=all&flagged=1", { scroll: false });

    // Narrowed to icons, it keeps the favorites.
    await user.click(within(nav).getByRole("button", { name: "Narrow the folder pane" }));
    expect(within(nav).queryByRole("group")).not.toBeInTheDocument();
    expect(within(nav).getByRole("button", { name: "All inboxes, 5 unread" })).toBeInTheDocument();
    expect(layout().railed).toBe(true);
  });

  it("shows flagged mail from every folder, and sent mail by who it went to", async () => {
    resetNavigation("/inbox", "scope=all&flagged=1");
    const server = inboxApi();
    server.on("GET", "/inbox/messages", {
      json: {
        items: [
          summary({ id: "msg3", folder_id: "f2", seen: true, flagged: true, subject: "Quote", to_preview: [PRIYA, BEN], to_count: 4 }),
        ],
        total: 1,
        next_cursor: null,
      },
    });
    renderWithAuth(<InboxPage />);

    expect(await findRow(/Quote/)).toHaveTextContent("To: Priya Patel, Ben +2");
    const query = server.calls.find((c) => c.path === "/inbox/messages")?.query;
    expect(Object.fromEntries(query ?? [])).toEqual({ scope: "all", flagged: "true" });
    expect(screen.getByRole("heading", { name: "Flagged" })).toBeInTheDocument();
    const nav = screen.getByRole("navigation", { name: "Folders" });
    expect(within(nav).getByRole("button", { name: "Flagged" })).toHaveAttribute("aria-current", "true");
    expect(screen.getByRole("combobox", { name: "Search in" })).toHaveTextContent("All mailboxes");
    expect(screen.getByText("Items: 1")).toBeInTheDocument(); // no unread count for a filter
  });

  it("names Outlook's date groups", () => {
    const now = new Date(2026, 11, 24, 9); // a Thursday
    const group = (day: number, month = 11) => dateGroup(new Date(2026, month, day, 8).toISOString(), now);
    expect([25, 24, 23, 22, 21, 20, 14, 13].map((day) => group(day))).toEqual([
      "Today",
      "Today",
      "Yesterday",
      "Tuesday",
      "Monday",
      "Last week",
      "Last week",
      "Earlier this month",
    ]);
    expect([group(30, 10), group(31, 9)]).toEqual(["Last month", "Older"]);
  });

  it("groups the list by date, loads more as it scrolls, and sorts it", async () => {
    const server = inboxApi();
    const today = new Date().toISOString();
    const longAgo = new Date(Date.now() - 400 * 86_400_000).toISOString();
    server.on("GET", "/inbox/messages", (_body, url) => ({
      json:
        url.searchParams.get("cursor") === "c1"
          ? { items: [summary({ id: "msg3", subject: "Old news", received_at: longAgo, seen: true })], total: 3, next_cursor: null }
          : {
              items: [summary({ received_at: today }), summary({ id: "msg2", subject: "Lunch?", received_at: today, seen: true })],
              total: 3,
              next_cursor: "c1",
            },
    }));
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    const list = await screen.findByRole("list", { name: "Messages" });
    expect(within(list).getAllByRole("heading").map((h) => h.textContent)).toEqual(["Today"]);
    await user.click(screen.getByRole("button", { name: "Load more" }));
    expect(await within(list).findByRole("button", { name: /Old news/ })).toBeInTheDocument();
    expect(within(list).getAllByRole("heading").map((h) => h.textContent)).toEqual(["Today", "Older"]);
    expect(screen.queryByRole("button", { name: "Load more" })).not.toBeInTheDocument();
    expect(server.calls.filter((c) => c.path === "/inbox/messages").map((c) => c.query.get("cursor"))).toEqual([null, "c1"]);
    expect(screen.getByText("Items: 3 · Unread: 2")).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Sort by date, newest on top" }));
    await user.click(await screen.findByRole("menuitemradio", { name: "From" }));
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?sort=from&order=asc", { scroll: false });
  });

  it("shows a reply's AI label and summary, and filters by label", async () => {
    resetNavigation("/inbox", "label=meeting_request&message=msg1");
    const server = inboxApi(
      "analyst",
      message({
        seen: true,
        ai_label: "meeting_request",
        ai_status: "done",
        ai_summary: "Priya asks for a 20-minute call on Tuesday.",
      }),
    );
    server.on("GET", "/inbox/messages", {
      json: { items: [summary({ seen: true, ai_label: "meeting_request" })], total: 1, next_cursor: null },
    });
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    expect(await findRow(/Invoice 42/)).toHaveTextContent("Meeting request");
    expect(server.calls.find((c) => c.path === "/inbox/messages")?.query.get("label")).toBe("meeting_request");
    const box = await screen.findByRole("region", { name: "AI summary" });
    expect(box).toHaveTextContent("AI summary, may be inaccurate");
    expect(box).toHaveTextContent("Priya asks for a 20-minute call on Tuesday.");

    await user.click(screen.getByRole("combobox", { name: "AI label" }));
    await user.click(await screen.findByRole("option", { name: "Interested" }));
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?label=interested", { scroll: false });
  }, 15_000);

  it("says why a reply has no AI summary when the month's summaries ran out", async () => {
    resetNavigation("/inbox", "message=msg1");
    inboxApi("viewer", message({ seen: true, ai_status: "over_quota" }));
    renderWithAuth(<InboxPage />);

    expect(await screen.findByText(/this month's summaries were used up/)).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "AI summary" })).not.toBeInTheDocument();
  });

  it("asks the API for the folder, search, filter and sort in the URL", async () => {
    resetNavigation("/inbox", "folder=f1&q=invoice&unread=1&sort=from&order=asc&page=2");
    const server = inboxApi();
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    expect(await screen.findByRole("list", { name: "Messages" })).toBeInTheDocument();
    const query = server.calls.find((c) => c.path === "/inbox/messages")?.query;
    expect(Object.fromEntries(query ?? [])).toEqual({
      folder_id: "f1",
      q: "invoice",
      unread: "true",
      sort: "from",
      order: "asc",
    });
    expect(screen.getByRole("searchbox", { name: "Search mail" })).toHaveValue("invoice");
    const show = screen.getByRole("group", { name: "Show" });
    expect(within(show).getByRole("button", { name: "Unread" })).toHaveAttribute("aria-pressed", "true");
    expect(screen.getByRole("button", { name: "Sort by from, a on top" })).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Search results" })).toBeInTheDocument();
    expect(screen.queryByRole("heading", { name: "Today" })).not.toBeInTheDocument(); // dates group only by date

    await user.click(within(show).getByRole("button", { name: "Has attachments" }));
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?folder=f1&q=invoice&sort=from&order=asc&attachments=1", {
      scroll: false,
    });
    await user.click(screen.getByRole("combobox", { name: "Search in" }));
    await user.click(await screen.findByRole("option", { name: "All mailboxes" }));
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?folder=f1&q=invoice&unread=1&sort=from&order=asc&scope=all", {
      scroll: false,
    });
  });

  it("marks a message read on opening, and shows its HTML sandboxed without remote images", async () => {
    resetNavigation("/inbox", "message=msg1");
    const server = inboxApi("analyst");
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    expect(await screen.findByRole("heading", { name: "Invoice 42" })).toBeInTheDocument();
    await waitFor(() => expect(patches(server)).toEqual([{ seen: true }]));
    expect(await within(messageActions()).findByRole("button", { name: "Mark unread" })).toBeEnabled();
    expect(await findRow(/Invoice 42/)).not.toHaveTextContent("Unread");

    const frame = screen.getByTitle("Message");
    expect(frame).toHaveAttribute("sandbox", "allow-popups allow-popups-to-escape-sandbox");
    expect(frame.getAttribute("srcdoc")).toContain("img-src data:;");
    await user.click(screen.getByRole("button", { name: "Show images" }));
    expect(screen.getByTitle("Message").getAttribute("srcdoc")).toContain("img-src data: https: http:;");

    // Marking it unread sticks: it is not marked read again.
    await user.click(within(messageActions()).getByRole("button", { name: "Mark unread" }));
    expect(await within(messageActions()).findByRole("button", { name: "Mark read" })).toBeInTheDocument();
    expect(await findRow(/Invoice 42/)).toHaveTextContent("Unread");
    await user.click(within(messageActions()).getByRole("button", { name: "Flag" }));
    expect(await within(messageActions()).findByRole("button", { name: "Unflag" })).toHaveAttribute(
      "aria-pressed",
      "true",
    );
    await waitFor(() =>
      expect(actions(server)).toEqual([
        { ids: ["msg1"], action: "unread" },
        { ids: ["msg1"], action: "flag" },
      ]),
    );
    expect(patches(server)).toEqual([{ seen: true }]);
  });

  it("flags and marks a row from its own buttons, and puts it back if that fails", async () => {
    const server = inboxApi("analyst", message({ seen: true }));
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    const invoice = (await findRow(/Invoice 42/)).closest("li")!;
    await user.click(within(invoice).getByRole("button", { name: "Flag" }));
    expect(await within(invoice).findByRole("img", { name: "Flagged" })).toBeInTheDocument();
    await waitFor(() => expect(actions(server)).toEqual([{ ids: ["msg1"], action: "flag" }]));

    server.on("POST", "/inbox/messages/actions", { status: 503, json: { detail: "Couldn't reach mail.acme.example." } });
    const lunch = (await findRow(/Lunch\?/)).closest("li")!;
    await user.click(within(lunch).getByRole("button", { name: "Mark unread" }));
    expect(await screen.findByText("Couldn't reach mail.acme.example.")).toBeInTheDocument();
    expect(within(lunch).getByRole("button", { name: /Lunch\?/ })).not.toHaveTextContent("Unread");
  });

  it("lets viewers read without marking or changing anything", async () => {
    resetNavigation("/inbox", "message=msg1");
    const server = inboxApi("viewer", message({ body_html: null, body_text: "Plain words." }));
    renderWithAuth(<InboxPage />);

    expect(await screen.findByText("Plain words.")).toBeInTheDocument();
    expect(screen.queryByTitle("Message")).not.toBeInTheDocument();
    expect(screen.queryByRole("group", { name: "Message actions" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Mark read" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Flag" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Reply" })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "More actions" })).not.toBeInTheDocument();
    expect(patches(server)).toEqual([]);
  });

  it("replies to everyone from the reading pane, then shows the message as replied", async () => {
    resetNavigation("/inbox", "message=msg1");
    const server = inboxApi("analyst", message({ seen: true }));
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    const pane = await screen.findByRole("article", { name: "Message" });
    await user.click(await within(pane).findByRole("button", { name: "Reply all" }));
    const form = screen.getByRole("form", { name: "Reply all" });
    expect(form).toHaveTextContent("ToPriya Patel <priya@client.example>CcBen <ben@client.example>");
    expect(within(messageActions()).getByRole("button", { name: "Reply all" })).toBeDisabled();
    const send = within(form).getByRole("button", { name: "Send" });
    expect(send).toBeDisabled();
    await user.type(within(form).getByRole("textbox", { name: "Your reply" }), "Paid, thanks.");
    await user.click(send);

    expect(await screen.findByText("Reply sent.")).toBeInTheDocument();
    expect(replies(server)).toEqual([{ body: "Paid, thanks.", reply_all: true }]);
    expect(screen.queryByRole("form")).not.toBeInTheDocument();
    const row = await findRow(/Invoice 42/);
    await waitFor(() => expect(within(row).getByRole("img", { name: "Replied" })).toBeInTheDocument());
  });

  it("keeps the reply when sending fails", async () => {
    resetNavigation("/inbox", "message=msg1");
    const server = inboxApi("analyst", message({ seen: true, reply_all_recipients: { to: [PRIYA], cc: [] } }));
    server.on("POST", "/inbox/messages/msg1/reply", {
      status: 503,
      json: { detail: "Couldn't connect to smtp.acme.example. Your reply wasn't sent; try again." },
    });
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    // Reply all would add no one, so only Reply is offered.
    const pane = await screen.findByRole("article", { name: "Message" });
    await user.click(await within(pane).findByRole("button", { name: "Reply" }));
    expect(within(pane).queryByRole("button", { name: "Reply all" })).not.toBeInTheDocument();
    expect(within(messageActions()).getByRole("button", { name: "Reply all" })).toBeDisabled();
    const box = screen.getByRole("textbox", { name: "Your reply" });
    await user.type(box, "Paid.");
    await user.click(screen.getByRole("button", { name: "Send" }));

    expect(await screen.findByText(/Your reply wasn't sent; try again/)).toBeInTheDocument();
    expect(replies(server)).toEqual([{ body: "Paid.", reply_all: false }]);
    expect(box).toHaveValue("Paid.");
  });

  it("explains why a mailbox without SMTP can't reply", async () => {
    resetNavigation("/inbox", "message=msg1");
    inboxApi("analyst", message({ seen: true }), { ...MAILBOX, smtp_host: null, smtp_port: null });
    renderWithAuth(<InboxPage />);

    expect(
      await screen.findByText("Sales was connected without an SMTP server, so it can only read mail."),
    ).toBeInTheDocument();
    const pane = screen.getByRole("article", { name: "Message" });
    expect(within(pane).queryByRole("button", { name: "Reply" })).not.toBeInTheDocument();
    expect(within(messageActions()).getByRole("button", { name: "Reply" })).toBeDisabled();
  });

  it("lets a Google mailbox reply without an SMTP server", async () => {
    resetNavigation("/inbox", "message=msg1");
    inboxApi("analyst", message({ seen: true }), { ...MAILBOX, provider: "google", smtp_host: null, smtp_port: null });
    renderWithAuth(<InboxPage />);

    const pane = await screen.findByRole("article", { name: "Message" });
    expect(await within(pane).findByRole("button", { name: "Reply" })).toBeInTheDocument();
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

  it("opens messages with Enter or a double-click when the reading pane is off, and keeps the layout", async () => {
    inboxApi("analyst", message({ seen: true }));
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "View" }));
    await user.click(await screen.findByRole("menuitemradio", { name: "Off" }));
    await user.click(screen.getByRole("button", { name: "View" }));
    await user.click(await screen.findByRole("menuitemradio", { name: "Compact" }));
    expect(layout()).toMatchObject({ pane: "off", density: "compact" });
    expect(screen.queryByRole("separator", { name: "Resize the message list" })).not.toBeInTheDocument();
    expect(screen.queryByText("Please find the invoice attached.")).not.toBeInTheDocument(); // no preview line

    const invoice = await findRow(/Invoice 42/);
    await user.click(invoice);
    expect(invoice).toHaveAttribute("aria-current", "true");
    expect(navigation.replace).not.toHaveBeenCalled();
    await user.keyboard("{Enter}");
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?message=msg1", { scroll: false });
    await user.dblClick(await findRow(/Lunch\?/));
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?message=msg2", { scroll: false });

    // The folder pane resizes from the keyboard too.
    const splitter = screen.getByRole("separator", { name: "Resize the folder pane" });
    splitter.focus();
    await user.keyboard("{ArrowRight}");
    expect(splitter).toHaveAttribute("aria-valuenow", "240");
    expect(layout().folderWidth).toBe(240);
  });

  it("works from the keyboard", async () => {
    resetNavigation("/inbox", "message=msg1");
    const server = inboxApi("analyst", message({ seen: true }));
    server.on("POST", "/inbox/accounts/sync", { json: { queued: 1 } });
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    expect(await screen.findByRole("heading", { name: "Invoice 42" })).toBeInTheDocument();
    await user.keyboard("{ArrowDown}");
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?message=msg2", { scroll: false });
    await user.keyboard("{Control>}u{/Control}{Insert}");
    await waitFor(() =>
      expect(actions(server)).toEqual([
        { ids: ["msg1"], action: "unread" },
        { ids: ["msg1"], action: "flag" },
      ]),
    );

    await user.keyboard("{F9}");
    expect(await screen.findByText("Checking for new mail…")).toBeInTheDocument();
    expect(server.calls.filter((c) => c.path === "/inbox/accounts/sync")).toHaveLength(1);
    expect(screen.getByRole("button", { name: "Check for new mail" })).toBeDisabled();

    await user.keyboard("?");
    expect(await screen.findByRole("dialog", { name: "Keyboard shortcuts" })).toHaveTextContent("Ctrl+Shift+R");
    await user.keyboard("{Escape}");
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await user.keyboard("{Control>}r{/Control}");
    expect(await screen.findByRole("form", { name: "Reply" })).toBeInTheDocument();
  });

  it("selects several messages with Shift, Ctrl, the checkboxes or Ctrl+A, and acts on them together", async () => {
    resetNavigation("/inbox", "message=msg1");
    const server = inboxApi("analyst", message({ seen: true }));
    server.on("GET", "/inbox/folders", { json: ALL_FOLDERS });
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    expect(await screen.findByRole("heading", { name: "Invoice 42" })).toBeInTheDocument();
    const pane = screen.getByRole("article", { name: "Message" });
    await user.keyboard("{Shift>}");
    await user.click(await findRow(/Lunch\?/));
    await user.keyboard("{/Shift}");
    expect(within(pane).getByText("2 items selected")).toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Select Invoice 42" })).toBeChecked();
    expect(within(messageActions()).getByRole("button", { name: "Reply" })).toBeDisabled();

    // Ctrl+click takes one out again, and the other is simply open; its checkbox puts it back.
    await user.keyboard("{Control>}");
    await user.click(await findRow(/Lunch\?/));
    await user.keyboard("{/Control}");
    expect(within(pane).queryByText(/items selected/)).not.toBeInTheDocument();
    expect(screen.getByRole("checkbox", { name: "Select Lunch?" })).not.toBeChecked();
    await user.click(screen.getByRole("checkbox", { name: "Select Lunch?" }));
    expect(within(pane).getByText("2 items selected")).toBeInTheDocument();
    await user.click(within(pane).getByRole("button", { name: "Clear selection" }));
    expect(within(pane).queryByText(/items selected/)).not.toBeInTheDocument();
    await user.keyboard("{Control>}a{/Control}");
    expect(within(pane).getByText("2 items selected")).toBeInTheDocument();

    await user.click(within(pane).getByRole("button", { name: "Mark unread" }));
    await waitFor(() => expect(actions(server)).toEqual([{ ids: ["msg1", "msg2"], action: "unread" }]));
    await user.click(within(pane).getByRole("button", { name: "Delete" }));
    expect(await screen.findByText("No messages here.")).toBeInTheDocument();
    expect(actions(server).at(-1)).toEqual({ ids: ["msg1", "msg2"], action: "delete" });
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox", { scroll: false });
  });

  it("deletes from the keyboard and opens the next message, and asks before deleting forever", async () => {
    resetNavigation("/inbox", "message=msg1");
    const server = inboxApi("analyst", message({ seen: true }));
    server.on("GET", "/inbox/folders", { json: ALL_FOLDERS });
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    expect(await screen.findByRole("heading", { name: "Invoice 42" })).toBeInTheDocument();
    await user.keyboard("{Shift>}{Delete}{/Shift}");
    const dialog = await screen.findByRole("dialog", { name: "Delete this message forever?" });
    await user.click(within(dialog).getByRole("button", { name: "Cancel" }));
    expect(actions(server)).toEqual([]);

    await user.keyboard("{Delete}");
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?message=msg2", { scroll: false });
    const list = screen.getByRole("list", { name: "Messages" });
    expect(within(list).queryByRole("button", { name: /Invoice 42/ })).not.toBeInTheDocument();
    expect(screen.getByText("Items: 1 · Unread: 2")).toBeInTheDocument();
    await waitFor(() => expect(actions(server)).toEqual([{ ids: ["msg1"], action: "delete" }]));
  });

  it("moves mail from the right-click menu, or by dragging it onto a folder of its mailbox", async () => {
    const server = inboxApi("analyst", message({ seen: true }));
    server.on("GET", "/inbox/folders", { json: ALL_FOLDERS });
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    await user.pointer({ keys: "[MouseRight]", target: await findRow(/Lunch\?/) });
    const menu = await screen.findByRole("menu");
    expect(within(menu).getAllByRole("menuitem").map((item) => item.textContent)).toEqual([
      "Reply",
      "Reply all",
      "Archive",
      "Move to…",
      "Junk",
      "Mark unread",
      "Unflag",
      "Delete",
    ]);
    expect(navigation.replace).toHaveBeenLastCalledWith("/inbox?message=msg2", { scroll: false }); // and it opens
    await user.click(within(menu).getByRole("menuitem", { name: "Move to…" }));
    const dialog = await screen.findByRole("dialog", { name: "Move 1 message" });
    await user.type(within(dialog).getByRole("textbox", { name: "Search folders" }), "arch{Enter}");
    await waitFor(() => expect(actions(server)).toEqual([{ ids: ["msg2"], action: "move", folder_id: "f8" }]));
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();

    const dataTransfer = { setData: vi.fn(), effectAllowed: "", dropEffect: "" };
    fireEvent.dragStart(await findRow(/Invoice 42/), { dataTransfer });
    const junk = within(screen.getByRole("navigation", { name: "Folders" })).getByRole("button", { name: "Junk" });
    fireEvent.dragOver(junk, { dataTransfer });
    fireEvent.drop(junk, { dataTransfer });
    await waitFor(() => expect(actions(server).at(-1)).toEqual({ ids: ["msg1"], action: "move", folder_id: "f9" }));
    expect(await screen.findByText("No messages here.")).toBeInTheDocument();
  });

  it("asks before deleting mail in Trash for good, and brings it back when the server refuses", async () => {
    resetNavigation("/inbox", "folder=f7");
    const server = inboxApi("analyst");
    server.on("GET", "/inbox/folders", { json: ALL_FOLDERS });
    server.on("GET", "/inbox/messages", {
      json: { items: [summary({ folder_id: "f7", seen: true })], total: 1, next_cursor: null },
    });
    server.on("POST", "/inbox/messages/actions", { status: 503, json: { detail: "mail.acme.example didn't answer. Try again." } });
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    const row = (await findRow(/Invoice 42/)).closest("li")!;
    await user.click(within(row).getByRole("button", { name: "Delete" }));
    const dialog = await screen.findByRole("dialog", { name: "Delete this message forever?" });
    await user.click(within(dialog).getByRole("button", { name: "Delete forever" }));
    expect(await screen.findByText("mail.acme.example didn't answer. Try again.")).toBeInTheDocument();
    expect(actions(server)).toEqual([{ ids: ["msg1"], action: "delete_forever" }]);
    expect(await findRow(/Invoice 42/)).toBeInTheDocument();
  });

  it("keeps the inbox when a refresh can't reach the server, and says so", async () => {
    resetNavigation("/inbox", "message=msg1");
    const server = inboxApi("analyst", message({ seen: true }));
    server.on("GET", "/inbox/folders", { json: ALL_FOLDERS });
    renderWithAuth(<InboxPage />);
    const user = userEvent.setup();

    expect(await screen.findByRole("heading", { name: "Invoice 42" })).toBeInTheDocument();
    for (const path of ["/inbox/accounts", "/inbox/folders", "/inbox/messages"]) {
      server.on("GET", path, { status: 502, json: {} }); // the API restarting behind the proxy
    }
    await user.keyboard("{Delete}"); // its refresh afterwards fails
    expect(await screen.findByText("Can't reach the server. Trying again…")).toBeInTheDocument();
    const list = screen.getByRole("list", { name: "Messages" });
    expect(within(list).getByRole("button", { name: /Lunch\?/ })).toBeInTheDocument();
    expect(within(list).queryByRole("button", { name: /Invoice 42/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "Try again" })).not.toBeInTheDocument();
  });

  it("offers Outlook's actions for what is selected", () => {
    const gmail: Mailbox = { ...MAILBOX, id: "m2", provider: "google" };
    const folders: MailFolder[] = [...ALL_FOLDERS, { id: "g1", account_id: "m2", name: "INBOX", role: "inbox", unread: 0, total: 0 }];
    const labels = (targets: MailSummary[]) => mailActions(targets, folders, [MAILBOX, gmail]).map((e) => e.label);
    const fromGmail = summary({ id: "g", account_id: "m2", folder_id: "g1" });
    const inJunk = summary({ id: "j", folder_id: "f9", seen: true, flagged: true });

    expect(labels([summary()])).toEqual(["Delete", "Archive", "Move to…", "Junk", "Mark read", "Flag"]);
    expect(labels([inJunk])).toEqual(["Delete", "Archive", "Move to…", "Not junk", "Mark unread", "Unflag"]);
    // Gmail archives to All Mail; mail moves only within its mailbox; Gmail here has no Junk folder.
    expect(labels([summary(), fromGmail])).toEqual(["Delete", "Archive", "Mark read", "Flag"]);
    // Mail already where an action puts it stays; Not junk takes only mail in Junk.
    const ids = (list: MailSummary[]) => list.map((m) => m.id);
    expect(ids(moving("not_junk", [summary(), inJunk], folders))).toEqual(["j"]);
    expect(ids(moving("junk", [summary(), inJunk], folders))).toEqual(["msg1"]);
    expect(ids(moving("move", [summary(), inJunk], folders, "f1"))).toEqual(["j"]);
    expect(ids(moving("delete_forever", [summary(), inJunk], folders))).toEqual(["msg1", "j"]);
  });

  it("explains an empty inbox", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("viewer") });
    server.on("GET", "/inbox/accounts", { json: [{ ...MAILBOX, has_access: false, can_manage: false }] });
    server.on("GET", "/inbox/folders", { json: [] });
    server.on("GET", "/inbox/messages", { json: { items: [], total: 0, next_cursor: null } });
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
