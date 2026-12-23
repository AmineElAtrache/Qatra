type JsonRecord = Record<string, unknown>;

export interface FarmerPrithviReport {
  status?: unknown;
  anomaly_detection?: unknown;
  spectral_xai?: unknown;
  ndvi_ndmi_comparison?: unknown;
}

const BAND_LABELS: Record<string, string> = {
  Blue: "la lumière bleue",
  Green: "la lumière verte",
  Red: "la lumière rouge",
  NIR: "le proche infrarouge",
  SWIR1: "la bande infrarouge liée à la réponse de la surface",
  SWIR2: "la bande infrarouge à ondes courtes",
};

function isRecord(value: unknown): value is JsonRecord {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function availableInfluences(value: unknown): string[] {
  if (!Array.isArray(value)) return [];

  return value.flatMap((item: unknown) => {
    if (!isRecord(item) || typeof item.band !== "string") return [];
    const label = BAND_LABELS[item.band];
    const influence = item.mean_signed_influence;
    if (!label || typeof influence !== "number" || !Number.isFinite(influence) || influence === 0) {
      return [];
    }

    const direction = influence > 0 ? "renforcé" : "atténué";
    return [`La contribution de ${label} a ${direction} sa réponse spectrale.`];
  });
}

export function farmerAnalysisSummary(report: FarmerPrithviReport): string {
  const anomaly = isRecord(report.anomaly_detection) ? report.anomaly_detection : {};
  const reason = anomaly.reason;

  if (reason === "insufficient_historical_references" || reason === "insufficient_reference_acquisitions") {
    return "Pas assez d’observations historiques pour évaluer les changements inhabituels.";
  }
  if (reason === "no_valid_shared_patches") {
    return "Les données disponibles ne permettent pas de conclure sur les changements inhabituels.";
  }
  if (report.status === "unavailable") {
    return "Les données disponibles ne permettent pas de conclure sur les changements inhabituels.";
  }

  const parts: string[] = [];
  const count = anomaly.anomalous_patches;
  if (typeof count === "number" && Number.isInteger(count) && count >= 0) {
    parts.push(count === 0
      ? "Aucun signal inhabituel marqué dans les zones de contexte analysables."
      : `${count} zones de contexte signalées pour examen; ce résultat ne localise pas un problème précis dans la parcelle.`);
  } else {
    parts.push("Les données disponibles ne permettent pas de conclure sur les changements inhabituels.");
  }

  const spectral = isRecord(report.spectral_xai) ? report.spectral_xai : {};
  const influences = spectral.status === "complete"
    ? availableInfluences(spectral.band_influence)
    : [];
  parts.push(influences.length
    ? influences.join(" ")
    : "L’explication spectrale n’est pas disponible.");

  const comparison = isRecord(report.ndvi_ndmi_comparison) ? report.ndvi_ndmi_comparison : {};
  if (comparison.status !== "complete") {
    parts.push("La comparaison NDVI/NDMI est indisponible ou partielle.");
  }

  parts.push("L’explication n’identifie pas la cause; ces signaux restent des indicateurs, sans confirmer à eux seuls un stress agricole.");
  return parts.join(" ");
}
