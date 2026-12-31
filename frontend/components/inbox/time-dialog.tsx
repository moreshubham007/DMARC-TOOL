"use client";

import { CalendarClock, CalendarDays, ChevronLeft, ChevronRight, Sunrise } from "lucide-react";
import { useRef, useState } from "react";

import { cityOf, deviceZone, useTimeZone, ZoneButton, ZoneList } from "@/components/time-zone";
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

import { tint, TitleIcon } from "./colors";

const MAX_DAYS = 365; // the server takes mail up to a year ahead
const WEEKDAYS = ["Mo", "Tu", "We", "Th", "Fr", "Sa", "Su"];
const HALF_HOURS = Array.from({ length: 48 }, (_, i) => `${String(i >> 1).padStart(2, "0")}:${i % 2 ? "30" : "00"}`);
const ARROWS: Record<string, number> = { ArrowLeft: -1, ArrowRight: 1, ArrowUp: -7, ArrowDown: 7 };

/** Tomorrow and Monday at 8:00 in `zone`; only tomorrow on a Sunday. */
export function sendTimes(now: Date, zone: string): [label: string, at: Date][] {
  const today = clockIn(zone, now).day;
  const at8 = (days: number) => momentIn(zone, addDays(today, days), "08:00");
  const toMonday = (8 - today.getDay()) % 7 || 7;
  const tomorrow: [string, Date] = ["Tomorrow 8:00", at8(1)];
  return toMonday === 1 ? [tomorrow] : [tomorrow, ["Monday 8:00", at8(toMonday)]];
}

const addDays = (day: Date, days: number) => new Date(day.getFullYear(), day.getMonth(), day.getDate() + days);
const addMonths = (day: Date, months: number) => new Date(day.getFullYear(), day.getMonth() + months, 1);

/** The calendar day and the time on the clocks in `zone` at that moment. */
function clockIn(zone: string, at: Date): { day: Date; time: string } {
  // Swedish writes "2027-01-08 14:30".
  const [date, time] = at.toLocaleString("sv-SE", { timeZone: zone, dateStyle: "short", timeStyle: "short" }).split(" ");
  const [year, month, day] = date.split("-").map(Number);
  return { day: new Date(year, month - 1, day), time };
}

/** The moment the clocks in `zone` show `time` on `day`. A time skipped in spring is an hour later. */
export function momentIn(zone: string, day: Date, time: string): Date {
  const [hours, minutes] = time.split(":").map(Number);
  const asUtc = Date.UTC(day.getFullYear(), day.getMonth(), day.getDate(), hours, minutes);
  const offset = (at: number) => {
    const there = clockIn(zone, new Date(at));
    const [h, m] = there.time.split(":").map(Number);
    return Date.UTC(there.day.getFullYear(), there.day.getMonth(), there.day.getDate(), h, m) - at;
  };
  const near = asUtc - offset(asUtc);
  const exact = asUtc - offset(near); // when the clocks change between the two
  return new Date(clockIn(zone, new Date(exact)).time === time ? exact : Math.max(near, exact));
}

/** Names the zone where a time could be taken for the device's own. */
export const zoneNote = (zone: string) => (zone === deviceZone() ? "" : ` in ${cityOf(zone)}`);
export const dateIn = (zone: string, at: Date) =>
  at.toLocaleString("en-GB", { dateStyle: "medium", timeStyle: "short", timeZone: zone }) + zoneNote(zone);
const longDay = (day: Date) =>
  day.toLocaleDateString("en-GB", { weekday: "long", day: "numeric", month: "long", year: "numeric" });

/** The day it goes out, as a page of a calendar. */
export function DayLeaf({ at, zone, color }: { at: Date; zone: string; color: string }) {
  const part = (options: Intl.DateTimeFormatOptions) => at.toLocaleDateString("en-GB", { ...options, timeZone: zone });
  return (
    <span
      aria-hidden
      className="flex w-14 shrink-0 flex-col overflow-hidden rounded-xl border bg-card text-center shadow-xs"
      style={{ borderColor: tint(color, 40) }}
    >
      <span className="py-0.5 text-[0.6875rem] font-semibold uppercase" style={{ background: tint(color, 24) }}>
        {part({ month: "short" })}
      </span>
      <span className="pt-0.5 text-xl leading-tight font-semibold tabular-nums">{part({ day: "numeric" })}</span>
      <span className="pb-1 text-[0.6875rem] leading-tight text-muted-foreground">{part({ weekday: "short" })}</span>
    </span>
  );
}

/** A colour for the part of the day a half hour is in: night, morning, afternoon or evening. */
function partOfDay(slot: string): string {
  if (slot < "06:00" || slot >= "21:00") return "var(--series-pass)";
  if (slot < "12:00") return "var(--status-warning)";
  return slot < "17:00" ? "var(--metric-blue)" : "var(--metric-pink)";
}

