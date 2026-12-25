import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { afterEach, beforeEach, describe, expect, it } from "vitest";

import BillingPage from "@/app/(app)/settings/billing/page";
import { formatMoney } from "@/lib/format";
import type { RazorpayOptions } from "@/lib/razorpay";
import type { Plan, Quote, SubscriptionInfo } from "@/lib/types";

import { fakeApi, me, renderWithAuth, resetNavigation } from "./utils";

const plan = (over: Partial<Plan>): Plan => ({
  id: "plan-basic",
  slug: "basic",
  name: "Basic",
  description: null,
  prices: { INR: 10000 },
  interval: "monthly",
  status: "active",
  max_domains: 2,
  max_members: null,
  max_mailboxes: null,
  max_ai_summaries_per_month: null,
  max_messages_per_month: null,
  history_retention_days: 90,
  sort_order: 0,
  subscriber_count: 0,
  ...over,
});
const basic = plan({});
const pro = plan({ id: "plan-pro", slug: "pro", name: "Pro", prices: { INR: 99900 }, max_domains: 10 });
const free = plan({ id: "plan-free", slug: "free", name: "Free", prices: { INR: 0 }, max_domains: 1 });

const onBasic: SubscriptionInfo = {
  plan: basic,
  status: "active",
  current_period_end: "2099-01-15T00:00:00Z",
  trial_ends_at: null,
  currency: "INR",
  usage: {
    domains_used: 1,
    domains_limit: 2,
    members_used: 1,
    members_limit: null,
    mailboxes_used: 0,
    mailboxes_limit: null,
    ai_used: 12,
    ai_limit: 100,
    max_messages_per_month: null,
    history_retention_days: 90,
  },
};

function server(subscription: SubscriptionInfo = onBasic) {
  const s = fakeApi();
  s.on("GET", "/auth/me", { json: me("owner") });
  s.on("GET", "/billing/subscription", { json: subscription });
  s.on("GET", "/billing/plans", { json: [free, basic, pro] });
  return s;
}

function card(name: string) {
  return within(screen.getByRole("listitem", { name }));
}

beforeEach(() => resetNavigation("/settings/billing"));
afterEach(() => {
  delete window.Razorpay;
});

