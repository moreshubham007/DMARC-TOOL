"use client";

import {
  ChevronDown,
  Forward,
  type LucideIcon,
  MailPlus,
  Paperclip,
  Reply,
  ReplyAll,
  Send,
  Signature,
  Trash2,
  X,
} from "lucide-react";
import { useEffect, useEffectEvent, useRef, useState } from "react";
import { toast } from "sonner";

import { useTimeZone } from "@/components/time-zone";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogFooter,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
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
import { api, ApiError } from "@/lib/api";
import { formatBytes } from "@/lib/format";
import type { MailAddress, Mailbox, MailMessage, MailSignature } from "@/lib/types";
import { cn } from "@/lib/utils";

import { AddressInput, isAddress, type Recipient } from "./address-input";
import { Avatar, FileTile, senderColor, tint } from "./colors";
import { asWritten, MailEditor, useMailEditor } from "./editor";
import type { Outgoing } from "./outbox";
import { fullDate, mailboxName } from "./reading-pane";
import { dateIn, sendTimes, TimeDialog, zoneNote } from "./time-dialog";

export type ComposeMode = "new" | "reply" | "all" | "forward";

const MB = 2 ** 20;
// The server's caps: Microsoft's API takes 4 MB at most, attachments base64-encoded.
const LIMIT = 25 * MB;
const MICROSOFT_LIMIT = 2 * MB;
const TITLES: Record<ComposeMode, [string, LucideIcon]> = {
  new: ["New email", MailPlus],
  reply: ["Reply", Reply],
  all: ["Reply all", ReplyAll],
  forward: ["Forward", Forward],
};
const RE = /^\s*re\s*(\[\d+\])?\s*:/i;
const FW = /^\s*fwd?\s*(\[\d+\])?\s*:/i;

/** A reply's or forward's subject: one "Re:" or "Fw:" in front, however many came before. */
export function subjectFor(mode: ComposeMode, subject: string | null): string {
  const s = (subject ?? "").trim();
  if (mode === "new") return s;
  return (mode === "forward" ? FW : RE).test(s) ? s : `${mode === "forward" ? "Fw" : "Re"}: ${s}`;
}

const people = (list: MailAddress[]): Recipient[] =>
  list.flatMap((a) => (a.address ? [{ name: a.name, address: a.address }] : []));
const names = (list: MailAddress[]) =>
  list.map((a) => (a.name && a.address ? `${a.name} <${a.address}>` : a.address || a.name)).join("; ");

function FileName({ name, size }: { name: string; size: number | null }) {
  return (
    <span className="min-w-0">
      <span className="block max-w-52 truncate font-medium" title={name}>
        {name}
      </span>{" "}
      {size !== null && <span className="block text-xs text-muted-foreground">{formatBytes(size)}</span>}
    </span>
  );
}

/** What is kept in this browser while writing, until the mail is sent or discarded. Not files. */
interface Draft {
  from: string;
  to: Recipient[];
  cc: Recipient[];
  bcc: Recipient[];
  subject: string;
  html: string;
  signature: string; // the signature at the end of `html`, as the editor wrote it
}

/** All the composer holds, to open it again as it was. */
export interface Written {
  draft: Draft;
  files: File[];
  left: string[]; // the original's attachments not forwarded
}

export const draftKey = (mode: ComposeMode, messageId: string | null | undefined) => `inbox-draft:${mode}:${messageId ?? "new"}`;

function readDraft(key: string): Draft | null {
  try {
    const d = JSON.parse(localStorage.getItem(key) ?? "null") as Draft | null;
    const lists = d && [d.to, d.cc, d.bcc].every((l) => Array.isArray(l) && l.every((r) => typeof r?.address === "string"));
    return lists && [d.from, d.subject, d.html, d.signature].every((v) => typeof v === "string") ? d : null;
  } catch {
    return null; // edited or from an older version: start afresh
  }
}

/**
 * Outlook's message form: new mail, a reply, reply all or a forward of `message`. What is written
 * is kept in this browser as it is typed, so it comes back when the same form opens again.
 */
