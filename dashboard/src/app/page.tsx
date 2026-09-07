/**
 * Root route — shows the public pricing for unauthed visitors,
 * and a link to the dashboard for authed ones.
 *
 * Lives OUTSIDE the (dashboard) route group so it uses the
 * marketing layout (no Sidebar, no AuthProvider chrome).
 */
"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

export default function RootPage() {
  const [loggedIn, setLoggedIn] = useState(false);

  useEffect(() => {
    setLoggedIn(
      typeof window !== "undefined" &&
        !!localStorage.getItem("access_token"),
    );
  }, []);

  return (
    <div className="mx-auto max-w-4xl px-6 py-20 text-center">
      <h1 className="text-4xl font-bold tracking-tight text-slate-900 sm:text-5xl">
        Revenue OS
      </h1>
      <p className="mt-4 text-lg text-slate-600">
        SEA proof-to-profit for Shopify / TikTok Shop / Lazada / Shopee.
      </p>
      <div className="mt-8 flex flex-col items-center gap-3 sm:flex-row sm:justify-center">
        <Link
          href="/pricing"
          className="rounded-lg bg-emerald-600 px-5 py-2.5 text-sm font-semibold text-white hover:bg-emerald-700"
        >
          See pricing
        </Link>
        {loggedIn ? (
          <Link
            href="/dashboard"
            className="rounded-lg border border-slate-200 bg-white px-5 py-2.5 text-sm font-semibold text-slate-700 hover:bg-slate-50"
          >
            Open dashboard
          </Link>
        ) : (
          <Link
            href="/login"
            className="rounded-lg border border-slate-200 bg-white px-5 py-2.5 text-sm font-semibold text-slate-700 hover:bg-slate-50"
          >
            Sign in
          </Link>
        )}
      </div>
    </div>
  );
}
