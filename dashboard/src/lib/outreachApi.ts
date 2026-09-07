export type Channel =
  "email" | "line" | "messenger" | "instagram" | "whatsapp" | "x";
export interface Lead {
  id: string;
  name: string | null;
  email: string | null;
  company: string | null;
  country: string | null;
  timezone: string | null;
  score: number;
  status: string;
  sequence_paused: boolean;
}
export interface Contact {
  id: string;
  lead_id: string;
  channel: Channel;
  address: string;
  consent: boolean;
}
export interface Connection {
  id: string;
  provider: string;
  account_id: string;
  enabled: boolean;
  verified_at: string | null;
}
export interface Campaign {
  id: string;
  name: string;
  enabled: boolean;
  language: string;
}
export interface Message {
  id: string;
  lead_id: string;
  direction: string;
  status: string;
  scheduled_at: string | null;
  failure_reason: string | null;
  payload?: { text: string; subject?: string } | null;
}
export interface Deal {
  id: string;
  lead_id: string;
  title: string;
  amount_cents: number | null;
  currency: string;
  checkout_url: string | null;
  status: "open" | "won" | "lost";
}
export interface Capabilities {
  outreach_enabled: boolean;
  channels: {
    channel: string;
    messages: boolean;
    publishing: boolean;
    enabled: boolean;
    blocked_reasons?: string[];
  }[];
}
export interface BillingStatus {
  entitled: boolean;
  monthly_thb: number;
}

const base =
  (process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000") +
  "/api/auto-post";
export async function outreachRequest<T>(
  path: string,
  body?: unknown,
  method = "POST",
): Promise<T> {
  const token =
    typeof window !== "undefined" ? localStorage.getItem("access_token") : null;
  const response = await fetch(base + path, {
    method: body === undefined ? "GET" : method,
    headers: {
      "Content-Type": "application/json",
      ...(token ? { Authorization: `Bearer ${token}` } : {}),
    },
    ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    cache: "no-store",
  });
  const data: unknown = await response.json().catch(() => null);
  if (!response.ok) {
    const detail =
      data && typeof data === "object" && "detail" in data ? data.detail : null;
    throw new Error(
      typeof detail === "string"
        ? detail
        : `Request failed (${response.status}). Check required fields and tenant access.`,
    );
  }
  return data as T;
}
export function safeExternalUrl(value: string | null): string | undefined {
  if (!value) return undefined;
  try {
    const url = new URL(value);
    return url.protocol === "https:" && !url.username && !url.password
      ? url.href
      : undefined;
  } catch {
    return undefined;
  }
}
