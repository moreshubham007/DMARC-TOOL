import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import PlatformSupportPage from "@/app/(platform)/platform/support/page";
import { SupportChat } from "@/components/support-chat";
import type { PlatformSupportTicket, SupportTicketDetail } from "@/lib/types";

import { fakeApi, me, renderWithAuth, resetNavigation } from "./utils";

const billing: SupportTicketDetail = {
  id: "t-1",
  reference: "CASE-1043",
  kind: "case",
  topic: "billing_problem",
  status: "waiting",
  created_at: "2026-12-05T10:00:00Z",
  updated_at: "2026-12-05T10:00:00Z",
  reply_due_at: "2026-12-05T14:00:00Z",
  overdue: false,
  messages: [{ author: "customer", body: "I was charged twice.", created_at: "2026-12-05T10:00:00Z" }],
};

describe("support chat widget", () => {
  beforeEach(() => resetNavigation("/dashboard"));

  it("opens a case from the chosen topic and shows when we will reply", async () => {
    const server = fakeApi();
    let opened = false;
    server.on("GET", "/auth/me", { json: me() });
    server.on("GET", "/support/tickets", () => ({ json: opened ? [billing] : [] }));
    server.on("POST", "/support/tickets", () => {
      opened = true;
      return { status: 201, json: billing };
    });
    server.on("GET", "/support/tickets/t-1", { json: billing });
    renderWithAuth(<SupportChat />);

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Support chat" }));
    const chat = screen.getByRole("dialog", { name: "Support chat" });
    expect(within(chat).getByText(/We reply within 4/)).toBeInTheDocument();
    await user.click(within(chat).getByRole("button", { name: "New conversation" }));
    await user.click(within(chat).getByRole("combobox", { name: "What is it about?" }));
    await user.click(await screen.findByRole("option", { name: "Billing problem" }));
    await user.type(within(chat).getByLabelText("Your message"), "I was charged twice.");
    await user.click(within(chat).getByRole("button", { name: "Send" }));

    await waitFor(() =>
      expect(server.calls.find((c) => c.method === "POST")?.body).toEqual({
        topic: "billing_problem",
        message: "I was charged twice.",
      }),
    );
    expect(await within(chat).findByText("CASE-1043 · Billing problem")).toBeInTheDocument();
    expect(within(chat).getByText("I was charged twice.")).toBeInTheDocument();
    expect(within(chat).getByText(/We reply within 4 hours, by/)).toBeInTheDocument();
  }, 15_000);

  it("flags new replies on the bubble and shows them in the conversation", async () => {
    const answered: SupportTicketDetail = {
      ...billing,
      status: "answered",
      reply_due_at: null,
      messages: [
        ...billing.messages,
        { author: "support", body: "Refunded the second charge.", created_at: "2026-12-05T11:00:00Z" },
      ],
    };
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me() });
    server.on("GET", "/support/tickets", { json: [answered] });
    server.on("GET", "/support/tickets/t-1", { json: answered });
    server.on("POST", "/support/tickets/t-1/messages", { json: answered });
    renderWithAuth(<SupportChat />);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Support chat, 1 new replies" }));
    const chat = screen.getByRole("dialog", { name: "Support chat" });
    expect(within(chat).getByText("Support replied")).toBeInTheDocument();
    await user.click(within(chat).getByRole("button", { name: /CASE-1043/ }));
    expect(await within(chat).findByText("Refunded the second charge.")).toBeInTheDocument();

    await user.type(within(chat).getByLabelText("Your message"), "Thanks!{Enter}");
    await waitFor(() =>
      expect(server.calls.find((c) => c.method === "POST")?.body).toEqual({ message: "Thanks!" }),
    );
  });
});

describe("platform support page", () => {
  beforeEach(() => resetNavigation("/platform/support"));

  const admin = { ...me(), user: { ...me().user, is_platform_admin: true } };
  const row: PlatformSupportTicket = {
    ...billing,
    overdue: true,
    requester_email: "owner@acme.example",
    organization_name: "Acme",
  };

  it("lists conversations with overdue ones flagged, and closes one", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin });
    server.on("GET", "/platform/support/tickets", { json: [row] });
    server.on("GET", "/platform/support/tickets/t-1", { json: { ...row, messages: billing.messages } });
    server.on("POST", "/platform/support/tickets/t-1/close", { json: { ...row, status: "closed" } });
    renderWithAuth(<PlatformSupportPage />);

    expect(await screen.findByText("CASE-1043")).toBeInTheDocument();
    expect(screen.getByText("Case")).toBeInTheDocument();
    expect(screen.getAllByText(/Overdue/).length).toBeGreaterThan(0);
    expect(screen.getByRole("status")).toHaveTextContent("1 overdue");

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Open CASE-1043" }));
    expect(await screen.findByText("I was charged twice.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Close conversation" }));
    await waitFor(() =>
      expect(server.calls.some((c) => c.path === "/platform/support/tickets/t-1/close")).toBe(true),
    );
  });
});
