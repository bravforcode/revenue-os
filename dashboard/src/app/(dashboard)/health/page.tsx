"use client";

import { useEffect, useState } from "react";
import { health } from "@/lib/api";

export default function HealthPage() {
  const [data, setData] = useState<any>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const check = () => {
    setLoading(true);
    setError(null);
    health.deep()
      .then(setData)
      .catch((e) => setError(e.message))
      .finally(() => setLoading(false));
  };

  useEffect(() => { check(); }, []);

  const statusColor = (s: string) => {
    if (s === "healthy" || s === "ok" || s === "connected") return "text-green-600 bg-green-50";
    if (s === "degraded" || s === "slow") return "text-amber-600 bg-amber-50";
    return "text-red-600 bg-red-50";
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between">
        <h1 className="text-2xl font-bold text-gray-900">System Health</h1>
        <button
          onClick={check}
          disabled={loading}
          className="rounded-lg border border-gray-200 bg-white px-4 py-2 text-sm font-medium text-gray-700 hover:bg-gray-50 disabled:opacity-50"
        >
          {loading ? "Checking..." : "Refresh"}
        </button>
      </div>

      {error && (
        <div className="rounded-xl border border-red-200 bg-red-50 p-4 text-sm text-red-700">
          {error}
        </div>
      )}

      {data && (
        <div className="grid grid-cols-1 gap-4 lg:grid-cols-2">
          {Object.entries(data.checks || data).map(([key, value]: [string, any]) => {
            if (key === "timestamp" || key === "overall") return null;
            return (
              <div key={key} className="rounded-xl border border-gray-200 bg-white p-5 shadow-sm">
                <div className="flex items-center justify-between">
                  <h3 className="text-sm font-semibold text-gray-900 capitalize">
                    {key.replace(/_/g, " ")}
                  </h3>
                  <span className={`inline-flex rounded-full px-2 py-0.5 text-xs font-medium ${statusColor(typeof value === "string" ? value : value?.status || "unknown")}`}>
                    {typeof value === "string" ? value : value?.status || JSON.stringify(value)}
                  </span>
                </div>
                {typeof value === "object" && value !== null && (
                  <div className="mt-3 space-y-1">
                    {Object.entries(value).map(([k, v]) => (
                      <div key={k} className="flex justify-between text-xs">
                        <span className="text-gray-500">{k}</span>
                        <span className="text-gray-700">{String(v)}</span>
                      </div>
                    ))}
                  </div>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}
