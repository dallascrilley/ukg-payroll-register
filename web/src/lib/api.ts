import type {
  AllocationsResponse,
  BatchRecord,
  CrosswalkOverrideResponse,
  CrosswalkResponse,
  ExceptionRecord,
  ExceptionStatus,
  OverrideEntityType,
  OverviewResponse,
  StoreLaborResponse,
} from "./types";

export const DEFAULT_API_BASE =
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000";

export class ApiError extends Error {
  readonly status: number;

  constructor(status: number, message: string) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

function buildUrl(base: string, path: string, params?: Record<string, string | undefined>): string {
  const normalizedBase = base.replace(/\/+$/, "");
  const url = new URL(`${normalizedBase}${path}`);
  if (params) {
    for (const [key, value] of Object.entries(params)) {
      if (value !== undefined && value !== "" && value !== "ALL") {
        url.searchParams.set(key, value);
      }
    }
  }
  return url.toString();
}

async function requestJson<T>(
  url: string,
  init?: RequestInit,
  fetchImpl: typeof fetch = fetch,
): Promise<T> {
  const response = await fetchImpl(url, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers ?? {}),
    },
    cache: "no-store",
  });
  if (!response.ok) {
    const detail = await response.text();
    throw new ApiError(response.status, detail || `HTTP ${response.status}`);
  }
  const data: T = await response.json();
  return data;
}

export async function fetchOverview(
  filters: { concept?: string; periodEnd?: string } = {},
  baseUrl: string = DEFAULT_API_BASE,
  fetchImpl: typeof fetch = fetch,
): Promise<OverviewResponse> {
  return requestJson<OverviewResponse>(
    buildUrl(baseUrl, "/api/overview", {
      concept: filters.concept,
      period_end: filters.periodEnd,
    }),
    undefined,
    fetchImpl,
  );
}

export async function fetchStoreLabor(
  filters: { concept?: string; periodEnd?: string } = {},
  baseUrl: string = DEFAULT_API_BASE,
  fetchImpl: typeof fetch = fetch,
): Promise<StoreLaborResponse> {
  return requestJson<StoreLaborResponse>(
    buildUrl(baseUrl, "/api/stores/labor", {
      concept: filters.concept,
      period_end: filters.periodEnd,
    }),
    undefined,
    fetchImpl,
  );
}

export async function fetchExceptions(
  filters: { concept?: string; periodEnd?: string } = {},
  baseUrl: string = DEFAULT_API_BASE,
  fetchImpl: typeof fetch = fetch,
): Promise<ExceptionRecord[]> {
  return requestJson<ExceptionRecord[]>(
    buildUrl(baseUrl, "/api/exceptions", {
      concept: filters.concept,
      period_end: filters.periodEnd,
    }),
    undefined,
    fetchImpl,
  );
}

export async function fetchCrosswalk(
  baseUrl: string = DEFAULT_API_BASE,
  fetchImpl: typeof fetch = fetch,
): Promise<CrosswalkResponse> {
  return requestJson<CrosswalkResponse>(buildUrl(baseUrl, "/api/crosswalk"), undefined, fetchImpl);
}

export async function fetchAllocations(
  filters: { periodEnd?: string } = {},
  baseUrl: string = DEFAULT_API_BASE,
  fetchImpl: typeof fetch = fetch,
): Promise<AllocationsResponse> {
  return requestJson<AllocationsResponse>(
    buildUrl(baseUrl, "/api/allocations", { period_end: filters.periodEnd }),
    undefined,
    fetchImpl,
  );
}

export async function fetchBatches(
  baseUrl: string = DEFAULT_API_BASE,
  fetchImpl: typeof fetch = fetch,
): Promise<BatchRecord[]> {
  return requestJson<BatchRecord[]>(buildUrl(baseUrl, "/api/batches"), undefined, fetchImpl);
}

export async function triageException(
  exceptionId: string,
  payload: { status: ExceptionStatus; resolutionNote?: string; actor?: string },
  baseUrl: string = DEFAULT_API_BASE,
  fetchImpl: typeof fetch = fetch,
): Promise<ExceptionRecord> {
  return requestJson<ExceptionRecord>(
    buildUrl(baseUrl, `/api/exceptions/${encodeURIComponent(exceptionId)}`),
    {
      method: "PATCH",
      body: JSON.stringify({
        status: payload.status,
        resolution_note: payload.resolutionNote ?? null,
        actor: payload.actor ?? "ops-workbench",
      }),
    },
    fetchImpl,
  );
}

export async function submitCrosswalkOverride(
  payload: {
    entityType: OverrideEntityType;
    sourceKey: string;
    targetKey: string;
    reason: string;
    actor?: string;
  },
  baseUrl: string = DEFAULT_API_BASE,
  fetchImpl: typeof fetch = fetch,
): Promise<CrosswalkOverrideResponse> {
  return requestJson<CrosswalkOverrideResponse>(
    buildUrl(baseUrl, "/api/crosswalk/overrides"),
    {
      method: "POST",
      body: JSON.stringify({
        entity_type: payload.entityType,
        source_key: payload.sourceKey,
        target_key: payload.targetKey,
        reason: payload.reason,
        actor: payload.actor ?? "ops-workbench",
      }),
    },
    fetchImpl,
  );
}

export function glAdjustmentsExportUrl(periodEnd?: string, baseUrl: string = DEFAULT_API_BASE): string {
  return buildUrl(baseUrl, "/api/exports/gl-adjustments.csv", { period_end: periodEnd });
}

export function exceptionsExportUrl(baseUrl: string = DEFAULT_API_BASE): string {
  return buildUrl(baseUrl, "/api/exports/payroll-exceptions.csv");
}
