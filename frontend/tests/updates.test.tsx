import { screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import UpdatesPage from "@/app/(app)/updates/page";
import PlatformUpdatesPage from "@/app/(platform)/platform/updates/page";
import { AppShell, RequireOrg } from "@/components/app-shell";
import type { Announcement, AudienceMember, PlatformAnnouncement } from "@/lib/types";

import { fakeApi, me, renderWithAuth, resetNavigation } from "./utils";

const maintenance: Announcement = {
  id: "upd-1",
  title: "Maintenance on Saturday",
  body: "Down 02:00-03:00 UTC.",
  kind: "maintenance",
  created_at: "2026-12-05T10:00:00Z",
  acknowledged_at: null,
};

const feature: Announcement = {
  id: "upd-0",
  title: "PDF exports",
  body: "Export any report as PDF.",
  kind: "feature",
  created_at: "2026-12-01T10:00:00Z",
  acknowledged_at: "2026-12-02T09:00:00Z",
};

function column(name: string) {
  return within(screen.getByRole("region", { name: new RegExp(`^${name}`) }));
}

describe("updates board", () => {
  beforeEach(() => resetNavigation("/updates"));

  it("sorts updates into New and Acknowledged, and acknowledging moves one across", async () => {
    const server = fakeApi();
    let acknowledged = false;
    server.on("GET", "/auth/me", () => ({
      json: { ...me(), unacknowledged_updates: acknowledged ? 0 : 1 },
    }));
    server.on("GET", "/announcements", () => ({
      json: [
        { ...maintenance, acknowledged_at: acknowledged ? "2026-12-05T11:00:00Z" : null },
        feature,
      ],
    }));
    server.on("POST", "/announcements/upd-1/acknowledge", () => {
      acknowledged = true;
      return { json: { ...maintenance, acknowledged_at: "2026-12-05T11:00:00Z" } };
    });
    renderWithAuth(<UpdatesPage />);

    expect(await screen.findByText("Maintenance on Saturday")).toBeInTheDocument();
    expect(column("New").getByText("Maintenance on Saturday")).toBeInTheDocument();
    expect(column("New").getByText("Maintenance")).toBeInTheDocument(); // the type badge
    expect(column("Acknowledged").getByText("PDF exports")).toBeInTheDocument();

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Acknowledge Maintenance on Saturday" }));

    await waitFor(() =>
      expect(column("Acknowledged").getByText("Maintenance on Saturday")).toBeInTheDocument(),
    );
    expect(column("New").getByText("You're all caught up.")).toBeInTheDocument();
    // The session is reloaded so the nav count and banner drop to zero.
    expect(server.calls.filter((c) => c.path === "/auth/me").length).toBeGreaterThan(1);
  });
});

describe("app shell updates reminder", () => {
  const page = <p>page content</p>;

  it("shows the newest new update in a top bar and acknowledges it there", async () => {
    resetNavigation("/dashboard");
    const server = fakeApi();
    let acknowledged = false;
    server.on("GET", "/auth/me", () => ({
      json: { ...me(), unacknowledged_updates: acknowledged ? 1 : 2 },
    }));
    server.on("GET", "/announcements", () => ({
      json: [
        { ...maintenance, acknowledged_at: acknowledged ? "2026-12-05T11:00:00Z" : null },
        { ...feature, acknowledged_at: null },
      ],
    }));
    server.on("POST", "/announcements/upd-1/acknowledge", () => {
      acknowledged = true;
      return { json: { ...maintenance, acknowledged_at: "2026-12-05T11:00:00Z" } };
    });
    renderWithAuth(<AppShell><RequireOrg>{page}</RequireOrg></AppShell>);

    expect(await screen.findByRole("link", { name: "Updates 2 new" })).toHaveAttribute(
      "href",
      "/updates",
    );
    const bar = await screen.findByRole("region", { name: "Announcement" });
    expect(await within(bar).findByText("Maintenance: Maintenance on Saturday")).toBeInTheDocument();
    expect(within(bar).getByRole("link", { name: "1 more" })).toHaveAttribute("href", "/updates");

    const user = userEvent.setup();
    await user.click(within(bar).getByRole("button", { name: "Acknowledge Maintenance on Saturday" }));
    // The next new update takes its place, and the count drops.
    expect(
      await within(screen.getByRole("region", { name: "Announcement" })).findByText(
        "New feature: PDF exports",
      ),
    ).toBeInTheDocument();
    expect(await screen.findByRole("link", { name: "Updates 1 new" })).toBeInTheDocument();
  });

  it("shows no count or banner once everything is acknowledged", async () => {
    resetNavigation("/dashboard");
    fakeApi().on("GET", "/auth/me", { json: me() });
    renderWithAuth(<AppShell><RequireOrg>{page}</RequireOrg></AppShell>);

    expect(await screen.findByRole("link", { name: "Updates" })).toBeInTheDocument();
    expect(screen.queryByRole("region", { name: "Announcement" })).not.toBeInTheDocument();
  });
});

describe("platform updates page", () => {
  beforeEach(() => resetNavigation("/platform/updates"));

  const admin = { ...me(), user: { ...me().user, is_platform_admin: true } };
  const posted: PlatformAnnouncement = {
    id: "upd-1",
    title: "Maintenance on Saturday",
    body: "Down 02:00-03:00 UTC.",
    kind: "maintenance",
    created_at: "2026-12-05T10:00:00Z",
    acknowledged_count: 1,
    audience_count: 3,
  };
  const audience: AudienceMember[] = [
    { email: "a@acme.example", full_name: "Ann", acknowledged_at: "2026-12-05T11:00:00Z" },
    { email: "b@acme.example", full_name: null, acknowledged_at: null },
    { email: "c@beta.example", full_name: null, acknowledged_at: null },
  ];

  it("shows how many users acknowledged each update, and who", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin });
    server.on("GET", "/platform/announcements", { json: [posted] });
    server.on("GET", "/platform/announcements/upd-1/audience", { json: audience });
    renderWithAuth(<PlatformUpdatesPage />);

    expect(await screen.findByText("1 of 3")).toBeInTheDocument();
    expect(screen.getByRole("meter", { name: "Acknowledged" })).toHaveAttribute("aria-valuenow", "33");

    const user = userEvent.setup();
    await user.click(screen.getByRole("button", { name: "Who acknowledged Maintenance on Saturday" }));
    expect(await screen.findByText("Not acknowledged yet (2)")).toBeInTheDocument();
    expect(screen.getByText("Acknowledged (1)")).toBeInTheDocument();
    expect(screen.getByText("c@beta.example")).toBeInTheDocument();
  });

  it("posts an update with its title, type and message", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin });
    server.on("GET", "/platform/announcements", { json: [] });
    server.on("POST", "/platform/announcements", { status: 201, json: posted });
    renderWithAuth(<PlatformUpdatesPage />);

    const user = userEvent.setup();
    expect(await screen.findByText("No updates yet")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: "New update" }));
    await user.type(await screen.findByLabelText("Title"), "Maintenance on Saturday");
    await user.click(screen.getByRole("combobox", { name: "Type" }));
    await user.click(await screen.findByRole("option", { name: "Maintenance" }));
    await user.type(screen.getByLabelText("Message"), "Down 02:00-03:00 UTC.{Enter}Back by 03:00.");
    await user.click(screen.getByRole("button", { name: "Post update" }));

    await waitFor(() =>
      expect(server.calls.find((c) => c.method === "POST")?.body).toEqual({
        title: "Maintenance on Saturday",
        kind: "maintenance",
        body: "Down 02:00-03:00 UTC.\nBack by 03:00.",
      }),
    );
  }, 15_000);

  it("edits an update starting from what was posted, and deletes one", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { json: admin });
    server.on("GET", "/platform/announcements", { json: [posted] });
    server.on("PATCH", "/platform/announcements/upd-1", { json: posted });
    server.on("DELETE", "/platform/announcements/upd-1", { status: 204 });
    renderWithAuth(<PlatformUpdatesPage />);

    const user = userEvent.setup();
    await user.click(await screen.findByRole("button", { name: "Edit Maintenance on Saturday" }));
    const title = await screen.findByLabelText("Title");
    expect(title).toHaveValue("Maintenance on Saturday");
    expect(screen.getByLabelText("Message")).toHaveValue("Down 02:00-03:00 UTC.");
    await user.clear(title);
    await user.type(title, "Maintenance moved to Sunday");
    await user.click(screen.getByRole("button", { name: "Save changes" }));
    await waitFor(() =>
      expect(server.calls.find((c) => c.method === "PATCH")?.body).toEqual({
        title: "Maintenance moved to Sunday",
        kind: "maintenance",
        body: "Down 02:00-03:00 UTC.",
      }),
    );

    await user.click(screen.getByRole("button", { name: "Delete" }));
    await user.click(await screen.findByRole("button", { name: "Delete update" }));
    await waitFor(() =>
      expect(server.calls.some((c) => c.method === "DELETE" && c.path === "/platform/announcements/upd-1")).toBe(true),
    );
  }, 15_000);
});
