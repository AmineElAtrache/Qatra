"use client";

import {
  CalendarClock,
  CircleX,
  CloudSun,
  Droplets,
  Leaf,
  SatelliteDish,
  ShieldAlert,
  SprayCan,
  Sun,
  TriangleAlert,
  Wind,
} from "lucide-react";
import StatusBadge from "@/components/ui/StatusBadge";
import TextsPanel from "./TextsPanel";
import {
  BLOCKING,
  FUNGAL_FACTOR_LABEL,
  RISK_LABEL,
  daysSince,
  fmtDate,
  fmtDateTime,
  fmtMm,
  methodLabel,
  reasonLabel,
  waterVolumeM3,
} from "@/lib/labels";
import type { Recommendation } from "@/lib/types";

const ET0_SOURCE_LABEL: Record<string, string> = {
  penman_monteith: "calcul FAO-56 Penman–Monteith",
  open_meteo_et0: "estimation Open-Meteo",
};

/** Result card. Every number shown here comes from the recommendation JSON. */
export default function TodayCard({
  rec,
  sample = false,
  computedAt,
}: {
  rec: Recommendation;
  sample?: boolean;
  /** When the result was stored (history row). Shown so an old result is never read as today's. */
  computedAt?: string | null;
}) {
  const dose = rec.status === "show_dose" ? (rec.display_dose ?? rec.gross_irrigation_mm ?? null) : null;
  const volumeM3 = dose === null ? null : waterVolumeM3(dose, rec.area_ha);
  const reasons = rec.reasons ?? [];
  const blocking = reasons.filter((r) => BLOCKING.has(r));
  const info = reasons.filter((r) => !BLOCKING.has(r) && r !== "ok");
  // Never invent a cause: if the API sent no blocking reason, say so plainly.
  const hiddenBecause = blocking.length ? blocking : ["reason_not_given"];
  const computedAge = daysSince(computedAt);
  const satAge = daysSince(rec.ndvi_observed_at);
  const et0Source = rec.et0_source
    ? ET0_SOURCE_LABEL[rec.et0_source] ?? rec.et0_source
    : null;
  const risk = rec.fungal_risk ?? rec.disease_risk ?? null;
  const why = (rec.fungal_factors ?? []).map((f) => FUNGAL_FACTOR_LABEL[f] ?? f);
  const riskText = risk
    ? `${RISK_LABEL[risk] ?? risk}${why.length ? ` : ${why.join(", ")}` : rec.fungal_factors ? " : temps sec" : ""}`
    : "Non évalué";

  return (
    <section className="panel result-card" aria-labelledby="today-title">
      <div className="today-head">
        <h2 id="today-title">{sample ? `Exemple sur ${rec.plot_id}` : `Résultat pour ${rec.plot_id}`}</h2>
        <div className="chips">
          {sample && <span className="badge sample">Démonstration</span>}
          <StatusBadge status={rec.status} />
        </div>
      </div>

      {computedAt && (
        <p className="small muted today-computed">
          <CalendarClock size={14} />
          Calculé le {fmtDateTime(computedAt)}
          {computedAge !== null && computedAge >= 1 ? ` (il y a ${computedAge} j : relancez le calcul pour aujourd'hui)` : ""}
        </p>
      )}

      {dose !== null ? (
        <div className="dose">
          <div className="dose-pair">
            <div>
              <p className="dose-caption">Dose indicative</p>
              <p className="dose-value num">{fmtMm(dose)} <small>mm</small></p>
            </div>
            {volumeM3 !== null && rec.area_ha != null && (
              <div>
                <p className="dose-caption">Volume pour {fmtMm(rec.area_ha)} ha</p>
                <p className="dose-value num">{volumeM3.toLocaleString("fr-FR")} <small>m³</small></p>
              </div>
            )}
          </div>
          <p className="dose-caption">{methodLabel(rec.irrigation_method)} · efficience comprise</p>
          <Ledger rec={rec} />
        </div>
      ) : (
        <div className="dose hidden" role="status">
          <p className="dose-title">
            <TriangleAlert size={22} /> Besoin à vérifier
          </p>
          <p className="dose-caption">
            La dose précise n&apos;est pas affichée tant que ces points ne sont pas confirmés.
          </p>
          <ul className="checklist">
            {hiddenBecause.map((r) => (
              <li key={r}>
                <CircleX size={17} color="var(--amber)" /> {reasonLabel(r)}
              </li>
            ))}
          </ul>
          {rec.etc_mm != null && (
            <p className="small muted" style={{ margin: "12px 0 0" }}>
              Besoin estimé de la culture : <strong className="num">{fmtMm(rec.etc_mm)} mm/j</strong> (ETc).
              Ce n&apos;est pas une dose à apporter.
            </p>
          )}
        </div>
      )}

      <div className="facts">
        <Fact
          icon={<CloudSun size={20} />}
          k="Météo"
          v={rec.weather_observed_at ? fmtDateTime(rec.weather_observed_at) : "Indisponible"}
        />
        <Fact
          icon={<SatelliteDish size={20} />}
          k="Image satellite"
          v={
            rec.ndvi_observed_at
              ? `${fmtDate(rec.ndvi_observed_at)}${satAge !== null ? ` (${satAge} j)` : ""}`
              : "Aucune image exploitable"
          }
        />
        <Fact
          icon={<Leaf size={20} />}
          k="Vigueur NDVI"
          v={
            rec.ndvi != null
              ? `${fmtMm(rec.ndvi)}${rec.valid_pixel_pct != null ? `, ${fmtMm(rec.valid_pixel_pct, 0)} % pixels valides` : ""}`
              : "Non mesurée"
          }
        />
        <Fact
          icon={<Sun size={20} />}
          k="Évapotranspiration ET0"
          v={
            rec.et0_mm_day != null
              ? `${fmtMm(rec.et0_mm_day)} mm/j${et0Source ? ` · ${et0Source}` : ""}`
              : "Non calculée"
          }
        />
        <Fact
          icon={rec.spray_blocked ? <Wind size={20} /> : <SprayCan size={20} />}
          k="Traitement"
          v={
            rec.spray_blocked
              ? `Bloqué${rec.wind_kmh != null ? `, vent ${fmtMm(rec.wind_kmh, 0)} km/h` : ""}`
              : `Possible${rec.wind_kmh != null ? `, vent ${fmtMm(rec.wind_kmh, 0)} km/h` : ""}${
                  rec.spray_volume_l != null ? `, ${fmtMm(rec.spray_volume_l, 0)} L de bouillie` : ""
                }`
          }
          tone={rec.spray_blocked ? "blocked" : "good"}
        />
        <Fact
          icon={<ShieldAlert size={20} />}
          k="Risque fongique"
          v={riskText}
          tone={risk === "high" ? "blocked" : undefined}
        />
      </div>

      {info.length > 0 && (
        <div className="chips" style={{ marginTop: 14 }} aria-label="Raisons">
          {info.map((r) => (
            <span key={r} className="chip">
              {reasonLabel(r)}
            </span>
          ))}
        </div>
      )}

      {rec.season && rec.season.days_counted > 0 && <SeasonLine rec={rec} />}

      <TextsPanel rec={rec} />

      <p className="small muted" style={{ margin: "14px 0 0", display: "flex", alignItems: "center", gap: 6 }}>
        <CalendarClock size={14} />
        Moteur {rec.engine_version ?? "—"}. Calcul journalier simplifié, sans mesure du sol ni irrigation appliquée
        enregistrée : vérifiez le sol avant d&apos;agir.
      </p>
    </section>
  );
}

