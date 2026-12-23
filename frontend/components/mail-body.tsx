"use client";

// Mail is untrusted. The server already removed scripts, forms and event handlers (nh3);
// this is the second wall. The iframe is sandboxed without scripts or same-origin access,
// and its own policy loads no remote content (tracking pixels included) until the reader
// asks for images.
const REMOTE_IMAGE = /\bsrc\s*=\s*["']?\s*https?:|url\(\s*["']?\s*https?:/i;

export function hasRemoteImages(html: string): boolean {
  return REMOTE_IMAGE.test(html);
}

export function mailDocument(html: string, showImages: boolean): string {
  const images = showImages ? "data: https: http:" : "data:";
  const policy = `default-src 'none'; img-src ${images}; style-src 'unsafe-inline'; font-src data:`;
  return (
    `<!doctype html><html><head><meta charset="utf-8">` +
    `<meta http-equiv="Content-Security-Policy" content="${policy}">` +
    `<meta name="referrer" content="no-referrer"><base target="_blank">` +
    `<style>body{margin:0;padding:16px;font:14px/1.5 system-ui,sans-serif;color:#111;` +
    `background:#fff;overflow-wrap:anywhere}img{max-width:100%;height:auto}</style>` +
    `</head><body>${html}</body></html>`
  );
}

export function MailBody({ html, showImages }: { html: string; showImages: boolean }) {
  return (
    <iframe
      title="Message"
      sandbox="allow-popups allow-popups-to-escape-sandbox"
      srcDoc={mailDocument(html, showImages)}
      className="h-full min-h-96 w-full rounded-md border bg-white"
    />
  );
}
