"use client";

import { useState } from "react";

import { Dialog, DialogContent, DialogTrigger } from "@/components/ui/dialog";

/**
 * A dialog whose form mounts afresh on every open, so an edit always starts from the saved
 * values rather than from whatever was typed before Cancel.
 */
export function FormDialog({
  trigger,
  onSaved,
  children,
}: {
  trigger: React.ReactNode;
  onSaved: () => void;
  children: (saved: () => void) => React.ReactNode;
}) {
  const [open, setOpen] = useState(false);
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>{trigger}</DialogTrigger>
      <DialogContent className="max-h-[90dvh] overflow-y-auto">
        {children(() => {
          setOpen(false);
          onSaved();
        })}
      </DialogContent>
    </Dialog>
  );
}
