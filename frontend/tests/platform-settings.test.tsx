import { screen } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import PlatformSettingsPage from "@/app/(platform)/platform/settings/page";

import { fakeApi, renderWithAuth, resetNavigation } from "./utils";

describe("platform settings", () => {
  beforeEach(() => resetNavigation("/platform/settings"));

  it("changes the reporting address after confirming, and lists the old one as still accepted", async () => {
    const server = fakeApi();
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

  it("shows the server's reason when the address is refused", async () => {
    const server = fakeApi();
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
});
