"use client";

import { Signature } from "lucide-react";
import { useEffect, useState } from "react";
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
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import { api, ApiError } from "@/lib/api";
import type { Mailbox, MailSignature } from "@/lib/types";

import { Avatar, senderColor, tint, TitleIcon } from "./colors";
import { MailEditor, useMailEditor } from "./editor";
import { mailboxName } from "./reading-pane";

function MailboxName({ box }: { box: Mailbox }) {
  return (
    <span className="flex min-w-0 items-center gap-2">
      <Avatar
        name={box.display_name ?? box.email_address}
        address={box.email_address}
        className="size-6 text-[0.6875rem]"
      />
      <span className="truncate">{mailboxName(box)}</span>
    </span>
  );
}

const SIGNATURE_LIMIT = 20 * 1024; // the server's

/** Outlook's signatures: the member's own, one for each mailbox they can send from. */
export function SignaturesDialog({
  mailboxes,
  signatures,
  first,
  onClose,
  onSaved,
}: {
  mailboxes: Mailbox[]; // those mail can go from
  signatures: MailSignature[];
  first: string; // the mailbox shown first
  onClose: () => void;
  onSaved: () => void;
}) {
  const saved = (id: string) => signatures.find((s) => s.account_id === id)?.html ?? "";
  const [shown, setShown] = useState(first);
  const [edits, setEdits] = useState<Record<string, string>>({}); // by mailbox, until saved
  const [busy, setBusy] = useState(false);
  const editor = useMailEditor({ content: saved(first), label: "Signature", placeholder: "Your name, role and phone" });

  useEffect(() => {
    if (!editor) return;
    const typed = () => setEdits((e) => ({ ...e, [shown]: editor.isEmpty ? "" : editor.getHTML() }));
    editor.on("update", typed);
    return () => {
      editor.off("update", typed);
    };
  }, [editor, shown]);

  function show(id: string) {
    setShown(id);
    editor?.commands.setContent(edits[id] ?? saved(id), { emitUpdate: false });
  }

  async function save() {
    const changed = Object.entries(edits).filter(([id, html]) => html !== saved(id));
    if (changed.some(([, html]) => html.length > SIGNATURE_LIMIT)) {
      toast.error("A signature can be 20 KB at most.");
      return;
    }
    setBusy(true);
    try {
      await Promise.all(changed.map(([id, html]) => api(`/inbox/signatures/${id}`, { method: "PUT", body: { html } })));
      toast.success(changed.length === 1 ? "Signature saved." : "Signatures saved.");
      onSaved();
      onClose();
    } catch (err) {
      toast.error(err instanceof ApiError ? err.message : "Could not save the signature.");
    } finally {
      setBusy(false);
    }
  }

  const color = senderColor(mailboxes.find((b) => b.id === shown)?.email_address ?? "");
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent
        className="sm:max-w-xl"
        style={{ backgroundImage: `linear-gradient(${tint(color, 14)}, transparent 9rem)` }}
      >
        <DialogHeader>
          <DialogTitle className="flex items-center gap-2.5 text-lg tracking-tight">
            <TitleIcon icon={Signature} color={color} />
            Signatures
          </DialogTitle>
          <DialogDescription>
            Added to the end of mail you write. They are yours: other members have their own.
          </DialogDescription>
        </DialogHeader>
        {mailboxes.length > 1 ? (
          <Select value={shown} onValueChange={show}>
            <SelectTrigger aria-label="Mailbox" className="w-full bg-card">
              <SelectValue />
            </SelectTrigger>
            <SelectContent>
              {mailboxes.map((b) => (
                <SelectItem key={b.id} value={b.id}>
                  <MailboxName box={b} />
                </SelectItem>
              ))}
            </SelectContent>
          </Select>
        ) : (
          <div className="text-sm">{mailboxes[0] && <MailboxName box={mailboxes[0]} />}</div>
        )}
        <MailEditor editor={editor} />
        <DialogFooter>
          <Button variant="outline" onClick={onClose}>
            Cancel
          </Button>
          <Button onClick={() => void save()} disabled={busy}>
            {busy ? "Saving…" : "Save"}
          </Button>
        </DialogFooter>
      </DialogContent>
    </Dialog>
  );
}
