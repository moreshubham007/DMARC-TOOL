"use client";

import { ChevronDown, Flag, Keyboard, Mail, MailOpen, PanelsTopLeft, RefreshCw, Reply, ReplyAll } from "lucide-react";
import type { Ref } from "react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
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

import type { Density, InboxLayout, ReadingPanePosition } from "./layout";
import type { FlagChange } from "./message-list";
import type { ReplyMode } from "./reading-pane";

export type SearchScope = "folder" | "all";

export function Toolbar({
  target,
  canReply,
  canReplyAll,
  canChange,
  onReply,
  onChange,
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
  target: { seen: boolean; flagged: boolean } | undefined; // the message Read and Flag act on
  canReply: boolean;
  canReplyAll: boolean;
  canChange: boolean;
  onReply: (mode: ReplyMode) => void;
  onChange: (change: FlagChange) => void;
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
    <div className="flex flex-wrap items-center gap-1 border-b p-2">
      {canChange && (
        // Phones show these in the message itself.
        <div role="group" aria-label="Message actions" className="flex items-center gap-0.5 max-md:hidden">
          <Button variant="ghost" size="sm" disabled={!canReply} onClick={() => onReply("reply")}>
            <Reply aria-hidden />
            Reply
          </Button>
          <Button variant="ghost" size="sm" disabled={!canReplyAll} onClick={() => onReply("all")}>
            <ReplyAll aria-hidden />
            Reply all
          </Button>
          <Button variant="ghost" size="sm" disabled={!target} onClick={() => target && onChange({ seen: !target.seen })}>
            {target?.seen === false ? <MailOpen aria-hidden /> : <Mail aria-hidden />}
            {target?.seen === false ? "Mark read" : "Mark unread"}
          </Button>
          <Button
            variant="ghost"
            size="sm"
            disabled={!target}
            aria-pressed={target?.flagged ?? false}
            onClick={() => target && onChange({ flagged: !target.flagged })}
          >
            <Flag className={cn(target?.flagged && "fill-current text-status-critical")} aria-hidden />
            {target?.flagged ? "Unflag" : "Flag"}
          </Button>
        </div>
      )}
      <form
        role="search"
        className="flex min-w-0 flex-1 items-center gap-1 md:ml-auto md:max-w-md"
        onSubmit={(event) => {
          event.preventDefault();
          onSearch(String(new FormData(event.currentTarget).get("q") ?? "").trim());
        }}
      >
        <Input
          key={q} // shows the search in the URL whenever that changes
          ref={searchRef}
          name="q"
          type="search"
          defaultValue={q}
          placeholder="Search mail"
          aria-label="Search mail"
          onKeyDown={(e) => e.key === "Escape" && q && onSearch("")}
        />
        <Select value={scope} onValueChange={(v) => onScope(v as SearchScope)}>
          <SelectTrigger size="sm" aria-label="Search in" className="w-36 shrink-0">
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
  );
}
