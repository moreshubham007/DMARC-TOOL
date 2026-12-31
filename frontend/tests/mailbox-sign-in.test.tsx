import { render, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

import MailboxSignInPage from "@/app/(auth)/mailbox-sign-in/page";
import { SIGN_IN_WINDOW } from "@/lib/mailbox-sign-in";

import { navigation, resetNavigation } from "./utils";

afterEach(() => {
  Reflect.deleteProperty(window, "closed"); // jsdom has none: a test gives it one
});

describe("where the sign-in window lands", () => {
  it("hands the outcome to the Mailboxes page and closes", async () => {
    resetNavigation("/mailbox-sign-in", "oauth=connected");
    const close = vi.spyOn(window, "close").mockImplementation(() => {
      Object.defineProperty(window, "closed", { value: true, configurable: true }); // as a browser does
    });
    const mailboxes = new BroadcastChannel(SIGN_IN_WINDOW);
    const received: unknown[] = [];
    mailboxes.onmessage = ({ data }: MessageEvent) => received.push(data);
    render(<MailboxSignInPage />);

    await waitFor(() => expect(received).toEqual(["connected"]));
    mailboxes.close();
    expect(close).toHaveBeenCalled();
    expect(navigation.replace).not.toHaveBeenCalled();
  });

  it("goes on to the Mailboxes page when the whole page came to sign in", async () => {
    resetNavigation("/mailbox-sign-in", "oauth=denied");
    vi.spyOn(window, "close").mockImplementation(() => {}); // not a window a script opened: it stays
    render(<MailboxSignInPage />);

    await waitFor(() => expect(navigation.replace).toHaveBeenCalledWith("/inbox/accounts?oauth=denied"));
  });
});
