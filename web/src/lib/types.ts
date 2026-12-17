/** Shapes from docs/contract.json and backend/app/api/v1. Never invent fields. */

export type Status = "show_dose" | "needs_check";

/** GeoJSON Feature as returned by the API (`geojson` field). Coordinates are [lon, lat]. */
export interface PlotFeature {
  type: "Feature";
  properties?: Record<string, unknown>;
  geometry: { type: "Polygon"; coordinates: number[][][] } | { type: "MultiPolygon"; coordinates: number[][][][] };
}

/** Agronomy seat, week 5: totals since 1 September. */
export interface SeasonTotals {
  season_start: string;
  days_counted: number;
  days_missing_etc: number;
  etc_mm: number | null;
  rain_mm: number | null;
  water_advised_mm: number | null;
  water_advised_m3: number | null;
  /** Final week: completeness. A missing day is counted here, never as 0. */
  days_elapsed?: number;
  days_without_record?: number;
  days_missing_rain?: number;
  days_with_dose?: number;
  days_needs_check?: number;
  /** Water the farmer reported as applied. null = no record (not zero). */
  water_applied_mm?: number | null;
  days_with_applied?: number;
  complete?: boolean;
}
export type Risk = "low" | "medium" | "high";

export interface Recommendation {
  plot_id: string;
  crop?: string;
  stage?: string | null;
  area_ha?: number | null;
  irrigation_method?: string | null;
  et0_mm_day?: number | null;
  et0_source?: string | null;
  kc?: number | null;
  etc_mm?: number | null;
  effective_rain_mm?: number | null;
  gross_irrigation_mm?: number | null;
  display_dose?: number | null;
  ndvi?: number | null;
  ndwi?: number | null;
  ndvi_observed_at?: string | null;
  valid_pixel_pct?: number | null;
  satellite_source?: string | null;
  satellite_quality?: string | null;
  wind_kmh?: number | null;
  spray_blocked?: boolean;
  spray_volume_l?: number | null;
  disease_risk?: Risk | null;
  fungal_risk?: Risk | null;
  fungal_factors?: string[] | null;
  humidity_pct?: number | null;
  temperature_c?: number | null;
  season?: SeasonTotals | null;
  status: Status;
  reasons?: string[];
  engine_version?: string;
  weather_observed_at?: string | null;
  weather_quality?: string | null;
  texts?: { fr?: string; darija?: string; ar?: string };
  text_fr?: string;
  text_ary?: string;
  text_ar?: string;
}

export interface Plot {
  id: number;
  public_id: string;
  crop: string;
  stage: string;
  irrigation_method: string;
  area_ha: number;
  geojson?: PlotFeature | null;
}

export interface PlotCreate {
  public_id: string;
  crop: string;
  stage: string;
  irrigation_method: string;
  area_ha: number;
  last_irrigation_on?: string | null;
  coordinates?: number[][][] | null;
}

export interface AdvisorPlot {
  public_id: string;
  stage: string | null;
  status: Status | null;
  etc_mm: number | null;
  gross_irrigation_mm: number | null;
  geojson?: PlotFeature | null;
  ndvi_observed_at?: string | null;
  season_start?: string | null;
  season_days?: number | null;
  season_etc_mm?: number | null;
  season_rain_mm?: number | null;
  season_water_mm?: number | null;
  season_water_m3?: number | null;
}

export interface AppNotification {
  id: number;
  plot_id: string | null;
  channel: string;
  body: string;
  status: string;
  created_at: string;
}

export interface Session {
  token: string;
  role: "farmer" | "advisor";
  email: string;
}

export interface AskAnswer {
  metric_id?: number | null;
  helpful?: boolean | null;
  answer: {
    language: "en" | "fr" | "ar" | "darija";
    source?: "gemini" | "grok" | "local" | "template" | "fallback";
    provider?: "gemini" | "grok" | "local" | null;
    model?: string | null;
    model_lookup?: boolean | null;
    evidence?: "stored" | "unavailable" | null;
    answer: string;
    en: string;
    fr: string;
    darija: string;
    ar: string;
    note?: string;
  };
  from_recommendation_id: number | null;
}


export type SatelliteLayer = "ndvi" | "ndmi" | "ndvi_delta" | "ndmi_delta";
export interface SatelliteAcquisition {
  scene_id: string;
  observed_at: string;
  ndvi: number | null;
  ndmi: number | null;
  valid_pixel_pct: number | null;
  quality: string;
  bounds: number[] | null;
}
export interface SatelliteAnalysis {
  plot_id: string;
  analysis_id: string;
  status: "complete" | "partial" | "unavailable" | "no_data";
  plot: { bounds: number[] };
  available_acquisitions: SatelliteAcquisition[];
  acquisition_selection: { total_available_count: number | null; truncated: boolean };
  temporal_comparison: {
    earlier_scene_id: string;
    later_scene_id: string;
    earlier_observed_at: string;
    later_observed_at: string;
    ndvi_change: number | null;
    ndmi_change: number | null;
    valid_pixel_pct: number | null;
  } | null;
  spatial_difference: { shared_valid_pixel_pct: number | null } | null;
  overlays: Partial<Record<SatelliteLayer, { scene_id: string; observed_at: string }>>;
  missing_data_reasons: string[];
}
export interface SatelliteAnalysisRequest {
  start_date: string;
  end_date: string;
  earlier_scene_id?: string;
  later_scene_id?: string;
  include_spatial_difference: boolean;
  generate_overlays: boolean;
}
