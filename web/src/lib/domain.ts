import type {
  AllocationRecord,
  ConfidenceTier,
  EntrySide,
  ExceptionRecord,
  ExceptionStatus,
  Severity,
  StoreLaborRow,
  WorkbenchTab,
} from "./types";

export function assertNever(value: never): never {
  throw new Error(`Unhandled discriminated union variant: ${String(value)}`);
}

export interface BadgeMeta {
  label: string;
  className: string;
}

export function severityMeta(severity: Severity): BadgeMeta {
  switch (severity) {
    case "CRITICAL":
      return { label: "Critical", className: "bg-rose-100 text-rose-800 border border-rose-300" };
    case "HIGH":
      return { label: "High", className: "bg-amber-100 text-amber-900 border border-amber-300" };
    case "MEDIUM":
      return { label: "Medium", className: "bg-sky-100 text-sky-900 border border-sky-300" };
    case "LOW":
      return { label: "Low", className: "bg-slate-100 text-slate-700 border border-slate-300" };
    default:
      return assertNever(severity);
  }
}

export function statusMeta(status: ExceptionStatus): BadgeMeta {
  switch (status) {
    case "OPEN":
      return { label: "Open", className: "bg-rose-50 text-rose-700 border border-rose-200" };
    case "ACKNOWLEDGED":
      return { label: "Acknowledged", className: "bg-amber-50 text-amber-800 border border-amber-200" };
    case "RESOLVED":
      return { label: "Resolved", className: "bg-emerald-50 text-emerald-800 border border-emerald-200" };
    default:
      return assertNever(status);
  }
}

export function confidenceMeta(tier: ConfidenceTier): BadgeMeta {
  switch (tier) {
    case "OVERRIDE":
      return { label: "Override (100%)", className: "bg-indigo-100 text-indigo-900 border border-indigo-300" };
    case "HIGH":
      return { label: "High (Payroll ID)", className: "bg-emerald-100 text-emerald-900 border border-emerald-300" };
    case "MEDIUM":
      return { label: "Medium (Email)", className: "bg-sky-100 text-sky-900 border border-sky-300" };
    case "LOW":
      return { label: "Low (Name + Store)", className: "bg-amber-100 text-amber-900 border border-amber-300" };
    case "UNMAPPED":
      return { label: "Unmapped", className: "bg-rose-100 text-rose-900 border border-rose-300" };
    default:
      return assertNever(tier);
  }
}

export function entrySideMeta(side: EntrySide): BadgeMeta {
  switch (side) {
    case "DEBIT":
      return { label: "DEBIT (Work Store)", className: "bg-amber-50 text-amber-900 border border-amber-200" };
    case "CREDIT":
      return { label: "CREDIT (Home Store)", className: "bg-emerald-50 text-emerald-900 border border-emerald-200" };
    default:
      return assertNever(side);
  }
}

export function tabLabel(tab: WorkbenchTab): string {
  switch (tab) {
    case "labor":
      return "Store Labor vs. Net Sales";
    case "exceptions":
      return "Exception Triage Queue";
    case "crosswalk":
      return "Crosswalk & Overrides";
    case "journal":
      return "Borrowed Labor & Batches";
    default:
      return assertNever(tab);
  }
}

export function formatCurrency(value: number): string {
  const sign = value < 0 ? "-" : "";
  const formatted = Math.abs(value).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${sign}$${formatted}`;
}

export function formatSignedCurrency(value: number): string {
  if (Math.abs(value) < 0.005) {
    return "$0.00";
  }
  const sign = value > 0 ? "+" : "-";
  const formatted = Math.abs(value).toLocaleString("en-US", {
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  });
  return `${sign}$${formatted}`;
}

export function formatPercent(value: number): string {
  return `${value.toFixed(2)}%`;
}

export function formatSignedPercentPoints(value: number): string {
  const sign = value > 0 ? "+" : "";
  return `${sign}${value.toFixed(2)} pp`;
}

export function computeLaborBarWidthPct(laborPct: number): number {
  const clamped = Math.max(0, Math.min(45, laborPct));
  return Math.round((clamped / 45) * 100);
}

export function summarizeStoreVariance(rows: StoreLaborRow[]): {
  totalNetSales: number;
  totalUkgPaid: number;
  totalToastWorked: number;
  totalVariance: number;
  blendedLaborPct: number;
} {
  let totalNetSales = 0;
  let totalUkgPaid = 0;
  let totalToastWorked = 0;
  for (const row of rows) {
    totalNetSales += row.net_sales;
    totalUkgPaid += row.ukg_paid_labor;
    totalToastWorked += row.toast_worked_labor;
  }
  const totalVariance = Math.round((totalUkgPaid - totalToastWorked) * 100) / 100;
  const blendedLaborPct =
    totalNetSales > 0 ? Math.round((totalUkgPaid / totalNetSales) * 10000) / 100 : 0;
  return {
    totalNetSales: Math.round(totalNetSales * 100) / 100,
    totalUkgPaid: Math.round(totalUkgPaid * 100) / 100,
    totalToastWorked: Math.round(totalToastWorked * 100) / 100,
    totalVariance,
    blendedLaborPct,
  };
}

export function verifyAllocationsZeroSum(allocations: AllocationRecord[]): {
  grossTransfer: number;
  netSum: number;
  isZeroSum: boolean;
} {
  let grossCents = 0;
  let netCents = 0;
  for (const leg of allocations) {
    const cents = Math.round(leg.signed_amount * 100);
    netCents += cents;
    if (leg.entry_side === "DEBIT") {
      grossCents += cents;
    }
  }
  return {
    grossTransfer: grossCents / 100,
    netSum: netCents / 100,
    isZeroSum: netCents === 0,
  };
}

export function filterExceptionsClientSide(
  exceptions: ExceptionRecord[],
  query: {
    severity: Severity | "ALL";
    status: ExceptionStatus | "ALL";
    category: string;
    storeCode: string;
    search: string;
  },
): ExceptionRecord[] {
  const needle = query.search.trim().toLowerCase();
  return exceptions.filter((exc) => {
    if (query.severity !== "ALL" && exc.severity !== query.severity) {
      return false;
    }
    if (query.status !== "ALL" && exc.status !== query.status) {
      return false;
    }
    if (query.category !== "ALL" && exc.category !== query.category) {
      return false;
    }
    if (query.storeCode !== "ALL" && exc.store_code !== query.storeCode) {
      return false;
    }
    if (needle.length > 0) {
      const hay = [
        exc.exception_id,
        exc.summary,
        exc.store_code,
        exc.concept_name,
        exc.ukg_employee_id ?? "",
        exc.toast_employee_guid ?? "",
      ]
        .join(" ")
        .toLowerCase();
      if (!hay.includes(needle)) {
        return false;
      }
    }
    return true;
  });
}
