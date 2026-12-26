"use client";

import { Console, SetupSteps, SignInClientPage, Step, Value } from "@/components/platform-sign-in";
import { RequirePlatformAdmin } from "@/components/require-platform-admin";
import type { PlatformSignInSettings } from "@/lib/types";

const APP_REGISTRATIONS = "https://entra.microsoft.com/#view/Microsoft_AAD_RegisteredApps/ApplicationsListBlade";
// Delegated: IMAP for reading, Graph for sending replies and saying which address signed in.
const PERMISSIONS = ["offline_access", "IMAP.AccessAsUser.All", "Mail.Send", "User.Read"];

function EntraSteps({ settings }: { settings: PlatformSignInSettings }) {
  return (
    <SetupSteps
      title="Set up in Microsoft Entra"
      description={
        <>
          Once, in the Microsoft Entra admin center of the organization that publishes Inbox Fairy. Steps 2 to 5 are
          pages of the app in <Console href={APP_REGISTRATIONS}>App registrations</Console>.
        </>
      }
    >
      <Step title="Register the app">
        <p>
          In App registrations, select New registration and name it Inbox Fairy. Under Supported account types, choose
          Accounts in any organizational directory (multitenant). Under Redirect URI, choose Web and add this, then
          select Register. Paste the Application (client) ID from its Overview page into the form above.
        </p>
        <Value label="Redirect URI" value={settings.redirect_uri} />
      </Step>
      <Step title="Branding & properties">
        <p>
          Add the logo, and these as the home page and privacy statement. People see them when Microsoft asks them to
          allow Inbox Fairy.
        </p>
        <Value label="Home page URL" value={settings.app_url} />
        <Value label="Privacy statement URL" value={`${settings.app_url}/privacy`} />
      </Step>
      <Step title="API permissions">
        <p>
          Select Add a permission, then Microsoft Graph and Delegated permissions, and add{" "}
          {PERMISSIONS.map((name, i) => (
            <span key={name}>
              <code className="rounded bg-muted px-1 py-0.5 font-mono text-xs text-foreground">{name}</code>
              {i < PERMISSIONS.length - 2 ? ", " : i === PERMISSIONS.length - 2 ? " and " : "."}
            </span>
          ))}{" "}
          People allow them when they first connect a mailbox, or their organization&apos;s admin approves them for
          everyone.
        </p>
      </Step>
      <Step title="Certificates & secrets">
        <p>
          Select New client secret and choose when it expires: 24 months at most. Copy its Value, not its Secret ID,
          while Microsoft shows it, and paste it into the form above. Before it expires, add a new secret and save it
          here: a new secret for the same app keeps mailboxes connected, an expired one stops them syncing.
        </p>
      </Step>
      <Step title="Publisher verification">
        <p>
          Under Branding & properties, add the Microsoft Partner Network ID of the organization that publishes Inbox
          Fairy. Until the publisher is verified, Microsoft shows the app as unverified, and many organizations let only
          their admin allow such apps: the Connect mailbox dialog gives customers the link their admin approves Inbox
          Fairy with.
        </p>
      </Step>
    </SetupSteps>
  );
}

export default function Page() {
  return (
    <RequirePlatformAdmin>
      <SignInClientPage provider="microsoft" steps={(settings) => <EntraSteps settings={settings} />} />
    </RequirePlatformAdmin>
  );
}
