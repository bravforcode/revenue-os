/**
 * Public pricing page — no auth required.
 * Lists the 3 SEA tiers (diagnostic / pilot / retainer) from the
 * /api/sea/reports/tiers endpoint and links each tier to /buy.
 * Lives outside the AuthProvider because Stripe buyers should be
 * able to browse pricing before signing up.
 */
"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { pricing, type Tier } from "@/lib/api";

export default function PricingPage() {
  const [tiers, setTiers] = useState<Tier[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    pricing
      .tiers()
      .then((r) => setTiers(r.tiers))
      .catch((e) => setError(e?.message || "Failed to load pricing"));
  }, []);

  return (
    <div className="mx-auto max-w-5xl space-y-12 px-6 py-12">
      {/* Header (no Sidebar — public page) */}
      <div className="text-center">
        <p className="text-sm font-medium uppercase tracking-wider text-emerald-600">
          Revenue OS · SEA proof-to-profit
        </p>
        <h1 className="mt-3 text-4xl font-bold tracking-tight text-slate-900 sm:text-5xl">
          Prove your channel makes money before you scale it.
        </h1>
        <p className="mx-auto mt-4 max-w-2xl text-lg text-slate-600">
          One paid diagnostic, one pilot month, one retainer. Money first,
          commitment second.
        </p>
        <div className="mt-6">
          <Link
            href="/login"
            className="text-sm font-medium text-indigo-600 hover:text-indigo-700"
          >
            Already a customer? Sign in →
          </Link>
        </div>
      </div>

      {/* Value props */}
      <ul className="mx-auto grid max-w-3xl gap-3 text-sm text-slate-700 sm:grid-cols-3">
        {[
          "Diagnostic in 24h: real orders, real margin, real go/pause.",
          "Pilot proves the channel: 1 month of read + 1 write per month.",
          "Retainer: monthly diagnostic + 4 follow-ups + quarterly reset.",
        ].map((v) => (
          <li
            key={v}
            className="rounded-lg border border-slate-200 bg-white px-3 py-3"
          >
            {v}
          </li>
        ))}
      </ul>

      {/* Tier cards */}
      {error && (
        <div className="rounded-lg border border-red-200 bg-red-50 px-4 py-3 text-sm text-red-700">
          {error}
        </div>
      )}

      {tiers === null ? (
        <div className="grid gap-6 sm:grid-cols-3">
          {[0, 1, 2].map((i) => (
            <div
              key={i}
              className="h-72 animate-pulse rounded-2xl border border-slate-200 bg-white"
            />
          ))}
        </div>
      ) : (
        <div className="grid gap-6 sm:grid-cols-3">
          {tiers.map((t, i) => (
            <TierCard
              key={t.tier}
              tier={t}
              highlighted={i === 0 /* diagnostic = entry tier */}
            />
          ))}
        </div>
      )}

      <p className="text-center text-xs text-slate-400">
        ~฿395k MRR at 10 diagnostics + 5 pilots + 3 retainers · cancel any time
      </p>
    </div>
  );
}

function TierCard({
  tier,
  highlighted,
}: {
  tier: Tier;
  highlighted: boolean;
}) {
  return (
    <div
      className={`flex flex-col rounded-2xl border bg-white p-6 shadow-sm ${
        highlighted
          ? "border-emerald-300 ring-2 ring-emerald-200"
          : "border-slate-200"
      }`}
    >
      {highlighted && (
        <span className="self-start rounded-full bg-emerald-100 px-2 py-0.5 text-xs font-medium text-emerald-700">
          Start here
        </span>
      )}
      <h2 className="mt-3 text-xl font-semibold capitalize text-slate-900">
        {tier.tier}
      </h2>
      <p className="mt-2 text-sm text-slate-600">{tier.description}</p>
      <div className="mt-5">
        <div className="text-3xl font-bold text-slate-900">
          ฿{tier.monthly_thb}
          <span className="text-sm font-normal text-slate-500">/mo</span>
        </div>
        <p className="mt-1 text-xs text-slate-500">
          annual: ฿{tier.annual_thb}/yr ({tier.annual_discount_pct} off)
        </p>
      </div>
      <Link
        href={`/buy?tier=${tier.tier}`}
        className={`mt-6 w-full rounded-lg px-4 py-2.5 text-center text-sm font-semibold transition ${
          highlighted
            ? "bg-emerald-600 text-white hover:bg-emerald-700"
            : "bg-slate-900 text-white hover:bg-slate-800"
        }`}
      >
        Buy {tier.tier}
      </Link>
    </div>
  );
}
