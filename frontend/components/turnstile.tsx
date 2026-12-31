"use client";

import { useEffect, useRef, useState } from "react";

interface TurnstileApi {
  render: (
    element: HTMLElement,
    options: {
      sitekey: string;
      theme: "light" | "dark";
      size: "flexible" | "compact";
      callback: (token: string) => void;
      "expired-callback": () => void;
      "error-callback": () => void;
      "unsupported-callback": () => void;
    },
  ) => string;
  remove: (widget: string) => void;
}

declare global {
  interface Window {
    turnstile?: TurnstileApi;
  }
}

// Cloudflare asks that this file is loaded from here, never from a copy.
const SCRIPT_SRC = "https://challenges.cloudflare.com/turnstile/v0/api.js?render=explicit";
let loading: Promise<TurnstileApi> | null = null;

function loadTurnstile(): Promise<TurnstileApi> {
  if (window.turnstile) return Promise.resolve(window.turnstile);
  loading ??= new Promise((resolve, reject) => {
    const script = document.createElement("script");
    script.src = SCRIPT_SRC;
    script.async = true;
    const fail = () => {
      loading = null; // allow a retry
      reject(new Error("Could not load Turnstile."));
    };
    script.onload = () => (window.turnstile ? resolve(window.turnstile) : fail());
    script.onerror = fail;
    document.body.appendChild(script);
  });
  return loading;
}

/**
 * Cloudflare's "are you human" check. `onToken` gets its pass (single use: remount for another),
 * null while there is none, or "" when the check can't run here. The API then decides, as it
 * knows whether Cloudflare is down.
 */
export function Turnstile({ siteKey, onToken }: { siteKey: string; onToken: (token: string | null) => void }) {
  const box = useRef<HTMLDivElement>(null);
  const [status, setStatus] = useState<"loading" | "shown" | "failed">("loading");

  useEffect(() => {
    let widget: string | undefined;
    let gone = false;
    let timer: number | undefined;
    // A blocked widget can stay silent. After 10 seconds the form works without a pass.
    const wait = () => {
      onToken(null);
      window.clearTimeout(timer);
      timer = window.setTimeout(() => onToken(""), 10_000);
    };
    const fail = () => {
      if (gone) return;
      window.clearTimeout(timer);
      setStatus("failed");
      onToken("");
    };
    wait();
    loadTurnstile()
      .then((turnstile) => {
        if (gone || !box.current) return;
        widget = turnstile.render(box.current, {
          sitekey: siteKey,
          theme: document.documentElement.classList.contains("dark") ? "dark" : "light",
          size: box.current.offsetWidth < 300 ? "compact" : "flexible", // flexible needs 300px
          callback: (token) => {
            window.clearTimeout(timer);
            setStatus("shown");
            onToken(token);
          },
          "expired-callback": wait, // it gets a new one by itself
          "error-callback": fail,
          "unsupported-callback": fail,
        });
        setStatus("shown");
      })
      .catch(fail);
    return () => {
      gone = true;
      window.clearTimeout(timer);
      if (widget) window.turnstile?.remove(widget);
    };
  }, [siteKey, onToken]);

  return (
    <div>
      <div ref={box} />
      {status !== "shown" && (
        <p role="status" className="text-xs text-muted-foreground">
          {status === "loading"
            ? "Loading the security check…"
            : "The security check couldn't run. If you can't sign up, pause your ad blocker for this page and reload it."}
        </p>
      )}
    </div>
  );
}
