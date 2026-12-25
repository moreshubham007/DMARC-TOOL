"use client";

import { Plus } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { ConfirmButton } from "@/components/confirm-button";
import { Field, FormMessage } from "@/components/form";
import { FormDialog } from "@/components/form-dialog";
import { RequirePlatformAdmin } from "@/components/require-platform-admin";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  DialogClose,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Label } from "@/components/ui/label";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import {
  CURRENCIES,
  CURRENCY_SYMBOL,
  formatDate,
  formatLimit,
  formatMoney,
  formatPrices,
  limitLine,
} from "@/lib/format";
import type {
  BillingInterval,
  Currency,
  Discount,
  DiscountType,
  Plan,
  PlanStatus,
} from "@/lib/types";

function CurrencySelect({
  id,
  value,
  onChange,
}: {
  id: string;
  value: Currency;
  onChange: (value: Currency) => void;
}) {
  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>Currency</Label>
      <Select value={value} onValueChange={(v) => onChange(v as Currency)}>
        <SelectTrigger id={id} className="w-full">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value="INR">INR (₹)</SelectItem>
          <SelectItem value="USD">USD ($)</SelectItem>
        </SelectContent>
      </Select>
    </div>
  );
}

/** Rupees/dollars in the form, paise/cents over the wire: the API never sees a fraction. */
function toMinor(rupees: FormDataEntryValue | null): number {
  return Math.round(Number(rupees ?? 0) * 100);
}

/** 99950 -> "999.50" to fill a form field; nothing leaves it empty. */
function toMajor(minor: number | null | undefined): string | undefined {
  return typeof minor === "number" ? (minor / 100).toFixed(2) : undefined;
}

/** The price fields filled in. An empty one means the plan is not sold in that currency. */
function pricesFrom(form: FormData): Partial<Record<Currency, number>> {
  const prices: Partial<Record<Currency, number>> = {};
  for (const c of CURRENCIES) {
    const value = String(form.get(`price_${c}`) ?? "").trim();
    if (value !== "") prices[c] = toMinor(value);
  }
  return prices;
}

function optionalInt(value: FormDataEntryValue | null): number | null {
  const text = String(value ?? "").trim();
  return text === "" ? null : Number(text);
}

/** "2027-01-31": the UTC day of a timestamp, as every date on this page is shown. */
function utcDay(iso: string | null | undefined): string | undefined {
  return iso ? new Date(iso).toISOString().slice(0, 10) : undefined;
}

