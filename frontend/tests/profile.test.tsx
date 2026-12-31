import { screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { expect, it } from "vitest";

import ProfilePage from "@/app/(app)/settings/profile/page";

import { fakeApi, me, renderWithAuth, resetNavigation } from "./utils";

it("keeps a time zone on the account, or follows the device again", async () => {
  resetNavigation("/settings/profile");
  const server = fakeApi();
  server.on("GET", "/auth/me", { json: me() });
  server.on("PATCH", "/auth/me", (body) => ({ json: me("owner", body as { time_zone: string | null }) }));
  renderWithAuth(<ProfilePage />);
  const user = userEvent.setup();

  expect(await screen.findByText(/It follows this device until you choose one/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: /^Time zone/ }));
  const first = () => within(screen.getByRole("list", { name: "Time zones" })).getAllByRole("button")[0];
  expect(first()).toHaveTextContent(/, yours/);
  await user.keyboard("utc+5:30");
  expect(screen.getByRole("button", { name: /^Kolkata \(Asia\).*IST · UTC\+5:30 · \d\d:\d\d$/ })).toBeInTheDocument();
  await user.clear(screen.getByRole("searchbox", { name: "Search time zones" }));
  await user.keyboard("jst");
  expect(first()).toHaveTextContent(/^Tokyo \(Asia\).*JST · UTC\+9/);
  await user.clear(screen.getByRole("searchbox", { name: "Search time zones" }));
  await user.keyboard("york{Enter}");
  expect(await screen.findByRole("button", { name: "Time zone: New York (America)" })).toBeInTheDocument();
  expect(screen.getByText(/It stays the same on every device/)).toBeInTheDocument();
  await user.click(screen.getByRole("button", { name: "Use my device's" }));
  expect(await screen.findByText(/It follows this device until you choose one/)).toBeInTheDocument();
  expect(server.calls.filter((c) => c.method === "PATCH").map((c) => c.body)).toEqual([
    { time_zone: "America/New_York" },
    { time_zone: null },
  ]);
});
