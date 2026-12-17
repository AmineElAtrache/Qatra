import type { AskSample } from "@/lib/api";

const reasons: Record<string, string> = {
  configuration: "Configuration du modèle", incomplete: "Génération interrompue",
  measurement: "Mesure générée refusée", timeout: "Délai dépassé", network: "Erreur réseau",
  invalid_response: "Réponse illisible", draft_validation: "Brouillon refusé",
  dialogue_validation: "Dialogue non conforme", http_429: "Limite de requêtes (429)",
  http_503: "Service indisponible (503)", unknown: "Cause inconnue",
};

export function reasonLabel(reason: string | null) {
  return reason ? reasons[reason] ?? reason.replace("http_", "HTTP ") : "Cause inconnue";
}

export const percent = (n: number, total: number) =>
  total ? (n / total).toLocaleString("fr-FR", { style: "percent", maximumFractionDigits: 1 }) : "—";

export function summarize(rows: AskSample[]) {
  const times = rows.map(r => r.latency_ms).sort((a, b) => a - b);
  const percentile = (p: number) => times[Math.ceil(p * times.length) - 1];
  const sum = (key: "attempts" | "reported" | "total_tokens" | "retries") =>
    rows.reduce((n, r) => n + r[key], 0);
  const fallback = rows.filter(r => r.source === "fallback");
  const causes = new Map<string, number>();
  for (const row of fallback) {
    const key = reasonLabel(row.reason);
    causes.set(key, (causes.get(key) ?? 0) + 1);
  }
  const rated = rows.filter(r => r.helpful !== null);
  const positive = rated.filter(r => r.helpful).length;
  return {
    median: percentile(.5), p95: percentile(.95), max: times[times.length - 1],
    attempts: sum("attempts"), reported: sum("reported"), retries: sum("retries"),
    tokens: sum("total_tokens"), rated: rated.length, positive, fallback: fallback.length,
    causes: Array.from(causes).sort((a, b) => b[1] - a[1]),
    blocked: fallback.filter(r => ["measurement", "draft_validation", "dialogue_validation"].includes(r.reason ?? "")).length,
  };
}
