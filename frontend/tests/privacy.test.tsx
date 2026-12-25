import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import RegisterPage from "@/app/(auth)/register/page";
import PrivacyPage from "@/app/privacy/page";

import { fakeApi, renderWithAuth } from "./utils";

describe("privacy page", () => {
  it("lists every cookie and browser storage key the app uses", () => {
    render(<PrivacyPage />);
    expect(screen.getByRole("heading", { level: 1, name: "Privacy and cookies" })).toBeInTheDocument();
    // Backend defaults (core/config.py) and the frontend's own keys (next-themes, app-shell,
    // inbox/layout.ts, inbox/composer.tsx, app/(app)/ask/page.tsx).
    const names = ["dmarc_session", "dmarc_csrf", "theme", "sidebar-hidden", "inbox-layout", "inbox-draft:…", "ask-ai:…"];
    for (const name of names) {
      expect(screen.getByText(name)).toBeInTheDocument();
    }
  });

  it("carries the Limited Use statement Google requires for Gmail access", () => {
    render(<PrivacyPage />);
    expect(screen.getByText(/including the Limited Use requirements/)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Google API Services User Data Policy" })).toHaveAttribute(
      "href",
      "https://developers.google.com/terms/api-services-user-data-policy",
    );
  });

  it("is linked from the sign-up form", async () => {
    fakeApi().on("GET", "/auth/me", { status: 401, json: {} });
    renderWithAuth(<RegisterPage />);
    expect(await screen.findByRole("link", { name: "privacy and cookies policy" })).toHaveAttribute("href", "/privacy");
  });
});
