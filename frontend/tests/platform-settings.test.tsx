import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import PlatformSettingsPage from "@/app/(platform)/platform/settings/page";

import { fakeApi, me, renderWithAuth, resetNavigation } from "./utils";

/** The page shows only to a signed-in platform admin. */
function adminApi() {
  const server = fakeApi();
  server.on("GET", "/auth/me", { json: { ...me(), user: { ...me().user, is_platform_admin: true } } });
  return server;
}

describe("platform settings", () => {
  beforeEach(() => resetNavigation("/platform/settings"));

  it("changes the reporting address after confirming, and lists the old one as still accepted", async () => {
    const server = adminApi();
    let current = "reports@old.example";
    let previous: string[] = [];
    server.on("GET", "/platform/reporting-address", () => ({ json: { current, previous } }));
    server.on("PUT", "/platform/reporting-address", (body) => {
      previous = [current];
      current = (body as { address: string }).address;
      return { json: { current, previous } };
    });
    renderWithAuth(<PlatformSettingsPage />);

    expect(await screen.findByText("reports@old.example")).toBeInTheDocument();
    expect(screen.getByText("None. The address has not been changed.")).toBeInTheDocument();

    const user = userEvent.setup();
    await user.type(screen.getByLabelText("New address"), "dmarc@new.example");
    await user.click(screen.getByRole("button", { name: "Change address" }));
    expect(screen.getByText(/\*\._report\._dmarc\.new\.example/)).toBeInTheDocument();
    await user.click(screen.getAllByRole("button", { name: "Change address" }).at(-1)!);

    expect(await screen.findByText("dmarc@new.example")).toBeInTheDocument();
    expect(screen.getByText("reports@old.example")).toBeInTheDocument(); // now under earlier addresses
    expect(server.calls.find((c) => c.method === "PUT")?.body).toEqual({ address: "dmarc@new.example" });
  });

  it("links to the mailbox sign-in pages", async () => {
    adminApi();
    renderWithAuth(<PlatformSettingsPage />);

    const google = await screen.findByRole("link", { name: /Google APIs/ });
    expect(google).toHaveAttribute("href", "/platform/settings/google");
    const microsoft = screen.getByRole("link", { name: /Microsoft Entra/ });
    expect(microsoft).toHaveAttribute("href", "/platform/settings/microsoft");
  });

  it("shows the server's reason when the address is refused", async () => {
    const server = adminApi();
    server.on("GET", "/platform/reporting-address", { json: { current: "reports@old.example", previous: [] } });
    server.on("PUT", "/platform/reporting-address", {
      status: 400,
      json: { detail: "Enter an address like reports@example.com." },
    });
    renderWithAuth(<PlatformSettingsPage />);

    const user = userEvent.setup();
    await user.type(await screen.findByLabelText("New address"), "nope");
    await user.click(screen.getByRole("button", { name: "Change address" }));
    await user.click(screen.getAllByRole("button", { name: "Change address" }).at(-1)!);

    expect(await screen.findByText("Enter an address like reports@example.com.")).toBeInTheDocument();
  });

  it("saves Inbox Fairy AI's own key over the environment's, then removes it", async () => {
    const server = adminApi();
    const fromEnvironment = {
      saved: false,
      environment_key: true,
      provider: "anthropic",
      model: "claude-sonnet-5-5",
      updated_at: null,
    };
    let ai: object = fromEnvironment;
    server.on("GET", "/platform/reporting-address", { json: { current: "reports@old.example", previous: [] } });
    server.on("GET", "/platform/ai", () => ({ json: ai }));
    server.on("PUT", "/platform/ai", (body) => {
      const { provider, model } = body as { provider: string; model: string };
      ai = { ...fromEnvironment, saved: true, provider, model, updated_at: "2026-12-25T10:00:00Z" };
      return { json: ai };
    });
    server.on("DELETE", "/platform/ai", () => ({ json: (ai = fromEnvironment) }));
    renderWithAuth(<PlatformSettingsPage />);
    const user = userEvent.setup();

    expect(await screen.findByText(/from the server's environment/)).toBeInTheDocument();
    await user.click(screen.getByRole("combobox", { name: "Provider" }));
    await user.click(await screen.findByRole("option", { name: "OpenAI" }));
    await user.type(screen.getByLabelText("Model"), "gpt-5");
    await user.type(screen.getByLabelText("API key"), "sk-panel");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText(/In use: OpenAI, model gpt-5, saved here on 25 Dec 2026/)).toBeInTheDocument();
    expect(server.calls.find((c) => c.method === "PUT")?.body).toEqual({
      provider: "openai",
      model: "gpt-5",
      api_key: "sk-panel",
    });
    expect(screen.getByLabelText("API key")).toHaveValue("");
    expect(screen.getByLabelText("API key")).toHaveAttribute("placeholder", "Saved. Leave empty to keep it.");

    await user.click(screen.getByRole("button", { name: "Remove saved key" }));
    expect(screen.getByText(/goes back to the key in the server's environment/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Remove key" }));
    expect(await screen.findByText(/from the server's environment/)).toBeInTheDocument();
    expect(server.calls.some((c) => c.method === "DELETE")).toBe(true);
  }, 15_000);

  it("tries a key without saving it, and shows a refused one", async () => {
    const server = adminApi();
    server.on("GET", "/platform/reporting-address", { json: { current: "reports@old.example", previous: [] } });
    server.on("GET", "/platform/ai", {
      json: { saved: false, environment_key: false, provider: null, model: null, updated_at: null },
    });
    server.on("POST", "/platform/ai/test", { json: { summary: "Wants a call on Tuesday.", label: "meeting_request" } });
    server.on("PUT", "/platform/ai", {
      status: 400,
      json: { detail: "The AI provider refused the API key: Incorrect API key" },
    });
    renderWithAuth(<PlatformSettingsPage />);
    const user = userEvent.setup();

    expect(await screen.findByText(/Not set up: organizations can only use AI with their own API keys/)).toBeInTheDocument();
    await user.type(screen.getByLabelText("API key"), "sk-try");
    await user.click(screen.getByRole("button", { name: "Test" }));
    expect(await screen.findByRole("status")).toHaveTextContent(
      "It works. Sample summary: Wants a call on Tuesday. (Meeting request)",
    );
    expect(server.calls.find((c) => c.method === "POST")?.body).toEqual({
      provider: "anthropic",
      model: "claude-sonnet-5-5",
      api_key: "sk-try",
    });

    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("The AI provider refused the API key: Incorrect API key")).toBeInTheDocument();
  }, 15_000);
});
