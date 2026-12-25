"use client";

import { Check } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { RequireOrg } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { Field, FormMessage } from "@/components/form";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Card,
  CardAction,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
} from "@/components/ui/card";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import {
  CURRENCIES,
  CURRENCY_SYMBOL,
  formatCount,
  formatDate,
  formatLimit,
  formatMoney,
  limitLine,
} from "@/lib/format";
import { can } from "@/lib/permissions";
import { loadRazorpay } from "@/lib/razorpay";
import type { CheckoutResult, Currency, Plan, Quote, SubscriptionInfo } from "@/lib/types";

const PER = { monthly: "month", yearly: "year" } as const;

function isExpired(info: SubscriptionInfo | undefined): boolean {
  const end = info?.current_period_end;
  return !!end && new Date(end).getTime() <= Date.now();
}

function CurrentPlan({ info }: { info: SubscriptionInfo }) {
  const expired = isExpired(info);
  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex items-center gap-2">
          {info.plan ? info.plan.name : info.trial_ends_at ? "Free trial" : "Free"}
          {info.status === "canceled" && <Badge variant="destructive">canceled</Badge>}
          {expired && info.status !== "canceled" && <Badge variant="destructive">expired</Badge>}
        </CardTitle>
        <CardDescription>
          {!info.plan || info.status === "canceled" // a canceled plan leaves the free tier
            ? info.usage.domains_limit === null && info.usage.ai_limit === null
              ? "Nothing is limited."
              : info.trial_ends_at
                ? `Everything but AI uses is unlimited until ${formatDate(info.trial_ends_at)}. After that the free tier allows 1 domain, 1 member, 1 mailbox and 100 AI uses a month.`
                : "The free tier allows 1 domain, 1 member, 1 mailbox and 100 AI uses a month. Choose a plan below for more."
            : info.current_period_end
              ? expired
                ? `Your paid period ended on ${formatDate(info.current_period_end)}. Choose a plan below to renew.`
                : `Paid until ${formatDate(info.current_period_end)}. Renew any time; unused days carry over.`
              : "This plan has no end date."}
        </CardDescription>
      </CardHeader>
      <CardContent>
        <dl className="grid gap-4 text-sm sm:grid-cols-3 lg:grid-cols-5">
          <div>
            <dt className="text-muted-foreground">Domains</dt>
            <dd>
              {info.usage.domains_used} / {formatLimit(info.usage.domains_limit)}
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Members</dt>
            <dd>
              {info.usage.members_used} / {formatLimit(info.usage.members_limit)}
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Mailboxes</dt>
            <dd>
              {info.usage.mailboxes_used} / {formatLimit(info.usage.mailboxes_limit)}
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground">AI uses this month</dt>
            <dd>
              {formatCount(info.usage.ai_used)} / {formatLimit(info.usage.ai_limit)}
            </dd>
          </div>
          <div>
            <dt className="text-muted-foreground">Report history</dt>
            <dd>{formatLimit(info.usage.history_retention_days, "days", "day")}</dd>
          </div>
        </dl>
      </CardContent>
    </Card>
  );
}

