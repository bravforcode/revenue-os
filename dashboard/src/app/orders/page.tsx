"use client";

import { useEffect, useState } from "react";
import { orders } from "@/lib/api";
import Pagination from "@/components/Pagination";
import { exportToCSV } from "@/lib/exportCSV";

const PAGE_SIZE = 20;
const STATUSES = ["", "pending", "processing", "paid", "fulfilled", "refunded", "cancelled"];

const STATUS_BADGE: Record<string, string> = {
  pending: "bg-amber-50 text-amber-700 dark:bg-amber-900/30 dark:text-amber-400",
  processing: "bg-blue-50 text-blue-700 dark:bg-blue-900/30 dark:text-blue-400",
  paid: "bg-emerald-50 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-400",
  fulfilled: "bg-emerald-50 text-emerald-700 dark:bg-emerald-900/30 dark:text-emerald-400",
  refunded: "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-400",
  cancelled: "bg-red-50 text-red-700 dark:bg-red-900/30 dark:text-red-400",
};

const STATUS_OPTIONS = ["pending", "processing", "paid", "fulfilled", "refunded", "cancelled"];

export default function OrdersPage() {
  const [data, setData] = useState<any[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [statusFilter, setStatusFilter] = useState("");
  const [search, setSearch] = useState("");
  const [loading, setLoading] = useState(true);
  const [selected, setSelected] = useState<any | null>(null);
  const [updating, setUpdating] = useState(false);

  useEffect(() => { setPage(1); }, [statusFilter, search]);

  useEffect(() => {
    setLoading(true);
    orders.list({ status: statusFilter || undefined, page_size: PAGE_SIZE, page })
      .then((r) => { setData(r.orders); setTotal(r.total); })
      .catch(() => {})
      .finally(() => setLoading(false));
  }, [statusFilter, page]);

  const filtered = search
    ? data.filter((o) => {
        const q = search.toLowerCase();
        return (
          o.customer_email?.toLowerCase().includes(q) ||
          o.platform_order_id?.toLowerCase().includes(q) ||
          o.platform?.toLowerCase().includes(q)
        );
      })
    : data;

  const handleExport = () => {
    // Phase 5+ fix (Bug #18): include status filter and a date
    // stamp in the filename, not just the page number. The previous
    // `orders_p${page}.csv` was meaningless when a status filter
    // was applied (e.g. file says 'p1' but data is 'paid' orders).
    const date_stamp = new Date().toISOString().slice(0, 10);
    const status_part = statusFilter ? `_${statusFilter}` : "";
    const filename = `orders${status_part}_${date_stamp}_p${page}.csv`;
    exportToCSV(
      filtered.map((o) => ({
        id: o.platform_order_id,
        platform: o.platform,
        customer: o.customer_email,
        amount: (o.amount_cents / 100).toFixed(2),
        currency: o.currency,
        status: o.status,
        created: o.created_at,
      })),
      filename,
      [
        { key: "id", header: "Order ID" },
        { key: "platform", header: "Platform" },
        { key: "customer", header: "Customer" },
        { key: "amount", header: "Amount (THB)" },
        { key: "currency", header: "Currency" },
        { key: "status", header: "Status" },
        { key: "created", header: "Created" },
      ]
    );
  };

  const handleStatusChange = async (orderId: string, newStatus: string) => {
    setUpdating(true);
    try {
      // Phase 5+ fix: use the api.ts helper (which injects the
      // Authorization header from localStorage) instead of raw fetch.
      // Without this, PATCH returned 401 and the change silently
      // failed (the catch {} swallowed the error).
      await orders.updateStatus(orderId, newStatus);
      setData((prev) => prev.map((o) => o.id === orderId ? { ...o, status: newStatus } : o));
      if (selected?.id === orderId) setSelected((prev: any) => prev ? { ...prev, status: newStatus } : null);
    } catch {
      // ignore
    } finally {
      setUpdating(false);
    }
  };

  return (
    <div className="space-y-6">
      {/* Header */}
      <div className="flex items-center justify-between">
        <div>
          <h1 className="text-2xl font-bold tracking-tight text-slate-900 dark:text-white">Orders</h1>
          <p className="mt-0.5 text-sm text-slate-500 dark:text-slate-400">{total} total orders across all platforms</p>
        </div>
        <button onClick={handleExport} className="rounded-lg bg-brand-600 px-4 py-2 text-sm font-medium text-white hover:bg-brand-700 transition-colors shadow-sm shadow-brand-500/25">
          📥 Export CSV
        </button>
      </div>

      {/* Search + Filters */}
      <div className="flex flex-col gap-3 sm:flex-row sm:items-center">
        <div className="relative flex-1 max-w-md">
          <svg className="absolute left-3 top-1/2 h-4 w-4 -translate-y-1/2 text-slate-400" fill="none" viewBox="0 0 24 24" stroke="currentColor"><path strokeLinecap="round" strokeLinejoin="round" strokeWidth={2} d="M21 21l-6-6m2-5a7 7 0 11-14 0 7 7 0 0114 0z" /></svg>
          <input
            type="text"
            placeholder="Search email, order ID, or platform..."
            value={search}
            onChange={(e) => setSearch(e.target.value)}
            className="w-full rounded-lg border border-slate-200 bg-white pl-10 pr-4 py-2 text-sm outline-none focus:border-brand-500 focus:ring-2 focus:ring-brand-500/20 dark:border-slate-600 dark:bg-slate-800 dark:text-slate-100"
          />
        </div>
        <div className="flex gap-1.5 flex-wrap">
          {STATUSES.map((s) => (
            <button
              key={s}
              onClick={() => setStatusFilter(s)}
              className={`rounded-lg px-3 py-1.5 text-xs font-medium transition-all ${
                statusFilter === s
                  ? "bg-brand-600 text-white shadow-sm shadow-brand-500/25"
                  : "bg-slate-100 text-slate-600 hover:bg-slate-200 dark:bg-slate-800 dark:text-slate-400 dark:hover:bg-slate-700"
              }`}
            >
              {s || "All"}
            </button>
          ))}
        </div>
      </div>

      {/* Table */}
      <div className="overflow-hidden rounded-xl border border-slate-200 bg-white shadow-sm dark:border-slate-700 dark:bg-slate-800">
        <table className="min-w-full divide-y divide-slate-200 dark:divide-slate-700">
          <thead>
            <tr className="bg-slate-50 dark:bg-slate-700/50">
              <th className="px-4 py-3 text-left text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">Order ID</th>
              <th className="px-4 py-3 text-left text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">Platform</th>
              <th className="px-4 py-3 text-left text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">Customer</th>
              <th className="px-4 py-3 text-right text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">Amount</th>
              <th className="px-4 py-3 text-left text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">Status</th>
              <th className="px-4 py-3 text-left text-[11px] font-semibold uppercase tracking-wider text-slate-500 dark:text-slate-400">Created</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-slate-100 dark:divide-slate-700/50">
            {loading ? (
              <tr><td colSpan={6} className="px-4 py-12 text-center text-sm text-slate-400">Loading orders...</td></tr>
            ) : filtered.length === 0 ? (
              <tr><td colSpan={6} className="px-4 py-12 text-center text-sm text-slate-400">No orders found</td></tr>
            ) : (
              filtered.map((o) => (
                <tr
                  key={o.id}
                  onClick={() => setSelected(o)}
                  className="cursor-pointer transition-colors hover:bg-slate-50 dark:hover:bg-slate-700/30"
                >
                  <td className="px-4 py-3 text-sm font-mono text-slate-700 dark:text-slate-300">
                    {o.platform_order_id?.slice(0, 16) || o.id?.slice(0, 8)}
                  </td>
                  <td className="px-4 py-3 text-sm capitalize text-slate-600 dark:text-slate-400">{o.platform}</td>
                  <td className="px-4 py-3 text-sm text-slate-600 dark:text-slate-400">{o.customer_email || "—"}</td>
                  <td className="px-4 py-3 text-sm text-right font-medium tabular-nums text-slate-900 dark:text-white">
                    ฿{((o.amount_cents || 0) / 100).toLocaleString()}
                  </td>
                  <td className="px-4 py-3">
                    <span className={`inline-flex items-center rounded-full px-2.5 py-0.5 text-xs font-medium ${STATUS_BADGE[o.status] || "bg-slate-100 text-slate-700 dark:bg-slate-800 dark:text-slate-400"}`}>{o.status}</span>
                  </td>
                  <td className="px-4 py-3 text-sm text-slate-500 dark:text-slate-400">
                    {o.created_at ? new Date(o.created_at).toLocaleDateString() : "—"}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
        <Pagination page={page} pageSize={PAGE_SIZE} total={total} onPageChange={setPage} />
      </div>

      {/* Detail Modal */}
      {selected && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 backdrop-blur-sm" onClick={() => setSelected(null)}>
          <div className="w-full max-w-lg rounded-2xl border border-slate-200 bg-white p-6 shadow-2xl dark:border-slate-700 dark:bg-slate-800" onClick={(e) => e.stopPropagation()}>
            {/* Modal Header */}
            <div className="flex items-start justify-between">
              <div>
                <h2 className="text-lg font-semibold text-slate-900 dark:text-white">Order Details</h2>
                <p className="mt-0.5 text-xs font-mono text-slate-400">{selected.id}</p>
              </div>
              <button onClick={() => setSelected(null)} className="rounded-lg p-1.5 text-slate-400 hover:bg-slate-100 dark:hover:bg-slate-700">✕</button>
            </div>

            {/* Order Info */}
            <div className="mt-5 grid grid-cols-2 gap-4">
              <InfoBlock label="Platform" value={selected.platform} />
              <InfoBlock label="Order ID" value={selected.platform_order_id} mono />
              <InfoBlock label="Customer" value={selected.customer_email} />
              <InfoBlock label="Amount" value={`฿${((selected.amount_cents || 0) / 100).toLocaleString()}`} />
              <InfoBlock label="Currency" value={selected.currency} />
              <InfoBlock label="Created" value={selected.created_at ? new Date(selected.created_at).toLocaleString() : "—"} />
            </div>

            {/* Status Change */}
            <div className="mt-5 rounded-lg border border-slate-200 bg-slate-50 p-4 dark:border-slate-600 dark:bg-slate-900">
              <p className="text-xs font-medium text-slate-500 dark:text-slate-400">Change Status</p>
              <div className="mt-2 flex flex-wrap gap-1.5">
                {STATUS_OPTIONS.map((s) => (
                  <button
                    key={s}
                    onClick={() => handleStatusChange(selected.id, s)}
                    disabled={updating || selected.status === s}
                    className={`rounded-md px-2.5 py-1 text-xs font-medium transition-all disabled:opacity-40 ${
                      selected.status === s
                        ? "bg-brand-600 text-white"
                        : "bg-white text-slate-600 hover:bg-slate-100 border border-slate-200 dark:bg-slate-800 dark:text-slate-400 dark:border-slate-600 dark:hover:bg-slate-700"
                    }`}
                  >
                    {s}
                  </button>
                ))}
              </div>
            </div>

            {/* Metadata */}
            {selected.metadata_ && Object.keys(selected.metadata_).length > 0 && (
              <div className="mt-4">
                <p className="text-xs font-medium text-slate-500 dark:text-slate-400">Metadata</p>
                <pre className="mt-1 overflow-x-auto rounded-lg bg-slate-50 p-3 text-xs text-slate-700 dark:bg-slate-900 dark:text-slate-300">
                  {JSON.stringify(selected.metadata_, null, 2)}
                </pre>
              </div>
            )}
          </div>
        </div>
      )}
    </div>
  );
}

function InfoBlock({ label, value, mono }: { label: string; value: string; mono?: boolean }) {
  return (
    <div>
      <p className="text-[11px] font-medium uppercase tracking-wider text-slate-400">{label}</p>
      <p className={`mt-0.5 text-sm text-slate-700 dark:text-slate-300 ${mono ? "font-mono" : ""}`}>{value || "—"}</p>
    </div>
  );
}
