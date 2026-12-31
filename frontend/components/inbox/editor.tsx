"use client";

import { generateHTML, generateJSON } from "@tiptap/core";
import { Link } from "@tiptap/extension-link";
import { Placeholder } from "@tiptap/extensions";
import { type Editor, EditorContent, useEditor, useEditorState } from "@tiptap/react";
import { StarterKit } from "@tiptap/starter-kit";
import { Bold, Italic, Link2, List, ListOrdered, type LucideIcon, RemoveFormatting, Underline } from "lucide-react";
import { useState } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { cn } from "@/lib/utils";

/** What mail written in the inbox can hold. */
const SCHEMA = [
  StarterKit.configure({
    trailingNode: false, // the signature stays last, so changing From can swap it
    link: false, // below
  }),
  // Text typed at a link's end stays out of it, as in Outlook (autolink makes TipTap's links take it in).
  Link.extend({ inclusive: false }).configure({ openOnClick: false, defaultProtocol: "https" }),
];

/** `html` the way the editor writes it, so it can be found in what the editor holds. */
export function asWritten(html: string): string {
  return generateHTML(generateJSON(html, SCHEMA), SCHEMA);
}

export function useMailEditor({
  content,
  label,
  placeholder,
  autofocus = false,
}: {
  content: string; // HTML
  label: string;
  placeholder: string;
  autofocus?: "start" | false;
}) {
  return useEditor({
    extensions: [...SCHEMA, Placeholder.configure({ placeholder })],
    content,
    autofocus,
    immediatelyRender: false, // made after the first render, as server rendering needs
    editorProps: {
      attributes: {
        role: "textbox",
        "aria-multiline": "true",
        "aria-label": label,
        class: "mail-editor min-h-40 px-4 py-3 text-sm outline-none",
      },
    },
  });
}

/** A web address for what was typed: "example.com" is https, "ana@example.com" is mailto. */
function linkTo(typed: string): string {
  if (/^[a-z][a-z\d+.-]*:/i.test(typed)) return typed;
  return typed.includes("@") && !typed.includes("/") ? `mailto:${typed}` : `https://${typed}`;
}

export function MailEditor({ editor, className }: { editor: Editor | null; className?: string }) {
  // Ribbon mounts with the editor: useEditorState keeps the editor it started with until a transaction.
  if (!editor) return <div className={cn("min-h-52 rounded-2xl border bg-card", className)} />;
  return <Ribbon editor={editor} className={className} />;
}

/** Outlook's message ribbon, cut down: bold, italic, underline, lists, a link, clear formatting. */
function Ribbon({ editor, className }: { editor: Editor; className?: string }) {
  const marks = useEditorState({
    editor,
    selector: ({ editor: e }) => ({
      bold: e.isActive("bold"),
      italic: e.isActive("italic"),
      underline: e.isActive("underline"),
      bullets: e.isActive("bulletList"),
      numbers: e.isActive("orderedList"),
      link: e.isActive("link"),
    }),
  });
  const [link, setLink] = useState<string | null>(null); // the address being typed for a link

  const openLink = () => setLink((editor.getAttributes("link").href as string | undefined) ?? "");
  const applyLink = () => {
    const typed = link?.trim() ?? "";
    const chain = editor.chain().focus().extendMarkRange("link");
    if (!typed) chain.unsetLink().run();
    else if (editor.state.selection.empty && !marks.link) {
      chain.insertContent({ type: "text", text: typed, marks: [{ type: "link", attrs: { href: linkTo(typed) } }] }).run();
    } else chain.setLink({ href: linkTo(typed) }).run();
    setLink(null);
  };

  const button = (label: string, keys: string, Icon: LucideIcon, pressed: boolean | undefined, run: () => void) => (
    <Button
      type="button"
      variant="ghost"
      size="icon-sm"
      className="aria-pressed:bg-primary/15 aria-pressed:text-primary"
      aria-label={label}
      title={keys ? `${label} (${keys})` : label}
      aria-pressed={pressed}
      onMouseDown={(e) => e.preventDefault()} // the text stays selected
      onClick={run}
    >
      <Icon />
    </Button>
  );
  return (
    <div
      className={cn("overflow-hidden rounded-2xl border bg-card transition-shadow focus-within:border-ring focus-within:ring-3 focus-within:ring-ring/20", className)}
      onKeyDownCapture={(e) => {
        if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === "k") {
          e.preventDefault(); // the browser's search box otherwise
          openLink();
        }
      }}
    >
      <div role="group" aria-label="Formatting" className="flex flex-wrap items-center gap-0.5 border-b bg-muted/50 p-1.5">
        {button("Bold", "Ctrl+B", Bold, marks.bold, () => editor.chain().focus().toggleBold().run())}
        {button("Italic", "Ctrl+I", Italic, marks.italic, () => editor.chain().focus().toggleItalic().run())}
        {button("Underline", "Ctrl+U", Underline, marks.underline, () => editor.chain().focus().toggleUnderline().run())}
        {button("Bulleted list", "", List, marks.bullets, () => editor.chain().focus().toggleBulletList().run())}
        {button("Numbered list", "", ListOrdered, marks.numbers, () => editor.chain().focus().toggleOrderedList().run())}
        {button("Link", "Ctrl+K", Link2, marks.link, openLink)}
        {button("Clear formatting", "", RemoveFormatting, undefined, () =>
          editor.chain().focus().unsetAllMarks().clearNodes().run(),
        )}
      </div>
      {link !== null && (
        <div className="flex items-center gap-1 border-b p-1.5">
          <Input
            autoFocus
            aria-label="Link address"
            placeholder="https://example.com"
            value={link}
            onChange={(e) => setLink(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === "Enter") {
                e.preventDefault();
                applyLink();
              } else if (e.key === "Escape") {
                e.preventDefault(); // closes this, not the message
                setLink(null);
                editor.commands.focus();
              }
            }}
            className="h-8"
          />
          <Button type="button" size="sm" onClick={applyLink}>
            {link.trim() || !marks.link ? "Apply" : "Remove link"}
          </Button>
          <Button type="button" variant="ghost" size="sm" onClick={() => setLink(null)}>
            Cancel
          </Button>
        </div>
      )}
      <EditorContent editor={editor} />
    </div>
  );
}
