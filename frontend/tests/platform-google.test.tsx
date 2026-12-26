import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import PlatformGooglePage from "@/app/(platform)/platform/settings/google/page";
import type { PlatformSignInSettings } from "@/lib/types";

import { fakeApi, me, renderWithAuth, resetNavigation } from "./utils";

const CLIENT = "123-abc.apps.googleusercontent.com";
const FROM_ENVIRONMENT: PlatformSignInSettings = {
  saved: false,
  environment_client: true,
  client_id: "999-env.apps.googleusercontent.com",
  redirect_uri: "https://app.example.com/api/v1/inbox/oauth/google/callback",
  scope: "https://mail.google.com/",
  app_url: "https://app.example.com",
  mailboxes: 0,
  updated_at: null,
};

/** The page shows only to a signed-in platform admin. */
function adminApi(google: () => PlatformSignInSettings) {
  const server = fakeApi();
  server.on("GET", "/auth/me", {
    json: { ...me(), user: { ...me().user, is_platform_admin: true } },
  });
  server.on("GET", "/platform/sign-in/google", () => ({ json: google() }));
  return server;
}

describe("platform Google APIs", () => {
  beforeEach(() => resetNavigation("/platform/settings/google"));

  it("shows what to set up in Google Cloud, saves a client over the environment's, then removes it", async () => {
    let google = FROM_ENVIRONMENT;
    const server = adminApi(() => google);
    server.on("PUT", "/platform/sign-in/google", (body) => {
      google = {
        ...FROM_ENVIRONMENT,
        saved: true,
        client_id: (body as { client_id: string }).client_id,
        updated_at: "2026-12-26T10:00:00Z",
      };
      return { json: google };
    });
    server.on("DELETE", "/platform/sign-in/google", () => ({
      json: (google = FROM_ENVIRONMENT),
    }));
    renderWithAuth(<PlatformGooglePage />);
    const user = userEvent.setup();

    expect(await screen.findByText(/from the server's environment \(GOOGLE_OAUTH_\*\)/)).toBeInTheDocument();
    for (const value of [
      FROM_ENVIRONMENT.redirect_uri,
      "https://mail.google.com/",
      "https://app.example.com/privacy",
      "app.example.com",
    ]) {
      expect(screen.getByText(value)).toBeInTheDocument();
    }
    await user.click(screen.getByRole("button", { name: "Copy redirect URI" }));
    expect(await navigator.clipboard.readText()).toBe(FROM_ENVIRONMENT.redirect_uri);

    const id = screen.getByLabelText("Client ID");
    await user.clear(id);
    await user.type(id, ` ${CLIENT} `);
    await user.type(screen.getByLabelText("Client secret"), "GOCSPX-new");
    await user.click(screen.getByRole("button", { name: "Save" }));

    expect(await screen.findByText(/In use: 123-abc\.apps\.googleusercontent\.com, saved here on 26 Dec 2026/));
    expect(server.calls.find((c) => c.method === "PUT")?.body).toEqual({
      client_id: CLIENT,
      client_secret: "GOCSPX-new",
    });
    expect(screen.getByLabelText("Client secret")).toHaveValue("");
    expect(screen.getByLabelText("Client secret")).toHaveAttribute("placeholder", "Saved. Leave empty to keep it.");

    await user.click(screen.getByRole("button", { name: "Remove saved client" }));
    expect(screen.getByText(/goes back to the client in the server's environment/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Remove client" }));
    expect(await screen.findByText(/from the server's environment/)).toBeInTheDocument();
    expect(server.calls.some((c) => c.method === "DELETE")).toBe(true);
  }, 15_000);

  it("asks before a new client ID signs connected mailboxes out, and shows a refused client", async () => {
    const google = {
      ...FROM_ENVIRONMENT,
      saved: true,
      client_id: CLIENT,
      mailboxes: 3,
    };
    const server = adminApi(() => google);
    server.on("PUT", "/platform/sign-in/google", {
      status: 400,
      json: { detail: "Google doesn't know this client ID and secret." },
    });
    renderWithAuth(<PlatformGooglePage />);
    const user = userEvent.setup();

    expect(await screen.findByText(/3 Google mailboxes are connected/)).toBeInTheDocument();
    const id = screen.getByLabelText("Client ID");
    await user.clear(id);
    await user.type(id, "456-new.apps.googleusercontent.com{Enter}");
    expect(server.calls.some((c) => c.method === "PUT")).toBe(false); // Enter doesn't skip the question
    expect(screen.getByText(/With a new client ID, each must be reconnected/)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: "Save" }));
    expect(screen.getByText(/they stop syncing within an hour/)).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "Change client" }));
    expect(await screen.findByText("Google doesn't know this client ID and secret.")).toBeInTheDocument();
    expect(server.calls.find((c) => c.method === "PUT")?.body).toEqual({
      client_id: "456-new.apps.googleusercontent.com",
      client_secret: null,
    });
  }, 15_000);

  it("says when Google sign-in is off", async () => {
    adminApi(() => ({
      ...FROM_ENVIRONMENT,
      environment_client: false,
      client_id: null,
    }));
    renderWithAuth(<PlatformGooglePage />);

    expect(await screen.findByText(/Off: customers don't see Connect with Google/)).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Save" })).toBeDisabled();
    expect(screen.queryByRole("button", { name: "Remove saved client" })).not.toBeInTheDocument();
  });
});
