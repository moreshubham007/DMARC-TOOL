import { RequireOrg } from "@/components/app-shell";

import Dashboard from "./dashboard";

export default function DashboardPage() {
  return (
    <RequireOrg>
      <Dashboard />
    </RequireOrg>
  );
}