function SeasonLine({ rec }: { rec: Recommendation }) {
  const s = rec.season!;
  return (
    <div className="season-line">
      <Droplets size={18} />
      <span>
        <strong>Depuis le 1er septembre</strong>
        <span className="small muted num" style={{ display: "block" }}>
          {s.water_advised_m3 != null
            ? `${fmtMm(s.water_advised_m3, 0)} m³ conseillés (${fmtMm(s.water_advised_mm, 1)} mm)`
            : `${fmtMm(s.water_advised_mm, 1)} mm conseillés`}
          {s.etc_mm != null ? `, besoin ${fmtMm(s.etc_mm, 1)} mm` : ""}
          {s.rain_mm != null ? `, pluie ${fmtMm(s.rain_mm, 1)} mm` : ""}, sur {s.days_counted} jour(s)
        </span>
      </span>
    </div>
  );
}

function Ledger({ rec }: { rec: Recommendation }) {
  const etc = rec.etc_mm;
  const rain = rec.effective_rain_mm ?? 0;
  if (etc == null || etc <= 0) return null;
  const rainShare = Math.min(rain / etc, 1) * 100;
  return (
    <div className="ledger">
      <div className="ledger-bar" aria-hidden="true">
        <div className="rain" style={{ width: `${rainShare}%` }} />
        <div className="need" style={{ width: `${100 - rainShare}%` }} />
      </div>
      <dl className="ledger-legend">
        <div>
          <dt>Besoin ETc</dt>
          <dd className="num">{fmtMm(etc)} mm/j</dd>
        </div>
        <div>
          <dt>
            <span className="swatch" style={{ background: "var(--water)" }} /> Pluie utile
          </dt>
          <dd className="num">{rec.effective_rain_mm == null ? "inconnue" : `${fmtMm(rec.effective_rain_mm)} mm`}</dd>
        </div>
        <div>
          <dt>
            <span className="swatch" style={{ background: "var(--drop)" }} /> Irrigation
          </dt>
          <dd className="num">{fmtMm(rec.display_dose ?? rec.gross_irrigation_mm)} mm brut</dd>
        </div>
      </dl>
      <p className="small muted num" style={{ margin: "10px 0 0" }}>
        ETc = Kc {fmtMm(rec.kc)} × ET0 {fmtMm(rec.et0_mm_day)} mm
      </p>
    </div>
  );
}

function Fact({
  icon,
  k,
  v,
  tone,
}: {
  icon: React.ReactNode;
  k: string;
  v: string;
  tone?: "blocked" | "good";
}) {
  return (
    <div className={`fact ${tone ?? ""}`}>
      {icon}
      <span className="k">{k}</span>
      <span className="v num">{v}</span>
    </div>
  );
}
