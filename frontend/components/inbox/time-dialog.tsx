"use client";

import { ChevronLeft, ChevronRight, Clock } from "lucide-react";
import { useRef, useState } from "react";

import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

const MAX_DAYS = 365; // the server takes mail up to a year ahead
const WEEKDAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"];
const HALF_HOURS = Array.from({ length: 48 }, (_, i) => `${String(i >> 1).padStart(2, "0")}:${i % 2 ? "30" : "00"}`);
const ARROWS: Record<string, number> = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };

/** Tomorrow and Monday at 8:00 in the user's own time; only tomorrow on a Sunday. */
export function sendTimes(now: Date): [label: string, at: Date][] {
  const at8 = (days: number) => new Date(now.getFullYear(), now.getMonth(), now.getDate() + days, 8);
  const toMonday = (8 - now.getDay()) % 7 || 7;
  const tomorrow: [string, Date] = ["Tomorrow 8:00", at8(1)];
  return toMonday === 1 ? [tomorrow] : [tomorrow, ["Monday 8:00", at8(toMonday)]];
}

const addDays = (day: Date, days: number) => new Date(day.getFullYear(), day.getMonth(), day.getDate() + days);
const addMonths = (day: Date, months: number) => new Date(day.getFullYear(), day.getMonth() + months, 1);
const timeOf = (at: Date) => at.toTimeString().slice(0, 5);
const longDay = (day: Date) =>
  day.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });

