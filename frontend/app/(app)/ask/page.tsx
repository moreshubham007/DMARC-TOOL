"use client";

import { useEffect, useState } from "react";

import { AiOffNote } from "@/components/ai-explanation";
import { RequireOrg } from "@/components/app-shell";
import { useAuth } from "@/components/auth-provider";
import { ErrorState, LoadingState, PageHeader } from "@/components/states";
import { Button } from "@/components/ui/button";
import { Card, CardContent } from "@/components/ui/card";
import { Textarea } from "@/components/ui/textarea";
import { useApi } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import { can } from "@/lib/permissions";
import type { AiInsightsStatus, AskAnswer, ChatMessage, Role } from "@/lib/types";

const QUESTION_CHARS = 2000;
const MAX_MESSAGES = 20; // the API takes a conversation of at most 20 turns
const SUGGESTIONS = [
  "How are my domains doing this month?",
  "Which senders fail DMARC, and why?",
  "Is any domain ready for a stricter DMARC policy?",
  "What changed in the last week?",
];

function stored(key: string): ChatMessage[] {
  try {
    const saved = JSON.parse(sessionStorage.getItem(key) ?? "[]") as ChatMessage[];
    const valid =
      Array.isArray(saved) &&
      saved.every((m) => ["user", "assistant"].includes(m?.role) && typeof m.content === "string");
    return valid ? saved : [];
  } catch {
    return []; // edited or from an older version: start afresh
  }
}

/**
 * A conversation about the organization's DMARC data. Each question goes to the API with the
 * conversation so far, which is kept only in this tab (sessionStorage), per organization.
 */
function Conversation({ org, role }: { org: string; role: Role }) {
  const key = `ask-ai:${org}`;
  const status = useApi<AiInsightsStatus>("/ai/status");
  // Pages render only in the browser, after sign-in, so sessionStorage is there.
  const [messages, setMessages] = useState<ChatMessage[]>(() =>
    typeof window === "undefined" ? [] : stored(key),
  );
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  useEffect(() => sessionStorage.setItem(key, JSON.stringify(messages)), [key, messages]);
  const full = messages.length >= MAX_MESSAGES;
  const open = status.data?.insights === true && can.useAi(role);

  async function ask(text: string) {
    const asked = text.trim();
    if (!asked || busy || full) return;
    const sent: ChatMessage[] = [...messages, { role: "user", content: asked }];
    setMessages(sent);
    setQuestion("");
    setBusy(true);
    setError(null);
    try {
      const { answer } = await api<AskAnswer>("/ai/ask", { method: "POST", body: { messages: sent } });
      setMessages([...sent, { role: "assistant", content: answer }]);
    } catch (err) {
      setMessages(messages); // the question goes back in the box, to try again
      setQuestion(asked);
      setError(err instanceof ApiError ? err.message : "The question couldn't be answered. Try again.");
    } finally {
      setBusy(false);
    }
  }

  function startOver() {
    setMessages([]);
    setError(null);
  }

  return (
    <div className="max-w-3xl space-y-6">
      <PageHeader
        title="Ask AI"
        description="Ask about your domains, senders and reports. Answers come from this organization's data."
        actions={
          open &&
          messages.length > 0 && (
            <Button variant="outline" disabled={busy} onClick={startOver}>
              New conversation
            </Button>
          )
        }
      />
      <Card>
        <CardContent className="space-y-4">
          {status.error ? (
            <ErrorState error={status.error} onRetry={status.reload} />
          ) : status.loading ? (
            <LoadingState rows={3} label="Loading Ask AI" />
          ) : !status.data?.insights ? (
            <AiOffNote role={role} />
          ) : !can.useAi(role) ? (
            <p className="text-sm text-muted-foreground">Analysts, admins and owners can ask questions.</p>
          ) : (
            <>
              {messages.length === 0 ? (
                <div className="space-y-2">
                  <p className="text-sm text-muted-foreground">Try asking:</p>
                  <ul aria-label="Suggested questions" className="flex flex-wrap gap-2">
                    {SUGGESTIONS.map((suggestion) => (
                      <li key={suggestion}>
                        <Button variant="outline" size="sm" disabled={busy} onClick={() => void ask(suggestion)}>
                          {suggestion}
                        </Button>
                      </li>
                    ))}
                  </ul>
                </div>
              ) : (
                <ol aria-label="Conversation" className="space-y-4">
                  {messages.map((message, i) => (
                    <li
                      key={i}
                      className={
                        message.role === "user" ? "ml-auto w-fit max-w-[85%] rounded-lg bg-muted px-3 py-2" : "max-w-[85%]"
                      }
                    >
                      <p className="text-xs font-medium text-muted-foreground">
                        {message.role === "user" ? "You" : "AI"}
                      </p>
                      {/* Plain text: nothing the AI writes can be a link. */}
                      <p className="whitespace-pre-wrap text-sm">{message.content}</p>
                    </li>
                  ))}
                </ol>
              )}
              {busy && (
                <p role="status" className="text-sm text-muted-foreground">
                  Looking it up… This can take a minute.
                </p>
              )}
              {error && (
                <p role="alert" className="text-sm text-destructive">
                  {error}
                </p>
              )}
              {full ? (
                <p className="text-sm text-muted-foreground">
                  This conversation is as long as it can be. Start a new conversation to ask more.
                </p>
              ) : (
                <form
                  className="space-y-2"
                  onSubmit={(event) => {
                    event.preventDefault();
                    void ask(question);
                  }}
                >
                  <Textarea
                    aria-label="Your question"
                    placeholder="Ask about your DMARC data. Enter sends, Shift+Enter adds a line."
                    value={question}
                    maxLength={QUESTION_CHARS}
                    disabled={busy}
                    onChange={(event) => setQuestion(event.target.value)}
                    onKeyDown={(event) => {
                      if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
                        event.preventDefault();
                        void ask(question);
                      }
                    }}
                  />
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <p className="text-xs text-muted-foreground">
                      Written by AI, so answers may be inaccurate. Each question counts as one AI use.
                      The conversation is kept only in this tab.
                    </p>
                    <Button type="submit" disabled={busy || !question.trim()}>
                      Ask
                    </Button>
                  </div>
                </form>
              )}
            </>
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function AskPage() {
  const { currentOrg } = useAuth();
  if (!currentOrg) return null; // RequireOrg renders this only with an organization
  // Another organization's conversation starts afresh, from its own storage.
  return <Conversation key={currentOrg.slug} org={currentOrg.slug} role={currentOrg.role} />;
}

export default function Page() {
  return (
    <RequireOrg>
      <AskPage />
    </RequireOrg>
  );
}
