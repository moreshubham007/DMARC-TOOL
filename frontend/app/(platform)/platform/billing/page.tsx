"use client";

import { Plus } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { ConfirmButton } from "@/components/confirm-button";
import { Field, FormMessage } from "@/components/form";
import { EmptyState, ErrorState, LoadingState, PageHeader } from "@/components/states";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import {
  Dialog,
  DialogClose,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
  DialogTrigger,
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
import { formatDate, formatLimit, formatMoney } from "@/lib/format";
import type {
  BillingInterval,
  Currency,
  Discount,
  DiscountType,
  Plan,
  PlanStatus,
} from "@/lib/types";

const CURRENCY_SYMBOL: Record<Currency, string> = { INR: "₹", USD: "$" };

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

function optionalInt(value: FormDataEntryValue | null): number | null {
  const text = String(value ?? "").trim();
  return text === "" ? null : Number(text);
}

function CreatePlanDialog({ onCreated }: { onCreated: () => void }) {
  const [open, setOpen] = useState(false);
  const [interval, setInterval] = useState<BillingInterval>("monthly");
  const [currency, setCurrency] = useState<Currency>("INR");
  const [status, setStatus] = useState<PlanStatus>("draft");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      await api("/platform/billing/plans", {
        method: "POST",
        body: {
          name: form.get("name"),
          description: form.get("description") || null,
          price_minor: toMinor(form.get("price")),
          currency,
          interval,
          status,
          max_domains: optionalInt(form.get("max_domains")),
          max_members: optionalInt(form.get("max_members")),
          max_messages_per_month: optionalInt(form.get("max_messages_per_month")),
          history_retention_days: optionalInt(form.get("history_retention_days")),
        },
      });
      toast.success("Plan created.");
      setOpen(false);
      onCreated();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not create the plan.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button>
          <Plus /> New plan
        </Button>
      </DialogTrigger>
      <DialogContent>
        <form onSubmit={submit} className="space-y-4" noValidate>
          <DialogHeader>
            <DialogTitle>New plan</DialogTitle>
            <DialogDescription>
              Leave a limit empty for unlimited. Plans start as a draft: you can assign them to an
              organization, but customers only see active ones.
            </DialogDescription>
          </DialogHeader>
          <FormMessage error={error} />
          <Field label="Name" name="name" autoComplete="off" required />
          <div className="grid gap-3 sm:grid-cols-2">
            <CurrencySelect id="plan-currency" value={currency} onChange={setCurrency} />
            <Field
              label={`Price (${CURRENCY_SYMBOL[currency]} per period)`}
              name="price"
              type="number"
              min={0}
              step="0.01"
              required
            />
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
            <Field label="Max domains" name="max_domains" type="number" min={1} hint="Empty = unlimited" />
            <Field label="Max members" name="max_members" type="number" min={1} hint="Empty = unlimited" />
            <Field label="Messages / month" name="max_messages_per_month" type="number" min={1} hint="Empty = unlimited" />
            <Field label="History (days)" name="history_retention_days" type="number" min={1} hint="Empty = unlimited" />
          </div>
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="outline">
                Cancel
              </Button>
            </DialogClose>
            <Button type="submit" disabled={busy}>
              {busy ? "Creating…" : "Create plan"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

function CreateDiscountDialog({ plans, onCreated }: { plans: Plan[]; onCreated: () => void }) {
  const [open, setOpen] = useState(false);
  const [type, setType] = useState<DiscountType>("percentage");
  const [planId, setPlanId] = useState("any");
  const [currency, setCurrency] = useState<Currency>("INR");

  function choosePlan(id: string) {
    setPlanId(id);
    // A fixed amount must be in the plan's currency; follow the plan to avoid a 400.
    const plan = plans.find((p) => p.id === id);
    if (plan) setCurrency(plan.currency);
  }
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  async function submit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    setBusy(true);
    setError(null);
    try {
      await api("/platform/billing/discounts", {
        method: "POST",
        body: {
          code: form.get("code"),
          description: form.get("description") || null,
          type,
          percent_off_bp:
            type === "percentage" ? Math.round(Number(form.get("percent") ?? 0) * 100) : null,
          amount_off_minor: type === "fixed" ? toMinor(form.get("amount")) : null,
          currency: type === "fixed" ? currency : null,
          plan_id: planId === "any" ? null : planId,
          max_redemptions: optionalInt(form.get("max_redemptions")),
        },
      });
      toast.success("Discount created.");
      setOpen(false);
      onCreated();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Could not create the discount.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        <Button variant="outline">
          <Plus /> New discount
        </Button>
      </DialogTrigger>
      <DialogContent>
        <form onSubmit={submit} className="space-y-4" noValidate>
          <DialogHeader>
            <DialogTitle>New discount</DialogTitle>
            <DialogDescription>
              Codes are stored in capitals and must be unique. A fixed amount only applies to
              plans priced in the same currency; a percentage applies to any.
            </DialogDescription>
          </DialogHeader>
          <FormMessage error={error} />
          <Field label="Code" name="code" autoComplete="off" required hint="e.g. LAUNCH50" />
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
            <Field label="Percent off" name="percent" type="number" min={0.01} max={100} step="0.01" required />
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
                    {p.name} ({p.currency})
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          </div>
          <Field label="Max redemptions" name="max_redemptions" type="number" min={1} hint="Empty = no limit" />
          <DialogFooter>
            <DialogClose asChild>
              <Button type="button" variant="outline">
                Cancel
              </Button>
            </DialogClose>
            <Button type="submit" disabled={busy}>
              {busy ? "Creating…" : "Create discount"}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

const STATUS_VARIANT: Record<PlanStatus, "secondary" | "outline" | "destructive"> = {
  active: "secondary",
  draft: "outline",
  archived: "destructive",
};

export default function PlatformBillingPage() {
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
            <CreateDiscountDialog plans={plans.data ?? []} onCreated={discounts.reload} />
            <CreatePlanDialog onCreated={plans.reload} />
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
                      {formatMoney(p.price_minor, p.currency)}
                      <span className="text-muted-foreground">
                        {p.interval === "monthly" ? " / month" : " / year"}
                      </span>
                    </TableCell>
                    <TableCell className="text-xs text-muted-foreground">
                      <div>{formatLimit(p.max_domains, "domains")}</div>
                      <div>{formatLimit(p.max_members, "members")}</div>
                      <div>{formatLimit(p.max_messages_per_month, "msg/month")}</div>
                      <div>{formatLimit(p.history_retention_days, "days history")}</div>
                    </TableCell>
                    <TableCell>
                      <Badge variant={STATUS_VARIANT[p.status]}>{p.status}</Badge>
                    </TableCell>
                    <TableCell>{p.subscriber_count}</TableCell>
                    <TableCell className="space-x-1 text-right whitespace-nowrap">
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
                      <TableCell className="text-right">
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
