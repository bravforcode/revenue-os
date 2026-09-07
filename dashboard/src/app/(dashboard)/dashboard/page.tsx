"use client";

import { useEffect, useState } from "react";
import { dashboard } from "@/lib/api";

/**
 * Backend shape of GET /api/dashboard/overview (see api/dashboard.py).
 * All money is in minor units (cents/satang) — the adapter below converts
 * to display units.
 */
interface BackendOverview {
  promptpay: {
    total_callbacks: number; successful: number; failed: number;
    unmatched: number; total_revenue_cents: number;
    pending_manual_review: number;
  };
  telegram: {
    total_approvals_sent: number; approved: number; rejected: number;
    pending: number; already_decided: number;
  };
  payouts: {
    total_entries: number; total_payout_cents: number;
    total_fee_cents: number; by_platform: Record<string, number>;
  };
  orders: {
    total_orders: number; pending: number; paid: number;
    processing: number; fulfilled: number; total_revenue_cents: number;
  };
  generated_at: string;
}

interface OverviewData {
  generated_at: string;
  orders: { total: number; pending: number; paid: number; cancelled: number };
  revenue: { total_revenue: number; average_order_value: number };
  promptpay: { total: number; successful: number; failed: number; unmatched: number };
  approvals: { total: number; pending: number; approved: number; rejected: number; expired: number };
  payouts: { total_revenue: number; entries: number; platforms: Record<string, number> };
}

/**
 * Adapt the backend overview payload to the view model this page renders.
 * Field mapping:
 *   orders.total     <- total_orders
 *   orders.cancelled <- remainder (total - paid - pending - processing - fulfilled), floored at 0
 *   revenue          <- total_revenue_cents / 100, avg over paid orders
 *   approvals.*      <- telegram approval counters (expired is 0: backend has no expiry bucket)
 *   payouts          <- payout cents / 100, platforms <- by_platform
 */
function adaptOverview(raw: BackendOverview): OverviewData {
  const o = raw.orders;
  const remainder = o.total_orders - o.paid - o.pending - o.processing - o.fulfilled;
  return {
    generated_at: raw.generated_at,
    orders: {
      total: o.total_orders,
      pending: o.pending,
      paid: o.paid,
      cancelled: Math.max(0, remainder),
    },
    revenue: {
      total_revenue: o.total_revenue_cents / 100,
      average_order_value: o.paid > 0 ? o.total_revenue_cents / 100 / o.paid : 0,
    },
    promptpay: {
      total: raw.promptpay.total_callbacks,
      successful: raw.promptpay.successful,
      failed: raw.promptpay.failed,
      unmatched: raw.promptpay.unmatched,
    },
    approvals: {
      total: raw.telegram.total_approvals_sent,
      pending: raw.telegram.pending,
      approved: raw.telegram.approved,
      rejected: raw.telegram.rejected,
      expired: 0,
    },
    payouts: {
      total_revenue: raw.payouts.total_payout_cents / 100,
      entries: raw.payouts.total_entries,
      platforms: raw.payouts.by_platform,
    },
  };
}

function StatCard({
  title,
  value,
  subtitle,
  color = "indigo",
}: {
  title: string;
  value: string | number;
  subtitle?: string;
  color?: string;
}) {
  const colors: Record<string, string> = {
    indigo: "bg-indigo-50 text-indigo-700",
    green: "bg-green-50 text-green-700",
    amber: "bg-amber-50 text-amber-700",
    red: "bg-red-50 text-red-700",
    blue: "bg-blue-50 text-blue-700",
  };

  return (
    <div className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
      <p className="text-sm font-medium text-gray-500">{title}</p>
      <p className="mt-2 text-3xl font-bold text-gray-900">{value}</p>
      {subtitle && (
        <p className={`mt-1 text-sm ${colors[color]?.split(" ")[1] || "text-gray-500"}`}>
          {subtitle}
        </p>
      )}
    </div>
  );
}

function OrdersBar({ data }: { data: OverviewData["orders"] }) {
  const total = data.total || 1;
  const bars = [
    { label: "Paid", count: data.paid, color: "bg-green-500", width: (data.paid / total) * 100 },
    { label: "Pending", count: data.pending, color: "bg-amber-500", width: (data.pending / total) * 100 },
    { label: "Cancelled", count: data.cancelled, color: "bg-red-500", width: (data.cancelled / total) * 100 },
  ];

  return (
    <div className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
      <h3 className="text-sm font-medium text-gray-500">Orders Status</h3>
      <div className="mt-4 space-y-3">
        {bars.map((b) => (
          <div key={b.label}>
            <div className="flex items-center justify-between text-sm">
              <span className="text-gray-600">{b.label}</span>
              <span className="font-medium">{b.count}</span>
            </div>
            <div className="mt-1 h-2 rounded-full bg-gray-100">
              <div
                className={`h-2 rounded-full ${b.color} transition-all`}
                style={{ width: `${b.width}%` }}
              />
            </div>
          </div>
        ))}
      </div>
    </div>
  );
}

