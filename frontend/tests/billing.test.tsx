import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import PlatformBillingPage from "@/app/(platform)/platform/billing/page";
import PlatformOrganizationDetailPage from "@/app/(platform)/platform/organizations/[id]/page";
import { formatLimit, formatMoney, limitLine } from "@/lib/format";
import type { Discount, Plan, PlatformOrganizationDetail, SubscriptionInfo } from "@/lib/types";

import { fakeApi, me, renderWithAuth, resetNavigation } from "./utils";

function admin() {
  return { ...me(), user: { ...me().user, is_platform_admin: true } };
}

const pro: Plan = {
  id: "plan-pro",
  slug: "pro",
  name: "Pro",
  description: null,
  prices: { INR: 99900 },
  interval: "monthly",
  status: "active",
  max_domains: 10,
  max_members: null,
  max_mailboxes: 5,
  max_ai_summaries_per_month: 1000,
  max_messages_per_month: null,
  history_retention_days: 365,
  sort_order: 0,
  subscriber_count: 2,
};

const launch: Discount = {
  id: "disc-1",
  code: "LAUNCH50",
  description: null,
  type: "percentage",
  percent_off_bp: 5000,
  amount_off_minor: null,
  currency: null,
  plan_id: "plan-pro",
  max_redemptions: 100,
  times_redeemed: 7,
  expires_at: null,
  is_active: true,
};

describe("money and limit formatting", () => {
  it("renders integer paise as currency without floating-point drift", () => {
    // 12345 paise is exactly ₹123.45; a float path would give 123.44999999999999.
    expect(formatMoney(12345)).toContain("123.45");
    expect(formatMoney(99900)).toContain("999");
    expect(formatMoney(99900)).not.toContain(".");
  });

  it("calls a null limit unlimited, never blank or zero", () => {
    expect(formatLimit(null, "domains")).toBe("Unlimited");
    expect(formatLimit(10, "domains")).toBe("10 domains");
    expect(formatLimit(1, "domains", "domain")).toBe("1 domain");
    expect(limitLine(null, "domains")).toBe("Unlimited domains");
    expect(limitLine(1, "mailboxes", "mailbox")).toBe("1 mailbox");
  });
});