/** Creates a plan, or edits `plan` when given one. */
function PlanForm({ plan, onSaved }: { plan?: Plan; onSaved: () => void }) {
  const [interval, setInterval] = useState<BillingInterval>(plan?.interval ?? "monthly");
  const [status, setStatus] = useState<PlanStatus>(plan?.status ?? "draft");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      await api(plan ? `/platform/billing/plans/${plan.id}` : "/platform/billing/plans", {
        method: plan ? "PATCH" : "POST",
        body: {
          name: form.get("name"),
          description: form.get("description") || null,
          prices: pricesFrom(form),
          interval,
          status,
          max_domains: optionalInt(form.get("max_domains")),
          max_members: optionalInt(form.get("max_members")),
          max_mailboxes: optionalInt(form.get("max_mailboxes")),
          max_ai_summaries_per_month: optionalInt(form.get("max_ai_summaries_per_month")),
          max_messages_per_month: optionalInt(form.get("max_messages_per_month")),
          history_retention_days: optionalInt(form.get("history_retention_days")),
        },
      });
      toast.success(plan ? "Plan updated." : "Plan created.");
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save the plan.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      <DialogHeader>
        <DialogTitle>{plan ? `Edit ${plan.name}` : "New plan"}</DialogTitle>
        <DialogDescription>
          {plan
            ? "New limits apply to everyone on this plan straight away; new prices from each customer's next payment. The billing interval is fixed once customers are on the plan or have paid for it."
            : "Price it in rupees, dollars or both: customers pay in the one they choose. Leave a limit empty for unlimited. Plans start as a draft: you can assign them to an organization, but customers only see active ones."}
        </DialogDescription>
      </DialogHeader>
      <FormMessage error={error} />
      <Field label="Name" name="name" autoComplete="off" required defaultValue={plan?.name} />
      <Field
        label="Description"
        name="description"
        autoComplete="off"
        defaultValue={plan?.description ?? undefined}
        hint="Optional. Customers see it on the plan."
      />
      <div className="grid gap-3 sm:grid-cols-2">
        {CURRENCIES.map((c) => (
          <Field
            key={c}
            label={`Price in ${CURRENCY_SYMBOL[c]} (per period)`}
            name={`price_${c}`}
            type="number"
            min={0}
            step="0.01"
            hint={`Empty = not sold in ${c}. 0 = free.`}
            defaultValue={toMajor(plan?.prices[c])}
          />
        ))}
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <div className="space-y-1.5">
          <Label htmlFor="plan-interval">Billing interval</Label>
          <Select value={interval} onValueChange={(v) => setInterval(v as BillingInterval)}>
            <SelectTrigger id="plan-interval" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="monthly">Monthly</SelectItem>
              <SelectItem value="yearly">Yearly</SelectItem>
            </SelectContent>
          </Select>
        </div>
        <div className="space-y-1.5">
          <Label htmlFor="plan-status">Status</Label>
          <Select value={status} onValueChange={(v) => setStatus(v as PlanStatus)}>
            <SelectTrigger id="plan-status" className="w-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="draft">Draft</SelectItem>
              <SelectItem value="active">Active</SelectItem>
              <SelectItem value="archived">Archived</SelectItem>
            </SelectContent>
          </Select>
        </div>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field label="Max domains" name="max_domains" type="number" min={1} hint="Empty = unlimited" defaultValue={plan?.max_domains ?? undefined} />
        <Field label="Max members" name="max_members" type="number" min={1} hint="Empty = unlimited" defaultValue={plan?.max_members ?? undefined} />
        <Field label="Max mailboxes" name="max_mailboxes" type="number" min={1} hint="Master inbox. Empty = unlimited" defaultValue={plan?.max_mailboxes ?? undefined} />
        <Field label="AI uses / month" name="max_ai_summaries_per_month" type="number" min={1} hint="Every use of Inbox Fairy AI counts once. Empty = unlimited" defaultValue={plan?.max_ai_summaries_per_month ?? undefined} />
        <Field label="Messages / month" name="max_messages_per_month" type="number" min={1} hint="Empty = unlimited" defaultValue={plan?.max_messages_per_month ?? undefined} />
        <Field label="History (days)" name="history_retention_days" type="number" min={1} hint="Empty = unlimited" defaultValue={plan?.history_retention_days ?? undefined} />
      </div>
      <DialogFooter>
        <DialogClose asChild>
          <Button type="button" variant="outline">
            Cancel
          </Button>
        </DialogClose>
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : plan ? "Save changes" : "Create plan"}
        </Button>
      </DialogFooter>
    </form>
  );
}

