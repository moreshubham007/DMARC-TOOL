import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import { AiExplanationCard } from "@/components/ai-explanation";
import type { Explanation, SenderExplanation } from "@/lib/types";

import { fakeApi, me, renderWithAuth, resetNavigation } from "./utils";

beforeEach(() => resetNavigation("/domains/d1"));

const DOMAIN_PATH = "/ai/explanations/domains/d1";
const SOURCE_PATH = "/ai/explanations/sources/203.0.113.9";
const EXPLAINED: Explanation = {
  content: {
    summary: "Two thirds of the mail passes DMARC.",
    issues: [
      {
        problem: "203.0.113.9 fails DMARC",
        cause: "It passes SPF for bulk.example, not for acme.example.",
        fix: "Set up a custom return path at the sending service.",
      },
    ],
    next_step: "Stay at p=none until it passes.",
  },
  period: { start: "2026-11-26", end: "2026-12-25" },
  provider: "anthropic",
  model: "claude-sonnet-5-5",
  created_at: "2026-12-25T10:20:00Z",
  created_by: "Olivia Owner",
};
const SENDER: Explanation<SenderExplanation> = {
  ...EXPLAINED,
  content: {
    verdict: "spoofing",
    summary: "Someone else sends as acme.example from this IP.",
    steps: ["Nothing to do: p=reject already blocks it."],
  },
};

function server(role: Parameters<typeof me>[0], insights: boolean) {
  const api = fakeApi();
  api.on("GET", "/auth/me", { json: me(role) });
  api.on("GET", "/ai/status", { json: { insights } });
  return api;
}

describe("AI explanation", () => {
  it("is explained on request, as plain text marked as AI", async () => {
    const api = server("analyst", true);
    api.on("GET", DOMAIN_PATH, { json: null });
    api.on("POST", DOMAIN_PATH, { json: EXPLAINED });
    renderWithAuth(<AiExplanationCard kind="domain" subject="d1" />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("button", { name: "Explain with AI" }));
    const section = await screen.findByRole("region", { name: "AI explanation" });
    expect(section).toHaveTextContent("Two thirds of the mail passes DMARC.");
    const issue = within(screen.getByRole("list", { name: "Issues" })).getByRole("listitem");
    expect(issue).toHaveTextContent("203.0.113.9 fails DMARC");
    expect(issue).toHaveTextContent("Likely cause: It passes SPF for bulk.example, not for acme.example.");
    expect(issue).toHaveTextContent("Fix: Set up a custom return path at the sending service.");
    expect(section).toHaveTextContent("Next step: Stay at p=none until it passes.");
    expect(section).toHaveTextContent(/Written by AI from the reports of .* so it may be inaccurate\. Asked by Olivia Owner/);
    expect(screen.getByRole("button", { name: "Explain again" })).toBeEnabled();
    expect(api.calls.filter((c) => c.method === "POST").map((c) => c.path)).toEqual([DOMAIN_PATH]);
  });

  it("shows why it couldn't explain, such as a used-up allowance", async () => {
    const api = server("owner", true);
    api.on("GET", DOMAIN_PATH, { json: EXPLAINED });
    api.on("POST", DOMAIN_PATH, {
      status: 429,
      json: { detail: "This month's AI uses are used up. They reset on 1 January." },
    });
    renderWithAuth(<AiExplanationCard kind="domain" subject="d1" />);
    const user = userEvent.setup();

    expect(await screen.findByText("Two thirds of the mail passes DMARC.")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Explain again" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("This month's AI uses are used up.");
    expect(screen.getByText("Two thirds of the mail passes DMARC.")).toBeInTheDocument(); // kept
  });

  it("lets viewers read a sender's explanation, but not ask for one", async () => {
    server("viewer", true).on("GET", SOURCE_PATH, { json: SENDER });
    renderWithAuth(<AiExplanationCard kind="source" subject="203.0.113.9" />);

    expect(await screen.findByText("Probably spoofing")).toBeInTheDocument();
    expect(screen.getByText("Someone else sends as acme.example from this IP.")).toBeInTheDocument();
    expect(within(screen.getByRole("list", { name: "Steps" })).getByRole("listitem")).toHaveTextContent(
      "Nothing to do: p=reject already blocks it.",
    );
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
  });

  it("tells viewers who can ask when there is nothing yet", async () => {
    server("viewer", true).on("GET", DOMAIN_PATH, { json: null });
    renderWithAuth(<AiExplanationCard kind="domain" subject="d1" />);

    expect(await screen.findByText("No explanation yet. Analysts, admins and owners can ask for one.")).toBeInTheDocument();
  });

  it("says who can turn it on while it is off", async () => {
    server("admin", false).on("GET", DOMAIN_PATH, { json: null });
    const view = renderWithAuth(<AiExplanationCard kind="domain" subject="d1" />);

    const link = await screen.findByRole("link", { name: "Turn them on in Settings → AI." });
    expect(link).toHaveAttribute("href", "/settings/ai");
    expect(screen.queryByRole("button")).not.toBeInTheDocument();
    view.unmount();

    server("analyst", false).on("GET", DOMAIN_PATH, { json: null });
    renderWithAuth(<AiExplanationCard kind="domain" subject="d1" />);
    await waitFor(() =>
      expect(screen.getByText(/An owner or admin can turn them on under Settings → AI\./)).toBeInTheDocument(),
    );
  });
});
