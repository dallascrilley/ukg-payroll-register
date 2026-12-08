import { describe, expect, it } from "vitest";

import {
  ApiError,
  exceptionsExportUrl,
  fetchOverview,
  glAdjustmentsExportUrl,
  submitCrosswalkOverride,
  triageException,
} from "@/lib/api";

describe("api client", () => {
  it("builds export URLs cleanly with optional query parameters", () => {
    expect(glAdjustmentsExportUrl("2026-11-22", "http://127.0.0.1:8000")).toBe(
      "http://127.0.0.1:8000/api/exports/gl-adjustments.csv?period_end=2026-11-22",
    );
    expect(glAdjustmentsExportUrl(undefined, "http://127.0.0.1:8000/")).toBe(
      "http://127.0.0.1:8000/api/exports/gl-adjustments.csv",
    );
    expect(exceptionsExportUrl("http://127.0.0.1:8000")).toBe(
      "http://127.0.0.1:8000/api/exports/payroll-exceptions.csv",
    );
  });

  it("sends filtered GET requests and parses JSON responses", async () => {
    let seenUrl = "";
    const fakeFetch: typeof fetch = async (input) => {
      seenUrl = String(input);
      return new Response(
        JSON.stringify({
          store_count: 8,
          concept_count: 3,
          employee_count: 120,
          toast_punch_count: 4349,
          ukg_payroll_line_count: 894,
          periods: ["2026-11-22"],
          concepts: ["Oak & Ember"],
          total_net_sales: 100000,
          total_ukg_paid_labor: 25000,
          total_toast_worked_labor: 24900,
          ukg_vs_toast_variance: 100,
          blended_labor_pct: 25,
          borrowed_labor_gross: 5000,
          borrowed_labor_net_check: 0,
          open_exceptions: 10,
          exceptions_by_severity: { CRITICAL: 1 },
          exceptions_by_category: {},
          crosswalk_tiers: { HIGH: 109 },
          unmapped_job_codes: 2,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    };

    const overview = await fetchOverview(
      { concept: "Oak & Ember", periodEnd: "2026-11-22" },
      "http://127.0.0.1:8000",
      fakeFetch,
    );
    expect(seenUrl).toContain("concept=Oak+%26+Ember");
    expect(seenUrl).toContain("period_end=2026-11-22");
    expect(overview.store_count).toBe(8);
  });

  it("raises ApiError on non-2xx responses", async () => {
    const fakeFetch: typeof fetch = async () =>
      new Response("Not Found", { status: 404 });

    await expect(
      triageException("MISSING", { status: "RESOLVED" }, "http://127.0.0.1:8000", fakeFetch),
    ).rejects.toBeInstanceOf(ApiError);
  });

  it("posts crosswalk override payload with expected snake_case keys", async () => {
    let seenBody = "";
    let seenMethod = "";
    const fakeFetch: typeof fetch = async (_input, init) => {
      seenMethod = init?.method ?? "GET";
      seenBody = String(init?.body ?? "");
      return new Response(
        JSON.stringify({
          applied: true,
          entity_type: "employee",
          source_key: "toast-unmapped-1021",
          target_key: "UKG-1021",
          open_exceptions: 42,
          crosswalk_tiers: { OVERRIDE: 1 },
          unmapped_job_codes: 2,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    };

    const res = await submitCrosswalkOverride(
      {
        entityType: "employee",
        sourceKey: "toast-unmapped-1021",
        targetKey: "UKG-1021",
        reason: "Verified manager match",
      },
      "http://127.0.0.1:8000",
      fakeFetch,
    );
    expect(seenMethod).toBe("POST");
    expect(JSON.parse(seenBody)).toMatchObject({
      entity_type: "employee",
      source_key: "toast-unmapped-1021",
      target_key: "UKG-1021",
    });
    expect(res.applied).toBe(true);
  });
});
