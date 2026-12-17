import type { AdvisorPlot, AppNotification, AskAnswer, AskLanguage, Plot, PlotCreate, PlotUpdate, Recommendation, Session, SatelliteAnalysis, SatelliteAnalysisRequest, SatelliteLayer } from "./types";

const API = process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export function apiBase(): string {
  return API;
}

export class ApiError extends Error {
  constructor(
    public status: number,
    message: string,
  ) {
    super(message);
  }
}

async function call<T>(path: string, init: RequestInit = {}, token?: string): Promise<T> {
  const headers: Record<string, string> = { "Content-Type": "application/json" };
  if (token) headers.Authorization = `Bearer ${token}`;
  let r: Response;
  try {
    r = await fetch(`${API}/api/v1${path}`, { ...init, headers, cache: "no-store" });
  } catch {
    throw new ApiError(0, "L'API ne répond pas. Vérifiez que le backend tourne sur " + API + ".");
  }
  if (!r.ok) {
    let detail = r.statusText;
    try {
      const body = await r.json();
      if (typeof body?.detail === "string") detail = body.detail;
      else if (Array.isArray(body?.detail)) {
        // FastAPI validation errors: [{loc, msg, ...}] → one readable line.
        const msgs = body.detail.map((d: { msg?: string }) => d?.msg).filter(Boolean);
        if (msgs.length) detail = msgs.join(" ; ");
      }
    } catch {
      /* body not JSON */
    }
    throw new ApiError(r.status, detail);
  }
  return r.json() as Promise<T>;
}

export function apiHealth(): Promise<{ status: string }> {
  return call("/health");
}

type TokenOut = { access_token: string; role: Session["role"] };

export async function login(email: string, password: string): Promise<Session> {
  const t = await call<TokenOut>("/auth/login", { method: "POST", body: JSON.stringify({ email, password }) });
  return { token: t.access_token, role: t.role, email };
}

export async function register(
  email: string,
  password: string,
  full_name: string,
  role: Session["role"],
): Promise<Session> {
  const t = await call<TokenOut>("/auth/register", {
    method: "POST",
    body: JSON.stringify({ email, password, full_name, role }),
  });
  return { token: t.access_token, role: t.role, email };
}

export const listPlots = (token: string) => call<Plot[]>("/plots", {}, token);

export const createPlot = (token: string, body: PlotCreate) =>
  call<Plot>("/plots", { method: "POST", body: JSON.stringify(body) }, token);

export const updatePlot = (token: string, plotId: string, body: PlotUpdate) =>
  call<Plot>(`/plots/${encodeURIComponent(plotId)}`, { method: "PATCH", body: JSON.stringify(body) }, token);

export const runRecommendation = (token: string, plotId: string) =>
  call<{ id: number; recommendation: Recommendation }>(
    `/plots/${encodeURIComponent(plotId)}/recommendation`,
    { method: "POST" },
    token,
  );

export const listRecommendations = (token: string, plotId: string) =>
  call<{ id: number; status: string; created_at: string; payload: Recommendation }[]>(
    `/plots/${encodeURIComponent(plotId)}/recommendations`,
    {},
    token,
  );

export async function getSatelliteOverlay(
  token: string,
  plotId: string,
  layer?: { type: SatelliteLayer; analysisId: string },
): Promise<{ url: string; bounds: [[number, number], [number, number]] }> {
  const path = layer
    ? `satellite-overlays/${layer.type}?analysis_id=${encodeURIComponent(layer.analysisId)}`
    : "satellite-overlay";
  let response: Response;
  try {
    response = await fetch(`${API}/api/v1/plots/${encodeURIComponent(plotId)}/${path}`, {
      headers: { Authorization: `Bearer ${token}` },
      cache: "no-store",
    });
  } catch {
    throw new ApiError(0, "L'API ne répond pas.");
  }
  if (!response.ok) {
    throw new ApiError(response.status, response.statusText || "Overlay indisponible");
  }
  const rawBounds = response.headers.get("X-Qatra-Overlay-Bounds");
  if (!rawBounds) throw new ApiError(502, "Les limites de l'overlay sont indisponibles.");
  let bounds: number[];
  try {
    bounds = JSON.parse(rawBounds);
  } catch {
    throw new ApiError(502, "Les limites de l'overlay sont invalides.");
  }
  if (bounds.length !== 4 || bounds.some((value) => typeof value !== "number" || !Number.isFinite(value))) {
    throw new ApiError(502, "Les limites de l'overlay sont invalides.");
  }
  const [west, south, east, north] = bounds;
  return {
    url: URL.createObjectURL(await response.blob()),
    bounds: [
      [south, west],
      [north, east],
    ],
  };
}

/** language omitted → the backend detects it from the question. */
export const askQatra = (token: string, plotId: string, question: string, language?: AskLanguage) =>
export const askHistory = (token: string, plotId: string) =>
  call<(Pick<AskAnswer, "answer" | "metric_id" | "helpful"> & { question: string })[]>(
    `/plots/${encodeURIComponent(plotId)}/ask/history`, {}, token,
  );

export interface AskSample {
  time: string;
  latency_ms: number;
  source: string;
  provider: string | null;
  helpful: boolean | null;
  attempts: number;
  retries: number;
  reported: number;
  total_tokens: number;
  reason: string | null;
}

export const askPerformance = (token: string, plotId: string, days: number) =>
  call<{ truncated: boolean; samples: AskSample[] }>(
    `/plots/${encodeURIComponent(plotId)}/ask/performance?days=${days}`, {}, token,
  );

export const rateAsk = (token: string, plotId: string, metricId: number, helpful: boolean | null) =>
  call<{ helpful: boolean | null }>(`/plots/${encodeURIComponent(plotId)}/ask/feedback/${metricId}`, {
    method: "PUT",
    body: JSON.stringify({ helpful }),
  }, token);

export const clearAskContext = (token: string, plotId: string) =>
  call<{ status: string; plot_id: string }>(`/plots/${encodeURIComponent(plotId)}/ask/clear`, {
    method: "POST",
  }, token);

export const askQatra = (token: string, plotId: string, question: string) =>
  call<AskAnswer>(`/plots/${encodeURIComponent(plotId)}/ask`, {
    method: "POST",
    body: JSON.stringify(language ? { question, language } : { question }),
  }, token);

export const advisorPlots = (token: string) => call<AdvisorPlot[]>("/advisor/plots", {}, token);

export const listNotifications = (token: string) => call<AppNotification[]>("/notifications", {}, token);

export const sendTestNotification = (token: string) =>
  call<AppNotification>("/notifications/test", { method: "POST" }, token);

/** Lets any screen ask the bell to refresh (e.g. after "Calculer aujourd'hui"). */
export const NOTIFY_EVENT = "qatra:notifications";
export function pingNotifications() {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(NOTIFY_EVENT));
}


export const analyzeSatellite = (token: string, plotId: string, body: SatelliteAnalysisRequest, signal?: AbortSignal) =>
  call<SatelliteAnalysis>(`/plots/${encodeURIComponent(plotId)}/satellite-analysis`, {
    method: "POST", body: JSON.stringify(body), signal,
  }, token);