/** A month's calendar and the day's half hours, or any time typed in, in the time zone chosen: the one kept, else the device's, at first. */
export function TimeDialog({ first, onPick, onClose }: { first: Date; onPick: (at: Date) => void; onClose: () => void }) {
  const { kept, home, keep } = useTimeZone();
  const [now] = useState(() => new Date());
  const [zone, setZone] = useState(home);
  const [choosing, setChoosing] = useState(false); // the list of zones is open
  const [day, setDay] = useState(() => clockIn(zone, first).day);
  const [time, setTime] = useState(() => clockIn(zone, first).time); // empty while it is being typed
  const [month, setMonth] = useState(() => addMonths(day, 0));
  const days = useRef<HTMLDivElement>(null);
  const slots = useRef<HTMLDivElement>(null);

  const clock = clockIn(zone, now);
  const today = clock.day;
  const last = addDays(today, MAX_DAYS);
  const at = time ? momentIn(zone, day, time) : null;
  const here = at && zone !== home ? clockIn(home, at) : null; // the same moment for the user
  const ok = at !== null && at > now;
  const inMonth = Array.from({ length: addDays(addMonths(month, 1), -1).getDate() }, (_, i) => addDays(month, i));
  const allowed = (d: Date) => d >= today && d <= last;
  // The day Tab reaches: the chosen one, or the first that can be chosen in another month.
  const reached = inMonth.find((d) => +d === +day) ?? inMonth.find(allowed);

  function choose(to: Date) {
    setDay(addDays(to, 0));
    setMonth(addMonths(to, 0));
  }

  /** Bring the half hour that `hhmm` is in to the middle of the list. */
  function showSlot(hhmm: string) {
    const list = slots.current;
    const slot = list?.querySelectorAll<HTMLElement>("button")[HALF_HOURS.findLastIndex((slot) => slot <= hhmm)];
    if (list && slot) list.scrollTop = slot.offsetTop - list.clientHeight / 2 + slot.offsetHeight / 2;
  }

  const color = at && !ok ? "var(--status-critical)" : "var(--metric-teal)";
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        style={{ backgroundImage: `linear-gradient(${tint("var(--metric-teal)", 14)}, transparent 10rem)` }}
        className="max-h-[calc(100dvh-1rem)] overflow-y-auto sm:max-w-lg"
        onEscapeKeyDown={(e) => {
          if (!choosing) return;
          e.preventDefault(); // closes the list of zones only
          setChoosing(false);
        }}
        onOpenAutoFocus={(e) => {
          e.preventDefault();
          showSlot(time); // not midnight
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
            <DialogTitle className="flex items-center gap-2.5 text-lg tracking-tight">
              <TitleIcon icon={CalendarClock} color="var(--metric-teal)" />
              Schedule send
            </DialogTitle>
            <DialogDescription className="sr-only">Choose when it goes out.</DialogDescription>
          </DialogHeader>
          <div className="flex items-center gap-4 rounded-2xl border bg-card p-3" style={{ borderColor: tint(color, 40) }}>
            <DayLeaf at={at ?? momentIn(zone, day, "12:00")} zone={zone} color={color} />
            <div aria-live="polite" className="min-w-0 text-base font-semibold">
              {at === null ? (
                "Choose a time."
              ) : !ok ? (
                <span className="text-destructive">That time has passed. Choose a later one.</span>
              ) : here ? (
                <>
                  {longDay(day)}, {time} in {cityOf(zone)}
                  <span className="block text-sm font-normal text-muted-foreground">
                    {longDay(here.day)}, {here.time} your time
                  </span>
                </>
              ) : (
                `${longDay(day)}, ${time}`
              )}
            </div>
          </div>
          <div className="flex items-center gap-3">
            <span className="text-muted-foreground">Time zone</span>
            <ZoneButton zone={zone} home={home} open={choosing} onOpen={setChoosing} />
          </div>
          <label className={cn("flex items-center gap-2", choosing && "hidden")}>
            <input
              type="checkbox"
              className="accent-primary"
              checked={kept === zone}
              onChange={(e) => void keep(e.target.checked ? zone : null)}
            />
            Always use this time zone
          </label>
          {choosing && (
            <ZoneList
              home={home}
              zone={zone}
              onPick={(picked) => {
                setZone(picked);
                setChoosing(false);
              }}
            />
          )}
          <div className={cn("flex flex-wrap gap-2", choosing && "hidden")}>
            {sendTimes(now, zone).map(([label, preset], i) => {
              const Icon = i === 0 ? Sunrise : CalendarDays;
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
                    choose(clockIn(zone, preset).day);
                    setTime("08:00");
                    showSlot("08:00");
                  }}
                >
                  <Icon aria-hidden />
                  {label}
                </Button>
              );
            })}
          </div>
          <div className={cn("flex flex-col gap-4 sm:flex-row", choosing && "hidden")}>
            <div className="flex-1 rounded-2xl border bg-card p-3">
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
                <p className="text-sm font-semibold" aria-live="polite">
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
                        +d === +today && "font-semibold text-primary ring-1 ring-primary/40 ring-inset",
                        chosen && "bg-primary font-semibold text-primary-foreground shadow-md shadow-primary/30 hover:bg-primary",
                      )}
                    >
                      {d.getDate()}
                    </button>
                  );
                })}
              </div>
            </div>
            <div className="flex flex-col gap-2 rounded-2xl border bg-card p-3 sm:w-36">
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
                className="relative grid max-h-24 grid-cols-4 gap-1 overflow-y-auto sm:max-h-60 sm:grid-cols-1"
              >
                {HALF_HOURS.map((slot) => (
                  <button
                    key={slot}
                    type="button"
                    aria-pressed={slot === time}
                    disabled={day < today || (+day === +today && slot <= clock.time)}
                    onClick={() => setTime(slot)}
                    className={cn(
                      "flex items-center justify-center gap-2 rounded-lg py-1.5 text-sm tabular-nums outline-none hover:bg-accent focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:ring-inset disabled:pointer-events-none disabled:opacity-35",
                      slot === time && "bg-primary font-semibold text-primary-foreground hover:bg-primary",
                    )}
                  >
                    <span
                      aria-hidden
                      className="size-1.5 rounded-full"
                      style={{ background: slot === time ? "currentColor" : partOfDay(slot) }}
                    />
                    {slot}
                  </button>
                ))}
              </div>
            </div>
          </div>
          <DialogFooter>
            <Button type="button" variant="outline" onClick={onClose}>
              Cancel
            </Button>
            <Button type="submit" disabled={!ok}>
              <CalendarClock aria-hidden />
              Schedule
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}
