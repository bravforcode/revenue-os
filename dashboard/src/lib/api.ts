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

// ─── Auth ────────────────────────────────────────────
export const auth = {
  login: (email: string, password: string) =>
    request<{ access_token: string; token_type: string }>("/auth/login", {
      method: "POST",
      body: JSON.stringify({ email, password }),
    }),
  register: (data: { email: string; password: string; full_name: string }) =>
    request<{ id: string; email: string; role: string }>("/auth/register", {
      method: "POST",
      body: JSON.stringify(data),
    }),
  me: () =>
    request<{ id: string; email: string; full_name: string; role: string }>("/auth/me"),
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
  list: (params?: { status?: string; platform?: string; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams(params as any).toString();
    return request<{ orders: any[]; total: number }>(`/api/orders${qs ? `?${qs}` : ""}`);
  },
  get: (id: string) => request<any>(`/api/orders/${id}`),
  create: (data: any) =>
    request<any>("/api/orders", { method: "POST", body: JSON.stringify(data) }),
  updateStatus: (id: string, status: string) =>
    request<any>(`/api/orders/${id}/status`, {
      method: "PATCH",
      body: JSON.stringify({ status }),
    }),
};

// ─── Customers ────────────────────────────────────────
export const customers = {
  list: (params?: { search?: string; limit?: number; offset?: number }) => {
    const qs = new URLSearchParams(params as any).toString();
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
    const qs = new URLSearchParams(params as any).toString();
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
    const qs = new URLSearchParams(params as any).toString();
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
    const qs = new URLSearchParams(params as any).toString();
    return request<any>(`/api/analytics/revenue${qs ? `?${qs}` : ""}`);
  },
};

// ─── Products ─────────────────────────────────────────
export const products = {
  list: (params?: { category?: string; limit?: number }) => {
    const qs = new URLSearchParams(params as any).toString();
    return request<{ products: any[]; total: number }>(`/api/products${qs ? `?${qs}` : ""}`);
  },
  get: (id: string) => request<any>(`/api/products/${id}`),
};

// ─── Webhooks ─────────────────────────────────────────
export const webhooks = {
  logs: (params?: { limit?: number; status?: string }) => {
    const qs = new URLSearchParams(params as any).toString();
    return request<{ events: any[]; total: number }>(`/api/webhooks/log${qs ? `?${qs}` : ""}`);
  },
  stats: () => request<any>("/api/webhooks/log/stats"),
};

// ─── Subscriptions ────────────────────────────────────
export const subscriptions = {
  list: (params?: { customer_id?: string; status?: string; limit?: number }) => {
    const qs = new URLSearchParams(params as any).toString();
    return request<{ subscriptions: any[]; total: number }>(`/api/subscriptions${qs ? `?${qs}` : ""}`);
  },
};

// ─── Dead Letters ─────────────────────────────────────
export const deadLetters = {
  list: (params?: { limit?: number }) => {
    const qs = new URLSearchParams(params as any).toString();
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
    const qs = new URLSearchParams(params as any).toString();
    return request<string>(`/api/payouts/export/${platform}${qs ? `?${qs}` : ""}`);
  },
};

// ─── Health ────────────────────────────────────────────
export const health = {
  check: () => request<any>("/api/health"),
  deep: () => request<any>("/api/health/deep"),
};
