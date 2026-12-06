import type { SupportTopic } from "@/lib/types";

/** Matches SUPPORT_REPLY_HOURS on the server (default 4). */
export const SUPPORT_REPLY_HOURS = 4;

/** Topics in the order shown; the first three open a request, the rest a case. */
export const SUPPORT_TOPICS: { value: SupportTopic; label: string; kind: "request" | "case" }[] = [
  { value: "question", label: "Question", kind: "request" },
  { value: "feature_request", label: "Feature request", kind: "request" },
  { value: "account_change", label: "Account change", kind: "request" },
  { value: "something_broken", label: "Something is broken", kind: "case" },
  { value: "billing_problem", label: "Billing problem", kind: "case" },
  { value: "reports_missing", label: "Reports missing", kind: "case" },
];

export const TOPIC_LABEL = Object.fromEntries(
  SUPPORT_TOPICS.map((t) => [t.value, t.label]),
) as Record<SupportTopic, string>;
