import { screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import AdminConsentPage from "@/app/(auth)/admin-consent/page";

import { fakeApi, renderWithAuth, resetNavigation } from "./utils";

describe("Microsoft 365 admin approval", () => {
  it.each([
    ["granted", "Inbox Fairy is approved for your organization."],
    ["declined", "Inbox Fairy wasn't approved: the request was cancelled."],
    ["failed", "Microsoft couldn't approve Inbox Fairy."],
    ["constructor", "Microsoft couldn't approve Inbox Fairy."], // only our own texts
  ])("says how it ended (%s), without an Inbox Fairy account", async (outcome, text) => {
    resetNavigation("/admin-consent", `outcome=${outcome}`);
    fakeApi().on("GET", "/auth/me", { status: 401, json: { detail: "Sign in to continue." } });
    renderWithAuth(<AdminConsentPage />);

    expect(await screen.findByText(new RegExp(`^${text.replace(/[.?]/g, "\\$&")}`))).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Go to Mailboxes" })).not.toBeInTheDocument();
  });
});
