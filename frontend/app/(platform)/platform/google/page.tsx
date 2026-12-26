"use client";

import { Console, SetupSteps, SignInClientPage, Step, Value } from "@/components/platform-sign-in";
import { RequirePlatformAdmin } from "@/components/require-platform-admin";
import type { PlatformSignInSettings } from "@/lib/types";

function GoogleCloudSteps({ settings }: { settings: PlatformSignInSettings }) {
  return (
    <SetupSteps
      title="Set up in Google Cloud"
      description={
        <>
          Once, in the Google Cloud project that holds Inbox Fairy&apos;s sign-in. Steps 2 to 6 are pages of{" "}
          <Console href="https://console.cloud.google.com/auth/overview">Google Auth Platform</Console>.
        </>
      }
    >
      <Step title="Turn on the Gmail API">
        <p>
          Choose the project at the top of the console, open the{" "}
          <Console href="https://console.cloud.google.com/apis/library/gmail.googleapis.com">Gmail API</Console> and
          select Enable.
        </p>
      </Step>
      <Step title="Branding">
        <p>Enter the app name Inbox Fairy, a support email and the logo. Under App domain and Authorized domains:</p>
        <Value label="Home page" value={settings.app_url} />
        <Value label="Privacy policy" value={`${settings.app_url}/privacy`} />
        <Value label="Authorized domain" value={new URL(settings.app_url).hostname} />
      </Step>
      <Step title="Audience">
        <p>
          Choose External. While the app is in Testing, only the test users you add (up to 100) can sign in, and Google
          ends their sign-ins after 7 days. Select Publish app once it&apos;s verified.
        </p>
      </Step>
      <Step title="Data access">
        <p>
          Select Add or remove scopes and add this one by hand. Google calls it restricted: it reads and sends mail over
          IMAP and the Gmail API, so the app must pass Google&apos;s verification and a yearly security assessment
          before everyone can use it.
        </p>
        <Value label="Scope" value={settings.scope} />
      </Step>
      <Step title="Clients">
        <p>
          Select Create client, choose Web application, and add this under Authorized redirect URIs. Then paste the
          client ID and secret into the form above. Copy the secret while Google shows it: it may not show it again.
        </p>
        <Value label="Redirect URI" value={settings.redirect_uri} />
      </Step>
      <Step title="Verification">
        <p>
          Submit the app in Verification Center. Until it&apos;s verified, customers on Google Workspace can still
          connect if their admin trusts Inbox Fairy: the Connect mailbox dialog shows them how.
        </p>
      </Step>
    </SetupSteps>
  );
}

export default function Page() {
  return (
    <RequirePlatformAdmin>
      <SignInClientPage provider="google" steps={(settings) => <GoogleCloudSteps settings={settings} />} />
    </RequirePlatformAdmin>
  );
}
