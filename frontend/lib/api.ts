export const API_BASE_URL =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8000/api/v1";

export type ApiHealth = { status: "ok" } | { status: "unreachable" };

export async function getApiHealth(): Promise<ApiHealth> {
  try {
    const res = await fetch(`${API_BASE_URL}/health`, { cache: "no-store" });
    if (!res.ok) return { status: "unreachable" };
    return (await res.json()) as ApiHealth;
  } catch {
    return { status: "unreachable" };
  }
}
