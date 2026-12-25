import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import AskPage from "@/app/(app)/ask/page";

import { type FakeApi, fakeApi, me, renderWithAuth, resetNavigation } from "./utils";

beforeEach(() => {
  resetNavigation("/ask");
  sessionStorage.clear(); // the conversation is kept there
});

const FIRST = "How are my domains doing this month?";

function server(role: Parameters<typeof me>[0], insights = true) {
  const api = fakeApi();
  api.on("GET", "/auth/me", { json: me(role) });
  api.on("GET", "/ai/status", { json: { insights } });
  return api;
}

const asked = (api: FakeApi) => api.calls.filter((c) => c.method === "POST").map((c) => c.body);

describe("Ask AI", () => {
  it("asks a suggested question, then a typed one, with the conversation so far", async () => {
    const api = server("analyst");
    const answers = ["acme.example: 66.7% passed DMARC.", "One sender fails: 203.0.113.9."];
    api.on("POST", "/ai/ask", () => ({ json: { answer: answers.shift() } }));
    renderWithAuth(<AskPage />);
    const user = userEvent.setup();

    const suggestions = await screen.findByRole("list", { name: "Suggested questions" });
    await user.click(within(suggestions).getByRole("button", { name: FIRST }));
    const conversation = await screen.findByRole("list", { name: "Conversation" });
    await waitFor(() => expect(conversation).toHaveTextContent("acme.example: 66.7% passed DMARC."));
    expect(screen.queryByRole("list", { name: "Suggested questions" })).not.toBeInTheDocument();

    await user.type(screen.getByRole("textbox", { name: "Your question" }), "Which ones fail?{Enter}");
    expect(await screen.findByText("One sender fails: 203.0.113.9.")).toBeInTheDocument();
    expect(asked(api)).toEqual([
      { messages: [{ role: "user", content: FIRST }] },
      {
        messages: [
          { role: "user", content: FIRST },
          { role: "assistant", content: "acme.example: 66.7% passed DMARC." },
          { role: "user", content: "Which ones fail?" },
        ],
      },
    ]);
    expect(JSON.parse(sessionStorage.getItem("ask-ai:acme") ?? "[]")).toHaveLength(4);
  });

  it("puts the question back when it can't be answered", async () => {
    const api = server("owner");
    api.on("POST", "/ai/ask", { status: 503, json: { detail: "The AI provider is busy. Try again in a minute." } });
    renderWithAuth(<AskPage />);
    const user = userEvent.setup();

    const box = await screen.findByRole("textbox", { name: "Your question" });
    await user.type(box, "Why did{Shift>}{Enter}{/Shift}it fail?");
    expect(asked(api)).toEqual([]); // Shift+Enter only adds a line
    await user.click(screen.getByRole("button", { name: "Ask" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("The AI provider is busy. Try again in a minute.");
    expect(box).toHaveValue("Why did\nit fail?");
    expect(screen.getByRole("list", { name: "Suggested questions" })).toBeInTheDocument(); // nothing kept
  });

  it("keeps the conversation in this tab until a new one is started", async () => {
    sessionStorage.setItem(
      "ask-ai:acme",
      JSON.stringify([
        { role: "user", content: FIRST },
        { role: "assistant", content: "acme.example: 66.7% passed DMARC." },
      ]),
    );
    server("admin");
    renderWithAuth(<AskPage />);
    const user = userEvent.setup();

    const conversation = await screen.findByRole("list", { name: "Conversation" });
    expect(conversation).toHaveTextContent("acme.example: 66.7% passed DMARC.");
    await user.click(screen.getByRole("button", { name: "New conversation" }));

    expect(await screen.findByRole("list", { name: "Suggested questions" })).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New conversation" })).not.toBeInTheDocument();
    expect(sessionStorage.getItem("ask-ai:acme")).toBe("[]");
  });

  it("says who can turn it on while it is off", async () => {
    sessionStorage.setItem("ask-ai:acme", JSON.stringify([{ role: "user", content: FIRST }]));
    server("admin", false);
    renderWithAuth(<AskPage />);

    const link = await screen.findByRole("link", { name: "Turn them on in Settings → AI." });
    expect(link).toHaveAttribute("href", "/settings/ai");
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: "New conversation" })).not.toBeInTheDocument();
  });

  it("tells viewers who can ask", async () => {
    server("viewer");
    renderWithAuth(<AskPage />);

    expect(await screen.findByText("Analysts, admins and owners can ask questions.")).toBeInTheDocument();
    expect(screen.queryByRole("textbox")).not.toBeInTheDocument();
  });
});
