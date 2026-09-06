"use client";

import { useEffect, useState } from "react";
import { campaigns } from "@/lib/api";

const STATUS_COLORS: Record<string, string> = {
  draft: "bg-gray-100 text-gray-800",
  active: "bg-green-100 text-green-800",
  paused: "bg-yellow-100 text-yellow-800",
  completed: "bg-blue-100 text-blue-800",
  cancelled: "bg-red-100 text-red-800",
};

export default function CampaignsPage() {
  const [data, setData] = useState<any[]>([]);
  const [total, setTotal] = useState(0);
  const [loading, setLoading] = useState(true);

  const load = () => {
    setLoading(true);
    campaigns.list({ limit: 50 })
      // Backend returns {campaigns, count} (not `total`).
      .then((r: any) => { setData(r.campaigns); setTotal(r.count ?? r.total ?? 0); })
      .catch(() => {})
      .finally(() => setLoading(false));
  };

  useEffect(() => { load(); }, []);

  const handleStatusChange = async (id: string, newStatus: string) => {
    try {
      await campaigns.updateStatus(id, newStatus);
      load();
    } catch (e) {
      console.error("Failed to update status:", e);
    }
  };

  return (
    <div className="space-y-6">
      <div>
        <h1 className="text-2xl font-bold text-gray-900">Campaigns</h1>
        <p className="text-sm text-gray-500">{total} campaigns</p>
      </div>

      {/* Columns mirror the real RevenueCampaign serialize shape
          (api/campaigns.py): name / objective / budget_cents /
          spend_cents / actual_revenue_cents / status. There is no
          channel or roas column server-side — ROAS is computed here
          as actual / spend (guarded against divide-by-zero). */}
      <div className="overflow-hidden rounded-xl border border-gray-200 bg-white shadow-sm">
        <table className="min-w-full divide-y divide-gray-200">
          <thead className="bg-gray-50">
            <tr>
              <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">Name</th>
              <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">Objective</th>
              <th className="px-4 py-3 text-right text-xs font-medium text-gray-500 uppercase">Budget</th>
              <th className="px-4 py-3 text-right text-xs font-medium text-gray-500 uppercase">Spent</th>
              <th className="px-4 py-3 text-right text-xs font-medium text-gray-500 uppercase">ROAS</th>
              <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">Status</th>
              <th className="px-4 py-3 text-left text-xs font-medium text-gray-500 uppercase">Actions</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-gray-100">
            {loading ? (
              <tr><td colSpan={7} className="px-4 py-8 text-center text-gray-400">Loading...</td></tr>
            ) : data.length === 0 ? (
              <tr><td colSpan={7} className="px-4 py-8 text-center text-gray-400">No campaigns yet</td></tr>
            ) : (
              data.map((c) => {
                const roas = c.spend_cents > 0 ? c.actual_revenue_cents / c.spend_cents : null;
                return (
                <tr key={c.id} className="hover:bg-gray-50">
                  <td className="px-4 py-3 text-sm font-medium text-gray-900">{c.name}</td>
                  <td className="px-4 py-3 text-sm text-gray-600">{c.objective || "-"}</td>
                  <td className="px-4 py-3 text-sm text-right text-gray-900">
                    ฿{((c.budget_cents || 0) / 100).toLocaleString()}
                  </td>
                  <td className="px-4 py-3 text-sm text-right text-gray-900">
                    ฿{((c.spend_cents || 0) / 100).toLocaleString()}
                  </td>
                  <td className="px-4 py-3 text-sm text-right font-medium text-gray-900">
                    {roas != null ? `${roas.toFixed(2)}x` : "-"}
                  </td>
                  <td className="px-4 py-3">
                    <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${STATUS_COLORS[c.status] || "bg-gray-100 text-gray-800"}`}>
                      {c.status}
                    </span>
                  </td>
                  <td className="px-4 py-3">
                    <select
                      value={c.status}
                      onChange={(e) => handleStatusChange(c.id, e.target.value)}
                      className="rounded border border-gray-200 bg-white px-2 py-1 text-xs"
                    >
                      <option value="draft">Draft</option>
                      <option value="active">Activate</option>
                      <option value="paused">Pause</option>
                      <option value="completed">Complete</option>
                      <option value="cancelled">Cancel</option>
                    </select>
                  </td>
                </tr>
                );
              })
            )}
          </tbody>
        </table>
      </div>
    </div>
  );
}
