import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import MailboxesPage from "@/app/(app)/inbox/accounts/page";
import { SIGN_IN_WINDOW } from "@/lib/mailbox-sign-in";
import type { Mailbox } from "@/lib/types";
import { leaveTo } from "@/lib/utils";

import { fakeApi, me, navigation, renderWithAuth, resetNavigation } from "./utils";

vi.mock("@/lib/utils", async (importOriginal) => ({
  ...(await importOriginal<typeof import("@/lib/utils")>()),
  leaveTo: vi.fn(), // jsdom can't leave the page
}));

beforeEach(() => {
  resetNavigation("/inbox/accounts");
  vi.mocked(leaveTo).mockReset();
});

/** The window a sign-in opens in, as window.open gives it: jsdom can't open one. */
function signInWindow() {
  const popup = { closed: false, location: { href: "" }, focus: vi.fn(), close: vi.fn() };
  vi.spyOn(window, "open").mockReturnValue(popup as unknown as Window);
  return popup;
}

/** What /mailbox-sign-in sends once the sign-in window lands there. */
function broadcast(outcome: string) {
  const channel = new BroadcastChannel(SIGN_IN_WINDOW);
  channel.postMessage(outcome);
  channel.close();
}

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
    sync_from: null,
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
    server.on("GET", "/inbox/oauth/providers", { json: [] });
    server.on("POST", "/inbox/accounts", () => {
      list = [mailbox({ status: "syncing" })];
      return { status: 201, json: list[0] };
    });
    renderWithAuth(<MailboxesPage />);
    const user = userEvent.setup();

    expect(await screen.findByText("No mailboxes yet")).toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: "Connect mailbox" })[0]);
    expect(await screen.findByRole("radio", { name: /^Google/ })).toBeChecked();
    expect(screen.queryByRole("button", { name: /Continue to Google/ })).not.toBeInTheDocument();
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
      sync_from: null,
    });
    expect(await screen.findByText("Copying mail")).toBeInTheDocument();
  }, 15_000);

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
    await user.click(await screen.findByRole("radio", { name: "Other" }));
    await user.type(await screen.findByLabelText("Email address"), "sales@acme.example");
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
  }, 15_000);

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
  }, 15_000);

  it.each([
    ["Google", "google", "https://accounts.google.com/o/oauth2/v2/auth?client_id=c1"],
    ["Microsoft", "microsoft", "https://login.microsoftonline.com/organizations/oauth2/v2.0/authorize?x=1"],
  ])("connects a mailbox by signing in with %s in a popup, copying only new mail", async (label, provider, url) => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("analyst") });
    server.on("GET", "/inbox/accounts", { json: [] });
    server.on("GET", "/inbox/oauth/providers", { json: ["google", "microsoft"] });
    server.on("POST", `/inbox/oauth/${provider}/start`, { json: { url } });
    const popup = signInWindow();
    renderWithAuth(<MailboxesPage />);
    const user = userEvent.setup();

    await user.click((await screen.findAllByRole("button", { name: "Connect mailbox" }))[0]);
    await user.click(await screen.findByRole("radio", { name: new RegExp(`^${label}`) }));
    await user.click(await screen.findByRole("combobox", { name: "Mail to copy" }));
    await user.click(await screen.findByRole("option", { name: "Only new mail, from now on" }));
    const before = Date.now();
    await user.click(screen.getByRole("button", { name: `Continue to ${label}` }));
    expect(await screen.findByText(`Finish signing in in the ${label} window.`)).toBeInTheDocument();
    expect(popup.location.href).toBe(url);
    expect(leaveTo).not.toHaveBeenCalled();
    const body = server.calls.find((c) => c.method === "POST")?.body;
    expect(body).toEqual({ account_id: null, sync_from: expect.any(String) });
    expect(Date.parse((body as { sync_from: string }).sync_from)).toBeGreaterThanOrEqual(before);

    const loads = () => server.calls.filter((c) => c.path === "/inbox/accounts").length;
    const loadsBefore = loads();
    broadcast("connected"); // the window landed on /mailbox-sign-in

    popup.closed = true;
    expect(await screen.findByText("Mailbox connected. Its mail is being copied now.")).toBeInTheDocument();
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    expect(loads()).toBeGreaterThan(loadsBefore); // the new mailbox shows
  }, 15_000);

  it("leaves the page to sign in where the browser blocks the sign-in window", async () => {
    const url = "https://accounts.google.com/o/oauth2/v2/auth?client_id=c1";
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("analyst") });
    server.on("GET", "/inbox/accounts", { json: [] });
    server.on("GET", "/inbox/oauth/providers", { json: ["google"] });
    server.on("POST", "/inbox/oauth/google/start", { json: { url } });
    vi.spyOn(window, "open").mockReturnValue(null);
    renderWithAuth(<MailboxesPage />);
    const user = userEvent.setup();

    await user.click((await screen.findAllByRole("button", { name: "Connect mailbox" }))[0]);
    await user.click(await screen.findByRole("button", { name: "Continue to Google" }));
    await waitFor(() => expect(leaveTo).toHaveBeenCalledWith(url));
  }, 15_000);

  it("connects Zoho in India, and explains Microsoft when its sign-in isn't set up", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("analyst") });
    server.on("GET", "/inbox/accounts", { json: [] });
    server.on("GET", "/inbox/oauth/providers", { json: ["google"] });
    server.on("POST", "/inbox/accounts", { status: 201, json: mailbox() });
    renderWithAuth(<MailboxesPage />);
    const user = userEvent.setup();

    await user.click((await screen.findAllByRole("button", { name: "Connect mailbox" }))[0]);
    expect(await screen.findByRole("button", { name: /Continue to Google/ })).toBeInTheDocument();
    await user.click(screen.getByRole("radio", { name: /^Microsoft.*Not set up/ }));
    expect(screen.getByText("Microsoft sign-in isn't set up yet")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Continue to/ })).not.toBeInTheDocument();

    await user.click(screen.getByRole("radio", { name: "Zoho Mail" }));
    await user.type(await screen.findByLabelText("Email address"), "sales@acme.example");
    await user.click(screen.getByRole("combobox", { name: "Data centre" }));
    await user.click(await screen.findByRole("option", { name: "India (zoho.in)" }));
    expect(screen.getByLabelText("Email address")).toHaveValue("sales@acme.example"); // kept
    await user.type(screen.getByLabelText("Password"), "app-pass");
    await user.click(screen.getByRole("button", { name: "Connect" }));

    await waitFor(() =>
      expect(server.calls.find((c) => c.method === "POST")?.body).toMatchObject({
        imap_host: "imappro.zoho.in",
        smtp_host: "smtppro.zoho.in",
        smtp_port: 465,
      }),
    );
  }, 15_000);

  it("offers Gmail's app password when Google sign-in is set up, and back", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("analyst") });
    server.on("GET", "/inbox/accounts", { json: [] });
    server.on("GET", "/inbox/oauth/providers", { json: ["google"] });
    renderWithAuth(<MailboxesPage />);
    const user = userEvent.setup();

    await user.click((await screen.findAllByRole("button", { name: "Connect mailbox" }))[0]);
    await user.click(await screen.findByRole("button", { name: "Use an app password" }));
    expect(screen.getByText(/2-Step Verification/)).toBeInTheDocument();
    expect(screen.getByRole("radio", { name: /^Google/ })).toBeChecked();
    await user.click(screen.getByRole("button", { name: "Sign in with Google instead" }));
    expect(screen.getByRole("button", { name: /Continue to Google/ })).toBeInTheDocument();
  }, 15_000);

  it("gives the steps for a Google Workspace admin to trust Inbox Fairy, with its client ID", async () => {
    const server = fakeApi();
    const clientId = "123-abc.apps.googleusercontent.com";
    server.on("GET", "/auth/me", { json: me("analyst") });
    server.on("GET", "/inbox/accounts", { json: [] });
    server.on("GET", "/inbox/oauth/providers", { json: ["google"] });
    server.on("GET", "/inbox/oauth/google/client", { json: { client_id: clientId } });
    renderWithAuth(<MailboxesPage />);
    const user = userEvent.setup();

    await user.click((await screen.findAllByRole("button", { name: "Connect mailbox" }))[0]);
    await user.click(await screen.findByText(/Using Google Workspace\?/));
    expect(await screen.findByText(clientId)).toBeInTheDocument(); // loaded once opened
    expect(screen.getByText(/Manage Third-Party App Access/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Copy these steps" }));
    const copied = await navigator.clipboard.readText();
    expect(copied).toContain(`search for Inbox Fairy's client ID, and select Inbox Fairy: ${clientId}\n4. `);
    expect(copied).toContain("Then select Trusted, and Finish.");
  }, 15_000);

  it("gives the steps for a Microsoft 365 admin to approve Inbox Fairy, with the approval link", async () => {
    const server = fakeApi();
    const link = "https://login.microsoftonline.com/organizations/v2.0/adminconsent?client_id=abc";
    server.on("GET", "/auth/me", { json: me("analyst") });
    server.on("GET", "/inbox/accounts", { json: [] });
    server.on("GET", "/inbox/oauth/providers", { json: ["microsoft"] });
    server.on("GET", "/inbox/oauth/microsoft/client", { json: { client_id: "abc", admin_consent_url: link } });
    renderWithAuth(<MailboxesPage />);
    const user = userEvent.setup();

    await user.click((await screen.findAllByRole("button", { name: "Connect mailbox" }))[0]);
    await user.click(await screen.findByRole("radio", { name: /^Microsoft/ }));
    expect(screen.getByRole("button", { name: /Continue to Microsoft/ })).toBeInTheDocument();
    await user.click(screen.getByText(/Using Microsoft 365 at work\?/));
    expect(await screen.findByRole("link", { name: "Microsoft's approval page" })).toHaveAttribute("href", link);
    expect(screen.getByText(/Manage email apps settings, and turn on IMAP/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Copy these steps" }));
    const copied = await navigator.clipboard.readText();
    expect(copied).toContain(`then select Accept: ${link}\n2. Check that IMAP is on`);
    expect(copied).toMatch(/^To let our Microsoft 365 mailboxes connect to Inbox Fairy:\n1\. Open this link/);
  }, 15_000);

  it("copies mail from a chosen day, counted from midnight where the user is", async () => {
    const server = fakeApi();
    let list: Mailbox[] = [];
    server.on("GET", "/auth/me", { json: me("analyst") });
    server.on("GET", "/inbox/accounts", () => ({ json: list }));
    server.on("GET", "/inbox/oauth/providers", { json: [] });
    server.on("POST", "/inbox/accounts", () => {
      list = [mailbox({ sync_from: "2026-12-01T12:00:00Z" })];
      return { status: 201, json: list[0] };
    });
    renderWithAuth(<MailboxesPage />);
    const user = userEvent.setup();

    await user.click((await screen.findAllByRole("button", { name: "Connect mailbox" }))[0]);
    await user.type(await screen.findByLabelText("Email address"), "sales@acme.example");
    await user.type(screen.getByLabelText("Password"), "app-pass");
    await user.click(screen.getByRole("combobox", { name: "Mail to copy" }));
    await user.click(await screen.findByRole("option", { name: "Mail from a date you choose" }));
    const day = screen.getByLabelText("Start date");
    const today = String(day.getAttribute("max")); // the input takes days up to today
    fireEvent.change(day, { target: { value: today } });
    await user.click(screen.getByRole("button", { name: "Connect" }));

    expect(await screen.findByText("Copies mail from 1 Dec 2026")).toBeInTheDocument();
    expect(server.calls.find((c) => c.method === "POST")?.body).toMatchObject({
      sync_from: new Date(`${today}T00:00`).toISOString(),
    });
  }, 15_000);

  it.each([
    ["wrong_account", "You signed in to a different account. Reconnect with the mailbox's own account."],
    [
      "blocked",
      "Your Google Workspace admin hasn't allowed Inbox Fairy yet. Connect mailbox → Google has the steps to send them.",
    ],
    ["constructor", "Could not connect the mailbox. Try again in a minute."], // only our own texts
  ])("says how a Google sign-in ended (%s), then drops it from the address", async (outcome, text) => {
    resetNavigation("/inbox/accounts", `oauth=${outcome}`);
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("analyst") });
    server.on("GET", "/inbox/accounts", { json: [] });
    renderWithAuth(<MailboxesPage />);

    expect(await screen.findByText(text)).toBeInTheDocument();
    expect(navigation.replace).toHaveBeenCalledWith("/inbox/accounts");
  });

  it("reconnects a Google mailbox by signing in again, not with a password", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("analyst") });
    server.on("GET", "/inbox/accounts", {
      json: [mailbox({ provider: "google", status: "auth_failed", smtp_host: null, smtp_port: null })],
    });
    server.on("POST", "/inbox/oauth/google/start", {
      status: 503,
      json: { detail: "Google sign-in is not set up on this server." },
    });
    const popup = signInWindow();
    renderWithAuth(<MailboxesPage />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Reconnect sales@acme.example" }));
    expect(await screen.findByText("Google sign-in is not set up on this server.")).toBeInTheDocument();
    expect(popup.close).toHaveBeenCalled(); // the window opened for the click
    expect(server.calls.find((c) => c.method === "POST")?.body).toEqual({ account_id: "m1", sync_from: null });
    expect(leaveTo).not.toHaveBeenCalled();
    expect(screen.queryByRole("dialog")).not.toBeInTheDocument();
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