function ApprovalStatus({ data }: { data: OverviewData["approvals"] }) {
  const items = [
    { label: "Pending", count: data.pending, color: "text-amber-600" },
    { label: "Approved", count: data.approved, color: "text-green-600" },
    { label: "Rejected", count: data.rejected, color: "text-red-600" },
    { label: "Expired", count: data.expired, color: "text-gray-400" },
  ];

  return (
    <div className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
      <h3 className="text-sm font-medium text-gray-500">Pending Approvals</h3>
      <div className="mt-4 grid grid-cols-2 gap-4">
        {items.map((item) => (
          <div key={item.label} className="text-center">
            <p className={`text-2xl font-bold ${item.color}`}>{item.count}</p>
            <p className="text-xs text-gray-500">{item.label}</p>
          </div>
        ))}
      </div>
    </div>
  );
}

function PromptPayStatus({ data }: { data: OverviewData["promptpay"] }) {
  return (
    <div className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
      <h3 className="text-sm font-medium text-gray-500">PromptPay Payments</h3>
      <div className="mt-4 space-y-2">
        <div className="flex justify-between text-sm">
          <span className="text-gray-600">Total</span>
          <span className="font-medium">{data.total}</span>
        </div>
        <div className="flex justify-between text-sm">
          <span className="text-green-600">Successful</span>
          <span className="font-medium">{data.successful}</span>
        </div>
        <div className="flex justify-between text-sm">
          <span className="text-red-600">Failed</span>
          <span className="font-medium">{data.failed}</span>
        </div>
        <div className="flex justify-between text-sm">
          <span className="text-amber-600">Unmatched (Dead Letter)</span>
          <span className="font-medium">{data.unmatched}</span>
        </div>
      </div>
    </div>
  );
}

function PlatformBreakdown({ data }: { data: OverviewData["payouts"]["platforms"] }) {
  return (
    <div className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
      <h3 className="text-sm font-medium text-gray-500">Revenue by Platform</h3>
      <div className="mt-4 space-y-2">
        {Object.entries(data).map(([platform, amount]) => (
          <div key={platform} className="flex items-center justify-between text-sm">
            <span className="capitalize text-gray-600">{platform}</span>
            <span className="font-medium">
              ฿{typeof amount === "number" ? amount.toLocaleString() : amount}
            </span>
          </div>
        ))}
        {Object.keys(data).length === 0 && (
          <p className="text-sm text-gray-400 italic">No payout data yet</p>
        )}
      </div>
    </div>
  );
}

export default function DashboardPage() {
  const [data, setData] = useState<OverviewData | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    dashboard.overview()
      .then((raw: any) => setData(adaptOverview(raw as BackendOverview)))
      .catch((e: any) => setError(e.message))
      .finally(() => setLoading(false));
  }, []);

  if (loading) {
    return (
      <div className="flex h-64 items-center justify-center">
        <div className="text-gray-400">Loading dashboard...</div>
      </div>
    );
  }

  if (error) {
    return (
      <div className="rounded-xl border border-red-200 bg-red-50 p-6">
        <h2 className="text-lg font-semibold text-red-800">Failed to load dashboard</h2>
        <p className="mt-2 text-sm text-red-600">{error}</p>
      </div>
    );
  }

  if (!data) return null;

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-gray-900">Dashboard</h1>
        <p className="text-sm text-gray-500">
          All-time overview · updated {new Date(data.generated_at).toLocaleString()}
        </p>
      </div>

      {/* Top Stats */}
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
        <StatCard
          title="Total Revenue"
          value={`฿${data.revenue.total_revenue.toLocaleString()}`}
          subtitle={`Avg ฿${data.revenue.average_order_value.toLocaleString()}/order`}
          color="green"
        />
        <StatCard
          title="Orders"
          value={data.orders.total}
          subtitle={`${data.orders.paid} paid, ${data.orders.pending} pending`}
          color="indigo"
        />
        <StatCard
          title="Approvals Pending"
          value={data.approvals.pending}
          subtitle={`${data.approvals.approved} approved`}
          color="amber"
        />
        <StatCard
          title="Unmatched Payments"
          value={data.promptpay.unmatched}
          subtitle="Need manual review"
          color="red"
        />
      </div>

      {/* Charts Row */}
      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <OrdersBar data={data.orders} />
        <ApprovalStatus data={data.approvals} />
      </div>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
        <PromptPayStatus data={data.promptpay} />
        <PlatformBreakdown data={data.payouts.platforms} />
      </div>
    </div>
  );
}
