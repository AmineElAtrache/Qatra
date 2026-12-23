/** French labels for codes coming from the API. Unknown codes are shown as-is. */

export const STAGES: { value: string; label: string; sensitive: boolean }[] = [
  { value: "initial", label: "Reprise végétative", sensitive: false },
  { value: "flowering", label: "Floraison", sensitive: true },
  { value: "fruit_growth", label: "Grossissement du fruit", sensitive: true },
  { value: "maturity", label: "Maturation", sensitive: false },
  { value: "dormant", label: "Repos", sensitive: false },
];

export const METHODS: { value: string; label: string }[] = [
  { value: "drip", label: "Goutte-à-goutte" },
  { value: "surface", label: "Gravitaire" },
];

export const stageLabel = (v?: string | null) => STAGES.find((s) => s.value === v)?.label ?? v ?? "Stade inconnu";
export const methodLabel = (v?: string | null) => METHODS.find((m) => m.value === v)?.label ?? v ?? "Méthode inconnue";
export const isSensitive = (v?: string | null) => STAGES.find((s) => s.value === v)?.sensitive ?? false;

const REASONS: Record<string, string> = {
  initial: "Reprise végétative",
  flowering: "Floraison, stade sensible",
  fruit_growth: "Grossissement du fruit, stade sensible",
  maturity: "Maturation",
  dormant: "Repos végétatif",
  rain_reduces_need: "La pluie réduit le besoin",
  wind_blocks_spray: "Vent trop fort pour traiter",
  wind_unknown: "Vent inconnu, traitement suspendu",
  fungal_risk_high: "Risque fongique élevé",
  deficit_above_raw: "Réserve du sol sous le seuil",
  soil_reserve_ok: "Réserve du sol suffisante",
  missing_stage: "Stade non renseigné",
  unknown_stage: "Stade non reconnu",
  missing_irrigation_method: "Méthode d'irrigation non renseignée",
  unknown_irrigation_method: "Méthode d'irrigation non reconnue",
  missing_weather: "Météo indisponible",
  missing_et0: "Évapotranspiration non calculée",
  weather_stale: "Météo de plus de 48 h",
  missing_ndvi: "Pas d'image satellite exploitable",
  satellite_stale: "Image satellite de plus de 10 jours",
  low_valid_pixels: "Image trop nuageuse",
  invalid_weather_date: "Date de la météo invalide",
  invalid_ndvi: "Valeur NDVI invalide",
  invalid_satellite_date: "Date de l'image satellite invalide",
  missing_satellite_date: "Date de l'image satellite manquante",
  // Agronomy, final week: missing is not zero.
  missing_rain: "Pluie du jour inconnue",
  invalid_rain: "Valeur de pluie invalide",
  invalid_et0: "Évapotranspiration invalide",
  invalid_wind: "Valeur de vent invalide, traitement suspendu",
  invalid_irrigation_applied: "Irrigation déjà apportée invalide",
  dose_not_computable: "La dose n'a pas pu être calculée",
  reason_not_given: "Raison non transmise par le calcul : relancez-le",
  ok: "Données complètes",
};

/** Reasons that explain why a dose is hidden. */
export const BLOCKING = new Set([
  "missing_stage",
  "unknown_stage",
  "missing_irrigation_method",
  "unknown_irrigation_method",
  "missing_weather",
  "missing_et0",
  "weather_stale",
  "missing_ndvi",
  "satellite_stale",
  "low_valid_pixels",
  "invalid_weather_date",
  "invalid_ndvi",
  "invalid_satellite_date",
  "missing_satellite_date",
  "missing_rain",
  "invalid_rain",
  "invalid_et0",
  "invalid_irrigation_applied",
  "dose_not_computable",
]);

export const reasonLabel = (code: string) => REASONS[code] ?? code;

export const FUNGAL_FACTOR_LABEL: Record<string, string> = {
  humid_air: "air humide",
  mild_temperature: "température douce",
  rain_wets_leaves: "feuilles mouillées par la pluie",
};

export const RISK_LABEL: Record<string, string> = { low: "Faible", medium: "Moyen", high: "Élevé" };

export function fmtMm(v?: number | null, digits = 2): string {
  if (v === null || v === undefined) return "—";
  return v.toLocaleString("fr-FR", { maximumFractionDigits: digits, minimumFractionDigits: 0 });
}

export function waterVolumeM3(doseMm?: number | null, areaHa?: number | null): number | null {
  if (
    doseMm == null ||
    areaHa == null ||
    !Number.isFinite(doseMm) ||
    !Number.isFinite(areaHa) ||
    doseMm < 0 ||
    areaHa <= 0
  ) {
    return null;
  }
  const volume = doseMm * areaHa * 10;
  const rounded = Math.round(volume * 100) / 100;
  return Number.isFinite(rounded) ? rounded : null;
}

export function fmtDateTime(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("fr-FR", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit" });
}

export function fmtDate(iso?: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso.length === 10 ? iso + "T12:00:00" : iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleDateString("fr-FR", { day: "2-digit", month: "short", year: "numeric" });
}

export function daysSince(iso?: string | null): number | null {
  if (!iso) return null;
  const d = new Date(iso.length === 10 ? iso + "T00:00:00" : iso);
  if (Number.isNaN(d.getTime())) return null;
  // Compare local calendar dates: elapsed hours can be negative on the day
  // of an afternoon acquisition and can cross DST boundaries.
  const observedDay = Date.UTC(d.getFullYear(), d.getMonth(), d.getDate());
  const today = new Date();
  const todayDay = Date.UTC(today.getFullYear(), today.getMonth(), today.getDate());
  return Math.floor((todayDay - observedDay) / 86_400_000);
}
