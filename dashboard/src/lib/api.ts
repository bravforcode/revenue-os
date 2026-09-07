/**
 * Revenue OS API Client
 * ====================
 * Typed client for all Revenue OS backend endpoints.
 */

const API_BASE = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

class ApiError extends Error {
  constructor(public status: number, message: string) {
    super(message);
    this.name = "ApiError";
  }
}

async function request<T>(
  path: string,
  options: RequestInit = {}
): Promise<T> {
  const token = typeof window !== "undefined"
    ? localStorage.getItem("access_token")
    : null;

  const headers: Record<string, string> = {
    "Content-Type": "application/json",
    ...(options.headers as Record<string, string> || {}),
  };
  if (token) headers["Authorization"] = `Bearer ${token}`;

  const res = await fetch(`${API_BASE}${path}`, { ...options, headers });

  if (!res.ok) {
    const body = await res.json().catch(() => ({ detail: res.statusText }));
    throw new ApiError(res.status, body.detail || res.statusText);
  }

  return res.json();
}

/** Strip undefined/null values so URLSearchParams doesn't serialize them as literal "undefined" strings */
function cleanParams<T extends Record<string, any>>(obj?: T): Record<string, string> {
  if (!obj) return {};
  const out: Record<string, string> = {};
  for (const [k, v] of Object.entries(obj)) {
    if (v != null && v !== "") out[k] = String(v);
  }
  return out;
}