describe("customer billing page", () => {
  it("shows the current plan, its usage and the plans on offer", async () => {
    server();
    renderWithAuth(<BillingPage />);

    expect(await screen.findByText(/Paid until/)).toBeInTheDocument();
    expect(screen.getByText("1 / 2")).toBeInTheDocument(); // domains used / limit
    expect(screen.getByText("12 / 100")).toBeInTheDocument(); // AI uses this month
    await screen.findByRole("listitem", { name: "Pro" });
    expect(card("Basic").getByText("Current plan")).toBeInTheDocument();
    expect(card("Basic").getByRole("button", { name: "Renew" })).toBeInTheDocument();
    expect(card("Pro").getByText("10 domains")).toBeInTheDocument();
    expect(card("Pro").getByText("Unlimited members")).toBeInTheDocument();
    expect(card("Free").getAllByText("Free")).toHaveLength(2); // name, and "Free" instead of ₹0
  });

  it("says the trial limits only AI uses", async () => {
    server({
      ...onBasic,
      plan: null,
      status: null,
      current_period_end: null,
      trial_ends_at: "2099-01-15T00:00:00Z",
      currency: null,
      usage: { ...onBasic.usage, domains_limit: null, ai_used: 0, ai_limit: 1000 },
    });
    renderWithAuth(<BillingPage />);

    expect(await screen.findByText(/^Everything but AI uses is unlimited until/)).toHaveTextContent(
      "After that the free tier allows 1 domain, 1 member, 1 mailbox and 100 AI uses a month.",
    );
    expect(screen.getByText("0 / 1,000")).toBeInTheDocument();
  });

  it("pays for an upgrade through Razorpay and confirms the signed result", async () => {
    const s = server();
    const quote: Quote = {
      plan_id: "plan-pro",
      plan_name: "Pro",
      currency: "INR",
      price_minor: 99900,
      credit_minor: 5000,
      due_minor: 94900,
      discount_code: null,
    };
    s.on("GET", "/billing/quote", { json: quote });
    s.on("POST", "/billing/checkout", {
      json: {
        status: "payment_required",
        quote,
        order: { key_id: "rzp_test_key", order_id: "order_1", amount_minor: 94900, currency: "INR" },
      },
    });
    s.on("POST", "/billing/checkout/confirm", { json: { ...onBasic, plan: pro } });

    let options: RazorpayOptions | undefined;
    let opened = false;
    window.Razorpay = class {
      constructor(o: RazorpayOptions) {
        options = o;
      }
      open() {
        opened = true;
      }
      on() {}
    };

    renderWithAuth(<BillingPage />);
    const user = userEvent.setup();
    await screen.findByRole("listitem", { name: "Pro" });
    await user.click(card("Pro").getByRole("button", { name: "Choose" }));

    // The quote shows the credit before anything is charged.
    expect(await screen.findByText("Credit for unused time")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: `Pay ${formatMoney(94900, "INR")}` }));

    await waitFor(() => expect(opened).toBe(true));
    expect(options).toMatchObject({ key: "rzp_test_key", order_id: "order_1", amount: 94900 });
    expect(s.calls.find((c) => c.path === "/billing/checkout")?.body).toEqual({
      plan_id: "plan-pro",
      currency: "INR",
      discount_code: null,
    });

    // Razorpay calls our handler on success; we forward the signed fields to the API.
    options!.handler({
      razorpay_order_id: "order_1",
      razorpay_payment_id: "pay_1",
      razorpay_signature: "sig",
    });
    await waitFor(() =>
      expect(s.calls.find((c) => c.path === "/billing/checkout/confirm")?.body).toEqual({
        razorpay_order_id: "order_1",
        razorpay_payment_id: "pay_1",
        razorpay_signature: "sig",
      }),
    );
    expect(await screen.findByText("Payment received. You are now on Pro.")).toBeInTheDocument();
  }, 15_000);

  it("switches without payment when nothing is due, and warns about losing credit", async () => {
    const s = server();
    s.on("GET", "/billing/quote", {
      json: {
        plan_id: "plan-free",
        plan_name: "Free",
        currency: "INR",
        price_minor: 0,
        credit_minor: 5000,
        due_minor: 0,
        discount_code: null,
      },
    });
    s.on("POST", "/billing/checkout", { json: { status: "switched", quote: {}, order: null } });
    renderWithAuth(<BillingPage />);

    const user = userEvent.setup();
    await screen.findByRole("listitem", { name: "Free" });
    await user.click(card("Free").getByRole("button", { name: "Choose" }));
    expect(await screen.findByText(/unused time on your current plan is given up/)).toBeInTheDocument();
    expect(screen.getByText("This plan is free. It starts as soon as you switch.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Switch plan" }));

    expect(await screen.findByText("You are now on Free.")).toBeInTheDocument();
    expect(window.Razorpay).toBeUndefined(); // Checkout never loaded
  }, 15_000);

  it("sends the discount code with the quote and checkout", async () => {
    const s = server();
    s.on("GET", "/billing/quote", (_body, url) => ({
      json: {
        plan_id: "plan-pro",
        plan_name: "Pro",
        currency: "INR",
        price_minor: 49950,
        credit_minor: 0,
        due_minor: 49950,
        discount_code: url.searchParams.get("discount_code"),
      },
    }));
    renderWithAuth(<BillingPage />);

    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("Discount code"), "half");
    await user.click(card("Pro").getByRole("button", { name: "Choose" }));
    expect(await screen.findByText(/code HALF/)).toBeInTheDocument(); // uppercased as typed
    expect(s.calls.find((c) => c.path === "/billing/quote")?.query.get("discount_code")).toBe("HALF");
  }, 15_000);

  it("tells non-owners only the owner can change the plan", async () => {
    const s = fakeApi();
    s.on("GET", "/auth/me", { json: me("admin") });
    s.on("GET", "/billing/subscription", { json: onBasic });
    s.on("GET", "/billing/plans", { json: [basic, pro] });
    renderWithAuth(<BillingPage />);

    expect(await screen.findByText("Only the organization's owner can change the plan.")).toBeInTheDocument();
    await screen.findByRole("listitem", { name: "Pro" });
    expect(screen.queryByRole("button", { name: "Choose" })).not.toBeInTheDocument();
    expect(screen.queryByLabelText("Discount code")).not.toBeInTheDocument();
  });

  it("marks a lapsed paid period as expired", async () => {
    server({ ...onBasic, current_period_end: "2020-01-01T00:00:00Z" });
    renderWithAuth(<BillingPage />);
    expect(await screen.findByText("expired")).toBeInTheDocument();
    expect(screen.getByText(/Choose a plan below to renew/)).toBeInTheDocument();
  });

  it("says a canceled plan leaves the free tier", async () => {
    server({
      ...onBasic,
      status: "canceled",
      usage: { ...onBasic.usage, domains_limit: 1, members_limit: 1, mailboxes_limit: 1 },
    });
    renderWithAuth(<BillingPage />);
    expect(await screen.findByText("canceled")).toBeInTheDocument();
    expect(screen.getByText(/^The free tier allows 1 domain/)).toBeInTheDocument();
  });

  it("switches to dollars, shows only plans sold in them and pays in USD", async () => {
    const s = fakeApi();
    s.on("GET", "/auth/me", { json: me("owner") });
    s.on("GET", "/billing/subscription", { json: onBasic }); // a rupee period still running
    s.on("GET", "/billing/plans", {
      json: [
        { ...basic, prices: { INR: 10000, USD: 200 } },
        { ...pro, prices: { INR: 99900, USD: 1200 } },
        plan({ id: "plan-local", slug: "local", name: "Local", prices: { INR: 5000 } }),
      ],
    });
    s.on("GET", "/billing/quote", (_body, url) => ({
      json: {
        plan_id: "plan-pro",
        plan_name: "Pro",
        currency: url.searchParams.get("currency"),
        price_minor: 1200,
        credit_minor: 0,
        due_minor: 1200,
        discount_code: null,
      },
    }));
    s.on("POST", "/billing/checkout", {
      json: {
        status: "payment_required",
        quote: {},
        order: { key_id: "rzp_test_key", order_id: "order_2", amount_minor: 1200, currency: "USD" },
      },
    });
    let options: RazorpayOptions | undefined;
    window.Razorpay = class {
      constructor(o: RazorpayOptions) {
        options = o;
      }
      open() {}
      on() {}
    };
    renderWithAuth(<BillingPage />);

    const user = userEvent.setup();
    // Rupees first, because that is what the customer paid in.
    const rupees = await screen.findByRole("button", { name: "₹ INR" });
    expect(rupees).toHaveAttribute("aria-pressed", "true");
    await screen.findByRole("listitem", { name: "Local" });
    await user.click(screen.getByRole("button", { name: "$ USD" }));

    expect(card("Pro").getByText(formatMoney(1200, "USD"))).toBeInTheDocument();
    expect(screen.queryByRole("listitem", { name: "Local" })).not.toBeInTheDocument(); // rupees only
    await user.click(card("Pro").getByRole("button", { name: "Choose" }));

    // Time paid for in rupees can't be credited to dollars, and the dialog says so.
    expect(await screen.findByText(/paid in INR, so its unused time/)).toBeInTheDocument();
    expect(s.calls.find((c) => c.path === "/billing/quote")?.query.get("currency")).toBe("USD");
    await user.click(screen.getByRole("button", { name: `Pay ${formatMoney(1200, "USD")}` }));

    await waitFor(() => expect(options?.currency).toBe("USD"));
    expect(s.calls.find((c) => c.path === "/billing/checkout")?.body).toEqual({
      plan_id: "plan-pro",
      currency: "USD",
      discount_code: null,
    });
  }, 15_000);
});