/** A month's calendar and the day's half hours, or any time typed in: all in the user's own time zone. */
export function TimeDialog({ first, onPick, onClose }: { first: Date; onPick: (at: Date) => void; onClose: () => void }) {
  const [now] = useState(() => new Date());
  const [day, setDay] = useState(() => addDays(first, 0));
  const [time, setTime] = useState(() => timeOf(first)); // empty while it is being typed
  const [month, setMonth] = useState(() => addMonths(first, 0));
  const days = useRef<HTMLDivElement>(null);
  const slots = useRef<HTMLDivElement>(null);

  const today = addDays(now, 0);
  const last = addDays(now, MAX_DAYS);
  const on = (hhmm: string) => {
    const [hours, minutes] = hhmm.split(":").map(Number);
    return new Date(day.getFullYear(), day.getMonth(), day.getDate(), hours, minutes);
  };
  const at = time ? on(time) : null;
  const ok = at !== null && at > now;
  const inMonth = Array.from({ length: addDays(addMonths(month, 1), -1).getDate() }, (_, i) => addDays(month, i));
  const allowed = (d: Date) => d >= today && d <= last;
  // The day Tab reaches: the chosen one, or the first that can be chosen in another month.
  const reached = inMonth.find((d) => +d === +day) ?? inMonth.find(allowed);

  function choose(to: Date) {
    setDay(addDays(to, 0));
    setMonth(addMonths(to, 0));
  }

  /** Bring the half hour `at` is in to the middle of the list. */
  function showSlot(at: Date) {
    const list = slots.current;
    const slot = list?.querySelectorAll<HTMLElement>("button")[at.getHours() * 2 + (at.getMinutes() < 30 ? 0 : 1)];
    if (list && slot) list.scrollTop = slot.offsetTop - list.clientHeight / 2 + slot.offsetHeight / 2;
  }

  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        className="sm:max-w-lg"
        onOpenAutoFocus={(e) => {
          e.preventDefault();
          showSlot(first); // not midnight
          days.current?.querySelector<HTMLElement>("[tabindex='0']")?.focus();
        }}
      >
        <form
          className="contents"
          onSubmit={(e) => {
            e.preventDefault();
            e.stopPropagation(); // not the message form's, when this opens from it
            if (ok) onPick(at);
          }}
        >
          <DialogHeader>
            <DialogTitle>Schedule send</DialogTitle>
            <DialogDescription>
              Times are in your time zone, {Intl.DateTimeFormat().resolvedOptions().timeZone.replaceAll("_", " ")}.
            </DialogDescription>
          </DialogHeader>
          <div className="flex flex-wrap gap-2">
            {sendTimes(now).map(([label, preset]) => {
              const chosen = at !== null && +at === +preset;
              return (
                <Button
                  key={label}
                  type="button"
                  size="sm"
                  variant={chosen ? "default" : "outline"}
                  className="rounded-full"
                  aria-pressed={chosen}
                  onClick={() => {
                    choose(preset);
                    setTime(timeOf(preset));
                    showSlot(preset);
                  }}
                >
                  {label}
                </Button>
              );
            })}
          </div>
          <div className="flex flex-col gap-4 sm:flex-row">
            <div className="flex-1">
              <div className="mb-2 flex items-center justify-between">
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Previous month"
                  disabled={month <= today}
                  onClick={() => setMonth(addMonths(month, -1))}
                >
                  <ChevronLeft />
                </Button>
                <p className="text-sm font-medium" aria-live="polite">
                  {month.toLocaleDateString("en-GB", { month: "long", year: "numeric" })}
                </p>
                <Button
                  type="button"
                  variant="ghost"
                  size="icon-sm"
                  aria-label="Next month"
                  disabled={addMonths(month, 1) > last}
                  onClick={() => setMonth(addMonths(month, 1))}
                >
                  <ChevronRight />
                </Button>
              </div>
              <div className="grid grid-cols-7 text-center text-xs text-muted-foreground" aria-hidden>
                {WEEKDAYS.map((name) => (
                  <span key={name} className="py-1">
                    {name}
                  </span>
                ))}
              </div>
              {/* Six rows high, so the dialog keeps its size from month to month. */}
              <div
                ref={days}
                role="group"
                aria-label="Date"
                className="grid h-54 auto-rows-[2.25rem] grid-cols-7 place-items-center text-sm"
                onKeyDown={(e) => {
                  const step = ARROWS[e.key];
                  if (!step || !reached) return;
                  e.preventDefault();
                  const to = addDays(reached, step);
                  if (!allowed(to)) return;
                  choose(to);
                  // Once the month it is in is drawn.
                  requestAnimationFrame(() => days.current?.querySelector<HTMLElement>("[tabindex='0']")?.focus());
                }}
              >
                {inMonth.map((d, i) => {
                  const chosen = +d === +day;
                  return (
                    <button
                      key={i}
                      type="button"
                      aria-label={longDay(d)}
                      aria-pressed={chosen}
                      aria-current={+d === +today ? "date" : undefined}
                      disabled={!allowed(d)}
                      tabIndex={d === reached ? 0 : -1}
                      onClick={() => choose(d)}
                      style={i === 0 ? { gridColumnStart: ((d.getDay() + 6) % 7) + 1 } : undefined}
                      className={cn(
                        "size-8 rounded-full tabular-nums outline-none hover:bg-accent focus-visible:ring-3 focus-visible:ring-ring/50 disabled:pointer-events-none disabled:opacity-35",
                        +d === +today && "font-semibold text-primary",
                        chosen && "bg-primary font-semibold text-primary-foreground hover:bg-primary",
                      )}
                    >
                      {d.getDate()}
                    </button>
                  );
                })}
              </div>
            </div>
            <div className="flex flex-col gap-2 sm:w-32 sm:border-l sm:pl-4">
              <Input
                type="time"
                aria-label="Time"
                required
                value={time}
                onChange={(e) => setTime(e.target.value)}
                className="[&::-webkit-calendar-picker-indicator]:hidden" // the list below does its job
              />
              <div
                ref={slots}
                role="group"
                aria-label="Times"
                className="relative grid max-h-32 grid-cols-4 gap-1 overflow-y-auto sm:max-h-60 sm:grid-cols-1"
              >
                {HALF_HOURS.map((slot) => (
                  <button
                    key={slot}
                    type="button"
                    aria-pressed={slot === time}
                    disabled={on(slot) <= now}
                    onClick={() => setTime(slot)}
                    className={cn(
                      "rounded-md py-1.5 text-center text-sm tabular-nums outline-none hover:bg-accent focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:ring-inset disabled:pointer-events-none disabled:opacity-35",
                      slot === time && "bg-primary font-semibold text-primary-foreground hover:bg-primary",
                    )}
                  >
                    {slot}
                  </button>
                ))}
              </div>
            </div>
          </div>
          <p
            aria-live="polite"
            className={cn("flex items-center gap-2 rounded-lg bg-muted px-3 py-2 text-sm", at && !ok && "text-destructive")}
          >
            <Clock className="size-4 shrink-0" aria-hidden />
            {at === null ? "Choose a time." : ok ? `${longDay(day)}, ${time}` : "That time has passed. Choose a later one."}
          </p>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={!ok}>
              Schedule
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
