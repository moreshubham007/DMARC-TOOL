"use client";

import { ChevronDown, Forward, Keyboard, MailPlus, PanelsTopLeft, RefreshCw, Reply, ReplyAll, Search, Signature } from "lucide-react";
import type { Ref } from "react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuCheckboxItem,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuLabel,
  DropdownMenuRadioGroup,
  DropdownMenuRadioItem,
  DropdownMenuSeparator,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Input } from "@/components/ui/input";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { cn } from "@/lib/utils";

import type { ComposeMode } from "./composer";
import type { Density, InboxLayout, ReadingPanePosition } from "./layout";
import { type ActionChoice, ActionButtons, type ActionEntry } from "./mail-actions";

export type SearchScope = "folder" | "all";

export function Toolbar({
  entries,
  onAction,
  canWrite,
  canReply,
  canReplyAll,
  canForward,
  canChange,
  onCompose,
  onSignatures,
  q,
  scope,
  onSearch,
  onScope,
  searchRef,
  layout,
  onLayout,
  checking,
  onSync,
  onHelp,
}: {
  entries: ActionEntry[]; // for the open or selected messages
  onAction: (choice: ActionChoice) => void;
  canWrite: boolean; // some mailbox can send
  canReply: boolean;
  canReplyAll: boolean;
  canForward: boolean;
  canChange: boolean;
  onCompose: (mode: ComposeMode) => void;
  onSignatures?: () => void;
  q: string;
  scope: SearchScope;
  onSearch: (q: string) => void;
  onScope: (scope: SearchScope) => void;
  searchRef: Ref<HTMLInputElement>;
  layout: InboxLayout;
  onLayout: (changes: Partial<InboxLayout>) => void;
  checking: boolean;
  onSync: () => void;
  onHelp: () => void;
}) {
  return (
    <div className="border-b bg-linear-to-r from-primary/8 via-transparent to-(--metric-pink)/8">
      <div className="flex items-center gap-1 p-2">
        {canWrite && (
          <Button
            size="sm"
            className="rounded-full shadow-md shadow-primary/25 md:h-9 md:px-4"
            onClick={() => onCompose("new")}
            title="New email (N)"
          >
            <MailPlus aria-hidden />
            <span className="max-md:sr-only">New email</span> {/* phones keep the room for search */}
          </Button>
        )}
        <form
          role="search"
          className="mx-auto flex min-w-0 flex-1 items-center gap-1 md:max-w-2xl md:px-4"
          onSubmit={(event) => {
            event.preventDefault();
            onSearch(String(new FormData(event.currentTarget).get("q") ?? "").trim());
          }}
        >
          <div className="relative min-w-0 flex-1">
            <Search className="max-md:hidden pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-muted-foreground" aria-hidden />
            <Input
              key={q} // shows the search in the URL whenever that changes
              ref={searchRef}
              name="q"
              type="search"
              className="rounded-full bg-card md:h-10 md:pl-9"
              defaultValue={q}
              placeholder="Search mail"
              aria-label="Search mail"
              onKeyDown={(e) => e.key === "Escape" && q && onSearch("")}
            />
          </div>
          <Select value={scope} onValueChange={(v) => onScope(v as SearchScope)}>
            <SelectTrigger size="sm" aria-label="Search in" className="w-36 shrink-0 bg-card data-[size=sm]:rounded-full">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              <SelectItem value="folder">Current folder</SelectItem>
              <SelectItem value="all">All mailboxes</SelectItem>
            </SelectContent>
          </Select>
        </form>
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="ghost" size="sm" className="max-md:hidden">
              <PanelsTopLeft aria-hidden />
              View
              <ChevronDown aria-hidden />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="end">
            <DropdownMenuLabel>Reading pane</DropdownMenuLabel>
            <DropdownMenuRadioGroup value={layout.pane} onValueChange={(v) => onLayout({ pane: v as ReadingPanePosition })}>
              <DropdownMenuRadioItem value="right">Right</DropdownMenuRadioItem>
              <DropdownMenuRadioItem value="bottom">Bottom</DropdownMenuRadioItem>
              <DropdownMenuRadioItem value="off">Off</DropdownMenuRadioItem>
            </DropdownMenuRadioGroup>
            <DropdownMenuSeparator />
            <DropdownMenuLabel>Density</DropdownMenuLabel>
            <DropdownMenuRadioGroup value={layout.density} onValueChange={(v) => onLayout({ density: v as Density })}>
              <DropdownMenuRadioItem value="comfortable">Comfortable</DropdownMenuRadioItem>
              <DropdownMenuRadioItem value="compact">Compact</DropdownMenuRadioItem>
            </DropdownMenuRadioGroup>
            <DropdownMenuSeparator />
            <DropdownMenuCheckboxItem
              checked={layout.conversations}
              onCheckedChange={(conversations) => onLayout({ conversations })}
            >
              Show as conversations
            </DropdownMenuCheckboxItem>
            {onSignatures && (
              <>
                <DropdownMenuSeparator />
                <DropdownMenuItem onSelect={onSignatures}>
                  <Signature aria-hidden />
                  Signatures…
                </DropdownMenuItem>
              </>
            )}
          </DropdownMenuContent>
        </DropdownMenu>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label="Check for new mail"
          title="Check for new mail (F9)"
          disabled={checking}
          onClick={onSync}
        >
          <RefreshCw className={cn(checking && "animate-spin")} />
        </Button>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label="Keyboard shortcuts"
          title="Keyboard shortcuts (?)"
          className="max-md:hidden"
          onClick={onHelp}
        >
          <Keyboard />
        </Button>
      </div>
      {canChange && (
        // Phones show these in the message itself.
        <div role="group" aria-label="Message actions" className="flex items-center gap-0.5 border-t px-2 py-1 max-md:hidden">
          <Button variant="ghost" size="sm" disabled={!canReply} onClick={() => onCompose("reply")} title="Reply">
            <Reply aria-hidden />
            <span className="max-xl:sr-only">Reply</span>
          </Button>
          <Button variant="ghost" size="sm" disabled={!canReplyAll} onClick={() => onCompose("all")} title="Reply all">
            <ReplyAll aria-hidden />
            <span className="max-xl:sr-only">Reply all</span>
          </Button>
          <Button variant="ghost" size="sm" disabled={!canForward} onClick={() => onCompose("forward")} title="Forward">
            <Forward aria-hidden />
            <span className="max-xl:sr-only">Forward</span>
          </Button>
          <ActionButtons entries={entries} onAction={onAction} />
        </div>
      )}
    </div>
  );
}
