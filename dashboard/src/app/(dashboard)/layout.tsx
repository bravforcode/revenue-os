/**
 * Authed dashboard layout — Sidebar + AuthProvider.
 * /dashboard and its children. The root <html>/<body> live in
 * the parent app/layout.tsx; this layout only replaces the inner
 * content (Sidebar + main).
 */
import "../globals.css";
import { Sidebar } from "@/components/Sidebar";
import { AuthProvider } from "@/lib/authContext";

export default function DashboardLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <AuthProvider>
      <div className="flex h-screen">
        <Sidebar />
        <main className="flex-1 overflow-y-auto p-6">{children}</main>
      </div>
    </AuthProvider>
  );
}
