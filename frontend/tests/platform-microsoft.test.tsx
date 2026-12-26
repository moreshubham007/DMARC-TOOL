import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import PlatformMicrosoftPage from "@/app/(platform)/platform/settings/microsoft/page";
import type { PlatformSignInSettings } from "@/lib/types";

import { fakeApi, me, renderWithAuth, resetNavigation } from "./utils";

const APP = "0f8fad5b-d9cb-469f-a165-70867728950e";
const OFF: PlatformSignInSettings = {
  saved: false,
  environment_client: false,
  client_id: null,
  redirect_uri: "https://app.example.com/api/v1/inbox/oauth/microsoft/callback",
  scope: "offline_access https://outlook.office.com/IMAP.AccessAsUser.All",
  app_url: "https://app.example.com",
  mailboxes: 0,
  updated_at: null,
};

describe("platform Microsoft Entra", () => {
  beforeEach(() => resetNavigation("/platform/settings/microsoft"));

  it("shows what to set up in Microsoft Entra, and saves the app once Microsoft accepts its secret", async () => {
    let settings = OFF;
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: { ...me(), user: { ...me().user, is_platform_admin: true } } });
    server.on("GET", "/platform/sign-in/microsoft", () => ({ json: settings }));
    let accepted = false;
    server.on("PUT", "/platform/sign-in/microsoft", () => {
      if (!accepted) {
        accepted = true; // the second try has the secret's Value
        return { status: 400, json: { detail: "Microsoft doesn't accept this client ID and secret." } };
      }
      settings = { ...OFF, saved: true, client_id: APP, updated_at: "2026-12-26T10:00:00Z" };
      return { json: settings };
    });
    renderWithAuth(<PlatformMicrosoftPage />);
    const user = userEvent.setup();

    expect(await screen.findByText(/Off: customers don't see Connect with Microsoft/)).toBeInTheDocument();
    for (const text of [OFF.redirect_uri, "https://app.example.com/privacy", "IMAP.AccessAsUser.All", "Mail.Send"]) {
      expect(screen.getByText(text)).toBeInTheDocument();
    }
    expect(screen.getByText(/Copy its Value, not its Secret ID/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Copy redirect URI" }));
    expect(await navigator.clipboard.readText()).toBe(OFF.redirect_uri);

    await user.type(screen.getByLabelText("Application (client) ID"), APP);
    await user.type(screen.getByLabelText("Client secret"), "the-secret-id");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText("Microsoft doesn't accept this client ID and secret.")).toBeInTheDocument();

    const secret = screen.getByLabelText("Client secret");
    await user.clear(secret);
    await user.type(secret, "the-value");
    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(await screen.findByText(new RegExp(`In use: ${APP}, saved here on 26 Dec 2026`))).toBeInTheDocument();
    expect(server.calls.filter((c) => c.method === "PUT").map((c) => c.body)).toEqual([
      { client_id: APP, client_secret: "the-secret-id" },
      { client_id: APP, client_secret: "the-value" },
    ]);
  }, 15_000);
});
