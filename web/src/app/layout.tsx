import type { Metadata } from "next";
import type { ReactNode } from "react";

import "./globals.css";

export const metadata: Metadata = {
  title: "UKG <-> Toast HR & Labor Reconciliation Workbench",
  description:
    "Synthetic multi-store hospitality payroll register and Toast POS timeclock reconciliation operator workbench.",
};

export default function RootLayout({ children }: { children: ReactNode }) {
  return (
    <html lang="en">
      <body className="min-h-screen bg-slate-50 text-slate-900 antialiased">{children}</body>
    </html>
  );
}
