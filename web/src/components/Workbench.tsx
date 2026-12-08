"use client";

import { useCallback, useEffect, useMemo, useState } from "react";

import {
  DEFAULT_API_BASE,
  exceptionsExportUrl,
  fetchAllocations,
  fetchBatches,
  fetchCrosswalk,
  fetchExceptions,
  fetchOverview,
  fetchStoreLabor,
  glAdjustmentsExportUrl,
  submitCrosswalkOverride,
  triageException,
} from "@/lib/api";
import {
  assertNever,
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
  tabLabel,
} from "@/lib/domain";
import type {
  AllocationsResponse,
  BatchRecord,
  ConfidenceTier,
  CrosswalkResponse,
  ExceptionRecord,
  ExceptionStatus,
  OverviewResponse,
  Severity,
  StoreLaborResponse,
  WorkbenchTab,
} from "@/lib/types";

const TABS: readonly WorkbenchTab[] = ["labor", "exceptions", "crosswalk", "journal"];
const SEVERITIES: readonly (Severity | "ALL")[] = ["ALL", "CRITICAL", "HIGH", "MEDIUM", "LOW"];
const STATUSES: readonly (ExceptionStatus | "ALL")[] = ["ALL", "OPEN", "ACKNOWLEDGED", "RESOLVED"];
const TIERS: readonly (ConfidenceTier | "ALL")[] = ["ALL", "UNMAPPED", "LOW", "MEDIUM", "OVERRIDE", "HIGH"];