/** Shows the quote for one plan, then switches or hands over to Razorpay Checkout. */
function ChangePlanDialog({
  plan,
  currency,
  paidIn,
  discountCode,
  onClose,
  onChanged,
}: {
  plan: Plan;
  currency: Currency;
  /** Currency of the paid period still running, if any: only it can be credited. */
  paidIn: Currency | null;
  discountCode: string;
  onClose: () => void;
  onChanged: () => void;
}) {
  const { me } = useAuth();
  const quote = useApi<Quote>("/billing/quote", {
    plan_id: plan.id,
    currency,
    discount_code: discountCode || undefined,
  });
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const q = quote.data;

  async function confirm(response: {
    razorpay_order_id: string;
    razorpay_payment_id: string;
    razorpay_signature: string;
  }) {
    try {
      await api("/billing/checkout/confirm", { method: "POST", body: response });
      toast.success(`Payment received. You are now on ${plan.name}.`);
    } catch (err) {
      // The webhook still activates the plan if the payment went through.
      toast.error(
        err instanceof ApiError
          ? `${err.message} If you were charged, your plan updates within a few minutes.`
          : "Could not confirm the payment.",
      );
    } finally {
      onChanged();
    }
  }

  async function proceed() {
    setBusy(true);
    setError(null);
    try {
      const result = await api<CheckoutResult>("/billing/checkout", {
        method: "POST",
        body: { plan_id: plan.id, currency, discount_code: discountCode || null },
      });
      if (result.status === "switched" || !result.order) {
        toast.success(`You are now on ${plan.name}.`);
        onChanged();
        onClose();
        return;
      }
      const Razorpay = await loadRazorpay();
      const order = result.order;
      // Close our dialog first: its focus trap would block clicks inside Razorpay's iframe.
      onClose();
      const checkout = new Razorpay({
        key: order.key_id,
        order_id: order.order_id,
        amount: order.amount_minor,
        currency: order.currency,
        name: "Inbox Fairy",
        description: `${plan.name} (${PER[plan.interval]})`,
        prefill: { email: me?.user.email, name: me?.user.full_name ?? undefined },
        handler: (response) => void confirm(response),
        modal: { ondismiss: () => toast.info("Payment canceled. Your plan has not changed.") },
      });
      checkout.on("payment.failed", (response) =>
        toast.error(response.error.description ?? "The payment failed. You can try again."),
      );
      checkout.open();
    } catch (err) {
      setError(err instanceof ApiError || err instanceof Error ? err.message : "Something went wrong.");
      setBusy(false);
    }
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Switch to {plan.name}</DialogTitle>
          <DialogDescription>
            {q?.price_minor === 0
              ? "This plan is free. It starts as soon as you switch."
              : "The new plan starts as soon as it is paid for. Unused time on your current plan is credited."}
          </DialogDescription>
        </DialogHeader>
        <FormMessage error={error ?? quote.error?.message ?? null} />
        {!q ? (
          !quote.error && <LoadingState rows={2} label="Working out the price" />
        ) : (
          <dl className="space-y-2 text-sm">
            <div className="flex justify-between">
              <dt>
                {plan.name}, one {PER[plan.interval]}
                {q.discount_code && ` (code ${q.discount_code})`}
              </dt>
              <dd>{formatMoney(q.price_minor, q.currency)}</dd>
            </div>
            {q.credit_minor > 0 && (
              <div className="flex justify-between text-muted-foreground">
                <dt>Credit for unused time</dt>
                <dd>−{formatMoney(q.credit_minor, q.currency)}</dd>
              </div>
            )}
            <div className="flex justify-between border-t pt-2 font-medium">
              <dt>Due now</dt>
              <dd>{formatMoney(q.due_minor, q.currency)}</dd>
            </div>
            {q.due_minor === 0 && q.price_minor > 0 && (
              <p className="text-muted-foreground">
                Your credit covers it. Any credit beyond one {PER[plan.interval]} makes your first
                period longer.
              </p>
            )}
            {q.price_minor === 0 && q.credit_minor > 0 && (
              <p className="text-destructive">
                This plan is free: the unused time on your current plan is given up.
              </p>
            )}
            {paidIn && paidIn !== currency && (
              <p className="text-destructive">
                Your current period was paid in {paidIn}, so its unused time can&apos;t be
                credited to a payment in {currency}. Pay in {paidIn} to keep it.
              </p>
            )}
          </dl>
        )}
        <DialogFooter>
          <DialogClose asChild>
            <Button type="button" variant="outline">
              Cancel
            </Button>
          </DialogClose>
          <Button onClick={() => void proceed()} disabled={!q || busy}>
            {busy
              ? "Working…"
              : q && q.due_minor > 0
                ? `Pay ${formatMoney(q.due_minor, q.currency)}`
                : "Switch plan"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}

function BillingPage() {
  const { currentOrg } = useAuth();
  const subscription = useApi<SubscriptionInfo>("/billing/subscription");
  const plans = useApi<Plan[]>("/billing/plans");
  const [chosen, setChosen] = useState<Plan | null>(null);
  const [code, setCode] = useState("");
  const [picked, setPicked] = useState<Currency | null>(null);
  const manage = can.manageBilling(currentOrg?.role);
  const info = subscription.data;
  const currentId = info?.status !== "canceled" ? info?.plan?.id : undefined;
  const paidIn = info?.status !== "canceled" && !isExpired(info) ? (info?.currency ?? null) : null;
  // Currencies any plan is sold in. Until the customer picks, show the one they paid in.
  const offered = CURRENCIES.filter((c) => plans.data?.some((p) => p.prices[c] !== undefined));
  const currency =
    picked ?? (info?.currency && offered.includes(info.currency) ? info.currency : offered[0] ?? "INR");
  const visible = (plans.data ?? []).flatMap((p) => {
    const price = p.prices[currency];
    return price === undefined ? [] : [{ p, price }];
  });

  return (
    <>
      <PageHeader title="Billing" description="Your plan, what it includes, and changing it." />

      {subscription.error ? (
        <ErrorState error={subscription.error} onRetry={subscription.reload} />
      ) : !info ? (
        <LoadingState rows={2} />
      ) : (
        <CurrentPlan info={info} />
      )}

      <Card>
        <CardHeader>
          <CardTitle>Plans</CardTitle>
          <CardDescription>
            {manage
              ? "Prices are per period, paid in advance through Razorpay in the currency you choose. Switching credits the unused time on your current plan."
              : "Only the organization's owner can change the plan."}
          </CardDescription>
          {offered.length > 1 && (
            <CardAction>
              <div role="group" aria-label="Currency" className="flex gap-1">
                {offered.map((c) => (
                  <Button
                    key={c}
                    size="sm"
                    variant={c === currency ? "default" : "outline"}
                    aria-pressed={c === currency}
                    onClick={() => setPicked(c)}
                  >
                    {CURRENCY_SYMBOL[c]} {c}
                  </Button>
                ))}
              </div>
            </CardAction>
          )}
        </CardHeader>
        <CardContent className="space-y-4">
          {manage && (
            <div className="max-w-xs">
              <Field
                label="Discount code"
                name="discount_code"
                autoComplete="off"
                value={code}
                onChange={(e) => setCode(e.target.value.toUpperCase())}
                hint="Optional. Applied when you choose a plan."
              />
            </div>
          )}
          {plans.error ? (
            <ErrorState error={plans.error} onRetry={plans.reload} />
          ) : !plans.data ? (
            <LoadingState rows={3} />
          ) : visible.length === 0 ? (
            <EmptyState title="No plans on offer yet" />
          ) : (
            <ul className="grid gap-4 sm:grid-cols-2 lg:grid-cols-3">
              {visible.map(({ p, price }) => {
                const current = p.id === currentId;
                return (
                  <li
                    key={p.id}
                    aria-label={p.name}
                    className={`flex flex-col gap-3 rounded-xl border bg-card p-4 shadow-xs ${current ? "border-primary" : ""}`}
                  >
                    <div className="flex items-center justify-between">
                      <h3 className="font-semibold">{p.name}</h3>
                      {current && <Badge>Current plan</Badge>}
                    </div>
                    <p>
                      <span className="text-2xl font-semibold">
                        {price === 0 ? "Free" : formatMoney(price, currency)}
                      </span>
                      {price > 0 && (
                        <span className="text-sm text-muted-foreground"> / {PER[p.interval]}</span>
                      )}
                    </p>
                    {p.description && <p className="text-sm text-muted-foreground">{p.description}</p>}
                    <ul className="flex-1 space-y-1 text-sm">
                      {[
                        limitLine(p.max_domains, "domains", "domain"),
                        limitLine(p.max_members, "members", "member"),
                        limitLine(p.max_mailboxes, "mailboxes", "mailbox"),
                        limitLine(p.max_ai_summaries_per_month, "AI uses a month", "AI use a month"),
                        p.history_retention_days === null
                          ? "Unlimited report history"
                          : `${formatLimit(p.history_retention_days, "days", "day")} of report history`,
                      ].map((line) => (
                        <li key={line} className="flex items-center gap-2">
                          <Check className="size-4 text-muted-foreground" aria-hidden />
                          {line}
                        </li>
                      ))}
                    </ul>
                    {manage && (
                      <Button
                        variant={current ? "outline" : "default"}
                        disabled={current && !info?.current_period_end}
                        onClick={() => setChosen(p)}
                      >
                        {current ? (info?.current_period_end ? "Renew" : "Current plan") : "Choose"}
                      </Button>
                    )}
                  </li>
                );
              })}
            </ul>
          )}
        </CardContent>
      </Card>

      {chosen && (
        <ChangePlanDialog
          plan={chosen}
          currency={currency}
          paidIn={paidIn}
          discountCode={code}
          onClose={() => setChosen(null)}
          onChanged={subscription.reload}
        />
      )}
    </>
  );
}

export default function Page() {
  return (
    <RequireOrg>
      <BillingPage />
    </RequireOrg>
  );
}
