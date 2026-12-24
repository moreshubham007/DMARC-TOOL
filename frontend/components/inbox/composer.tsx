"use client";

import { Paperclip, Send, Signature, Trash2, X } from "lucide-react";
import { useEffect, useEffectEvent, useRef, useState } from "react";
import { toast } from "sonner";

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
import { asWritten, MailEditor, useMailEditor } from "./editor";
import { fullDate, mailboxName } from "./reading-pane";

export type ComposeMode = "new" | "reply" | "all" | "forward";

const MB = 2 ** 20;
// The server's caps: Microsoft's API takes 4 MB at most, attachments base64-encoded.
const LIMIT = 25 * MB;
const MICROSOFT_LIMIT = 2 * MB;
const TITLES: Record<ComposeMode, string> = { new: "New email", reply: "Reply", all: "Reply all", forward: "Forward" };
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

const draftKey = (mode: ComposeMode, messageId: string | undefined) => `inbox-draft:${mode}:${messageId ?? "new"}`;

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
  onClose,
  onSent,
}: {
  mode: ComposeMode;
  message?: MailMessage; // a reply's or forward's
  mailboxes: Mailbox[]; // those mail can go from
  signatures: MailSignature[] | undefined; // undefined until loaded
  onSignatures: (accountId: string) => void;
  onClose: () => void;
  onSent: () => void;
}) {
  const key = draftKey(mode, message?.id);
  const [draft] = useState(() => readDraft(key));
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
  const [files, setFiles] = useState<File[]>([]);
  const [left, setLeft] = useState<string[]>([]); // the original's attachments not forwarded
  const [busy, setBusy] = useState(false);
  const [asking, setAsking] = useState(false); // whether to discard what was written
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

  const save = useEffectEvent(() => {
    if (!editor) return;
    if (!written()) return localStorage.removeItem(key);
    const kept: Draft = { from, to, cc, bcc, subject, html: editor.getHTML(), signature: signed.current };
    localStorage.setItem(key, JSON.stringify(kept));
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

  async function send() {
    if (busy || !editor) return;
    const bad = [...to, ...cc, ...bcc].find((r) => !isAddress(r.address));
    const problem =
      to.length + cc.length + bcc.length === 0
        ? "Add someone to send it to."
        : bad
          ? `"${bad.address}" isn't an email address.`
          : size > limit
            ? tooLarge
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
    setBusy(true);
    try {
      const { refused } = await api<{ refused: string[] }>("/inbox/send", { method: "POST", body: form });
      localStorage.removeItem(key);
      if (refused.length > 0) toast.warning(`Sent, but the mail server refused ${refused.join(", ")}.`);
      else toast.success("Sent.");
      onSent();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not send the message.");
      setBusy(false);
    }
  }

  const addFiles = (list: FileList | null) => list && setFiles((f) => [...f, ...Array.from(list)]);
  const field = (label: string, input: React.ReactNode) => (
    <>
      <span className="text-muted-foreground">{label}</span>
      {input}
    </>
  );
  return (
    <form
      aria-label={TITLES[mode]}
      className="space-y-3 border-b p-4"
      onSubmit={(e) => e.preventDefault()} // Send is a button: Enter in a field doesn't send
      onKeyDownCapture={(e) => {
        if ((e.ctrlKey || e.metaKey) && e.key === "Enter") {
          e.preventDefault(); // not a line break
          void send();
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
      <div className="flex flex-wrap items-center gap-1">
        <Button type="button" size="sm" onClick={() => void send()} disabled={busy} title="Send (Ctrl+Enter)">
          <Send aria-hidden />
          {busy ? "Sending…" : "Send"}
        </Button>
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
      <div className="grid grid-cols-[auto_1fr] items-center gap-x-3 gap-y-1.5 text-sm">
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
            <span className="truncate">{box ? mailboxName(box) : message?.mailbox}</span>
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
          <Input aria-label="Subject" value={subject} onChange={(e) => setSubject(e.target.value)} maxLength={998} className="h-8" />,
        )}
      </div>
      <MailEditor editor={editor} />
      {(originals.length > 0 || files.length > 0) && (
        <ul aria-label="Attachments" className="flex flex-wrap gap-2 text-sm">
          {originals.map((a) => (
            <li key={a.part}>
              <label className="flex items-center gap-1.5 rounded-md border px-2 py-1">
                <input
                  type="checkbox"
                  className="accent-primary"
                  checked={!left.includes(a.part)}
                  onChange={(e) => setLeft(e.target.checked ? left.filter((p) => p !== a.part) : [...left, a.part])}
                />
                {a.filename ?? "Attachment"}
                {a.size !== null && <span className="text-muted-foreground">{formatBytes(a.size)}</span>}
              </label>
            </li>
          ))}
          {files.map((f, i) => (
            <li key={`${f.name}:${i}`} className="flex items-center gap-1.5 rounded-md border py-1 pr-1 pl-2">
              <Paperclip className="size-3.5 text-muted-foreground" aria-hidden />
              {f.name}
              <span className="text-muted-foreground">{formatBytes(f.size)}</span>
              <Button
                type="button"
                variant="ghost"
                size="icon-sm"
                className="size-6"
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
          <div className="mt-2 max-h-60 overflow-y-auto rounded-md border bg-muted/40 p-3 text-xs break-words whitespace-pre-wrap">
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
