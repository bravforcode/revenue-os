"use client";

import Link from "next/link";
import { useState } from "react";
import { usePathname } from "next/navigation";
import { useAuth } from "@/lib/authContext";

const nav = [
  { href: "/dashboard", label: "Dashboard", icon: "📊" },
  { href: "/dashboard/leads", label: "Leads", icon: "◎" },
  { href: "/dashboard/outreach", label: "Outreach", icon: "↗" },
  { href: "/dashboard/pipeline", label: "Pipeline", icon: "◇" },
  { href: "/dashboard/integrations", label: "Integrations", icon: "⇄" },
  { href: "/dashboard/orders", label: "Orders", icon: "📦" },
  { href: "/dashboard/customers", label: "Customers", icon: "👥" },
  { href: "/dashboard/products", label: "Products", icon: "🏷️" },
  { href: "/dashboard/campaigns", label: "Campaigns", icon: "📢" },
  { href: "/dashboard/approvals", label: "Approvals", icon: "✅" },
  { href: "/dashboard/subscriptions", label: "Subscriptions", icon: "🔄" },
  { href: "/dashboard/analytics", label: "Analytics", icon: "📈" },
  { divider: true, label: "Finance" },
  { href: "/dashboard/payouts", label: "Payouts", icon: "💰" },
  { href: "/dashboard/dead-letters", label: "Dead Letters", icon: "📮" },
  { divider: true, label: "System" },
  { href: "/dashboard/webhooks", label: "Webhooks", icon: "🔗" },
  { href: "/dashboard/audit", label: "Audit Log", icon: "📋" },
  { href: "/dashboard/health", label: "Health", icon: "🏥" },
  { href: "/dashboard/settings", label: "Settings", icon: "⚙️" },
];

export function Sidebar() {
  const [mobileOpen, setMobileOpen] = useState(false);
  const pathname = usePathname();
  const { user, logout, isLoading } = useAuth();

  return (
    <aside className="flex h-screen w-44 shrink-0 flex-col border-r border-gray-200 bg-white lg:w-64 max-sm:h-auto max-sm:w-full">
      {/* Logo */}
      <div className="flex items-center gap-3 border-b border-gray-100 px-6 py-5">
        <div className="flex h-9 w-9 items-center justify-center rounded-lg bg-indigo-600 text-white font-bold text-lg">
          R
        </div>
        <div>
          <h1 className="text-sm font-bold text-gray-900">Revenue OS</h1>
          <p className="text-xs text-gray-500">Admin Panel</p>
        </div>
        <button
          type="button"
          aria-controls="dashboard-navigation"
          aria-expanded={mobileOpen}
          onClick={() => setMobileOpen((value) => !value)}
          className="ml-auto rounded border border-gray-300 px-3 py-2 text-sm text-gray-800 sm:hidden"
        >
          Menu
        </button>
      </div>

      {/* Navigation */}
      <nav
        id="dashboard-navigation"
        className={`flex-1 overflow-y-auto px-3 py-4 ${mobileOpen ? "" : "max-sm:hidden"}`}
      >
        {nav.map((item, i) => {
          if ("divider" in item && item.divider) {
            return (
              <div key={i} className="mb-1 mt-4 px-3">
                <p className="text-xs font-semibold text-gray-400 uppercase tracking-wider">
                  {item.label}
                </p>
              </div>
            );
          }

          const configuredHref = "href" in item ? (item.href as string) : "/";
          const outreachRoutes = [
            "/dashboard/leads",
            "/dashboard/outreach",
            "/dashboard/pipeline",
            "/dashboard/integrations",
          ];
          // Existing route-group pages live at /orders, /customers, etc.
          const href =
            configuredHref === "/dashboard" ||
            outreachRoutes.includes(configuredHref)
              ? configuredHref
              : configuredHref.replace(/^\/dashboard\//, "/");
          const isActive = pathname === href;

          return (
            <Link
              key={href}
              href={href}
              onClick={() => setMobileOpen(false)}
              className={`flex items-center gap-3 rounded-lg px-3 py-2 text-sm font-medium transition-colors ${
                isActive
                  ? "bg-indigo-50 text-indigo-700"
                  : "text-gray-600 hover:bg-gray-50 hover:text-gray-900"
              }`}
            >
              <span aria-hidden="true" className="text-base">
                {"icon" in item ? item.icon : ""}
              </span>
              {"label" in item ? item.label : ""}
            </Link>
          );
        })}
      </nav>

      {/* Footer — session state (real user from /api/me, not a stub) */}
      <div
        className={`border-t border-gray-100 px-6 py-3 ${mobileOpen ? "" : "max-sm:hidden"}`}
      >
        {!isLoading && user ? (
          <div className="flex items-center justify-between gap-2">
            <div className="min-w-0">
              <p className="truncate text-xs font-medium text-gray-900">
                {(user as any).email}
              </p>
              <p className="text-[11px] text-gray-400 capitalize">
                {(user as any).role}
              </p>
            </div>
            <button
              onClick={logout}
              className="rounded-md px-2 py-1 text-xs font-medium text-gray-500 hover:bg-gray-100 hover:text-gray-900"
            >
              Logout
            </button>
          </div>
        ) : !isLoading ? (
          <Link
            href="/login"
            className="block rounded-md px-2 py-1 text-center text-xs font-medium text-indigo-600 hover:bg-indigo-50"
          >
            Sign in
          </Link>
        ) : null}
        <p className="mt-2 text-xs text-gray-400">Revenue OS v1.0</p>
      </div>
    </aside>
  );
}
