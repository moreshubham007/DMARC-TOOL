"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useMemo } from "react";

import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { useApi } from "@/hooks/use-api";
import { DEFAULT_DAYS, PERIOD_PRESETS, readFilters, type Filters } from "@/lib/filters";
import type { Domain } from "@/lib/types";

const ALL = "all";

/** Filters and page number live in the URL. Changing a filter resets the page. */
export function useFilters() {
  const params = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const filters = useMemo(() => readFilters(new URLSearchParams(params.toString())), [params]);
  const page = Math.max(1, Number(params.get("page")) || 1);

  const update = useCallback(
    (changes: Record<string, string | null>, { push = false } = {}) => {
      const next = new URLSearchParams(params.toString());
      for (const [key, value] of Object.entries(changes)) {
        if (value === null || value === "") next.delete(key);
        else next.set(key, value);
      }
      const qs = next.toString();
      router[push ? "push" : "replace"](qs ? `${pathname}?${qs}` : pathname, { scroll: false });
    },
    [params, pathname, router],
  );

  const setFilters = useCallback(
    (changes: Partial<Filters>) => {
      const days = changes.days ?? filters.days;
      const domainId = changes.domainId === undefined ? filters.domainId : changes.domainId;
      update({
        days: days === DEFAULT_DAYS ? null : String(days),
        domain: domainId,
        page: null,
      });
    },
    [filters, update],
  );

  const setPage = useCallback((p: number) => update({ page: p > 1 ? String(p) : null }), [update]);
  return { filters, setFilters, page, setPage, update, params };
}

/** One row of filters above the content: time range + domain. */
export function FilterBar({ children }: { children?: React.ReactNode }) {
  const { filters, setFilters } = useFilters();
  const domains = useApi<Domain[]>("/domains");

  return (
    <div className="flex flex-wrap items-center gap-2" role="group" aria-label="Filters">
      <Select
        value={String(filters.days)}
        onValueChange={(v) => setFilters({ days: Number(v) })}
      >
        <SelectTrigger className="w-40" aria-label="Time range">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {PERIOD_PRESETS.map((p) => (
            <SelectItem key={p.days} value={String(p.days)}>
              {p.label}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      <Select
        value={filters.domainId ?? ALL}
        onValueChange={(v) => setFilters({ domainId: v === ALL ? null : v })}
      >
        <SelectTrigger className="w-56" aria-label="Domain">
          <SelectValue placeholder="All domains" />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={ALL}>All domains</SelectItem>
          {(domains.data ?? []).map((d) => (
            <SelectItem key={d.id} value={d.id}>
              {d.domain_name}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {children}
      <span className="text-xs text-muted-foreground">Dates in UTC</span>
    </div>
  );
}
