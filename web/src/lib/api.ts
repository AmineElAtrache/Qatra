import type { AdvisorPlot, AppNotification, AskAnswer, AskLanguage, Plot, PlotCreate, PlotUpdate, Recommendation, Session, SatelliteAnalysis, SatelliteAnalysisRequest, SatelliteLayer } from "./types";

const API = process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export function apiBase(): string {
  return API;
}

export type PrithviJob = { analysis_id: string; start_date: string; end_date: string; submission_status: string; technical_status: string | null; scientific_status: string | null; current_stage: string | null; safe_error_code: string | null; created_at: string; execution_duration_seconds: number | null; missing_data_reasons: string[]; acquisition_selection_truncated: boolean | null; geometry_staleness: string };
export type PrithviHistory = { items: PrithviJob[]; page: number; page_size: number; total: number; total_pages: number };
export type PrithviReport = Record<string, any>;
export const createPrithviAnalysis = (token: string, plot: string, body: { start_date: string; end_date: string; max_acquisitions: number; min_parcel_valid_pct?: number; min_context_valid_pct?: number; confirm_uncertain_suitability?: boolean }) => call<PrithviJob>(`/plots/${encodeURIComponent(plot)}/prithvi-analyses`, { method: "POST", body: JSON.stringify(body) }, token);
export const listPrithviAnalyses = (token: string, plot: string, page = 1) => call<PrithviHistory>(`/plots/${encodeURIComponent(plot)}/prithvi-analyses?page=${page}&page_size=10`, {}, token);
export const getPrithviAnalysis = (token: string, plot: string, id: string) => call<PrithviJob>(`/plots/${encodeURIComponent(plot)}/prithvi-analyses/${encodeURIComponent(id)}`, {}, token);
export const reconcilePrithviAnalysis = (token: string, plot: string, id: string) => call<PrithviJob>(`/plots/${encodeURIComponent(plot)}/prithvi-analyses/${encodeURIComponent(id)}/reconcile`, { method: "POST" }, token);
export const getPrithviReport = (token: string, plot: string, id: string) => call<PrithviReport>(`/plots/${encodeURIComponent(plot)}/prithvi-analyses/${encodeURIComponent(id)}/report`, {}, token);
export type SatelliteExplanation = {
  analysis_id: string;
  language: "fr" | "ar" | "en";
  content: {
    observed: string;
    flag_reason: string;
    actions: string[];
    limitations: string;
    mode: "gemini" | "template";
    retryable: boolean;
  };
  model: string;
  cached: boolean;
};
export const createSatelliteExplanation = (
  token: string,
  plot: string,
  id: string,
  language: SatelliteExplanation["language"],
  retry = false,
) => call<SatelliteExplanation>(
  `/plots/${encodeURIComponent(plot)}/prithvi-analyses/${encodeURIComponent(id)}/explanation`,
  { method: "POST", body: JSON.stringify({ language, retry }) },
  token,
);
export const getPrithviArtifacts = (token: string, plot: string, id: string) => call<{ artifacts: { artifact_id: string; display_name: string; artifact_type: string; media_type: string; retrieval_url: string }[] }>(`/plots/${encodeURIComponent(plot)}/prithvi-analyses/${encodeURIComponent(id)}/artifacts`, {}, token);
export const getPrithviArtifactJson = (token: string, plot: string, analysisId: string, artifactId: string) => call<Record<string, any>>(`/plots/${encodeURIComponent(plot)}/prithvi-analyses/${encodeURIComponent(analysisId)}/artifacts/${encodeURIComponent(artifactId)}`, {}, token);
export async function getPrithviRasterPreview(token: string, plot: string, analysisId: string, artifactId: string): Promise<{ url: string; bounds: [[number, number], [number, number]]; observedAt: string }> {
  const path = `/plots/${encodeURIComponent(plot)}/prithvi-analyses/${encodeURIComponent(analysisId)}/map-layers/${encodeURIComponent(artifactId)}`;
  const response = await fetch(`${API}/api/v1${path}`, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
  if (!response.ok) throw new ApiError(response.status, response.statusText);
  if (response.headers.get("X-Qatra-Raster-CRS") !== "EPSG:4326") throw new ApiError(502, "La carte n’est pas dans un système géographique compatible.");
  let bounds: number[];
  try { bounds = JSON.parse(response.headers.get("X-Qatra-Raster-Bounds") || "null"); } catch { throw new ApiError(502, "Emprise de carte invalide"); }
  if (!Array.isArray(bounds) || bounds.length !== 4 || bounds.some(v => typeof v !== "number" || !Number.isFinite(v)) || bounds[0] < -180 || bounds[2] > 180 || bounds[1] < -90 || bounds[3] > 90 || bounds[0] >= bounds[2] || bounds[1] >= bounds[3]) throw new ApiError(502, "Emprise de carte invalide");
  return { url: URL.createObjectURL(await response.blob()), bounds: [[bounds[1], bounds[0]], [bounds[3], bounds[2]]], observedAt: response.headers.get("X-Qatra-Observed-At") || "" };
}
export async function getAuthenticatedImage(token: string, path: string): Promise<string> {
  const response = await fetch(`${API}/api/v1${path}`, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
  if (!response.ok) throw new ApiError(response.status, response.statusText);
  return URL.createObjectURL(await response.blob());
}
export async function downloadAuthenticatedArtifact(token: string, path: string, name: string, expectedMediaType?: string): Promise<void> {
  // The backend catalog deliberately returns public API URLs. Other callsites
  // pass API-relative routes, so normalize exactly once here.
  const apiPath = path.startsWith("/api/v1/") ? path : `/api/v1${path}`;
  const response = await fetch(`${API}${apiPath}`, { headers: { Authorization: `Bearer ${token}` }, cache: "no-store" });
  if (!response.ok) throw new ApiError(response.status, response.statusText);
  const mediaType = response.headers.get("Content-Type")?.split(";", 1)[0].trim().toLowerCase();
  if (expectedMediaType && mediaType !== expectedMediaType.toLowerCase()) throw new ApiError(502, "Le fichier reçu ne correspond pas au type attendu.");
  const bytes = await response.arrayBuffer();
  const signature = new Uint8Array(bytes.slice(0, 8));
  if (mediaType === "image/png" && !(signature.length >= 8 && [137,80,78,71,13,10,26,10].every((v, i) => signature[i] === v))) throw new ApiError(502, "Image PNG invalide.");
  if (mediaType === "image/tiff" && !(signature[0] === 73 && signature[1] === 73 && signature[2] === 42 && signature[3] === 0 || signature[0] === 77 && signature[1] === 77 && signature[2] === 0 && signature[3] === 42)) throw new ApiError(502, "Fichier GeoTIFF invalide.");
  if (mediaType === "application/pdf" && new TextDecoder().decode(bytes.slice(0, 5)) !== "%PDF-") throw new ApiError(502, "Document PDF invalide.");
  if (mediaType === "application/json") { try { JSON.parse(new TextDecoder().decode(bytes)); } catch { throw new ApiError(502, "Rapport JSON invalide."); } }
  const url = URL.createObjectURL(new Blob([bytes], { type: mediaType || "application/octet-stream" }));
  const link = document.createElement("a"); link.href = url; link.download = name; link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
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
    throw new ApiError(0, "Serveur Qatra injoignable. Vérifiez votre connexion, puis réessayez.");
  }
  if (!r.ok) {
    let detail = r.statusText;
    try {
      const body = await r.json();
      if (typeof body?.detail === "string") detail = body.detail;
      else if (typeof body?.detail?.code === "string") detail = body.detail.code;
      else if (Array.isArray(body?.detail)) {
        // FastAPI validation errors: [{loc, msg, ...}] → one readable line.
        const msgs = body.detail.map((d: { msg?: string }) => d?.msg).filter(Boolean);
        if (msgs.length) detail = msgs.join(" ; ");
      }
    } catch {
      /* body not JSON */
    }
    const messages: Record<string, string> = {
      "public_id already exists": "Ce nom est déjà utilisé. Ajoutez un mot ou un numéro pour distinguer votre parcelle.",
      "A valid advisor is required": "Aucun compte conseiller correspondant. Vérifiez l’adresse e-mail.",
      "Email already registered": "Cette adresse est déjà utilisée. Connectez-vous avec votre compte.",
      "Bad credentials": "Adresse e-mail ou mot de passe incorrect.",
    };
    throw new ApiError(r.status, messages[detail] ?? detail);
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

export const sharePlot = (token: string, id: string, email: string | null) =>
  call<{ advisor_id: number | null }>(`/plots/${encodeURIComponent(id)}/advisor`, {
    method: "PUT",
    body: JSON.stringify(email ? { advisor_email: email } : { advisor_id: null }),
  }, token);

export const createPlot = (token: string, body: PlotCreate) =>
  call<Plot>("/plots", { method: "POST", body: JSON.stringify(body) }, token);

export const updatePlot = (token: string, plotId: string, body: PlotUpdate) =>
  call<Plot>(`/plots/${encodeURIComponent(plotId)}`, { method: "PATCH", body: JSON.stringify(body) }, token);

export type SuitabilityAssessment = { status: "compatible" | "uncertain" | "incompatible" | "unavailable"; reason: string | null; observations: number; valid_coverage_pct: number | null; land_cover_proportions: Record<string, number> | null };
export const checkPlotSuitability = (token: string, geojson: unknown) =>
  call<SuitabilityAssessment>("/plots/suitability-check", { method: "POST", body: JSON.stringify({ geojson }) }, token);

export const runRecommendation = (token: string, plotId: string, confirmedUncertain = false) =>
  call<{ id: number; recommendation: Recommendation }>(
    `/plots/${encodeURIComponent(plotId)}/recommendation?confirm_uncertain_suitability=${confirmedUncertain}`,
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

/** Omit language to let the backend detect it from the question. */
export const askQatra = (token: string, plotId: string, question: string, language?: AskLanguage) =>
  call<AskAnswer>(`/plots/${encodeURIComponent(plotId)}/ask`, {
    method: "POST",
    body: JSON.stringify(language ? { question, language } : { question }),
  }, token);

export const advisorPlots = (token: string) => call<AdvisorPlot[]>("/advisor/plots", {}, token);

export const listNotifications = (token: string) => call<AppNotification[]>("/notifications", {}, token);

export const sendTestNotification = (token: string) =>
  call<AppNotification>("/notifications/test", { method: "POST" }, token);

export type TelegramLinkStatus = { connected: boolean; notifications_enabled: boolean };
export const getTelegramLinkStatus = (token: string) =>
  call<TelegramLinkStatus>("/telegram/link", {}, token);
export const createTelegramLink = (token: string) =>
  call<{ url: string; expires_in_seconds: number }>("/telegram/link", { method: "POST" }, token);
export const disconnectTelegram = (token: string) =>
  call<TelegramLinkStatus>("/telegram/link", { method: "DELETE" }, token);

/** Lets any screen ask the bell to refresh (e.g. after "Calculer aujourd'hui"). */
export const NOTIFY_EVENT = "qatra:notifications";
export function pingNotifications() {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(NOTIFY_EVENT));
}


export const analyzeSatellite = (token: string, plotId: string, body: SatelliteAnalysisRequest, signal?: AbortSignal) =>
  call<SatelliteAnalysis>(`/plots/${encodeURIComponent(plotId)}/satellite-analysis`, {
    method: "POST", body: JSON.stringify(body), signal,
  }, token);
