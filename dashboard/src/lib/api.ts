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
  updateStatus: (id: string, status: string) =>
    request<any>(`/api/orders/${id}/status`, {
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
  getProfile: (id: string) => request<any>(`/api/customers/${id}/profile`),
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
    request<any>(`/api/campaigns/${id}`, { method: "PATCH", body: JSON.stringify(data) }),
  updateStatus: (id: string, status: string) =>
    request<any>(`/api/campaigns/${id}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),
};

// ─── Approvals ────────────────────────────────────────
export const approvals = {
  list: (params?: { status?: string; limit?: number }) => {
    const qs = new URLSearchParams(cleanParams(params)).toString();
    return request<{ approvals: any[]; total: number }>(`/api/approvals${qs ? `?${qs}` : ""}`);
  },
  approve: (id: string, data?: { notes?: string }) =>
    request<any>(`/api/approvals/${id}/approve`, {
      method: "POST",
      body: JSON.stringify(data || {}),
    }),
  reject: (id: string, data?: { reason?: string }) =>
    request<any>(`/api/approvals/${id}/reject`, {
      method: "POST",
      body: JSON.stringify(data || {}),
    }),
};

// ─── Analytics ────────────────────────────────────────
export const analytics = {
  revenue: (params?: { start_date?: string; end_date?: string }) => {
    const qs = new URLSearchParams(cleanParams(params)).toString();
    return request<any>(`/api/analytics/revenue${qs ? `?${qs}` : ""}`);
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
  retry: (id: string) =>
    request<any>(`/api/promptpay/dead-letters/${id}/retry`, { method: "POST" }),
  retryAll: () =>
    request<any>("/api/promptpay/dead-letters/retry", { method: "POST" }),
};

// ─── Payouts ──────────────────────────────────────────
export const payouts = {
  export: (platform: string, params?: { start_date?: string; end_date?: string }) => {
    const qs = new URLSearchParams(cleanParams(params)).toString();
    return request<string>(`/api/payouts/export/${platform}${qs ? `?${qs}` : ""}`);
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