describe("platform billing page", () => {
  beforeEach(() => resetNavigation("/platform/billing"));

  it("lists plans with their limits, and discounts with their value", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/billing/plans", { json: [pro] });
    server.on("GET", "/platform/billing/discounts", { json: [launch] });
    renderWithAuth(<PlatformBillingPage />);

    expect(await screen.findByText("10 domains")).toBeInTheDocument();
    expect(screen.getByText("365 days history")).toBeInTheDocument();
    expect(screen.getByText("5 mailboxes")).toBeInTheDocument();
    // Null limits read as "Unlimited" with their unit, not as a blank or a zero.
    expect(screen.getByText("Unlimited members")).toBeInTheDocument();
    expect(screen.getByText("Unlimited msg/month")).toBeInTheDocument();
    expect(screen.getByText("LAUNCH50")).toBeInTheDocument();
    expect(screen.getByText("50% off")).toBeInTheDocument();
    // The discount's plan name resolves from the plans list, not from the discount row.
    expect(screen.getAllByText("Pro")).toHaveLength(2);
  });

  it("creates a plan, sending rupees as integer paise and empty limits as unlimited", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/billing/plans", { json: [] });
    server.on("GET", "/platform/billing/discounts", { json: [] });
    server.on("POST", "/platform/billing/plans", { status: 201, json: pro });
    renderWithAuth(<PlatformBillingPage />);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "New plan" }));
    await user.type(await screen.findByLabelText("Name"), "Pro");
    await user.type(screen.getByLabelText("Price in ₹ (per period)"), "999.50");
    await user.type(screen.getByLabelText("Max domains"), "10");
    await user.click(screen.getByRole("button", { name: "Create plan" }));

    await waitFor(() => {
      const body = server.calls.find((c) => c.method === "POST")?.body as Record<string, unknown>;
      expect(body).toBeDefined();
      // 999.50 rupees -> paise, no float residue; the empty dollar price is left out.
      expect(body.prices).toEqual({ INR: 99950 });
      expect(body.max_domains).toBe(10);
      expect(body.max_members).toBeNull();
      expect(body.status).toBe("draft");
    });
  });

  it("creates a plan with a price in each currency, sent as integer paise and cents", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/billing/plans", { json: [] });
    server.on("GET", "/platform/billing/discounts", { json: [] });
    server.on("POST", "/platform/billing/plans", { status: 201, json: pro });
    renderWithAuth(<PlatformBillingPage />);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "New plan" }));
    await user.type(await screen.findByLabelText("Name"), "Pro");
    await user.type(screen.getByLabelText("Price in ₹ (per period)"), "999");
    await user.type(screen.getByLabelText("Price in $ (per period)"), "12.99");
    await user.click(screen.getByRole("button", { name: "Create plan" }));

    await waitFor(() => {
      const body = server.calls.find((c) => c.method === "POST")?.body as Record<string, unknown>;
      expect(body).toBeDefined();
      expect(body.prices).toEqual({ INR: 99900, USD: 1299 });
    });
  }, 15_000);

  it("shows each price and fixed discount in its own currency", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/billing/plans", {
      json: [{ ...pro, id: "plan-usd", name: "Pro USD", prices: { USD: 1200 } }],
    });
    server.on("GET", "/platform/billing/discounts", {
      json: [
        {
          ...launch,
          code: "FIVE",
          type: "fixed",
          percent_off_bp: null,
          amount_off_minor: 500,
          currency: "USD",
        },
      ],
    });
    renderWithAuth(<PlatformBillingPage />);

    expect(await screen.findByText(formatMoney(1200, "USD"))).toBeInTheDocument();
    expect(screen.getByText(`${formatMoney(500, "USD")} off`)).toBeInTheDocument();
    expect(formatMoney(500, "USD")).not.toBe(formatMoney(500, "INR")); // not a rupee amount
  });

  it("sends a percentage discount in basis points", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/billing/plans", { json: [pro] });
    server.on("GET", "/platform/billing/discounts", { json: [] });
    server.on("POST", "/platform/billing/discounts", { status: 201, json: launch });
    renderWithAuth(<PlatformBillingPage />);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "New discount" }));
    await user.type(await screen.findByLabelText("Code"), "LAUNCH50");
    await user.type(screen.getByLabelText("Percent off"), "50");
    await user.click(screen.getByRole("button", { name: "Create discount" }));

    await waitFor(() => {
      const body = server.calls.find((c) => c.method === "POST")?.body as Record<string, unknown>;
      expect(body).toBeDefined();
      expect(body.percent_off_bp).toBe(5000); // 50% -> basis points
      expect(body.amount_off_minor).toBeNull();
      expect(body.currency).toBeNull(); // a percentage has no currency
      expect(body.plan_id).toBeNull(); // "Any plan" is the default
    });
  });

  it("archives an active plan", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/billing/plans", { json: [pro] });
    server.on("GET", "/platform/billing/discounts", { json: [] });
    server.on("PATCH", "/platform/billing/plans/plan-pro", { json: { ...pro, status: "archived" } });
    renderWithAuth(<PlatformBillingPage />);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Archive" }));

    await waitFor(() =>
      expect(server.calls.find((c) => c.method === "PATCH")?.body).toEqual({ status: "archived" }),
    );
    // An active plan offers Archive, not Activate.
    expect(screen.queryByRole("button", { name: "Activate" })).not.toBeInTheDocument();
  });

  it("shows the backend's refusal when deleting a plan that has subscribers", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/billing/plans", { json: [pro] });
    server.on("GET", "/platform/billing/discounts", { json: [] });
    server.on("DELETE", "/platform/billing/plans/plan-pro", {
      status: 409,
      json: { detail: "2 organization(s) are on this plan. Archive it instead." },
    });
    renderWithAuth(<PlatformBillingPage />);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Delete" }));
    await user.click(await screen.findByRole("button", { name: "Delete plan" }));

    expect(await screen.findByText(/Archive it instead/)).toBeInTheDocument();
  });

  it("edits a plan starting from its saved values", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/billing/plans", { json: [pro] });
    server.on("GET", "/platform/billing/discounts", { json: [] });
    server.on("PATCH", "/platform/billing/plans/plan-pro", { json: { ...pro, prices: { INR: 149900 } } });
    renderWithAuth(<PlatformBillingPage />);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit Pro" }));
    const price = await screen.findByLabelText("Price in ₹ (per period)");
    expect(price).toHaveValue(999);
    expect(screen.getByLabelText("Price in $ (per period)")).toHaveValue(null); // not sold in USD
    expect(screen.getByLabelText("Name")).toHaveValue("Pro");
    expect(screen.getByLabelText("Max members")).toHaveValue(null); // unlimited
    await user.clear(price);
    await user.type(price, "1499");
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    // Every field the form shows is sent as saved, so nothing else changes by accident.
    await waitFor(() =>
      expect(server.calls.find((c) => c.method === "PATCH")?.body).toEqual({
        name: "Pro",
        description: null,
        prices: { INR: 149900 },
        interval: "monthly",
        status: "active",
        max_domains: 10,
        max_members: null,
        max_mailboxes: 5,
        max_ai_summaries_per_month: 1000,
        max_messages_per_month: null,
        history_retention_days: 365,
      }),
    );
  }, 15_000);

  it("edits a discount code's value, expiry and whether it can be used", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/billing/plans", { json: [pro] });
    server.on("GET", "/platform/billing/discounts", { json: [launch] });
    server.on("PATCH", "/platform/billing/discounts/disc-1", {
      json: { ...launch, percent_off_bp: 2500 },
    });
    renderWithAuth(<PlatformBillingPage />);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit LAUNCH50" }));
    expect(await screen.findByLabelText("Code")).toHaveValue("LAUNCH50");
    const percent = screen.getByLabelText("Percent off");
    expect(percent).toHaveValue(50);
    await user.clear(percent);
    await user.type(percent, "25");
    fireEvent.change(screen.getByLabelText("Valid until"), { target: { value: "2027-01-31" } });
    await user.click(screen.getByRole("checkbox", { name: /Active/ }));
    await user.click(screen.getByRole("button", { name: "Save changes" }));

    await waitFor(() =>
      expect(server.calls.find((c) => c.method === "PATCH")?.body).toEqual({
        code: "LAUNCH50",
        type: "percentage",
        percent_off_bp: 2500,
        amount_off_minor: null,
        currency: null,
        plan_id: "plan-pro",
        max_redemptions: 100,
        expires_at: "2027-01-31T23:59:59Z", // through that whole day, UTC
        is_active: false,
      }),
    );
  }, 15_000);
});

