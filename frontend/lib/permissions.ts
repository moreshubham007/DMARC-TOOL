// Mirrors backend/app/services/permissions.py. Only used to hide controls the user
// cannot use; the backend enforces every permission regardless.
import type { Role } from "@/lib/types";

const RANK: Record<Role, number> = { viewer: 0, analyst: 1, admin: 2, owner: 3 };

export const can = {
  manageDomains: (role?: Role) => !!role && RANK[role] >= RANK.admin,
  runDnsCheck: (role?: Role) => !!role && RANK[role] >= RANK.analyst,
  manageMembers: (role?: Role) => !!role && RANK[role] >= RANK.admin,
  connectMailbox: (role?: Role) => !!role && RANK[role] >= RANK.analyst,
  replyInInbox: (role?: Role) => !!role && RANK[role] >= RANK.analyst,
  manageInbox: (role?: Role) => !!role && RANK[role] >= RANK.admin,
  manageAi: (role?: Role) => !!role && RANK[role] >= RANK.admin,
  // Each AI answer uses the organization's allowance, so viewers read saved ones only.
  useAi: (role?: Role) => !!role && RANK[role] >= RANK.analyst,
  updateOrganization: (role?: Role) => role === "owner",
  deleteDomains: (role?: Role) => role === "owner",
  manageBilling: (role?: Role) => role === "owner",
  manageRole: (actor?: Role, target?: Role) =>
    actor === "owner" || (actor === "admin" && target !== "owner"),
};

export const ROLE_LABELS: Record<Role, string> = {
  owner: "Owner",
  admin: "Admin",
  analyst: "Analyst",
  viewer: "Viewer",
};
