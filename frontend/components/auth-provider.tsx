"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";

import { clearApiCache } from "@/hooks/use-api";
import { api, ApiError } from "@/lib/api";
import type { Me, OrganizationSummary } from "@/lib/types";

type Status = "loading" | "authenticated" | "anonymous" | "error";

interface AuthValue {
  status: Status;
  me: Me | null;
  currentOrg: OrganizationSummary | null;
  refresh: () => Promise<Me | null>;
  setMe: (me: Me) => void;
  logout: () => Promise<void>;
  switchOrganization: (slug: string) => Promise<void>;
}

const AuthContext = createContext<AuthValue | null>(null);

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [me, setMeState] = useState<Me | null>(null);
  const [status, setStatus] = useState<Status>("loading");

  const identity = useRef<string | null>(null);
  const setMe = useCallback((value: Me) => {
    // Cached API responses belong to one user in one organization.
    const next = `${value.user.email}:${value.current_organization ?? ""}`;
    if (identity.current !== next) clearApiCache();
    identity.current = next;
    setMeState(value);
    setStatus("authenticated");
  }, []);

  const refresh = useCallback(async () => {
    try {
      const value = await api<Me>("/auth/me");
      setMe(value);
      return value;
    } catch (error) {
      clearApiCache();
      identity.current = null;
      setMeState(null);
      setStatus(error instanceof ApiError && error.status === 401 ? "anonymous" : "error");
      return null;
    }
  }, [setMe]);

  useEffect(() => {
    // Initial session check; state is only set from the async callbacks.
    let cancelled = false;
    api<Me>("/auth/me")
      .then((value) => {
        if (!cancelled) setMe(value);
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        setStatus(error instanceof ApiError && error.status === 401 ? "anonymous" : "error");
      });
    return () => {
      cancelled = true;
    };
  }, [setMe]);

  const logout = useCallback(async () => {
    try {
      await api("/auth/logout", { method: "POST" });
    } finally {
      clearApiCache();
      identity.current = null;
      setMeState(null);
      setStatus("anonymous");
    }
  }, []);

  const switchOrganization = useCallback(
    async (slug: string) => {
      await api("/organizations/current", { method: "POST", body: { slug } });
      await refresh();
    },
    [refresh],
  );

  const value = useMemo<AuthValue>(() => {
    const currentOrg =
      me?.organizations.find((o) => o.slug === me.current_organization) ?? null;
    return { status, me, currentOrg, refresh, setMe, logout, switchOrganization };
  }, [status, me, refresh, setMe, logout, switchOrganization]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside <AuthProvider>");
  return value;
}