const orgDetail: PlatformOrganizationDetail = {
  id: "org-1",
  slug: "acme",
  name: "Acme",
  status: "active",
  created_at: "2026-11-01T00:00:00Z",
  domain_count: 3,
  members: [{ id: "m1", email: "owner@acme.example", full_name: null, role: "owner" }],
  domain_names: ["acme.example"],
};

const onPro: SubscriptionInfo = {
  plan: pro,
  status: "active",
  current_period_end: null,
  trial_ends_at: null,
  currency: null, // assigned by an operator, not paid
  usage: {
    domains_used: 3,
    domains_limit: 10,
    members_used: 1,
    members_limit: null,
    mailboxes_used: 0,
    mailboxes_limit: null,
    ai_used: 40,
    ai_limit: 500,
    max_messages_per_month: null,
    history_retention_days: 365,
  },
};

describe("organization subscription panel", () => {
  beforeEach(() => resetNavigation("/platform/organizations/org-1", "", { id: "org-1" }));

  /** CardTitle is a styled div, not a heading, so anchor on its text. */
  async function panel() {
    const title = await screen.findByText("Subscription");
    return within(title.closest("[data-slot='card']") as HTMLElement);
  }

  it("shows usage against the plan's limits and assigns a plan", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/organizations/org-1", { json: orgDetail });
    server.on("GET", "/platform/billing/plans", { json: [pro] });
    server.on("GET", "/platform/organizations/org-1/subscription", { json: onPro });
    server.on("PUT", "/platform/organizations/org-1/subscription", { json: onPro });
    renderWithAuth(<PlatformOrganizationDetailPage />);

    const card = await panel();
    await waitFor(() => expect(card.getByText("3 / 10")).toBeInTheDocument());
    expect(card.getByText("1 / Unlimited")).toBeInTheDocument(); // null member limit
    expect(card.getByText("40 / 500")).toBeInTheDocument(); // AI uses this month

    const user = userEvent.setup();
    await user.click(card.getByRole("combobox", { name: "Assign a plan" }));
    await user.click(await screen.findByRole("option", { name: /Pro/ }));
    await user.click(card.getByRole("button", { name: "Assign" }));

    await waitFor(() =>
      expect(server.calls.find((c) => c.method === "PUT")?.body).toEqual({ plan_id: "plan-pro" }),
    );
  }, 15_000); // full org page + a Radix Select: brushes the 5 s default under a loaded full run

  it("cancels a subscription through the confirm dialog", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/organizations/org-1", { json: orgDetail });
    server.on("GET", "/platform/billing/plans", { json: [pro] });
    server.on("GET", "/platform/organizations/org-1/subscription", { json: onPro });
    server.on("DELETE", "/platform/organizations/org-1/subscription", { status: 204 });
    renderWithAuth(<PlatformOrganizationDetailPage />);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Cancel subscription" }));
    expect(await screen.findByText(/drops to the free tier/)).toBeInTheDocument();
    // The dialog's confirm button carries the same label; the last one is the dialog's.
    const buttons = await screen.findAllByRole("button", { name: "Cancel subscription" });
    await user.click(buttons[buttons.length - 1]);

    await waitFor(() =>
      expect(
        server.calls.some(
          (c) =>
            c.method === "DELETE" && c.path === "/platform/organizations/org-1/subscription",
        ),
      ).toBe(true),
    );
  });

  it("says nothing is limited when no plan is assigned", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin() });
    server.on("GET", "/platform/organizations/org-1", { json: orgDetail });
    server.on("GET", "/platform/billing/plans", { json: [pro] });
    server.on("GET", "/platform/organizations/org-1/subscription", {
      json: {
        plan: null,
        status: null,
        current_period_end: null,
        trial_ends_at: null,
        usage: {
          domains_used: 3,
          domains_limit: null,
          members_used: 1,
          members_limit: null,
          mailboxes_used: 0,
          mailboxes_limit: null,
          ai_used: 7,
          ai_limit: null,
          max_messages_per_month: null,
          history_retention_days: null,
        },
      },
    });
    renderWithAuth(<PlatformOrganizationDetailPage />);

    expect(await screen.findByText("No plan assigned, so nothing is limited.")).toBeInTheDocument();
    expect(screen.getByText("7 / Unlimited")).toBeInTheDocument(); // AI uses, shown without a plan too
    expect(screen.queryByRole("button", { name: "Cancel subscription" })).not.toBeInTheDocument();
  });
});