export function Workbench() {
  const [activeTab, setActiveTab] = useState<WorkbenchTab>("labor");
  const [concept, setConcept] = useState<string>("ALL");
  const [periodEnd, setPeriodEnd] = useState<string>("ALL");

  const [overview, setOverview] = useState<OverviewResponse | null>(null);
  const [storeLabor, setStoreLabor] = useState<StoreLaborResponse | null>(null);
  const [exceptions, setExceptions] = useState<ExceptionRecord[]>([]);
  const [crosswalk, setCrosswalk] = useState<CrosswalkResponse | null>(null);
  const [allocations, setAllocations] = useState<AllocationsResponse | null>(null);
  const [batches, setBatches] = useState<BatchRecord[]>([]);

  const [loading, setLoading] = useState<boolean>(true);
  const [error, setError] = useState<string | null>(null);
  const [banner, setBanner] = useState<string | null>(null);

  // Exception queue filters
  const [severityFilter, setSeverityFilter] = useState<Severity | "ALL">("ALL");
  const [statusFilter, setStatusFilter] = useState<ExceptionStatus | "ALL">("OPEN");
  const [categoryFilter, setCategoryFilter] = useState<string>("ALL");
  const [storeFilter, setStoreFilter] = useState<string>("ALL");
  const [searchQuery, setSearchQuery] = useState<string>("");
  const [noteByExc, setNoteByExc] = useState<Record<string, string>>({});
  const [busyId, setBusyId] = useState<string | null>(null);

  // Crosswalk filters & inline override state
  const [tierFilter, setTierFilter] = useState<ConfidenceTier | "ALL">("ALL");
  const [empTargetByGuid, setEmpTargetByGuid] = useState<Record<string, string>>({});
  const [empReasonByGuid, setEmpReasonByGuid] = useState<Record<string, string>>({});
  const [jobTargetByCode, setJobTargetByCode] = useState<Record<string, string>>({});

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    const filters = {
      concept: concept === "ALL" ? undefined : concept,
      periodEnd: periodEnd === "ALL" ? undefined : periodEnd,
    };
    try {
      const [ov, sl, exc, cw, alloc, bat] = await Promise.all([
        fetchOverview(filters),
        fetchStoreLabor(filters),
        fetchExceptions(filters),
        fetchCrosswalk(),
        fetchAllocations({ periodEnd: filters.periodEnd }),
        fetchBatches(),
      ]);
      setOverview(ov);
      setStoreLabor(sl);
      setExceptions(exc);
      setCrosswalk(cw);
      setAllocations(alloc);
      setBatches(bat);
    } catch (err) {
      const message = err instanceof Error ? err.message : "Failed to reach local FastAPI backend";
      setError(message);
    } finally {
      setLoading(false);
    }
  }, [concept, periodEnd]);

  useEffect(() => {
    void loadData();
  }, [loadData]);

  const categories = useMemo(() => {
    const set = new Set<string>();
    for (const item of exceptions) {
      set.add(item.category);
    }
    return ["ALL", ...Array.from(set).sort()];
  }, [exceptions]);

  const storeOptions = useMemo(() => {
    const codes = (storeLabor?.stores ?? []).map((s) => s.store_code);
    return ["ALL", ...codes];
  }, [storeLabor]);

  const filteredExceptions = useMemo(
    () =>
      filterExceptionsClientSide(exceptions, {
        severity: severityFilter,
        status: statusFilter,
        category: categoryFilter,
        storeCode: storeFilter,
        search: searchQuery,
      }),
    [exceptions, severityFilter, statusFilter, categoryFilter, storeFilter, searchQuery],
  );

  const filteredCrosswalkEmployees = useMemo(() => {
    const list = crosswalk?.employees ?? [];
    if (tierFilter === "ALL") {
      return list;
    }
    return list.filter((row) => row.confidence_tier === tierFilter);
  }, [crosswalk, tierFilter]);

  const handleTriage = async (excId: string, nextStatus: ExceptionStatus) => {
    setBusyId(excId);
    setBanner(null);
    try {
      const note = noteByExc[excId]?.trim() || `Marked ${nextStatus} from operator workbench`;
      await triageException(excId, { status: nextStatus, resolutionNote: note });
      setBanner(`Updated ${excId} -> ${nextStatus}`);
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to update exception");
    } finally {
      setBusyId(null);
    }
  };

  const handleEmployeeOverride = async (guid: string) => {
    const target = empTargetByGuid[guid];
    if (!target) {
      setError(`Select a UKG employee before saving override for ${guid}.`);
      return;
    }
    setBusyId(guid);
    setBanner(null);
    try {
      const reason = empReasonByGuid[guid]?.trim() || "Verified store manager roster match";
      const res = await submitCrosswalkOverride({
        entityType: "employee",
        sourceKey: guid,
        targetKey: target,
        reason,
      });
      setBanner(
        `Applied employee override ${guid} -> ${target}. Open exceptions: ${res.open_exceptions}.`,
      );
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to apply employee override");
    } finally {
      setBusyId(null);
    }
  };

  const handleJobOverride = async (toastJobCode: string) => {
    const target = jobTargetByCode[toastJobCode];
    if (!target) {
      setError(`Select a UKG job code before mapping ${toastJobCode}.`);
      return;
    }
    setBusyId(toastJobCode);
    setBanner(null);
    try {
      const res = await submitCrosswalkOverride({
        entityType: "job_code",
        sourceKey: toastJobCode,
        targetKey: target,
        reason: "Mapped Toast POS job code from operator workbench",
      });
      setBanner(
        `Mapped job code ${toastJobCode} -> ${target}. Remaining unmapped job codes: ${res.unmapped_job_codes}.`,
      );
      await loadData();
    } catch (err) {
      setError(err instanceof Error ? err.message : "Failed to apply job-code override");
    } finally {
      setBusyId(null);
    }
  };

  const renderTabContent = (tab: WorkbenchTab) => {
    switch (tab) {
      case "labor": {
        const stores = storeLabor?.stores ?? [];
        const breachedDays = (storeLabor?.daily ?? [])
          .filter((d) => d.labor_pct > d.target_labor_pct + 4)
          .slice(-12)
          .reverse();
        return (
          <div className="space-y-6">
            <section className="rounded-xl border border-slate-200 bg-white shadow-sm">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-4">
                <div>
                  <h2 className="text-base font-semibold text-slate-900">
                    Store Labor % vs. Toast Net Sales &amp; UKG Payroll Variance
                  </h2>
                  <p className="text-xs text-slate-500">
                    Adjusted labor incorporates balanced inter-store borrowed-labor reallocations (DEBIT work store, CREDIT home store).
                  </p>
                </div>
                <span className="rounded-full bg-slate-100 px-3 py-1 text-xs font-medium text-slate-700">
                  {stores.length} stores
                </span>
              </div>
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-sm">
                  <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-500">
                    <tr>
                      <th className="px-4 py-3 text-left">Store / Concept</th>
                      <th className="px-4 py-3 text-right">Toast Net Sales</th>
                      <th className="px-4 py-3 text-right">UKG Paid</th>
                      <th className="px-4 py-3 text-right">Toast Worked</th>
                      <th className="px-4 py-3 text-right">UKG vs Toast</th>
                      <th className="px-4 py-3 text-right">Borrowed Net</th>
                      <th className="px-4 py-3 text-right">Adjusted Labor</th>
                      <th className="px-4 py-3 text-left">Labor % vs Target</th>
                      <th className="px-4 py-3 text-right">Open Exc.</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {stores.map((row) => {
                      const overTarget = row.variance_to_target_pct > 0;
                      const barWidth = computeLaborBarWidthPct(row.labor_pct);
                      const targetMarker = computeLaborBarWidthPct(row.target_labor_pct);
                      return (
                        <tr key={row.store_code} className="hover:bg-slate-50/70">
                          <td className="px-4 py-3">
                            <div className="font-semibold text-slate-900">{row.store_code}</div>
                            <div className="text-xs text-slate-500">
                              {row.concept_name} &middot; {row.region}
                            </div>
                          </td>
                          <td className="px-4 py-3 text-right font-mono">{formatCurrency(row.net_sales)}</td>
                          <td className="px-4 py-3 text-right font-mono">{formatCurrency(row.ukg_paid_labor)}</td>
                          <td className="px-4 py-3 text-right font-mono">{formatCurrency(row.toast_worked_labor)}</td>
                          <td
                            className={`px-4 py-3 text-right font-mono font-medium ${
                              Math.abs(row.ukg_vs_toast_variance) > 250 ? "text-amber-700" : "text-slate-700"
                            }`}
                          >
                            {formatSignedCurrency(row.ukg_vs_toast_variance)}
                          </td>
                          <td
                            className={`px-4 py-3 text-right font-mono ${
                              row.borrowed_labor_net > 0
                                ? "text-amber-800"
                                : row.borrowed_labor_net < 0
                                  ? "text-emerald-700"
                                  : "text-slate-500"
                            }`}
                          >
                            {formatSignedCurrency(row.borrowed_labor_net)}
                          </td>
                          <td className="px-4 py-3 text-right font-mono font-semibold text-slate-900">
                            {formatCurrency(row.adjusted_labor)}
                          </td>
                          <td className="px-4 py-3">
                            <div className="flex items-center justify-between gap-2 text-xs">
                              <span className={overTarget ? "font-semibold text-rose-700" : "font-semibold text-emerald-700"}>
                                {formatPercent(row.labor_pct)}
                              </span>
                              <span className="text-slate-500">
                                Target {formatPercent(row.target_labor_pct)} ({formatSignedPercentPoints(row.variance_to_target_pct)})
                              </span>
                            </div>
                            <div className="relative mt-1.5 h-2 w-44 rounded-full bg-slate-200">
                              <div
                                className={`h-2 rounded-full ${overTarget ? "bg-rose-500" : "bg-emerald-500"}`}
                                style={{ width: `${barWidth}%` }}
                              />
                              <div
                                className="absolute top-0 h-2 w-0.5 bg-slate-900"
                                style={{ left: `${targetMarker}%` }}
                                title={`Target ${row.target_labor_pct}%`}
                              />
                            </div>
                          </td>
                          <td className="px-4 py-3 text-right">
                            <span
                              className={`inline-flex rounded-full px-2.5 py-0.5 text-xs font-semibold ${
                                row.open_exceptions > 0
                                  ? "bg-amber-100 text-amber-900"
                                  : "bg-emerald-100 text-emerald-800"
                              }`}
                            >
                              {row.open_exceptions}
                            </span>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>

            <section className="rounded-xl border border-slate-200 bg-white shadow-sm">
              <div className="border-b border-slate-200 px-5 py-4">
                <h3 className="text-sm font-semibold text-slate-900">
                  Recent High-Labor Days (&gt; Target + 4.00 pp)
                </h3>
                <p className="text-xs text-slate-500">
                  Store business days where Toast worked labor significantly outpaced net sales.
                </p>
              </div>
              <div className="grid gap-3 p-5 sm:grid-cols-2 lg:grid-cols-4">
                {breachedDays.length === 0 ? (
                  <p className="text-sm text-slate-500">No store-days exceeded the breach threshold for this filter.</p>
                ) : (
                  breachedDays.map((day) => (
                    <div
                      key={`${day.store_code}-${day.business_date}`}
                      className="rounded-lg border border-rose-200 bg-rose-50/40 p-3"
                    >
                      <div className="flex items-center justify-between text-xs font-semibold text-slate-700">
                        <span>{day.store_code}</span>
                        <span>{day.business_date}</span>
                      </div>
                      <div className="mt-1 text-lg font-bold text-rose-800">
                        {formatPercent(day.labor_pct)}{" "}
                        <span className="text-xs font-normal text-slate-500">
                          vs {formatPercent(day.target_labor_pct)}
                        </span>
                      </div>
                      <div className="mt-1 text-xs text-slate-600">
                        Sales {formatCurrency(day.net_sales)} &middot; Labor {formatCurrency(day.toast_worked_labor)}
                      </div>
                    </div>
                  ))
                )}
              </div>
            </section>
          </div>
        );
      }

      case "exceptions":
        return (
          <section className="rounded-xl border border-slate-200 bg-white shadow-sm">
            <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-4">
              <div>
                <h2 className="text-base font-semibold text-slate-900">Reconciliation Exception Triage Queue</h2>
                <p className="text-xs text-slate-500">
                  Filter by severity, category, store, or status and record audit-logged triage actions.
                </p>
              </div>
              <a
                href={exceptionsExportUrl()}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
              >
                Export Exceptions CSV
              </a>
            </div>

            <div className="grid gap-3 border-b border-slate-200 bg-slate-50/70 px-5 py-3 sm:grid-cols-2 lg:grid-cols-5">
              <select
                aria-label="Filter by severity"
                value={severityFilter}
                onChange={(e) => setSeverityFilter(e.target.value as Severity | "ALL")}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs"
              >
                {SEVERITIES.map((sev) => (
                  <option key={sev} value={sev}>
                    Severity: {sev}
                  </option>
                ))}
              </select>
              <select
                aria-label="Filter by status"
                value={statusFilter}
                onChange={(e) => setStatusFilter(e.target.value as ExceptionStatus | "ALL")}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs"
              >
                {STATUSES.map((st) => (
                  <option key={st} value={st}>
                    Status: {st}
                  </option>
                ))}
              </select>
              <select
                aria-label="Filter by category"
                value={categoryFilter}
                onChange={(e) => setCategoryFilter(e.target.value)}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs"
              >
                {categories.map((cat) => (
                  <option key={cat} value={cat}>
                    Category: {cat}
                  </option>
                ))}
              </select>
              <select
                aria-label="Filter by store"
                value={storeFilter}
                onChange={(e) => setStoreFilter(e.target.value)}
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs"
              >
                {storeOptions.map((code) => (
                  <option key={code} value={code}>
                    Store: {code}
                  </option>
                ))}
              </select>
              <input
                type="search"
                value={searchQuery}
                onChange={(e) => setSearchQuery(e.target.value)}
                placeholder="Search employee, GUID, summary..."
                className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs"
              />
            </div>

            <div className="divide-y divide-slate-100">
              {filteredExceptions.length === 0 ? (
                <div className="p-8 text-center text-sm text-slate-500">
                  No reconciliation exceptions match the active filters.
                </div>
              ) : (
                filteredExceptions.map((exc) => {
                  const sev = severityMeta(exc.severity);
                  const st = statusMeta(exc.status);
                  const isBusy = busyId === exc.exception_id;
                  return (
                    <div key={exc.exception_id} className="flex flex-col gap-3 px-5 py-4 lg:flex-row lg:items-center lg:justify-between">
                      <div className="min-w-0 flex-1 space-y-1">
                        <div className="flex flex-wrap items-center gap-2">
                          <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${sev.className}`}>
                            {sev.label}
                          </span>
                          <span className={`rounded-full px-2 py-0.5 text-xs font-medium ${st.className}`}>
                            {st.label}
                          </span>
                          <span className="rounded bg-slate-100 px-2 py-0.5 font-mono text-xs text-slate-700">
                            {exc.category}
                          </span>
                          <span className="text-xs text-slate-500">
                            {exc.store_code} ({exc.concept_name}) &middot; Period {exc.period_end}
                          </span>
                        </div>
                        <p className="text-sm font-medium text-slate-900">{exc.summary}</p>
                        <div className="flex flex-wrap gap-4 text-xs text-slate-500">
                          <span>Dollar Impact: <strong className="font-mono text-slate-800">{formatCurrency(exc.dollar_impact)}</strong></span>
                          {exc.ukg_employee_id ? <span>UKG ID: <code className="text-slate-700">{exc.ukg_employee_id}</code></span> : null}
                          {exc.toast_employee_guid ? <span>Toast GUID: <code className="text-slate-700">{exc.toast_employee_guid}</code></span> : null}
                          {exc.resolution_note ? <span>Note: <em>{exc.resolution_note}</em></span> : null}
                        </div>
                      </div>

                      <div className="flex flex-wrap items-center gap-2">
                        <input
                          type="text"
                          value={noteByExc[exc.exception_id] ?? ""}
                          onChange={(e) =>
                            setNoteByExc((prev) => ({ ...prev, [exc.exception_id]: e.target.value }))
                          }
                          placeholder="Resolution note..."
                          className="w-48 rounded-lg border border-slate-300 px-2.5 py-1.5 text-xs"
                        />
                        {exc.status !== "ACKNOWLEDGED" ? (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => void handleTriage(exc.exception_id, "ACKNOWLEDGED")}
                            className="rounded-lg border border-amber-300 bg-amber-50 px-2.5 py-1.5 text-xs font-semibold text-amber-900 hover:bg-amber-100 disabled:opacity-50"
                          >
                            Acknowledge
                          </button>
                        ) : null}
                        {exc.status !== "RESOLVED" ? (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => void handleTriage(exc.exception_id, "RESOLVED")}
                            className="rounded-lg border border-emerald-300 bg-emerald-600 px-2.5 py-1.5 text-xs font-semibold text-white hover:bg-emerald-700 disabled:opacity-50"
                          >
                            Resolve
                          </button>
                        ) : (
                          <button
                            type="button"
                            disabled={isBusy}
                            onClick={() => void handleTriage(exc.exception_id, "OPEN")}
                            className="rounded-lg border border-slate-300 bg-white px-2.5 py-1.5 text-xs font-semibold text-slate-700 hover:bg-slate-50 disabled:opacity-50"
                          >
                            Reopen
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })
              )}
            </div>
          </section>
        );

      case "crosswalk": {
        const empOptions = crosswalk?.ukg_employee_options ?? [];
        const jobOptions = crosswalk?.ukg_job_code_options ?? [];
        const jobRows = crosswalk?.job_codes ?? [];
        return (
          <div className="space-y-6">
            <section className="rounded-xl border border-slate-200 bg-white shadow-sm">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-4">
                <div>
                  <h2 className="text-base font-semibold text-slate-900">Employee Crosswalk Resolver</h2>
                  <p className="text-xs text-slate-500">
                    Deterministic matching (Override &rarr; Payroll ID &rarr; Email &rarr; Name+Store) with live manual overrides and audit logging.
                  </p>
                </div>
                <div className="flex flex-wrap gap-1.5">
                  {TIERS.map((tier) => (
                    <button
                      key={tier}
                      type="button"
                      onClick={() => setTierFilter(tier)}
                      className={`rounded-lg px-2.5 py-1 text-xs font-medium ${
                        tierFilter === tier
                          ? "bg-slate-900 text-white"
                          : "border border-slate-200 bg-white text-slate-700 hover:bg-slate-50"
                      }`}
                    >
                      {tier}
                    </button>
                  ))}
                </div>
              </div>

              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-sm">
                  <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-500">
                    <tr>
                      <th className="px-4 py-3 text-left">Toast GUID &amp; Observed Info</th>
                      <th className="px-4 py-3 text-left">Confidence Tier</th>
                      <th className="px-4 py-3 text-left">Matched UKG Employee</th>
                      <th className="px-4 py-3 text-left">Manual Override</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {filteredCrosswalkEmployees.slice(0, 40).map((row) => {
                      const tier = confidenceMeta(row.confidence_tier);
                      const isBusy = busyId === row.toast_employee_guid;
                      return (
                        <tr key={row.toast_employee_guid} className="hover:bg-slate-50/70">
                          <td className="px-4 py-3">
                            <div className="font-mono text-xs font-semibold text-slate-900">{row.toast_employee_guid}</div>
                            <div className="text-xs text-slate-600">
                              {row.observed_name} &middot; {row.observed_store_code}
                            </div>
                            <div className="text-xs text-slate-400">
                              {row.observed_email ?? "no email"} &middot; Payroll ID: {row.observed_payroll_id ?? "missing"}
                            </div>
                          </td>
                          <td className="px-4 py-3">
                            <span className={`inline-flex rounded-full px-2.5 py-0.5 text-xs font-semibold ${tier.className}`}>
                              {tier.label}
                            </span>
                            <div className="mt-1 text-xs text-slate-500">{row.match_method}</div>
                          </td>
                          <td className="px-4 py-3">
                            {row.ukg_employee_id ? (
                              <div>
                                <div className="font-semibold text-slate-900">
                                  {row.ukg_employee_id} &middot; {row.ukg_employee_name}
                                </div>
                                <div className="text-xs text-slate-500">Home: {row.home_store_code}</div>
                              </div>
                            ) : (
                              <span className="text-xs font-semibold text-rose-700">Unresolved</span>
                            )}
                          </td>
                          <td className="px-4 py-3">
                            <div className="flex flex-wrap items-center gap-2">
                              <select
                                aria-label={`Select UKG employee for ${row.toast_employee_guid}`}
                                value={empTargetByGuid[row.toast_employee_guid] ?? row.ukg_employee_id ?? ""}
                                onChange={(e) =>
                                  setEmpTargetByGuid((prev) => ({
                                    ...prev,
                                    [row.toast_employee_guid]: e.target.value,
                                  }))
                                }
                                className="w-56 rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs"
                              >
                                <option value="">Choose UKG employee...</option>
                                {empOptions.map((opt) => (
                                  <option key={opt.ukg_employee_id} value={opt.ukg_employee_id}>
                                    {opt.ukg_employee_id} - {opt.full_name} ({opt.home_store_code})
                                  </option>
                                ))}
                              </select>
                              <input
                                type="text"
                                value={empReasonByGuid[row.toast_employee_guid] ?? ""}
                                onChange={(e) =>
                                  setEmpReasonByGuid((prev) => ({
                                    ...prev,
                                    [row.toast_employee_guid]: e.target.value,
                                  }))
                                }
                                placeholder="Override reason"
                                className="w-40 rounded-lg border border-slate-300 px-2 py-1 text-xs"
                              />
                              <button
                                type="button"
                                disabled={isBusy}
                                onClick={() => void handleEmployeeOverride(row.toast_employee_guid)}
                                className="rounded-lg bg-slate-900 px-2.5 py-1 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                              >
                                Apply
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>

            <section className="rounded-xl border border-slate-200 bg-white shadow-sm">
              <div className="border-b border-slate-200 px-5 py-4">
                <h3 className="text-base font-semibold text-slate-900">Toast &rarr; UKG Job-Code Crosswalk</h3>
                <p className="text-xs text-slate-500">
                  Resolve unmapped store POS job codes to UKG payroll job codes; exceptions auto-resolve on reconciliation rerun.
                </p>
              </div>
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-sm">
                  <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-500">
                    <tr>
                      <th className="px-4 py-3 text-left">Toast Job Code</th>
                      <th className="px-4 py-3 text-left">UKG Job Code</th>
                      <th className="px-4 py-3 text-left">Department</th>
                      <th className="px-4 py-3 text-left">Method</th>
                      <th className="px-4 py-3 text-left">Override</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {jobRows.map((job) => {
                      const isBusy = busyId === job.toast_job_code;
                      return (
                        <tr key={job.toast_job_code}>
                          <td className="px-4 py-3 font-mono text-xs font-semibold text-slate-900">{job.toast_job_code}</td>
                          <td className="px-4 py-3 font-mono text-xs">
                            {job.ukg_job_code ?? <span className="font-semibold text-rose-700">UNMAPPED</span>}
                          </td>
                          <td className="px-4 py-3 text-xs text-slate-600">{job.department}</td>
                          <td className="px-4 py-3 text-xs text-slate-600">{job.match_method}</td>
                          <td className="px-4 py-3">
                            <div className="flex items-center gap-2">
                              <select
                                aria-label={`Select UKG job code for ${job.toast_job_code}`}
                                value={jobTargetByCode[job.toast_job_code] ?? job.ukg_job_code ?? ""}
                                onChange={(e) =>
                                  setJobTargetByCode((prev) => ({
                                    ...prev,
                                    [job.toast_job_code]: e.target.value,
                                  }))
                                }
                                className="rounded-lg border border-slate-300 bg-white px-2 py-1 text-xs"
                              >
                                <option value="">Choose UKG job code...</option>
                                {jobOptions.map((code) => (
                                  <option key={code} value={code}>
                                    {code}
                                  </option>
                                ))}
                              </select>
                              <button
                                type="button"
                                disabled={isBusy}
                                onClick={() => void handleJobOverride(job.toast_job_code)}
                                className="rounded-lg bg-slate-900 px-2.5 py-1 text-xs font-semibold text-white hover:bg-slate-800 disabled:opacity-50"
                              >
                                Map
                              </button>
                            </div>
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>
          </div>
        );
      }

      case "journal": {
        const legs = allocations?.allocations ?? [];
        return (
          <div className="space-y-6">
            <section className="rounded-xl border border-slate-200 bg-white shadow-sm">
              <div className="flex flex-wrap items-center justify-between gap-3 border-b border-slate-200 px-5 py-4">
                <div>
                  <h2 className="text-base font-semibold text-slate-900">
                    Inter-Store Borrowed-Labor Journal Allocations
                  </h2>
                  <p className="text-xs text-slate-500">
                    Zero-sum reallocations moving labor dollars from home store (CREDIT) to working store (DEBIT).
                  </p>
                </div>
                <div className="flex items-center gap-3">
                  <span
                    className={`rounded-full px-3 py-1 text-xs font-semibold ${
                      allocations?.is_zero_sum
                        ? "bg-emerald-100 text-emerald-800"
                        : "bg-rose-100 text-rose-800"
                    }`}
                  >
                    Net Check: {formatCurrency(allocations?.net_sum ?? 0)} ({allocations?.is_zero_sum ? "ZERO-SUM OK" : "IMBALANCED"})
                  </span>
                  <a
                    href={glAdjustmentsExportUrl(periodEnd === "ALL" ? undefined : periodEnd)}
                    className="rounded-lg border border-slate-300 bg-white px-3 py-1.5 text-xs font-medium text-slate-700 hover:bg-slate-50"
                  >
                    Export GL CSV
                  </a>
                </div>
              </div>
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-sm">
                  <thead className="bg-slate-50 text-xs font-semibold uppercase tracking-wide text-slate-500">
                    <tr>
                      <th className="px-4 py-3 text-left">Business Date</th>
                      <th className="px-4 py-3 text-left">Employee</th>
                      <th className="px-4 py-3 text-left">Transfer Path</th>
                      <th className="px-4 py-3 text-left">Entry Side</th>
                      <th className="px-4 py-3 text-left">GL Store</th>
                      <th className="px-4 py-3 text-right">Signed Hours</th>
                      <th className="px-4 py-3 text-right">Signed Amount</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {legs.slice(0, 50).map((leg) => {
                      const side = entrySideMeta(leg.entry_side);
                      return (
                        <tr key={leg.allocation_id}>
                          <td className="px-4 py-2.5 font-mono text-xs">{leg.business_date}</td>
                          <td className="px-4 py-2.5 font-mono text-xs">{leg.ukg_employee_id}</td>
                          <td className="px-4 py-2.5 text-xs text-slate-600">
                            {leg.home_store_code} &rarr; {leg.work_store_code}
                          </td>
                          <td className="px-4 py-2.5">
                            <span className={`rounded-full px-2 py-0.5 text-xs font-semibold ${side.className}`}>
                              {side.label}
                            </span>
                          </td>
                          <td className="px-4 py-2.5 font-mono text-xs font-semibold">{leg.store_code}</td>
                          <td className="px-4 py-2.5 text-right font-mono text-xs">{leg.signed_hours.toFixed(2)}</td>
                          <td className="px-4 py-2.5 text-right font-mono text-xs font-semibold">
                            {formatSignedCurrency(leg.signed_amount)}
                          </td>
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            </section>

            <section className="rounded-xl border border-slate-200 bg-white shadow-sm">
              <div className="border-b border-slate-200 px-5 py-4">
                <h3 className="text-base font-semibold text-slate-900">Content-Hash Ingestion Batch History</h3>
                <p className="text-xs text-slate-500">
                  Idempotent batch ledger tracking created, updated, unchanged, quarantined, and duplicate-skipped files.
                </p>
              </div>
              <div className="overflow-x-auto">
                <table className="min-w-full divide-y divide-slate-200 text-xs">
                  <thead className="bg-slate-50 font-semibold uppercase tracking-wide text-slate-500">
                    <tr>
                      <th className="px-4 py-2.5 text-left">File</th>
                      <th className="px-4 py-2.5 text-left">Source</th>
                      <th className="px-4 py-2.5 text-left">Status</th>
                      <th className="px-4 py-2.5 text-right">Created</th>
                      <th className="px-4 py-2.5 text-right">Updated</th>
                      <th className="px-4 py-2.5 text-right">Unchanged</th>
                      <th className="px-4 py-2.5 text-right">Quarantined</th>
                      <th className="px-4 py-2.5 text-left">SHA-256 Prefix</th>
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {batches.slice(0, 30).map((b) => (
                      <tr key={b.batch_id}>
                        <td className="px-4 py-2 font-mono text-slate-900">{b.file_name}</td>
                        <td className="px-4 py-2 text-slate-600">{b.source_system} / {b.source_type}</td>
                        <td className="px-4 py-2">
                          <span
                            className={`rounded-full px-2 py-0.5 font-semibold ${
                              b.status === "DUPLICATE_SKIPPED"
                                ? "bg-sky-100 text-sky-900"
                                : "bg-emerald-100 text-emerald-800"
                            }`}
                          >
                            {b.status}
                          </span>
                        </td>
                        <td className="px-4 py-2 text-right font-mono">{b.created_count}</td>
                        <td className="px-4 py-2 text-right font-mono">{b.updated_count}</td>
                        <td className="px-4 py-2 text-right font-mono">{b.unchanged_count}</td>
                        <td className="px-4 py-2 text-right font-mono">{b.quarantined_count}</td>
                        <td className="px-4 py-2 font-mono text-slate-500">{b.content_hash.slice(0, 12)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </section>
          </div>
        );
      }

      default:
        return assertNever(tab);
    }
  };

  return (
    <div className="min-h-screen bg-slate-50">
      <header className="border-b border-slate-200 bg-slate-900 text-white">
        <div className="mx-auto max-w-7xl px-4 py-5 sm:px-6">
          <div className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <div className="flex items-center gap-2">
                <span className="rounded bg-amber-400/20 px-2 py-0.5 text-[11px] font-semibold uppercase tracking-wider text-amber-300">
                  Synthetic Hospitality Data &middot; Personal Project
                </span>
              </div>
              <h1 className="mt-1 text-xl font-bold tracking-tight">
                UKG &harr; Toast POS HR &amp; Labor Reconciliation Workbench
              </h1>
              <p className="text-xs text-slate-300">
                Oak &amp; Ember &middot; Copper Vine &middot; Central Food Hall (No UKG, Toast, or client affiliation)
              </p>
            </div>

            <div className="flex flex-wrap items-center gap-2">
              <select
                aria-label="Filter concept"
                value={concept}
                onChange={(e) => setConcept(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-white"
              >
                <option value="ALL">All Concepts</option>
                {(overview?.concepts ?? []).map((c) => (
                  <option key={c} value={c}>
                    {c}
                  </option>
                ))}
              </select>

              <select
                aria-label="Filter pay period"
                value={periodEnd}
                onChange={(e) => setPeriodEnd(e.target.value)}
                className="rounded-lg border border-slate-700 bg-slate-800 px-3 py-1.5 text-xs text-white"
              >
                <option value="ALL">All 4 Pay Periods</option>
                {(overview?.periods ?? []).map((p) => (
                  <option key={p} value={p}>
                    Period Ending {p}
                  </option>
                ))}
              </select>

              <button
                type="button"
                onClick={() => void loadData()}
                className="rounded-lg bg-amber-500 px-3 py-1.5 text-xs font-semibold text-slate-950 hover:bg-amber-400"
              >
                Refresh
              </button>
            </div>
          </div>
        </div>
      </header>

      <main className="mx-auto max-w-7xl space-y-6 px-4 py-6 sm:px-6">
        {error ? (
          <div className="rounded-xl border border-rose-300 bg-rose-50 px-4 py-3 text-sm text-rose-900">
            <div className="font-semibold">Backend Connection Error</div>
            <p className="mt-1 text-xs">
              {error}. Ensure the local FastAPI API is running at <code>{DEFAULT_API_BASE}</code> via{" "}
              <code>uv run ukg-bridge serve --db /tmp/ukg_demo.sqlite</code>.
            </p>
          </div>
        ) : null}

        {banner ? (
          <div className="rounded-xl border border-emerald-300 bg-emerald-50 px-4 py-2.5 text-xs font-medium text-emerald-900">
            {banner}
          </div>
        ) : null}

        <section className="grid gap-4 sm:grid-cols-2 lg:grid-cols-5">
          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="text-xs font-medium text-slate-500">Toast Net Sales</div>
            <div className="mt-1 font-mono text-2xl font-bold text-slate-900">
              {overview ? formatCurrency(overview.total_net_sales) : "--"}
            </div>
            <div className="mt-1 text-xs text-slate-500">
              {overview ? `${overview.store_count} stores · ${overview.toast_punch_count.toLocaleString()} punches` : ""}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="text-xs font-medium text-slate-500">UKG Paid vs Toast Worked</div>
            <div className="mt-1 font-mono text-2xl font-bold text-slate-900">
              {overview ? formatCurrency(overview.total_ukg_paid_labor) : "--"}
            </div>
            <div className="mt-1 text-xs text-slate-600">
              Toast: {overview ? formatCurrency(overview.total_toast_worked_labor) : "--"} (
              <span className="font-semibold text-amber-700">
                {overview ? formatSignedCurrency(overview.ukg_vs_toast_variance) : "--"}
              </span>
              )
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="text-xs font-medium text-slate-500">Blended Labor % of Sales</div>
            <div className="mt-1 font-mono text-2xl font-bold text-slate-900">
              {overview ? formatPercent(overview.blended_labor_pct) : "--"}
            </div>
            <div className="mt-1 text-xs text-slate-500">
              {overview ? `${overview.employee_count} UKG employees · ${overview.ukg_payroll_line_count} lines` : ""}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="text-xs font-medium text-slate-500">Borrowed Labor Reallocated</div>
            <div className="mt-1 font-mono text-2xl font-bold text-slate-900">
              {overview ? formatCurrency(overview.borrowed_labor_gross) : "--"}
            </div>
            <div className="mt-1 text-xs font-semibold text-emerald-700">
              Net check: {overview ? formatCurrency(overview.borrowed_labor_net_check) : "--"}
            </div>
          </div>

          <div className="rounded-xl border border-slate-200 bg-white p-4 shadow-sm">
            <div className="text-xs font-medium text-slate-500">Open Exceptions</div>
            <div className="mt-1 font-mono text-2xl font-bold text-rose-700">
              {overview ? overview.open_exceptions : "--"}
            </div>
            <div className="mt-1 text-xs text-slate-600">
              {overview
                ? `CRIT ${overview.exceptions_by_severity.CRITICAL ?? 0} · HIGH ${overview.exceptions_by_severity.HIGH ?? 0} · MED ${overview.exceptions_by_severity.MEDIUM ?? 0}`
                : ""}
            </div>
          </div>
        </section>

        <nav className="flex flex-wrap gap-2 border-b border-slate-200 pb-3" aria-label="Workbench sections">
          {TABS.map((tab) => (
            <button
              key={tab}
              type="button"
              onClick={() => setActiveTab(tab)}
              className={`rounded-lg px-4 py-2 text-sm font-semibold transition ${
                activeTab === tab
                  ? "bg-slate-900 text-white shadow-sm"
                  : "border border-slate-200 bg-white text-slate-700 hover:bg-slate-100"
              }`}
            >
              {tabLabel(tab)}
            </button>
          ))}
        </nav>

        {loading && !overview ? (
          <div className="rounded-xl border border-slate-200 bg-white p-10 text-center text-sm text-slate-500">
            Loading reconciliation metrics from local FastAPI backend...
          </div>
        ) : (
          renderTabContent(activeTab)
        )}
      </main>
    </div>
  );
}
