import { screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it } from "vitest";

import LoginPage from "@/app/(auth)/login/page";
import RegisterPage from "@/app/(auth)/register/page";
import { safeNext } from "@/components/form";
import { api } from "@/lib/api";

import { fakeApi, me, navigation, renderWithAuth, resetNavigation } from "./utils";

beforeEach(() => resetNavigation("/login"));

async function fillLogin(email: string, password: string) {
  const user = userEvent.setup();
  await user.type(screen.getByLabelText("Email"), email);
  await user.type(screen.getByLabelText("Password"), password);
  await user.click(screen.getByRole("button", { name: "Sign in" }));
}

describe("login", () => {
  it("signs in and goes to the requested page", async () => {
    resetNavigation("/login", "next=/reports");
    const server = fakeApi();
    server.on("GET", "/auth/me", { status: 401, json: { detail: "Sign in to continue." } });
    server.on("POST", "/auth/login", { json: me() });
    renderWithAuth(<LoginPage />);

    await fillLogin("owner@acme.example", "correct horse battery");
    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith("/reports"));
    const login = server.calls.find((c) => c.path === "/auth/login");
    expect(login?.body).toEqual({ email: "owner@acme.example", password: "correct horse battery" });
  });

  it("shows the server's error and stays on the page", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { status: 401, json: {} });
    server.on("POST", "/auth/login", { status: 401, json: { detail: "Incorrect email or password." } });
    renderWithAuth(<LoginPage />);

    await fillLogin("owner@acme.example", "wrong password!!");
    expect(await screen.findByRole("alert")).toHaveTextContent("Incorrect email or password.");
    expect(navigation.replace).not.toHaveBeenCalled();
  });

  it("never redirects off-site after login", () => {
    expect(safeNext("/domains/1")).toBe("/domains/1");
    expect(safeNext("//evil.example")).toBe("/dashboard");
    expect(safeNext("https://evil.example")).toBe("/dashboard");
    expect(safeNext("/\\evil.example")).toBe("/dashboard");
    expect(safeNext(null)).toBe("/dashboard");
  });
});

describe("registration", () => {
  it("submits the form and asks the user to check their email", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { status: 401, json: {} });
    server.on("POST", "/auth/register", {
      status: 202,
      json: { detail: "If the details are valid, we have sent you an email with the next step." },
    });
    renderWithAuth(<RegisterPage />);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Email"), "new@acme.example");
    await user.type(screen.getByLabelText("Password"), "a long enough password");
    await user.click(screen.getByRole("button", { name: "Create account" }));

    expect(await screen.findByText("Check your email")).toBeInTheDocument();
    const body = server.calls.find((c) => c.path === "/auth/register")?.body;
    expect(body).toMatchObject({ email: "new@acme.example", full_name: null });
    // The organization is named after verifying, not here.
    expect(body).not.toHaveProperty("organization_name");
    expect(screen.queryByLabelText("Organization name")).not.toBeInTheDocument();
  });

  it("shows validation errors from the API", async () => {
    const server = fakeApi();
    server.on("GET", "/auth/me", { status: 401, json: {} });
    server.on("POST", "/auth/register", {
      status: 400,
      json: { detail: "Password must be at least 12 characters." },
    });
    renderWithAuth(<RegisterPage />);
    const user = userEvent.setup();
    await user.type(screen.getByLabelText("Email"), "new@acme.example");
    await user.type(screen.getByLabelText("Password"), "short");
    await user.click(screen.getByRole("button", { name: "Create account" }));
    expect(await screen.findByRole("alert")).toHaveTextContent("at least 12 characters");
  });
});

describe("api client", () => {
  it("sends the CSRF cookie value on state-changing requests only", async () => {
    document.cookie = "dmarc_csrf=token-123; path=/";
    const server = fakeApi();
    server.on("POST", "/auth/logout", { status: 204 });
    server.on("GET", "/auth/me", { json: me() });
    const fetchMock = globalThis.fetch as unknown as { mock: { calls: [string, RequestInit][] } };

    await api("/auth/logout", { method: "POST" });
    await api("/auth/me");
    const [post, get] = fetchMock.mock.calls.map(([, init]) => init.headers as Record<string, string>);
    expect(post["X-CSRF-Token"]).toBe("token-123");
    expect(get["X-CSRF-Token"]).toBeUndefined();
    document.cookie = "dmarc_csrf=; expires=Thu, 01 Jan 1970 00:00:00 GMT; path=/";
  });
});
