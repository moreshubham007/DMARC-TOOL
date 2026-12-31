"use client";

import { ChevronDown, Globe } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { useAuth } from "@/components/auth-provider";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { api, ApiError } from "@/lib/api";
import type { Me } from "@/lib/types";
import { cn } from "@/lib/utils";

// Browsers still use these cities' old names.
const RENAMED: Record<string, string> = {
  Calcutta: "Kolkata",
  Katmandu: "Kathmandu",
  Kiev: "Kyiv",
  Rangoon: "Yangon",
  Saigon: "Ho Chi Minh City",
};
export function cityOf(zone: string): string {
  const city = zone.split("/").at(-1)!.replaceAll("_", " ");
  return RENAMED[city] ?? city;
}
const zoneName = (zone: string) =>
  zone.includes("/") ? `${cityOf(zone)} (${zone.split("/")[0]})` : zone;
export const deviceZone = () => Intl.DateTimeFormat().resolvedOptions().timeZone;
// By the browser's own name for the zone. Its short names are mostly offsets ("GMT+5:30"), and initials
// would make up acronyms nobody uses, so a zone that isn't here shows none.
const ACRONYMS: Record<string, string> = {
  "Coordinated Universal Time": "UTC",
  "Greenwich Mean Time": "GMT",
  "British Summer Time": "BST",
  "Irish Standard Time": "IST",
  "Western European Standard Time": "WET",
  "Western European Summer Time": "WEST",
  "Central European Standard Time": "CET",
  "Central European Summer Time": "CEST",
  "Eastern European Standard Time": "EET",
  "Eastern European Summer Time": "EEST",
  "Moscow Standard Time": "MSK",
  "Eastern Standard Time": "EST",
  "Eastern Daylight Time": "EDT",
  "Central Standard Time": "CST",
  "Central Daylight Time": "CDT",
  "Mountain Standard Time": "MST",
  "Mountain Daylight Time": "MDT",
  "Pacific Standard Time": "PST",
  "Pacific Daylight Time": "PDT",
  "Alaska Standard Time": "AKST",
  "Alaska Daylight Time": "AKDT",
  "Atlantic Standard Time": "AST",
  "Atlantic Daylight Time": "ADT",
  "Newfoundland Standard Time": "NST",
  "Newfoundland Daylight Time": "NDT",
  "Hawaii-Aleutian Standard Time": "HST",
  "Hawaii-Aleutian Daylight Time": "HDT",
  "Brasilia Standard Time": "BRT",
  "Argentina Standard Time": "ART",
  "Chile Standard Time": "CLT",
  "Chile Summer Time": "CLST",
  "Colombia Standard Time": "COT",
  "Peru Standard Time": "PET",
  "West Africa Standard Time": "WAT",
  "Central Africa Time": "CAT",
  "East Africa Time": "EAT",
  "South Africa Standard Time": "SAST",
  "Israel Standard Time": "IST",
  "Israel Daylight Time": "IDT",
  "Arabian Standard Time": "AST",
  "Gulf Standard Time": "GST",
  "Pakistan Standard Time": "PKT",
  "India Standard Time": "IST",
  "Nepal Time": "NPT",
  "Bangladesh Standard Time": "BST",
  "Indochina Time": "ICT",
  "Western Indonesia Time": "WIB",
  "Central Indonesia Time": "WITA",
  "Eastern Indonesia Time": "WIT",
  "Malaysia Time": "MYT",
  "Singapore Standard Time": "SGT",
  "Philippine Standard Time": "PHT",
  "Hong Kong Standard Time": "HKT",
  "China Standard Time": "CST",
  "Japan Standard Time": "JST",
  "Korean Standard Time": "KST",
  "Australian Western Standard Time": "AWST",
  "Australian Central Standard Time": "ACST",
  "Australian Central Daylight Time": "ACDT",
  "Australian Eastern Standard Time": "AEST",
  "Australian Eastern Daylight Time": "AEDT",
  "New Zealand Standard Time": "NZST",
  "New Zealand Daylight Time": "NZDT",
};
/** "IST" (or ""), "UTC+5:30" and "14:05": the zone's clocks now, so summer time changes the first two. */
function clockNow(zone: string, now: Date) {
  // One formatter a zone: a second one, for the offset, doubles the wait for the list.
  const parts = new Intl.DateTimeFormat("en-GB", {
    timeZone: zone,
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
    hourCycle: "h23",
    timeZoneName: "long",
  }).formatToParts(now);
  const part = (type: string) => parts.find((p) => p.type === type)?.value ?? "";
  const time = `${part("hour")}:${part("minute")}`;
  const there = Date.parse(`${part("year")}-${part("month")}-${part("day")}T${time}Z`);
  const ahead = Math.floor(there / 60_000) - Math.floor(now.getTime() / 60_000);
  const minutes = Math.abs(ahead) % 60;
  return {
    acronym: ACRONYMS[part("timeZoneName")] ?? "",
    offset: `UTC${ahead < 0 ? "-" : "+"}${Math.floor(Math.abs(ahead) / 60)}${minutes ? `:${String(minutes).padStart(2, "0")}` : ""}`,
    time,
  };
}
function allZones(home: string) {
  const now = new Date();
  return [...new Set([home, "UTC", ...Intl.supportedValuesOf("timeZone")])]
    .map((id) => ({ id, name: zoneName(id), ...clockNow(id, now) }))
    .sort((a, b) => Number(b.id === home) - Number(a.id === home) || a.name.localeCompare(b.name));
}