export function Composer({
  mode,
  message,
  mailboxes,
  signatures,
  onSignatures,
  restored,
  onClose,
  onSend,
  onScheduled,
}: {
  mode: ComposeMode;
  message?: MailMessage; // a reply's or forward's
  mailboxes: Mailbox[]; // those mail can go from
  signatures: MailSignature[] | undefined; // undefined until loaded
  onSignatures: (accountId: string) => void;
  restored?: Written; // mail taken back after Send
  onClose: () => void;
  onSend: (mail: Outgoing) => void;
  onScheduled: () => void;
}) {
  const { home } = useTimeZone();
  const key = draftKey(mode, message?.id);
  const [draft] = useState(() => restored?.draft ?? readDraft(key));
  const [initial] = useState(() => {
    const answer = mode === "reply" ? message?.reply_recipients : mode === "all" ? message?.reply_all_recipients : null;
    return { to: people(answer?.to ?? []), cc: people(answer?.cc ?? []), subject: subjectFor(mode, message?.subject ?? null) };
  });
  const [from, setFrom] = useState(
    message?.account_id ?? (mailboxes.some((b) => b.id === draft?.from) ? draft!.from : (mailboxes[0]?.id ?? "")),
  );
  const [to, setTo] = useState(draft?.to ?? initial.to);
  const [cc, setCc] = useState(draft?.cc ?? initial.cc);
  const [bcc, setBcc] = useState(draft?.bcc ?? []);
  const [showCc, setShowCc] = useState(cc.length > 0);
  const [showBcc, setShowBcc] = useState(bcc.length > 0);
  const [subject, setSubject] = useState(draft?.subject ?? initial.subject);
  const [files, setFiles] = useState<File[]>(restored?.files ?? []);
  const [left, setLeft] = useState<string[]>(restored?.left ?? []); // the original's attachments not forwarded
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false); // whether to discard what was written
  const [times, setTimes] = useState<ReturnType<typeof sendTimes>>([]); // offered when the menu opens
  const [picking, setPicking] = useState(false); // another time
  const signed = useRef(draft?.signature ?? ""); // the signature the text ends with
  const fileInput = useRef<HTMLInputElement>(null);
  const editor = useMailEditor({
    content: draft?.html ?? "<p></p>",
    label: "Message text",
    placeholder: "Write your message",
    autofocus: mode === "reply" || mode === "all" ? "start" : false, // new mail and forwards start at To
  });

  const box = mailboxes.find((b) => b.id === from);
  const limit = box?.provider === "microsoft" ? MICROSOFT_LIMIT : LIMIT;
  const originals = mode === "forward" ? (message?.attachments ?? []) : [];
  const forwarded = originals.filter((a) => !left.includes(a.part));
  const size = files.reduce((n, f) => n + f.size, 0) + forwarded.reduce((n, a) => n + (a.size ?? 0), 0);
  const tooLarge = `Attachments can be ${limit / MB} MB in all from this mailbox.`;

  // As in Outlook, the mailbox's signature ends the message, and changing From swaps it, unless
  // it was edited. Signatures load with the inbox, so they may come after the form opens.
  const signature = signatures?.find((s) => s.account_id === from)?.html ?? (signatures ? "" : null);
  useEffect(() => {
    if (!editor || signature === null) return;
    const next = signature && asWritten(signature);
    const html = editor.getHTML();
    if (next === signed.current || !html.endsWith(signed.current)) return;
    const { from: anchor, to: head } = editor.state.selection;
    editor
      .chain()
      .setContent(html.slice(0, html.length - signed.current.length) + next)
      .setTextSelection({ from: anchor, to: head })
      .run();
    signed.current = next;
  }, [editor, signature]);

  /** Anything written, apart from what the form opened with. */
  function written(): boolean {
    const html = editor?.getHTML() ?? "";
    const text = html.endsWith(signed.current) ? html.slice(0, html.length - signed.current.length) : html;
    return (
      files.length > 0 ||
      text.replaceAll("<p></p>", "") !== "" ||
      subject !== initial.subject ||
      JSON.stringify([to, cc, bcc]) !== JSON.stringify([initial.to, initial.cc, []])
    );
  }

  const current = (html: string): Draft => ({ from, to, cc, bcc, subject, html, signature: signed.current });
  const save = useEffectEvent(() => {
    if (!editor) return;
    if (!written()) return localStorage.removeItem(key);
    localStorage.setItem(key, JSON.stringify(current(editor.getHTML())));
  });
  useEffect(() => save(), [from, to, cc, bcc, subject, files]);
  useEffect(() => {
    if (!editor) return;
    const typed = () => save();
    editor.on("update", typed);
    return () => {
      editor.off("update", typed);
    };
  }, [editor]);

  const leaving = useEffectEvent((event: BeforeUnloadEvent) => {
    if (written()) event.preventDefault(); // the browser asks first: files aren't kept
  });
  useEffect(() => {
    const listener = (event: BeforeUnloadEvent) => leaving(event);
    window.addEventListener("beforeunload", listener);
    return () => window.removeEventListener("beforeunload", listener);
  }, []);

  function discard() {
    localStorage.removeItem(key);
    onClose();
  }

  /** The mail as the server takes it, or undefined once the user is told what is missing. */
  function finished(): FormData | undefined {
    if (busy || !editor) return;
    const bad = [...to, ...cc, ...bcc].find((r) => !isAddress(r.address));
    const problem =
      to.length + cc.length + bcc.length === 0
        ? "Add someone to send it to."
        : bad
          ? `"${bad.address}" isn't an email address.`
          : size > limit
            ? tooLarge
            : mode !== "forward" && files.length === 0 && !editor.getText().trim()
              ? "Write your message first." // the server says so too, but only after the time for Undo
              : null;
    if (problem) {
      toast.error(problem);
      return;
    }
    const form = new FormData();
    form.set(
      "payload",
      JSON.stringify({
        mode: mode === "all" ? "reply" : mode,
        account_id: mode === "new" ? from : undefined,
        message_id: message?.id,
        to,
        cc,
        bcc,
        subject,
        html: editor.getHTML().replaceAll("<p></p>", "<p><br></p>"), // an empty line stays one in mail
        forward_parts: forwarded.map((a) => a.part),
      }),
    );
    for (const file of files) form.append("files", file);
    return form;
  }

  function send() {
    const form = finished();
    if (!form || !editor) return;
    localStorage.removeItem(key);
    onSend({ mode, messageId: message?.id ?? null, form, written: { draft: current(editor.getHTML()), files, left } });
  }

  async function schedule(at: Date) {
    const form = finished();
    if (!form) return;
    form.set("send_at", at.toISOString());
    setBusy(true);
    try {
      await api("/inbox/scheduled", { method: "POST", body: form });
      localStorage.removeItem(key);
      toast.success(`Scheduled for ${dateIn(home, at)}.`);
      onScheduled();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not schedule the message.");
      setBusy(false);
    }
  }

  const addFiles = (list: FileList | null) => list && setFiles((f) => [...f, ...Array.from(list)]);
  const field = (label: string, input: React.ReactNode) => (
    <>
      <span className="text-xs font-medium text-muted-foreground">{label}</span>
      {input}
    </>
  );
  const [title, TitleIcon] = TITLES[mode];
  return (
    <form
      aria-label={title}
      className="space-y-3 border-b p-4"
      // A wash of the mailbox's colour, as an open message has its sender's.
      style={{
        background: `linear-gradient(${tint(senderColor(box?.email_address ?? ""), 14)}, transparent 10rem)`,
      }}
      onSubmit={(e) => e.preventDefault()} // Send is a button: Enter in a field doesn't send
      onKeyDownCapture={(e) => {
        if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
          e.preventDefault(); // not a line break
          send();
        }
      }}
      onKeyDown={(e) => {
        // Esc closes an empty form; fields that use Esc themselves prevent this.
        if (e.key === "Escape" && !e.defaultPrevented && e.currentTarget.contains(e.target as Node) && !written()) {
          e.preventDefault();
          onClose();
        }
      }}
      onDragOver={(e) => {
        if (!e.dataTransfer.types.includes("Files")) return;
        e.preventDefault();
        e.dataTransfer.dropEffect = "copy";
      }}
      onDrop={(e) => {
        if (e.dataTransfer.files.length === 0) return;
        e.preventDefault();
        addFiles(e.dataTransfer.files);
      }}
    >
      <p className="flex items-center gap-2.5 text-lg font-semibold tracking-tight">
        <span aria-hidden className="flex size-9 items-center justify-center rounded-xl bg-primary/15 text-primary">
          <TitleIcon className="size-4.5" />
        </span>
        {title}
      </p>
      <div className="flex flex-wrap items-center gap-1">
        <div className="mr-1 flex rounded-full shadow-md shadow-primary/25">
          <Button type="button" size="sm" className="rounded-l-full rounded-r-none pl-3.5" onClick={send} disabled={busy} title="Send (Ctrl+Enter)">
            <Send aria-hidden />
            {busy ? "Scheduling…" : "Send"}
          </Button>
          <DropdownMenu onOpenChange={(open) => open && setTimes(sendTimes(new Date(), home))}>
            <DropdownMenuTrigger asChild>
              <Button
                type="button"
                size="sm"
                className="rounded-l-none rounded-r-full border-l border-l-primary-foreground/30 pr-2.5 pl-1.5"
                disabled={busy}
                aria-label="Send later"
                title="Send later"
              >
                <ChevronDown aria-hidden />
              </Button>
            </DropdownMenuTrigger>
            <DropdownMenuContent align="start" className="w-auto">
              {times.map(([label, at]) => (
                <DropdownMenuItem key={label} onSelect={() => void schedule(at)}>
                  {label}
                  {zoneNote(home)}
                </DropdownMenuItem>
              ))}
              <DropdownMenuItem onSelect={() => setPicking(true)}>Pick date and time</DropdownMenuItem>
            </DropdownMenuContent>
          </DropdownMenu>
        </div>
        <Button type="button" variant="ghost" size="sm" onClick={() => fileInput.current?.click()}>
          <Paperclip aria-hidden />
          Attach files
        </Button>
        <Button type="button" variant="ghost" size="sm" onClick={() => onSignatures(from)} disabled={!from}>
          <Signature aria-hidden />
          Signature
        </Button>
        <Button
          type="button"
          variant="ghost"
          size="sm"
          className="ml-auto"
          onClick={() => (written() ? setAsking(true) : discard())}
          disabled={busy}
        >
          <Trash2 aria-hidden />
          Discard
        </Button>
        <input
          ref={fileInput}
          type="file"
          multiple
          hidden
          onChange={(e) => {
            addFiles(e.target.files);
            e.target.value = ""; // the same file can be chosen again
          }}
        />
      </div>
      <div className="grid grid-cols-[auto_1fr] items-center gap-x-3 gap-y-2 rounded-2xl border bg-card p-3 text-sm">
        {field(
          "From",
          mode === "new" && mailboxes.length > 1 ? (
            <Select value={from} onValueChange={setFrom}>
              <SelectTrigger size="sm" aria-label="From" className="w-full max-w-md">
                <SelectValue />
              </SelectTrigger>
              <SelectContent>
                {mailboxes.map((b) => (
                  <SelectItem key={b.id} value={b.id}>
                    {mailboxName(b)}
                  </SelectItem>
                ))}
              </SelectContent>
            </Select>
          ) : (
            <span className="flex min-w-0 items-center gap-2">
              {box && (
                <Avatar
                  name={box.display_name ?? box.email_address}
                  address={box.email_address}
                  className="size-6 text-[0.6875rem]"
                />
              )}
              <span className="truncate">{box ? mailboxName(box) : message?.mailbox}</span>
            </span>
          ),
        )}
        {field(
          "To",
          <div className="flex min-w-0 items-start gap-1">
            <AddressInput label="To" value={to} onChange={setTo} autoFocus={mode === "new" || mode === "forward"} />
            {!showCc && (
              <Button type="button" variant="ghost" size="sm" onClick={() => setShowCc(true)} aria-label="Add Cc">
                Cc
              </Button>
            )}
            {!showBcc && (
              <Button type="button" variant="ghost" size="sm" onClick={() => setShowBcc(true)} aria-label="Add Bcc">
                Bcc
              </Button>
            )}
          </div>,
        )}
        {showCc && field("Cc", <AddressInput label="Cc" value={cc} onChange={setCc} />)}
        {showBcc && field("Bcc", <AddressInput label="Bcc" value={bcc} onChange={setBcc} />)}
        {field(
          "Subject",
          <Input aria-label="Subject" value={subject} onChange={(e) => setSubject(e.target.value)} maxLength={998} className="h-8 font-medium" />,
        )}
      </div>
      <MailEditor editor={editor} className={cn(mode === "new" && "[&_.mail-editor]:min-h-52")} />
      {(originals.length > 0 || files.length > 0) && (
        <ul aria-label="Attachments" className="flex flex-wrap gap-2 text-sm">
          {originals.map((a) => (
            <li key={a.part}>
              <label
                className={cn(
                  "flex cursor-pointer items-center gap-2.5 rounded-xl border bg-card p-2 pr-3",
                  left.includes(a.part) && "opacity-60",
                )}
              >
                <input
                  type="checkbox"
                  className="accent-primary"
                  checked={!left.includes(a.part)}
                  onChange={(e) => setLeft(e.target.checked ? left.filter((p) => p !== a.part) : [...left, a.part])}
                />
                <FileTile type={a.content_type} />
                <FileName name={a.filename ?? "Attachment"} size={a.size} />
              </label>
            </li>
          ))}
          {files.map((f, i) => (
            <li key={`${f.name}:${i}`} className="flex items-center gap-2.5 rounded-xl border bg-card p-2">
              <FileTile type={f.type} />
              <FileName name={f.name} size={f.size} />
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                className="size-6 rounded-full"
                aria-label={`Remove ${f.name}`}
                onClick={() => setFiles(files.filter((_, j) => j !== i))}
              >
                <X />
              </Button>
            </li>
          ))}
        </ul>
      )}
      <p className={cn("text-xs text-muted-foreground", size > limit && "text-destructive")}>
        {size > limit ? tooLarge : `Attach up to ${limit / MB} MB in all, or drop files here.`}
      </p>
      {message && (
        <details className="text-sm">
          <summary className="cursor-pointer text-muted-foreground">Original message</summary>
          <div className="mt-2 max-h-60 overflow-y-auto rounded-xl border bg-muted/40 p-3 text-xs break-words whitespace-pre-wrap">
            {[
              `From: ${names([{ name: message.from_name, address: message.from_address }])}`,
              `Sent: ${fullDate(message.sent_at ?? message.received_at)}`,
              `To: ${names(message.to)}`,
              ...(message.cc.length > 0 ? [`Cc: ${names(message.cc)}`] : []),
              `Subject: ${message.subject ?? ""}`,
              "",
              message.body_text || message.snippet,
            ].join("\n")}
          </div>
        </details>
      )}
      {picking && (
        <TimeDialog
          first={sendTimes(new Date(), home)[0][1]}
          onPick={(at) => {
            setPicking(false);
            void schedule(at);
          }}
          onClose={() => setPicking(false)}
        />
      )}
      <Dialog open={asking} onOpenChange={setAsking}>
        <DialogContent>
          <DialogHeader>
            <DialogTitle>Discard this message?</DialogTitle>
            <DialogDescription>What you wrote isn&apos;t sent, and isn&apos;t kept.</DialogDescription>
          </DialogHeader>
          <DialogFooter>
            <Button variant="outline" onClick={() => setAsking(false)}>
              Keep writing
            </Button>
            <Button variant="destructive" onClick={discard}>
              Discard
            </Button>
          </DialogFooter>
        </DialogContent>
      </Dialog>
    </form>
  );
}
