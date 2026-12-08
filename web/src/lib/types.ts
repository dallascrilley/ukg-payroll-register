export type Severity = "CRITICAL" | "HIGH" | "MEDIUM" | "LOW";

export type ExceptionStatus = "OPEN" | "ACKNOWLEDGED" | "RESOLVED";

export type ConfidenceTier = "OVERRIDE" | "HIGH" | "MEDIUM" | "LOW" | "UNMAPPED";

export type EntrySide = "DEBIT" | "CREDIT";

export type WorkbenchTab = "labor" | "exceptions" | "crosswalk" | "journal";

export type OverrideEntityType = "employee" | "job_code";

export interface OverviewResponse {
  store_count: number;
  concept_count: number;
  employee_count: number;
  toast_punch_count: number;
  ukg_payroll_line_count: number;
  periods: string[];
  concepts: string[];
  total_net_sales: number;
  total_ukg_paid_labor: number;
  total_toast_worked_labor: number;
  ukg_vs_toast_variance: number;
  blended_labor_pct: number;
  borrowed_labor_gross: number;
  borrowed_labor_net_check: number;
  open_exceptions: number;
  exceptions_by_severity: Record<string, number>;
  exceptions_by_category: Record<string, number>;
  crosswalk_tiers: Record<string, number>;
  unmapped_job_codes: number;
}

export interface StoreLaborRow {
  store_code: string;
  store_name: string;
  concept_name: string;
  region: string;
  target_labor_pct: number;
  net_sales: number;
  ukg_paid_labor: number;
  toast_worked_labor: number;
  borrowed_labor_net: number;
  adjusted_labor: number;
  ukg_vs_toast_variance: number;
  labor_pct: number;
  variance_to_target_pct: number;
  worked_hours: number;
  open_exceptions: number;
}

export interface DailyLaborPoint {
  business_date: string;
  period_end: string;
  store_code: string;
  concept_name: string;
  net_sales: number;
  toast_worked_labor: number;
  borrowed_labor_net: number;
  adjusted_labor: number;
  labor_pct: number;
  target_labor_pct: number;
}

export interface StoreLaborResponse {
  stores: StoreLaborRow[];
  daily: DailyLaborPoint[];
}

export interface ExceptionRecord {
  exception_id: string;
  period_end: string;
  store_code: string;
  concept_name: string;
  category: string;
  severity: Severity;
  status: ExceptionStatus;
  ukg_employee_id: string | null;
  toast_employee_guid: string | null;
  toast_punch_id: string | null;
  metric_variance: number;
  dollar_impact: number;
  summary: string;
  details: Record<string, unknown>;
  resolved_by: string | null;
  resolution_note: string | null;
  updated_at: string;
}

export interface EmployeeCrosswalkRecord {
  toast_employee_guid: string;
  ukg_employee_id: string | null;
  ukg_employee_name: string | null;
  home_store_code: string | null;
  observed_name: string;
  observed_email: string | null;
  observed_payroll_id: string | null;
  observed_store_code: string;
  match_method: string;
  confidence_tier: ConfidenceTier;
  confidence_score: number;
  status: string;
  resolved_by: string;
  notes: string | null;
}

export interface JobCodeCrosswalkRecord {
  toast_job_code: string;
  ukg_job_code: string | null;
  job_title: string;
  department: string;
  match_method: string;
  is_mapped: boolean;
}

export interface UkgEmployeeOption {
  ukg_employee_id: string;
  full_name: string;
  home_store_code: string;
  job_code: string;
  status: string;
}

export interface CrosswalkResponse {
  employees: EmployeeCrosswalkRecord[];
  job_codes: JobCodeCrosswalkRecord[];
  ukg_employee_options: UkgEmployeeOption[];
  ukg_job_code_options: string[];
}

export interface CrosswalkOverrideResponse {
  applied: boolean;
  entity_type: string;
  source_key: string;
  target_key: string;
  open_exceptions: number;
  crosswalk_tiers: Record<string, number>;
  unmapped_job_codes: number;
}

export interface AllocationRecord {
  allocation_id: string;
  journal_group_id: string;
  period_end: string;
  business_date: string;
  ukg_employee_id: string;
  home_store_code: string;
  work_store_code: string;
  entry_side: EntrySide;
  store_code: string;
  signed_hours: number;
  signed_amount: number;
  rate_used: number;
}

export interface AllocationsResponse {
  total_legs: number;
  gross_transfer: number;
  net_sum: number;
  is_zero_sum: boolean;
  allocations: AllocationRecord[];
}

export interface BatchRecord {
  batch_id: string;
  source_system: string;
  source_type: string;
  file_name: string;
  content_hash: string;
  status: string;
  created_count: number;
  updated_count: number;
  unchanged_count: number;
  quarantined_count: number;
  loaded_at: string;
}