/** Creates a discount code, or edits `discount` when given one. */
function DiscountForm({
  discount,
  plans,
  onSaved,
}: {
  discount?: Discount;
  plans: Plan[];
  onSaved: () => void;
}) {
  const [type, setType] = useState<DiscountType>(discount?.type ?? "percentage");
  const [planId, setPlanId] = useState(discount?.plan_id ?? "any");
  const [currency, setCurrency] = useState<Currency>(discount?.currency ?? "INR");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function choosePlan(id: string) {
    setPlanId(id);
    // A fixed amount must be in a currency the plan is sold in: follow a one-currency plan.
    const plan = plans.find((p) => p.id === id);
    const sold = CURRENCIES.filter((c) => plan?.prices[c] !== undefined);
    if (sold.length === 1) setCurrency(sold[0]);
  }

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const validUntil = String(form.get("valid_until") ?? "");
    setBusy(true);
    setError(null);
    try {
      await api(
        discount ? `/platform/billing/discounts/${discount.id}` : "/platform/billing/discounts",
        {
          method: discount ? "PATCH" : "POST",
          body: {
            code: form.get("code"),
            type,
            percent_off_bp:
              type === "percentage" ? Math.round(Number(form.get("percent") ?? 0) * 100) : null,
            amount_off_minor: type === "fixed" ? toMinor(form.get("amount")) : null,
            currency: type === "fixed" ? currency : null,
            plan_id: planId === "any" ? null : planId,
            max_redemptions: optionalInt(form.get("max_redemptions")),
            // Through the end of that day, in UTC like every date on this page.
            expires_at: validUntil ? `${validUntil}T23:59:59Z` : null,
            ...(discount && { is_active: form.get("is_active") === "on" }),
          },
        },
      );
      toast.success(discount ? "Discount updated." : "Discount created.");
      onSaved();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not save the discount.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <form onSubmit={submit} className="space-y-4" noValidate>
      <DialogHeader>
        <DialogTitle>{discount ? `Edit ${discount.code}` : "New discount"}</DialogTitle>
        <DialogDescription>
          {discount
            ? "Changes apply from the next checkout. Payments already made keep the price they were charged."
            : "Codes are stored in capitals and must be unique. A fixed amount only applies to payments in its currency; a percentage applies to any."}
        </DialogDescription>
      </DialogHeader>
      <FormMessage error={error} />
      <Field
        label="Code"
        name="code"
        autoComplete="off"
        required
        hint="e.g. LAUNCH50"
        defaultValue={discount?.code}
      />
      <div className="space-y-1.5">
        <Label htmlFor="discount-type">Type</Label>
        <Select value={type} onValueChange={(v) => setType(v as DiscountType)}>
          <SelectTrigger id="discount-type" className="w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="percentage">Percentage off</SelectItem>
            <SelectItem value="fixed">Fixed amount off</SelectItem>
          </SelectContent>
        </Select>
      </div>
      {type === "percentage" ? (
        <Field
          label="Percent off"
          name="percent"
          type="number"
          min={0.01}
          max={100}
          step="0.01"
          required
          defaultValue={discount?.percent_off_bp ? discount.percent_off_bp / 100 : undefined}
        />
      ) : (
        <div className="grid gap-3 sm:grid-cols-2">
          <CurrencySelect id="discount-currency" value={currency} onChange={setCurrency} />
          <Field
            label={`Amount off (${CURRENCY_SYMBOL[currency]})`}
            name="amount"
            type="number"
            min={0.01}
            step="0.01"
            required
            defaultValue={toMajor(discount?.amount_off_minor)}
          />
        </div>
      )}
      <div className="space-y-1.5">
        <Label htmlFor="discount-plan">Applies to</Label>
        <Select value={planId} onValueChange={choosePlan}>
          <SelectTrigger id="discount-plan" className="w-full">
            <SelectValue />
          </SelectTrigger>
          <SelectContent>
            <SelectItem value="any">Any plan</SelectItem>
            {plans.map((p) => (
              <SelectItem key={p.id} value={p.id}>
                {p.name} ({CURRENCIES.filter((c) => p.prices[c] !== undefined).join(", ")})
              </SelectItem>
            ))}
          </SelectContent>
        </Select>
      </div>
      <div className="grid gap-3 sm:grid-cols-2">
        <Field
          label="Max redemptions"
          name="max_redemptions"
          type="number"
          min={1}
          hint="Empty = no limit"
          defaultValue={discount?.max_redemptions ?? undefined}
        />
        <Field
          label="Valid until"
          name="valid_until"
          type="date"
          hint="Empty = never expires"
          defaultValue={utcDay(discount?.expires_at)}
        />
      </div>
      {discount && (
        <label className="flex items-center gap-2 text-sm">
          <input
            type="checkbox"
            name="is_active"
            defaultChecked={discount.is_active}
            className="size-4"
          />
          Active: customers can use this code
        </label>
      )}
      <DialogFooter>
        <DialogClose asChild>
          <Button type="button" variant="outline">
            Cancel
          </Button>
        </DialogClose>
        <Button type="submit" disabled={busy}>
          {busy ? "Saving…" : discount ? "Save changes" : "Create discount"}
        </Button>
      </DialogFooter>
    </form>
  );
}

