import { describe, expect, it } from "vitest";

import {
  computeLaborBarWidthPct,
  confidenceMeta,
  entrySideMeta,
  filterExceptionsClientSide,
  formatCurrency,
  formatPercent,
  formatSignedCurrency,
  formatSignedPercentPoints,
  severityMeta,
  statusMeta,
  summarizeStoreVariance,
  tabLabel,
  verifyAllocationsZeroSum,
} from "@/lib/domain";
import type {
  AllocationRecord,
  ConfidenceTier,
  EntrySide,
  ExceptionRecord,
  ExceptionStatus,
  Severity,
  StoreLaborRow,
  WorkbenchTab,
} from "@/lib/types";

describe("domain exhaustive metadata switches", () => {
  it("handles every Severity variant", () => {
    const severities: Severity[] = ["CRITICAL", "HIGH", "MEDIUM", "LOW"];
    const labels = severities.map((s) => severityMeta(s).label);
    expect(labels).toEqual(["Critical", "High", "Medium", "Low"]);
  });

  it("handles every ExceptionStatus variant", () => {
    const statuses: ExceptionStatus[] = ["OPEN", "ACKNOWLEDGED", "RESOLVED"];
    expect(statuses.map((s) => statusMeta(s).label)).toEqual(["Open", "Acknowledged", "Resolved"]);
  });

  it("handles every ConfidenceTier variant", () => {
    const tiers: ConfidenceTier[] = ["OVERRIDE", "HIGH", "MEDIUM", "LOW", "UNMAPPED"];
    expect(tiers.map((t) => confidenceMeta(t).label)).toHaveLength(5);
  });

  it("handles every EntrySide and WorkbenchTab variant", () => {
    const sides: EntrySide[] = ["DEBIT", "CREDIT"];
    expect(sides.map((s) => entrySideMeta(s).label)).toEqual([
      "DEBIT (Work Store)",
      "CREDIT (Home Store)",
    ]);
    const tabs: WorkbenchTab[] = ["labor", "exceptions", "crosswalk", "journal"];
    expect(tabs.map((t) => tabLabel(t))).toHaveLength(4);
  });
});

describe("domain formatting and financial aggregations", () => {
  it("formats currency, signed currency, and percentages deterministically", () => {
    expect(formatCurrency(12345.6)).toBe("$12,345.60");
    expect(formatCurrency(-42.5)).toBe("-$42.50");
    expect(formatSignedCurrency(0)).toBe("$0.00");
    expect(formatSignedCurrency(150.25)).toBe("+$150.25");
    expect(formatSignedCurrency(-88.1)).toBe("-$88.10");
    expect(formatPercent(25.432)).toBe("25.43%");
    expect(formatSignedPercentPoints(1.25)).toBe("+1.25 pp");
    expect(formatSignedPercentPoints(-0.75)).toBe("-0.75 pp");
    expect(computeLaborBarWidthPct(22.5)).toBe(50);
    expect(computeLaborBarWidthPct(99)).toBe(100);
  });

  it("computes store labor variance summary accurately", () => {
    const rows: StoreLaborRow[] = [
      {
        store_code: "OE-DAL-01",
        store_name: "Oak & Ember - Uptown Dallas",
        concept_name: "Oak & Ember",
        region: "South",
        target_labor_pct: 26,
        net_sales: 100000,
        ukg_paid_labor: 25000,
        toast_worked_labor: 24500,
        borrowed_labor_net: 400,
        adjusted_labor: 25400,
        ukg_vs_toast_variance: 500,
        labor_pct: 25.4,
        variance_to_target_pct: -0.6,
        worked_hours: 1200,
        open_exceptions: 2,
      },
      {
        store_code: "CV-DAL-01",
        store_name: "Copper Vine - Plano Legacy",
        concept_name: "Copper Vine",
        region: "South",
        target_labor_pct: 25,
        net_sales: 100000,
        ukg_paid_labor: 24000,
        toast_worked_labor: 24200,
        borrowed_labor_net: -400,
        adjusted_labor: 23600,
        ukg_vs_toast_variance: -200,
        labor_pct: 23.6,
        variance_to_target_pct: -1.4,
        worked_hours: 1180,
        open_exceptions: 1,
      },
    ];
    const summary = summarizeStoreVariance(rows);
    expect(summary.totalNetSales).toBe(200000);
    expect(summary.totalUkgPaid).toBe(49000);
    expect(summary.totalToastWorked).toBe(48700);
    expect(summary.totalVariance).toBe(300);
    expect(summary.blendedLaborPct).toBe(24.5);
  });

  it("verifies zero-sum borrowed-labor allocation legs", () => {
    const balanced: AllocationRecord[] = [
      {
        allocation_id: "BL|1|DEBIT",
        journal_group_id: "BL|1",
        period_end: "2026-11-22",
        business_date: "2026-11-15",
        ukg_employee_id: "UKG-1001",
        home_store_code: "OE-DAL-01",
        work_store_code: "CV-DAL-01",
        entry_side: "DEBIT",
        store_code: "CV-DAL-01",
        signed_hours: 8,
        signed_amount: 172.0,
        rate_used: 21.5,
      },
      {
        allocation_id: "BL|1|CREDIT",
        journal_group_id: "BL|1",
        period_end: "2026-11-22",
        business_date: "2026-11-15",
        ukg_employee_id: "UKG-1001",
        home_store_code: "OE-DAL-01",
        work_store_code: "CV-DAL-01",
        entry_side: "CREDIT",
        store_code: "OE-DAL-01",
        signed_hours: -8,
        signed_amount: -172.0,
        rate_used: 21.5,
      },
    ];
    expect(verifyAllocationsZeroSum(balanced)).toEqual({
      grossTransfer: 172,
      netSum: 0,
      isZeroSum: true,
    });
  });

  it("filters exceptions by severity, status, category, store, and text", () => {
    const list: ExceptionRecord[] = [
      {
        exception_id: "POST_TERM|TP-1",
        period_end: "2026-10-25",
        store_code: "OE-DAL-01",
        concept_name: "Oak & Ember",
        category: "POST_TERMINATION_PUNCH",
        severity: "CRITICAL",
        status: "OPEN",
        ukg_employee_id: "UKG-1006",
        toast_employee_guid: "toast-emp-1006",
        toast_punch_id: "TP-1",
        metric_variance: 6,
        dollar_impact: 120,
        summary: "Post-termination punch detected",
        details: {},
        resolved_by: null,
        resolution_note: null,
        updated_at: "2026-12-08T00:00:00Z",
      },
      {
        exception_id: "UNMAPPED_JOB|TOAST_EVENT_RUNNER|CV-DAL-01",
        period_end: "2026-11-22",
        store_code: "CV-DAL-01",
        concept_name: "Copper Vine",
        category: "UNMAPPED_JOB_CODE",
        severity: "MEDIUM",
        status: "RESOLVED",
        ukg_employee_id: null,
        toast_employee_guid: null,
        toast_punch_id: "TP-2",
        metric_variance: 16,
        dollar_impact: 280,
        summary: "Unmapped job code TOAST_EVENT_RUNNER",
        details: {},
        resolved_by: "operator",
        resolution_note: "Mapped",
        updated_at: "2026-12-08T00:00:00Z",
      },
    ];

    const filtered = filterExceptionsClientSide(list, {
      severity: "CRITICAL",
      status: "OPEN",
      category: "ALL",
      storeCode: "OE-DAL-01",
      search: "ukg-1006",
    });
    expect(filtered).toHaveLength(1);
    expect(filtered[0]?.exception_id).toBe("POST_TERM|TP-1");
  });
});
