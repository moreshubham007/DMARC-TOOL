import { render, screen } from "@testing-library/react";
import { describe, expect, it } from "vitest";

import RegisterPage from "@/app/(auth)/register/page";
import PrivacyPage from "@/app/privacy/page";

import { fakeApi, renderWithAuth } from "./utils";

describe("privacy page", () => {
  it("lists every cookie and browser storage key the app uses", () => {
    render(<PrivacyPage />);
    expect(screen.getByRole("heading", { level: 1, name: "Privacy and cookies" })).toBeInTheDocument();
    // Backend defaults (core/config.py) and the frontend's own keys (next-themes, app-shell).
    for (const name of ["dmarc_session", "dmarc_csrf", "theme", "sidebar-hidden"]) {
      expect(screen.getByText(name)).toBeInTheDocument();
    }
  });

  it("is linked from the sign-up form", async () => {
    fakeApi().on("GET", "/auth/me", { status: 401, json: {} });
    renderWithAuth(<RegisterPage />);
    expect(await screen.findByRole("link", { name: "privacy and cookies policy" })).toHaveAttribute("href", "/privacy");
  });
});