function known(zone: string | null | undefined): zone is string {
  try {
    return Boolean(zone && Intl.DateTimeFormat("en-GB", { timeZone: zone }));
  } catch {
    return false; // saved by a browser that knows more zones than this one
  }
}

/** The time zone the user keeps on their account (`kept`), and the one that is theirs: that, or the device's. */
export function useTimeZone() {
  const { me, setMe } = useAuth();
  const kept = known(me?.user.time_zone) ? me!.user.time_zone : null;
  /** null: the device's again. */
  async function keep(zone: string | null) {
    try {
      setMe(await api<Me>("/auth/me", { method: "PATCH", body: { time_zone: zone } }));
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not save the time zone.");
    }
  }
  return { kept, home: kept ?? deviceZone(), keep };
}

/** The zone chosen, which opens the list of them. */
export function ZoneButton({
  zone,
  home,
  open,
  onOpen,
}: {
  zone: string;
  home: string;
  open: boolean;
  onOpen: (open: boolean) => void;
}) {
  return (
    <Button
      type="button"
      variant="outline"
      aria-label={`Time zone: ${zoneName(zone)}`}
      aria-expanded={open}
      className="min-w-0 flex-1 justify-between font-normal"
      onClick={() => onOpen(!open)}
    >
      <Globe className="text-(--metric-teal)" aria-hidden />
      <span className="flex-1 truncate text-left">
        {zoneName(zone)}
        {zone === home && ", yours"}
      </span>
      <ChevronDown className="text-muted-foreground" aria-hidden />
    </Button>
  );
}

/** Every time zone, the user's own first, found by city, region, acronym or offset. */
export function ZoneList({ home, zone, onPick }: { home: string; zone: string; onPick: (zone: string) => void }) {
  const [zones] = useState(() => allZones(home));
  const [text, setText] = useState("");
  const wanted = text.trim().toLowerCase();
  // The old names too: "calcutta" finds Kolkata.
  const exact = (acronym: string) => Number(wanted !== "" && acronym.toLowerCase() === wanted);
  const found = zones
    .filter(({ id, name, acronym, offset }) =>
      `${name} ${id.replaceAll("_", " ")} ${acronym} ${offset}`.toLowerCase().includes(wanted),
    )
    // The acronym's own zones first: "est" is in Budapest too.
    .sort((a, b) => exact(b.acronym) - exact(a.acronym));
  return (
    <div className="space-y-2">
      <Input
        type="search"
        aria-label="Search time zones"
        placeholder="Search by city, acronym or UTC offset"
        autoFocus
        value={text}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key !== "Enter") return;
          e.preventDefault(); // doesn't schedule
          if (found[0]) onPick(found[0].id);
        }}
      />
      <ul aria-label="Time zones" className="h-64 overflow-y-auto">
        {found.map(({ id, name, acronym, offset, time }) => (
          <li key={id}>
            <button
              type="button"
              aria-pressed={id === zone}
              onClick={() => onPick(id)}
              className={cn(
                "flex w-full items-center justify-between gap-3 rounded-lg px-3 py-1.5 text-left text-sm outline-none hover:bg-accent focus-visible:ring-3 focus-visible:ring-ring/50 focus-visible:ring-inset",
                id === zone && "bg-accent font-medium",
              )}
            >
              <span>
                {name}
                {id === home && ", yours"}
              </span>
              <span className="shrink-0 font-normal text-muted-foreground tabular-nums">
                {acronym && `${acronym} · `}
                {offset} · {time}
              </span>
            </button>
          </li>
        ))}
        {found.length === 0 && (
          <li className="p-3 text-sm text-muted-foreground">No time zone found. Try a large city in the same zone.</li>
        )}
      </ul>
    </div>
  );
}
