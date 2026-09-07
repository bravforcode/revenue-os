"use client";

import { useEffect, useState } from "react";
import { analytics } from "@/lib/api";

export default function AnalyticsPage() {
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    analytics.revenue()
      .then(setData)
      .catch(() => {})
      .finally(() => setLoading(false));
  }, []);

  if (loading) return <div className="flex h-64 items-center justify-center text-gray-400">Loading...</div>;
  if (!data) return <div className="text-gray-400">No analytics data available</div>;

  return (
    <div className="space-y-6">
      <h1 className="text-2xl font-bold text-gray-900">Analytics</h1>

      <div className="grid grid-cols-1 gap-4 lg:grid-cols-3">
        <div className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
          <p className="text-sm text-gray-500">Total Revenue</p>
          <p className="mt-2 text-3xl font-bold text-green-600">฿{data.total_revenue?.toLocaleString() || "0"}</p>
        </div>
        <div className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
          <p className="text-sm text-gray-500">Conversion Rate</p>
          <p className="mt-2 text-3xl font-bold text-indigo-600">{data.conversion_rate ? `${(data.conversion_rate * 100).toFixed(1)}%` : "—"}</p>
        </div>
        <div className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
          <p className="text-sm text-gray-500">Average Order Value</p>
          <p className="mt-2 text-3xl font-bold text-blue-600">฿{data.average_order_value?.toLocaleString() || "0"}</p>
        </div>
      </div>

      {data.daily && (
        <div className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
          <h3 className="text-sm font-medium text-gray-500">Daily Revenue</h3>
          <div className="mt-4 space-y-2">
            {data.daily.slice(-14).map((d: any) => (
              <div key={d.date} className="flex items-center gap-4">
                <span className="w-24 text-xs text-gray-500">{d.date}</span>
                <div className="flex-1 h-4 rounded-full bg-gray-100 overflow-hidden">
                  <div
                    className="h-4 rounded-full bg-indigo-500"
                    style={{ width: `${Math.min(100, (d.revenue / (data.max_daily_revenue || 1)) * 100)}%` }}
                  />
                </div>
                <span className="w-20 text-right text-xs font-medium text-gray-900">฿{d.revenue?.toLocaleString()}</span>
              </div>
            ))}
          </div>
        </div>
      )}

      {data.platform_breakdown && (
        <div className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
          <h3 className="text-sm font-medium text-gray-500">Platform Breakdown</h3>
          <div className="mt-4 space-y-3">
            {Object.entries(data.platform_breakdown).map(([platform, revenue]) => (
              <div key={platform}>
                <div className="flex justify-between text-sm">
                  <span className="capitalize text-gray-600">{platform}</span>
                  <span className="font-medium">฿{(revenue as number)?.toLocaleString()}</span>
                </div>
              </div>
            ))}
          </div>
        </div>
      )}
    </div>
  );
}