// ─── Auth ────────────────────────────────────────────
export const auth = {
  login: (email: string, password: string) =>
    request<{ access_token: string; token_type: string; user: any }>("/api/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  register: (data: { email: string; password: string; full_name: string }) =>
    request<{ id: string; email: string; role: string }>("/api/register", {
      method: "POST",
      body: JSON.stringify(data),
    }),
  me: () =>
    // Phase 5+ shape: flat user object with all fields at top level.
    // `user` is also present as an alias for backward compatibility
    // with any in-flight client that still does data.user.
    request<{ id: string; email: string; name: string; full_name?: string; role: string; tenant_id?: string; user?: any }>("/api/me"),
};

// ─── Dashboard ────────────────────────────────────────
export const dashboard = {
  overview: (params?: { start_date?: string; end_date?: string }) => {
    const qs = new URLSearchParams(params as any).toString();
    return request<{
      period: { start: string; end: string };
      orders: { total: number; pending: number; paid: number; cancelled: number };
      revenue: { total_revenue: number; average_order_value: number };
      promptpay: { total: number; successful: number; failed: number; unmatched: number };
      approvals: { total: number; pending: number; approved: number; rejected: number; expired: number };
      payouts: { total_revenue: number; entries: number; platforms: Record<string, number> };
    }>(`/api/dashboard/overview${qs ? `?${qs}` : ""}`);
  },
};

// ─── Orders ───────────────────────────────────────────
export const orders = {
  list: (params?: { status?: string; platform?: string; limit?: number; page_size?: number; page?: number }) => {
    // Map frontend 'limit' to backend 'page_size' if needed
    const mapped = params ? { ...params, page_size: params.page_size || params.limit, limit: undefined } : undefined;
    const qs = new URLSearchParams(cleanParams(mapped)).toString();
    return request<{ orders: any[]; total: number; page: number; page_size: number }>(`/api/orders${qs ? `?${qs}` : ""}`);
  },
  get: (id: string) => request<any>(`/api/orders/${id}`),
  create: (data: any) =>
    request<any>("/api/orders", { method: "POST", body: JSON.stringify(data) }),
  // Backend route is PATCH /api/orders/{order_id} with an OrderUpdate
  // body (NOT /{id}/status — that route never existed; the old path
  // 404'd and the page's catch{} swallowed it).
  updateStatus: (id: string, status: string) =>
    request<any>(`/api/orders/${id}`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),
}

// ─── Customers ────────────────────────────────────────
export const customers = {
  list: (params?: { search?: string; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams(cleanParams(params)).toString();
    return request<{ customers: any[]; total: number }>(`/api/customers${qs ? `?${qs}` : ""}`);
  },
  get: (id: string) => request<any>(`/api/customers/${id}`),
  // Backend route is GET /profile/{email} (lookup by email, not id).
  getProfile: (email: string) => request<any>(`/api/customers/profile/${encodeURIComponent(email)}`),
  create: (data: any) =>
    request<any>("/api/customers", { method: "POST", body: JSON.stringify(data) }),
};

// ─── Campaigns ────────────────────────────────────────
export const campaigns = {
  list: (params?: { status?: string; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams(cleanParams(params)).toString();
    return request<{ campaigns: any[]; total: number }>(`/api/campaigns${qs ? `?${qs}` : ""}`);
  },
  get: (id: string) => request<any>(`/api/campaigns/${id}`),
  create: (data: any) =>
    request<any>("/api/campaigns", { method: "POST", body: JSON.stringify(data) }),
  update: (id: string, data: any) =>
    request<any>(`/api/campaigns/${id}`, { method: "PUT", body: JSON.stringify(data) }),
  // Backend route is PUT /{id}/status with a CampaignStatusUpdate body
  // (NOT PATCH — that route never existed).
  updateStatus: (id: string, status: string) =>
    request<any>(`/api/campaigns/${id}/status`, {
      method: "PUT",
      body: JSON.stringify({ status }),
    }),
};

// ─── Approvals ────────────────────────────────────────
export const approvals = {
  list: (params?: { status?: string; limit?: number }) => {
    const qs = new URLSearchParams(cleanParams(params)).toString();
    return request<{ approvals: any[]; total: number }>(`/api/approvals${qs ? `?${qs}` : ""}`);
  },
  // Live auto-approve policy (which object types / agents skip humans).
  policy: () => request<{ enabled: boolean; object_types: string[]; agents: string[] }>(
    "/api/approvals/policy"
  ),
  approve: (id: string, data?: { notes?: string }) =>
    request<any>(`/api/approvals/${id}/approve`, {
      method: "POST",
      body: JSON.stringify(data || {}),
    }),
  // Backend requires `reason` for rejections (400 otherwise); `notes`
  // is an optional extra recorded as ceo_notes.
  reject: (id: string, data: { reason: string; notes?: string }) =>
    request<any>(`/api/approvals/${id}/reject`, {
      method: "POST",
      body: JSON.stringify(data),
    }),
};

// ─── Pricing ───────────────────────────────────────
export interface Tier {
  tier: string;
  monthly_thb: string;
  annual_thb: string;
  annual_discount_pct: string;
  description: string;
}

// Public endpoint — used by /pricing and /buy (no auth required).
export const pricing = {
  tiers: () =>
    request<{ tiers: Tier[] }>("/api/sea/reports/tiers"),
};

// Money-in: creates a REAL Stripe Checkout Session via the backend.
// Amounts come from pricing.TIERS server-side (request has no amount
// field); the backend returns the Stripe-hosted checkout URL that
// the buyer is redirected to. tenant_id + channel become metadata
// for the webhook handler downstream.
export interface CheckoutBody {
  tier: "diagnostic" | "pilot" | "retainer";
  tenant_id: string;
  channel: string;
  success_url: string;
  cancel_url: string;
  billing_cycle?: "monthly" | "annual";
}
export interface CheckoutCreated {
  url: string;
  session_id: string;
  tier: string;
  billing_cycle: string;
  amount_minor: number;
  currency: string;
}
export const checkout = {
  create: (body: CheckoutBody) =>
    request<CheckoutCreated>("/api/sea/payments/checkout", {
      method: "POST",
      body: JSON.stringify(body),
    }),
};

// ─── Analytics ────────────────────────────────────────
// Backend route GET /api/analytics/revenue (added for this page;
// last-30d window by default). /metrics and /revenue/daily need
// explicit date ranges and a different shape.
export const analytics = {
  revenue: (params?: { days?: number }) => {
    const qs = new URLSearchParams(cleanParams(params)).toString();
    return request<{
      total_revenue: number; conversion_rate: number;
      average_order_value: number; total_orders: number;
      paid_orders: number; window_days: number;
      daily: { date: string; revenue: number; orders: number }[];
    }>(`/api/analytics/revenue${qs ? `?${qs}` : ""}`);
  },
};

// ─── Products ─────────────────────────────────────────
export const products = {
  list: (params?: { category?: string; limit?: number }) => {
    const qs = new URLSearchParams(cleanParams(params)).toString();
    return request<{ products: any[]; total: number }>(`/api/products${qs ? `?${qs}` : ""}`);
  },
  get: (id: string) => request<any>(`/api/products/${id}`),
};

// ─── Webhooks ─────────────────────────────────────────
export const webhooks = {
  logs: (params?: { limit?: number; status?: string }) => {
    const qs = new URLSearchParams(cleanParams(params)).toString();
    return request<{ events: any[]; total: number }>(`/api/webhooks/log${qs ? `?${qs}` : ""}`);
  },
  stats: () => request<any>("/api/webhooks/log/stats"),
};

// ─── Subscriptions ────────────────────────────────────
export const subscriptions = {
  list: (params?: { customer_id?: string; status?: string; limit?: number }) => {
    const qs = new URLSearchParams(cleanParams(params)).toString();
    return request<{ subscriptions: any[]; total: number }>(`/api/subscriptions${qs ? `?${qs}` : ""}`);
  },
};

// ─── Dead Letters ─────────────────────────────────────
export const deadLetters = {
  list: (params?: { limit?: number }) => {
    // Phase 5+ fix (Bug #10): use cleanParams() so undefined /
    // null don't serialize as the literal string "undefined".
    const qs = new URLSearchParams(cleanParams(params)).toString();
    return request<{ dead_letters: any[]; total: number }>(`/api/promptpay/dead-letters${qs ? `?${qs}` : ""}`);
  },
  // NOTE: there is no per-item retry endpoint server-side (only
  // retry-all below) — the page shows the error per row instead.
  retryAll: () =>
    request<any>("/api/promptpay/dead-letters/retry", { method: "POST" }),
};

// ─── Payouts ──────────────────────────────────────────
export const payouts = {
  // The export endpoint streams text/csv, NOT JSON — so it cannot go
  // through request<T>() (which calls res.json()). Fetch as text with
  // the same Bearer header logic.
  export: async (platform: string, params?: { start_date?: string; end_date?: string }) => {
    const qs = new URLSearchParams(cleanParams(params)).toString();
    const token = typeof window !== "undefined"
      ? localStorage.getItem("access_token")
      : null;
    const headers: Record<string, string> = {};
    if (token) headers["Authorization"] = `Bearer ${token}`;
    const res = await fetch(
      `${API_BASE}/api/payouts/export/${platform}${qs ? `?${qs}` : ""}`,
      { headers }
    );
    if (!res.ok) {
      const body = await res.json().catch(() => ({ detail: res.statusText }));
      throw new ApiError(res.status, body.detail || res.statusText);
    }
    return res.text();
  },
};

// ─── API Keys ─────────────────────────────────────────
export const apiKeys = {
  list: () => request<{ keys: any[] }>("/api/keys"),
  create: (data: { name: string; scopes: string[] }) =>
    request<{ id?: string; key: string }>("/api/keys", {
      method: "POST",
      body: JSON.stringify(data),
    }),
};

// ─── OAuth2 Clients ─────────────────────────────────
export const oauthClients = {
  list: () => request<{ clients: any[] }>("/api/oauth/clients"),
};

// ─── Health ────────────────────────────────────────────
// Backend mounts the health router at root (no /api prefix):
//   GET /health  → liveness (always 200 when the process is up)
//   GET /ready   → readiness gate (200 only when DB + Redis + env +
//                  audit chain + alembic head are all healthy, else 503)
export const health = {
  check: () => request<any>("/health"),
  deep: () => request<any>("/ready"),
};
