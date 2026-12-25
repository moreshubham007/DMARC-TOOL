import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import AiSettingsPage from "@/app/(app)/settings/ai/page";
import type { AiSettings } from "@/lib/types";

import { fakeApi, me, renderWithAuth, resetNavigation } from "./utils";

beforeEach(() => resetNavigation("/settings/ai"));

const PATH = "/organizations/current/ai-settings";
const OFF: AiSettings = {
  enabled: false,
  reply_summaries: true,
  insights: false,
  monthly_summary: false,
  mode: "platform",
  provider: null,
  model: null,
  has_key: false,
  platform_available: true,
  used_this_month: 0,
  monthly_limit: 100,
  resets_at: "2027-01-01T00:00:00Z",
};

const sent = (server: ReturnType<typeof fakeApi>, method: string) =>
  server.calls.filter((c) => c.method === method).map((c) => c.body);

describe("AI settings", () => {
  it("turns on Inbox Fairy AI and shows the month's usage", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("owner") });
    server.on("GET", PATH, { json: OFF });
    server.on("PUT", PATH, { json: { ...OFF, enabled: true } });
    renderWithAuth(<AiSettingsPage />);
    const user = userEvent.setup();

    await user.click(await screen.findByRole("combobox", { name: "AI" }));
    await user.click(await screen.findByRole("option", { name: "Inbox Fairy AI" }));
    expect(screen.getByText(/0 of 100 AI uses this month/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText("AI settings saved.")).toBeInTheDocument();
    expect(sent(server, "PUT")).toEqual([{ enabled: true, mode: "platform", reply_summaries: true, insights: false, monthly_summary: false }]);
  });

  it("tests and saves your own key, which is never shown again", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("admin") });
    server.on("GET", PATH, { json: { ...OFF, platform_available: false } });
    server.on("POST", `${PATH}/test`, {
      json: { summary: "Priya asks for a call.", label: "meeting_request" },
    });
    server.on("PUT", PATH, {
      json: { ...OFF, enabled: true, mode: "own", provider: "anthropic", model: "claude-sonnet-5-5", has_key: true },
    });
    renderWithAuth(<AiSettingsPage />);
    const user = userEvent.setup();

    expect(await screen.findByText("Inbox Fairy AI isn't set up on this server.")).toBeInTheDocument();
    await user.click(screen.getByRole("combobox", { name: "AI" }));
    expect(await screen.findByRole("option", { name: "Inbox Fairy AI" })).toHaveAttribute("aria-disabled", "true");
    await user.click(screen.getByRole("option", { name: "Your own API key" }));
    expect(screen.getByLabelText("Model")).toHaveValue("claude-sonnet-5-5");
    await user.type(screen.getByLabelText("API key"), "sk-test-123");
    await user.click(screen.getByRole("button", { name: "Test" }));

    expect(await screen.findByRole("status")).toHaveTextContent(
      "It works. Sample summary: Priya asks for a call. (Meeting request)",
    );
    const key = { provider: "anthropic", model: "claude-sonnet-5-5", api_key: "sk-test-123" };
    expect(sent(server, "POST")).toEqual([key]);

    await user.click(screen.getByRole("button", { name: "Save" }));
    const uses = { reply_summaries: true, insights: false, monthly_summary: false };
    await waitFor(() => expect(sent(server, "PUT")).toEqual([{ enabled: true, mode: "own", ...uses, ...key }]));
    // The form starts again from what was saved: the key is kept but not shown.
    await waitFor(() => expect(screen.getByLabelText("API key")).toHaveAttribute("placeholder", "Saved. Leave empty to keep it."));
    expect(screen.getByLabelText("API key")).toHaveValue("");
  }, 15_000);

  it("shows why a key was refused and keeps what was typed", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("owner") });
    server.on("GET", PATH, {
      json: { ...OFF, enabled: true, mode: "own", provider: "openai", model: "gpt-5", has_key: true },
    });
    server.on("PUT", PATH, { status: 400, json: { detail: "OpenAI refused the API key. Check it and try again." } });
    renderWithAuth(<AiSettingsPage />);
    const user = userEvent.setup();

    const key = await screen.findByLabelText("API key");
    expect(screen.getByLabelText("Model")).toHaveValue("gpt-5");
    await user.type(key, "sk-wrong");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByRole("alert")).toHaveTextContent("OpenAI refused the API key.");
    expect(key).toHaveValue("sk-wrong");
  });

  it("turns on explanations and the monthly email without reply summaries, but not nothing at all", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("owner") });
    server.on("GET", PATH, { json: { ...OFF, enabled: true } });
    server.on("PUT", PATH, { json: { ...OFF, enabled: true, reply_summaries: false, insights: true, monthly_summary: true } });
    renderWithAuth(<AiSettingsPage />);
    const user = userEvent.setup();

    const summaries = await screen.findByRole("checkbox", { name: /Reply summaries in the master inbox/ });
    const explanations = screen.getByRole("checkbox", { name: /Explanations of your DMARC data/ });
    const monthly = screen.getByRole("checkbox", { name: /A monthly summary email to owners and admins/ });
    expect(summaries).toBeChecked();
    expect(explanations).not.toBeChecked();
    expect(monthly).not.toBeChecked();
    expect(screen.getByText(/report numbers: sending IPs and their names/)).toBeInTheDocument();

    await user.click(summaries);
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("Choose what to use AI for, or turn it off.");
    expect(sent(server, "PUT")).toEqual([]);

    await user.click(explanations);
    await user.click(monthly);
    await user.click(screen.getByRole("button", { name: "Save" }));
    await waitFor(() =>
      expect(sent(server, "PUT")).toEqual([
        { enabled: true, mode: "platform", reply_summaries: false, insights: true, monthly_summary: true },
      ]),
    );
  });

  it("is for owners and admins only", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: me("analyst") });
    renderWithAuth(<AiSettingsPage />);

    expect(await screen.findByText("Only owners and admins can change AI settings.")).toBeInTheDocument();
    expect(server.calls.some((c) => c.path === PATH)).toBe(false);
  });
});
