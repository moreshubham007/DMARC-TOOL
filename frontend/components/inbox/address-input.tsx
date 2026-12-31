"use client";

import { X } from "lucide-react";
import { useEffect, useId, useRef, useState } from "react";

import { useApi } from "@/hooks/use-api";
import type { MailAddress } from "@/lib/types";
import { cn } from "@/lib/utils";

import { Avatar } from "./colors";

export interface Recipient {
  name: string | null;
  address: string;
}

const LOOKUP_DELAY_MS = 200;

/** Looks like an address mail can go to; the server checks it properly. */
export const isAddress = (address: string) => /^[^\s@<>,;"]+@[^\s@<>,;"]+\.[^\s@<>,;".]+$/.test(address);

/** People typed or pasted as "Priya Patel <priya@x.example>, ben@x.example; …". */
export function parseRecipients(text: string): Recipient[] {
  return (text.match(/(?:"[^"]*"|<[^>]*>|[^,;\n])+/g) ?? []).flatMap((part) => {
    const named = /^(.*?)\s*<([^<>]*)>$/.exec(part.trim());
    const name = named?.[1].replace(/^"(.*)"$/, "$1").trim();
    const address = (named ? named[2] : part).trim();
    return address ? [{ name: name || null, address }] : [];
  });
}

/** To, Cc or Bcc: each person a chip; names from earlier mail are offered while typing. */
export function AddressInput({
  label,
  value,
  onChange,
  autoFocus = false,
}: {
  label: string;
  value: Recipient[];
  onChange: (value: Recipient[]) => void;
  autoFocus?: boolean;
}) {
  const [text, setText] = useState("");
  const [lookup, setLookup] = useState("");
  const [open, setOpen] = useState(false);
  const [active, setActive] = useState(0);
  const input = useRef<HTMLInputElement>(null);
  const listId = useId();

  useEffect(() => {
    const timer = window.setTimeout(() => setLookup(text.trim()), LOOKUP_DELAY_MS);
    return () => window.clearTimeout(timer);
  }, [text]);
  const found = useApi<MailAddress[]>(lookup ? "/inbox/contacts" : null, { q: lookup });
  const taken = new Set(value.map((r) => r.address.toLowerCase()));
  const options =
    open && text.trim()
      ? (found.data ?? []).flatMap((c) =>
          c.address && !taken.has(c.address.toLowerCase()) ? [{ name: c.name, address: c.address }] : [],
        )
      : [];
  const current = Math.min(active, options.length - 1);

  function add(people: Recipient[]) {
    const seen = new Set(taken);
    const fresh = people.filter((r) => !seen.has(r.address.toLowerCase()) && seen.add(r.address.toLowerCase()));
    if (fresh.length > 0) onChange([...value, ...fresh]);
    setText("");
    setOpen(false);
    setActive(0);
  }
  const quoted = text.split('"').length % 2 === 0; // inside a "Last, First" name

  return (
    <div className="relative min-w-0 flex-1">
      <div
        className="flex min-h-8 flex-wrap items-center gap-1 rounded-md border px-1.5 py-1 focus-within:border-ring"
        onClick={() => input.current?.focus()}
      >
        {value.map((r, i) => {
          const bad = !isAddress(r.address);
          return (
            <span
              key={`${r.address}:${i}`}
              title={r.address}
              className={cn(
                "inline-flex max-w-full items-center gap-1 rounded-full bg-accent py-0.5 pr-1 pl-0.5 text-xs",
                bad && "bg-destructive/10 text-destructive line-through",
              )}
            >
              <Avatar name={r.name || r.address} address={r.address} className="size-5 text-[0.625rem]" />
              <span className="truncate">{r.name || r.address}</span>
              {bad && <span className="sr-only"> (not an email address)</span>}
              <button
                type="button"
                aria-label={`Remove ${r.name || r.address}`}
                className="rounded-full p-0.5 hover:bg-foreground/10"
                onClick={() => onChange(value.filter((_, j) => j !== i))}
              >
                <X className="size-3" aria-hidden />
              </button>
            </span>
          );
        })}
        <input
          ref={input}
          role="combobox"
          aria-label={label}
          aria-autocomplete="list"
          aria-expanded={options.length > 0}
          aria-controls={listId}
          aria-activedescendant={options.length > 0 ? `${listId}-${current}` : undefined}
          autoFocus={autoFocus}
          autoComplete="off"
          value={text}
          onChange={(e) => {
            setText(e.target.value);
            setOpen(true);
            setActive(0);
          }}
          onKeyDown={(e) => {
            if (options.length > 0 && (e.key === "ArrowDown" || e.key === "ArrowUp")) {
              e.preventDefault();
              setActive((current + (e.key === "ArrowDown" ? 1 : options.length - 1)) % options.length);
            } else if (options.length > 0 && (e.key === "Enter" || e.key === "Tab")) {
              e.preventDefault();
              add([options[current]]);
            } else if (text.trim() && (e.key === "Enter" || ((e.key === "," || e.key === ";") && !quoted))) {
              e.preventDefault();
              add(parseRecipients(text));
            } else if (e.key === "Backspace" && !text && value.length > 0) {
              onChange(value.slice(0, -1));
            } else if (e.key === "Escape" && options.length > 0) {
              e.preventDefault(); // closes the suggestions, not the message
              setOpen(false);
            }
          }}
          onPaste={(e) => {
            const pasted = e.clipboardData.getData("text");
            if (!/[,;\n]/.test(pasted)) return;
            e.preventDefault();
            add(parseRecipients(text + pasted));
          }}
          onBlur={() => (text.trim() ? add(parseRecipients(text)) : setOpen(false))}
          className="min-w-16 flex-1 bg-transparent px-1 text-sm outline-none"
        />
      </div>
      {options.length > 0 && (
        <ul
          id={listId}
          role="listbox"
          aria-label={`Suggestions for ${label}`}
          className="absolute top-full left-0 z-50 mt-1 w-full max-w-sm rounded-xl border bg-popover p-1 text-sm shadow-lg"
        >
          {options.map((c, i) => (
            <li
              key={c.address}
              id={`${listId}-${i}`}
              role="option"
              aria-selected={i === current}
              onMouseDown={(e) => {
                e.preventDefault(); // the field keeps its focus
                add([c]);
              }}
              className={cn("flex cursor-pointer items-center gap-2.5 rounded-lg px-2 py-1.5", i === current && "bg-accent")}
            >
              <Avatar name={c.name || c.address} address={c.address} className="size-7 text-xs" />
              <span className="min-w-0">
                <span className="block truncate">{c.name || c.address}</span>
                {c.name && <span className="block truncate text-xs text-muted-foreground">{c.address}</span>}
              </span>
            </li>
          ))}
        </ul>
      )}
    </div>
  );
}
