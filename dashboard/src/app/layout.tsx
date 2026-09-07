/**
 * Root layout — applies to every page in the Next.js app (including
 * the (dashboard) route group's children, which OVERRIDE the body
 * and main with their own authed chrome). Top-level <html>/<body>
 * must be here; the inner layouts just replace {children}.
 */
import "./globals.css";
import type { Metadata } from "next";

export const metadata: Metadata = {
  title: "Revenue OS",
  description: "SEA proof-to-profit for Shopify / TikTok Shop / Lazada / Shopee.",
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-slate-50 text-slate-900 antialiased">
        {children}
      </body>
    </html>
  );
}
