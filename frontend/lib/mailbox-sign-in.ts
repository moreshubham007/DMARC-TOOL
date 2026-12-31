// A sign-in with Google or Microsoft opens in a window of this name. The API's callback sends that
// window to /mailbox-sign-in, which hands the outcome to the Mailboxes page on a BroadcastChannel of
// the same name. Not through window.opener: Google's pages can cut it (Cross-Origin-Opener-Policy).
export const SIGN_IN_WINDOW = "inbox-fairy-sign-in";