const STATUS_VARIANT: Record<PlanStatus, "secondary" | "outline" | "destructive"> = {
  active: "secondary",
  draft: "outline",
  archived: "destructive",
};

function PlatformBillingPage() {
  const plans = useApi<Plan[]>("/platform/billing/plans");
  const discounts = useApi<Discount[]>("/platform/billing/discounts");

  function fail(err: unknown, fallback: string) {
    toast.error(err instanceof ApiError ? err.message : fallback);
  }

  async function setStatus(plan: Plan, status: PlanStatus) {
    try {
      await api(`/platform/billing/plans/${plan.id}`, { method: "PATCH", body: { status } });
      toast.success(`${plan.name} is now ${status}.`);
      plans.reload();
    } catch (err) {
      fail(err, "Could not update the plan.");
    }
  }

  return (
    <>
      <PageHeader
        title="Billing"
        description="Plans and discount codes for every organization on the platform."
        actions={
          <>
            <FormDialog
              trigger={
                <Button variant="outline">
                  <Plus /> New discount
                </Button>
              }
              onSaved={discounts.reload}
            >
              {(saved) => <DiscountForm plans={plans.data ?? []} onSaved={saved} />}
            </FormDialog>
            <FormDialog
              trigger={
                <Button>
                  <Plus /> New plan
                </Button>
              }
              onSaved={plans.reload}
            >
              {(saved) => <PlanForm onSaved={saved} />}
            </FormDialog>
          </>
        }
      />

      <Card>
        <CardHeader>
          <CardTitle>Plans</CardTitle>
          <CardDescription>
            Customers only see active plans. A plan with subscribers cannot be deleted — archive it
            instead, which leaves existing subscribers on it.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {plans.error ? (
            <ErrorState error={plans.error} onRetry={plans.reload} />
          ) : !plans.data ? (
            <LoadingState />
          ) : plans.data.length === 0 ? (
            <EmptyState title="No plans yet" description="Create one to start charging for the product." />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Plan</TableHead>
                  <TableHead>Price</TableHead>
                  <TableHead>Limits</TableHead>
                  <TableHead>Status</TableHead>
                  <TableHead>Subscribers</TableHead>
                  <TableHead className="sr-only">Actions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {plans.data.map((p) => (
                  <TableRow key={p.id}>
                    <TableCell>
                      <div className="font-medium">{p.name}</div>
                      <code className="text-xs text-muted-foreground">{p.slug}</code>
                    </TableCell>
                    <TableCell className="whitespace-nowrap">
                      {formatPrices(p.prices)}
                      <span className="text-muted-foreground">
                        {p.interval === "monthly" ? " / month" : " / year"}
                      </span>
                    </TableCell>
                    <TableCell className="text-xs text-muted-foreground">
                      <div>{limitLine(p.max_domains, "domains", "domain")}</div>
                      <div>{limitLine(p.max_members, "members", "member")}</div>
                      <div>{limitLine(p.max_mailboxes, "mailboxes", "mailbox")}</div>
                      <div>{limitLine(p.max_ai_summaries_per_month, "AI uses/month", "AI use/month")}</div>
                      <div>{limitLine(p.max_messages_per_month, "msg/month")}</div>
                      <div>
                        {p.history_retention_days === null
                          ? "Unlimited history"
                          : formatLimit(p.history_retention_days, "days history", "day history")}
                      </div>
                    </TableCell>
                    <TableCell>
                      <Badge variant={STATUS_VARIANT[p.status]}>{p.status}</Badge>
                    </TableCell>
                    <TableCell>{p.subscriber_count}</TableCell>
                    <TableCell className="space-x-1 text-right whitespace-nowrap">
                      <FormDialog
                        trigger={
                          <Button variant="ghost" size="sm" aria-label={`Edit ${p.name}`}>
                            Edit
                          </Button>
                        }
                        onSaved={plans.reload}
                      >
                        {(saved) => <PlanForm plan={p} onSaved={saved} />}
                      </FormDialog>
                      {p.status !== "active" && (
                        <Button variant="ghost" size="sm" onClick={() => void setStatus(p, "active")}>
                          Activate
                        </Button>
                      )}
                      {p.status === "active" && (
                        <Button variant="ghost" size="sm" onClick={() => void setStatus(p, "archived")}>
                          Archive
                        </Button>
                      )}
                      <ConfirmButton
                        label="Delete"
                        variant="ghost"
                        destructive
                        title={`Delete ${p.name}?`}
                        description={
                          <p>
                            This cannot be undone. It is only possible while no organization is on
                            this plan.
                          </p>
                        }
                        confirmLabel="Delete plan"
                        onConfirm={async () => {
                          try {
                            await api(`/platform/billing/plans/${p.id}`, { method: "DELETE" });
                            toast.success("Plan deleted.");
                            plans.reload();
                          } catch (err) {
                            fail(err, "Could not delete the plan.");
                          }
                        }}
                      />
                    </TableCell>
                  </TableRow>
                ))}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Discount codes</CardTitle>
        </CardHeader>
        <CardContent>
          {discounts.error ? (
            <ErrorState error={discounts.error} onRetry={discounts.reload} />
          ) : !discounts.data ? (
            <LoadingState />
          ) : discounts.data.length === 0 ? (
            <EmptyState title="No discount codes" />
          ) : (
            <Table>
              <TableHeader>
                <TableRow>
                  <TableHead>Code</TableHead>
                  <TableHead>Value</TableHead>
                  <TableHead>Applies to</TableHead>
                  <TableHead>Used</TableHead>
                  <TableHead>Expires</TableHead>
                  <TableHead className="sr-only">Actions</TableHead>
                </TableRow>
              </TableHeader>
              <TableBody>
                {discounts.data.map((d) => {
                  const plan = plans.data?.find((p) => p.id === d.plan_id);
                  return (
                    <TableRow key={d.id}>
                      <TableCell>
                        <code className="font-medium">{d.code}</code>
                        {!d.is_active && (
                          <Badge variant="outline" className="ml-2">
                            inactive
                          </Badge>
                        )}
                      </TableCell>
                      <TableCell>
                        {d.type === "percentage"
                          ? `${(d.percent_off_bp ?? 0) / 100}% off`
                          : `${formatMoney(d.amount_off_minor ?? 0, d.currency ?? "INR")} off`}
                      </TableCell>
                      <TableCell className="text-muted-foreground">{plan?.name ?? "Any plan"}</TableCell>
                      <TableCell>
                        {d.times_redeemed}
                        {d.max_redemptions !== null && ` / ${d.max_redemptions}`}
                      </TableCell>
                      <TableCell className="text-muted-foreground">
                        {d.expires_at ? formatDate(d.expires_at) : "Never"}
                      </TableCell>
                      <TableCell className="space-x-1 text-right whitespace-nowrap">
                        <FormDialog
                          trigger={
                            <Button variant="ghost" size="sm" aria-label={`Edit ${d.code}`}>
                              Edit
                            </Button>
                          }
                          onSaved={discounts.reload}
                        >
                          {(saved) => (
                            <DiscountForm discount={d} plans={plans.data ?? []} onSaved={saved} />
                          )}
                        </FormDialog>
                        <ConfirmButton
                          label="Delete"
                          variant="ghost"
                          destructive
                          title={`Delete ${d.code}?`}
                          description={
                            <p>
                              Organizations that already used it keep their plan; only the code
                              stops working.
                            </p>
                          }
                          confirmLabel="Delete code"
                          onConfirm={async () => {
                            try {
                              await api(`/platform/billing/discounts/${d.id}`, { method: "DELETE" });
                              toast.success("Discount deleted.");
                              discounts.reload();
                            } catch (err) {
                              fail(err, "Could not delete the discount.");
                            }
                          }}
                        />
                      </TableCell>
                    </TableRow>
                  );
                })}
              </TableBody>
            </Table>
          )}
        </CardContent>
      </Card>
    </>
  );
}

export default function Page() {
  return (
    <RequirePlatformAdmin>
      <PlatformBillingPage />
    </RequirePlatformAdmin>
  );
}
