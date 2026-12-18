"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import dynamic from "next/dynamic";
import Link from "next/link";
import {
  ArrowDownToLine,
  ArrowUpRight,
  CalendarDays,
  Check,
  CircleAlert,
  CloudSun,
  Layers3,
  LoaderCircle,
  MapPinned,
  Satellite,
  ScanLine,
  Sprout,
  Droplets,
} from "lucide-react";
import RequireRole from "@/components/ui/RequireRole";
import {
  advisorPlots,
  analyzeSatellite,
  ApiError,
  getSatelliteOverlay,
  listPlots,
} from "@/lib/api";
import { ringFromFeature } from "@/lib/geo";
import { useSession } from "@/lib/session";
import type {
  AdvisorPlot,
  Plot,
  SatelliteAcquisition,
  SatelliteAnalysis,
  SatelliteLayer,
  Session,
} from "@/lib/types";

const PlotMap = dynamic(() => import("@/components/map/PlotMap"), {
  ssr: false,
  loading: () => (
    <div className="empty satellite-map-loading">
      <LoaderCircle className="spin" size={26} />
      Chargement de la carte…
    </div>
  ),
});
const LAYERS = [
  {
    key: "ndvi",
    label: "Végétation",
    name: "NDVI",
    icon: Sprout,
    palette: "#440154, #21918c, #fde725",
  },
  {
    key: "ndmi",
    label: "Humidité",
    name: "NDMI",
    icon: Droplets,
    palette: "#8c510a, #f6e8c3, #5ab4ac, #01665e",
  },
  {
    key: "ndvi_delta",
    label: "Évolution végétation",
    name: "Δ NDVI",
    icon: ScanLine,
    palette: "#b2182b, #f7f7f7, #2166ac",
  },
  {
    key: "ndmi_delta",
    label: "Évolution humidité",
    name: "Δ NDMI",
    icon: Layers3,
    palette: "#b2182b, #f7f7f7, #2166ac",
  },
] as const;
const REASONS: Record<string, string> = {
  earth_engine_project_not_registered:
    "Le projet Google Cloud du serveur doit être enregistré auprès de Google Earth Engine.",
  earth_engine_api_disabled:
    "L’API Earth Engine doit être activée pour le projet Google Cloud du serveur.",
  earth_engine_permission_denied:
    "Le compte utilisé par le serveur n’a pas les autorisations requises sur le projet Earth Engine.",
  earth_engine_authentication_failed:
    "La connexion Earth Engine doit être configurée sur le serveur.",
  gee_project_id_missing:
    "Le projet Earth Engine doit être configuré sur le serveur.",
  no_valid_sentinel2_acquisitions:
    "Aucune acquisition Sentinel-2 exploitable sur cette période. Essayez une période plus large.",
  fewer_than_two_acquisitions_for_comparison:
    "Deux acquisitions exploitables sont nécessaires pour comparer les dates.",
  shared_valid_coverage_below_threshold:
    "La couverture commune est insuffisante pour une comparaison fiable.",
  acquisition_list_truncated:
    "Les acquisitions les plus récentes sont affichées. Réduisez la période pour toutes les consulter.",
  spatial_overlay_generation_incomplete:
    "Certaines cartes de variation sont indisponibles. Vous pouvez relancer l’analyse.",
  index_overlay_generation_incomplete:
    "Certaines cartes d’indice sont indisponibles. Vous pouvez relancer l’analyse.",
  optical_valid_coverage_below_threshold:
    "La couverture de pixels valides est insuffisante.",
};
function dateValue(date: Date) {
  return date.toISOString().slice(0, 10);
}
function displayDate(value: string) {
  return new Intl.DateTimeFormat("fr", {
    day: "numeric",
    month: "short",
    year: "numeric",
    timeZone: "UTC",
  }).format(new Date(value));
}
function number(value: number | null | undefined, signed = false) {
  if (value == null || !Number.isFinite(value)) return "—";
  return new Intl.NumberFormat("fr", {
    maximumFractionDigits: 3,
    minimumFractionDigits: 3,
    signDisplay: signed ? "exceptZero" : "auto",
  }).format(value);
}

export default function SatellitePage() {
  return (
    <RequireRole>
      {(session) => <SatelliteWorkspace session={session} />}
    </RequireRole>
  );
}

function SatelliteWorkspace({ session }: { session: Session }) {
  const { signOut } = useSession();
  const [plots, setPlots] = useState<(Plot | AdvisorPlot)[]>([]);
  const [selected, setSelected] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  useEffect(() => {
    let active = true;
    const request =
      session.role === "advisor"
        ? advisorPlots(session.token)
        : listPlots(session.token);
    request
      .then((items) => {
        if (!active) return;
        setPlots(items);
        const requested = new URLSearchParams(window.location.search).get(
          "plot",
        );
        setSelected(
          items.find((item) => item.public_id === requested)?.public_id ??
            items[0]?.public_id ??
            "",
        );
      })
      .catch((err) => {
        if (!active) return;
        if (err instanceof ApiError && err.status === 401) signOut();
        else
          setError(
            err instanceof Error
              ? err.message
              : "Impossible de charger les parcelles.",
          );
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [session.token, session.role, signOut]);
  const plot = plots.find((item) => item.public_id === selected);
  return (
    <main className="page satellite-page">
      <header className="satellite-page-heading">
        <div>
          <span className="satellite-eyebrow">
            <Satellite size={16} /> OBSERVATION SATELLITE
          </span>
          <h1>Votre parcelle, au fil du temps.</h1>
          <p>
            Explorez la végétation et l’humidité à partir des acquisitions
            Sentinel-2.
          </p>
        </div>
        {plots.length > 0 && (
          <label className="satellite-plot-select">
            Parcelle
            <select
              value={selected}
              onChange={(e) => setSelected(e.target.value)}
            >
              {plots.map((item) => (
                <option key={item.public_id} value={item.public_id}>
                  {item.public_id}
                </option>
              ))}
            </select>
          </label>
        )}
      </header>
      {error && (
        <div className="notice error" role="alert">
          <CircleAlert size={20} />
          {error}
        </div>
      )}
      {loading ? (
        <div className="panel empty">
          <LoaderCircle className="spin" />
          Chargement des parcelles…
        </div>
      ) : plot ? (
        <Analysis
          key={plot.public_id + JSON.stringify(plot.geojson)}
          plot={plot}
          session={session}
        />
      ) : (
        !error && (
          <div className="panel satellite-empty">
            <MapPinned size={38} />
            <h2>Aucune parcelle disponible</h2>
            <p>
              {session.role === "advisor"
                ? "Les parcelles qui vous sont affectées apparaîtront ici."
                : "Dessinez une parcelle pour explorer ses données satellite."}
            </p>
            <Link
              className="btn btn-primary"
              href={session.role === "advisor" ? "/advisor" : "/farmer"}
            >
              Voir les parcelles <ArrowUpRight size={17} />
            </Link>
          </div>
        )
      )}
    </main>
  );
}

function Analysis({
  plot,
  session,
}: {
  plot: Plot | AdvisorPlot;
  session: Session;
}) {
  const { signOut } = useSession();
  const [start, setStart] = useState(() =>
    dateValue(new Date(Date.now() - 90 * 86400000)),
  );
  const [end, setEnd] = useState(() => dateValue(new Date()));
  const [report, setReport] = useState<SatelliteAnalysis | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [earlier, setEarlier] = useState("");
  const [later, setLater] = useState("");
  const [layer, setLayer] = useState<SatelliteLayer>("ndvi");
  const [opacity, setOpacity] = useState(80);
  const [overlay, setOverlay] = useState<{
    url: string;
    bounds: [[number, number], [number, number]];
    layer: SatelliteLayer;
    analysisId: string;
  } | null>(null);
  const [imageBusy, setImageBusy] = useState(false);
  const [imageError, setImageError] = useState("");
  const requestRef = useRef<AbortController | null>(null);
  useEffect(() => () => requestRef.current?.abort(), []);
  const ring = useMemo(() => ringFromFeature(plot.geojson), [plot.geojson]);
  const days = (new Date(end).getTime() - new Date(start).getTime()) / 86400000;
  const validRange = Boolean(
    start && end && Number.isFinite(days) && days >= 0 && days <= 366,
  );
  const acquisitions = report?.available_acquisitions ?? [];
  const comparison = report?.temporal_comparison;
  const observed =
    acquisitions.find((item) => item.scene_id === comparison?.later_scene_id) ??
    acquisitions[acquisitions.length - 1];
  const currentLayer = LAYERS.find((item) => item.key === layer)!;
  const activeOverlay =
    overlay?.layer === layer && overlay.analysisId === report?.analysis_id
      ? overlay
      : null;
  const mapPlots = useMemo(
    () => [
      {
        id: plot.public_id,
        ring,
        overlayUrl: activeOverlay?.url,
        overlayBounds: activeOverlay?.bounds,
      },
    ],
    [plot.public_id, ring, activeOverlay],
  );

  useEffect(() => {
    let active = true;
    let url: string | null = null;
    setOverlay(null);
    setImageError("");
    setImageBusy(false);
    if (!report?.overlays[layer]) return;
    setImageBusy(true);
    getSatelliteOverlay(session.token, plot.public_id, {
      type: layer,
      analysisId: report.analysis_id,
    })
      .then((result) => {
        url = result.url;
        if (active)
          setOverlay({ ...result, layer, analysisId: report.analysis_id });
        else URL.revokeObjectURL(result.url);
      })
      .catch((err) => {
        if (!active) return;
        if (err instanceof ApiError && err.status === 401) signOut();
        else
          setImageError(
            err instanceof ApiError && err.status === 409
              ? "Une nouvelle analyse a remplacé ces cartes. Relancez l’analyse."
              : "La carte n’a pas pu être chargée. Relancez l’analyse.",
          );
      })
      .finally(() => {
        if (active) setImageBusy(false);
      });
    return () => {
      active = false;
      if (url) URL.revokeObjectURL(url);
    };
  }, [layer, report, session.token, plot.public_id, signOut]);

  async function analyze(compare = false) {
    if (!validRange || busy) return;
    const controller = new AbortController();
    requestRef.current = controller;
    setBusy(true);
    setError("");
    try {
      const result = await analyzeSatellite(
        session.token,
        plot.public_id,
        {
          start_date: start,
          end_date: end,
          include_spatial_difference: true,
          generate_overlays: true,
          ...(compare
            ? { earlier_scene_id: earlier, later_scene_id: later }
            : {}),
        },
        controller.signal,
      );
      if (controller.signal.aborted) return;
      setReport(result);
      setEarlier(
        result.temporal_comparison?.earlier_scene_id ??
          result.available_acquisitions[0]?.scene_id ??
          "",
      );
      setLater(
        result.temporal_comparison?.later_scene_id ??
          result.available_acquisitions[
            result.available_acquisitions.length - 1
          ]?.scene_id ??
          "",
      );
    } catch (err) {
      if (controller.signal.aborted) return;
      if (err instanceof ApiError && err.status === 401) signOut();
      else
        setError(
          err instanceof Error ? err.message : "L’analyse a échoué. Réessayez.",
        );
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  const comparisonValid =
    earlier &&
    later &&
    earlier !== later &&
    (acquisitions.find((item) => item.scene_id === earlier)?.observed_at ??
      "") <
      (acquisitions.find((item) => item.scene_id === later)?.observed_at ?? "");
  return (
    <>
      <form
        className="satellite-period"
        onSubmit={(event) => {
          event.preventDefault();
          analyze();
        }}
      >
        <div className="satellite-period-label">
          <CalendarDays size={21} />
          <div>
            <strong>Période d’observation</strong>
            <span>Jusqu’à un an d’acquisitions</span>
          </div>
        </div>
        <label>
          Du
          <input
            type="date"
            value={start}
            max={end}
            required
            disabled={busy}
            onChange={(event) => {
              setStart(event.target.value);
              setReport(null);
            }}
          />
        </label>
        <label>
          Au
          <input
            type="date"
            value={end}
            min={start}
            max={dateValue(new Date())}
            required
            disabled={busy}
            onChange={(event) => {
              setEnd(event.target.value);
              setReport(null);
            }}
          />
        </label>
        <button
          className="btn btn-primary"
          disabled={busy || !ring || !validRange}
        >
          {busy ? (
            <LoaderCircle size={18} className="spin" />
          ) : (
            <Satellite size={18} />
          )}
          {busy ? "Analyse en cours…" : "Analyser la parcelle"}
        </button>
        {!validRange && (
          <p className="satellite-form-error" role="alert">
            Choisissez une période ordonnée de 366 jours maximum.
          </p>
        )}
      </form>
      {!ring && (
        <div className="notice error">
          <MapPinned size={20} />
          Enregistrez le contour de cette parcelle pour lancer une analyse
          satellite.
        </div>
      )}
      {error && (
        <div className="notice error" role="alert">
          <CircleAlert size={20} />
          {error}
        </div>
      )}
      <div className="satellite-workspace" aria-busy={busy}>
        <section
          className="satellite-map-card"
          aria-label="Carte satellite de la parcelle"
        >
          <div className="satellite-map-heading">
            <span>
              <MapPinned size={17} />
              <strong>{plot.public_id}</strong>
            </span>
            <span>
              {report?.overlays[layer]
                ? displayDate(report.overlays[layer]!.observed_at)
                : "Fond de carte Esri"}
            </span>
          </div>
          <div className="satellite-map">
            <PlotMap
              plots={mapPlots}
              selected={plot.public_id}
              overlayOpacity={opacity / 100}
            />
            {(busy || imageBusy) && (
              <div className="satellite-map-progress" role="status">
                <LoaderCircle size={17} className="spin" />
                {busy
                  ? "Recherche et traitement des acquisitions…"
                  : "Chargement de la couche…"}
              </div>
            )}
          </div>
          <div className="satellite-map-footer">
            <span>
              <span className="satellite-live-dot" />
              {activeOverlay
                ? `Sentinel-2 · ${currentLayer.name}`
                : "Imagerie de référence Esri"}
            </span>
            {activeOverlay && (
              <a
                href={activeOverlay.url}
                download={`${plot.public_id}-${layer}-${report?.overlays[layer]?.observed_at}.png`}
                className="btn btn-sm"
              >
                <ArrowDownToLine size={16} />
                PNG
              </a>
            )}
          </div>
        </section>

        <aside className="satellite-sidebar">
          <section className="panel satellite-layers">
            <div className="satellite-section-heading">
              <Layers3 size={19} />
              <h2>Couches d’analyse</h2>
            </div>
            <div
              className="satellite-layer-grid"
              role="group"
              aria-label="Choisir la couche satellite"
            >
              {LAYERS.map((item) => (
                <button
                  type="button"
                  className="satellite-layer-button"
                  key={item.key}
                  aria-pressed={layer === item.key}
                  onClick={() => setLayer(item.key)}
                >
                  <item.icon size={21} />
                  <strong>{item.name}</strong>
                  <span>{item.label}</span>
                  {layer === item.key && (
                    <Check size={15} className="satellite-layer-check" />
                  )}
                </button>
              ))}
            </div>
            <div
              className="satellite-scale"
              style={{
                background: `linear-gradient(90deg, ${currentLayer.palette})`,
              }}
            />
            <div className="satellite-scale-labels">
              <span>−1</span>
              <span>0</span>
              <span>+1</span>
            </div>
            <p className="satellite-scale-description">
              {layer.endsWith("delta")
                ? "Variation entre les deux acquisitions sélectionnées."
                : "Indice spectral calculé sur les pixels valides de la parcelle."}
            </p>
            <label className="satellite-opacity">
              Opacité <span>{opacity} %</span>
              <input
                type="range"
                min="0"
                max="100"
                value={opacity}
                onChange={(event) => setOpacity(Number(event.target.value))}
              />
            </label>
            {imageError && (
              <p className="satellite-form-error" role="alert">
                {imageError}
              </p>
            )}
            {report && !report.overlays[layer] && !busy && (
              <p className="satellite-layer-missing" role="status">
                Cette couche est indisponible pour les acquisitions retenues.
              </p>
            )}
          </section>
          <section className="panel satellite-observation">
            <div className="satellite-section-heading">
              <CloudSun size={19} />
              <h2>Dernière acquisition analysée</h2>
            </div>
            {observed ? (
              <>
                <p className="satellite-acquisition-date">
                  {displayDate(observed.observed_at)}
                </p>
                <div className="satellite-metrics">
                  <div>
                    <span>NDVI · Végétation</span>
                    <strong>{number(observed.ndvi)}</strong>
                  </div>
                  <div>
                    <span>NDMI · Humidité</span>
                    <strong>{number(observed.ndmi)}</strong>
                  </div>
                </div>
                <div className="satellite-coverage">
                  <span>Pixels valides</span>
                  <strong>
                    {observed.valid_pixel_pct == null
                      ? "—"
                      : `${Math.round(observed.valid_pixel_pct)} %`}
                  </strong>
                </div>
                <progress
                  max="100"
                  value={observed.valid_pixel_pct ?? 0}
                  aria-label="Couverture de pixels valides"
                />
                <p className="small muted">
                  Nuages et pixels non exploitables exclus du calcul.
                </p>
              </>
            ) : (
              <p className="small muted">
                Lancez une analyse pour afficher les mesures et la date
                d’acquisition.
              </p>
            )}
          </section>
        </aside>
      </div>
      {!report && !busy && (
        <div className="satellite-start">
          <Satellite size={25} />
          <div>
            <strong>Une vue précise, à chaque acquisition.</strong>
            <p>
              Sélectionnez une période, puis analysez la parcelle pour afficher
              ses indices et comparer leur évolution.
            </p>
          </div>
        </div>
      )}
      {report && (
        <>
          {report.missing_data_reasons.length > 0 && (
            <div className="satellite-status" role="status">
              <CircleAlert size={20} />
              <div>
                <strong>
                  {report.status === "no_data"
                    ? "Aucune acquisition exploitable"
                    : report.status === "unavailable"
                      ? "Données satellite indisponibles"
                      : "Certaines données sont indisponibles"}
                </strong>
                <ul>
                  {report.missing_data_reasons.map((reason) => (
                    <li key={reason}>
                      {REASONS[reason] ??
                        "Certaines acquisitions ne permettent pas une analyse complète. Essayez d’autres dates ou relancez l’analyse."}
                    </li>
                  ))}
                </ul>
              </div>
            </div>
          )}
          {acquisitions.length > 0 && (
            <section className="panel satellite-timeline">
              <div className="satellite-section-heading">
                <CalendarDays size={20} />
                <h2>Évolution dans le temps</h2>
                <span>
                  {acquisitions.length} acquisitions
                  {report.acquisition_selection.truncated ? " récentes" : ""}
                </span>
              </div>
              <Trend acquisitions={acquisitions} />
              <div className="satellite-comparison-controls">
                <label>
                  Acquisition initiale
                  <select
                    value={earlier}
                    disabled={busy}
                    onChange={(event) => setEarlier(event.target.value)}
                  >
                    {acquisitions.map((item) => (
                      <option key={item.scene_id} value={item.scene_id}>
                        {displayDate(item.observed_at)} ·{" "}
                        {item.scene_id.slice(-5)}
                      </option>
                    ))}
                  </select>
                </label>
                <span className="satellite-comparison-arrow">→</span>
                <label>
                  Acquisition finale
                  <select
                    value={later}
                    disabled={busy}
                    onChange={(event) => setLater(event.target.value)}
                  >
                    {acquisitions.map((item) => (
                      <option key={item.scene_id} value={item.scene_id}>
                        {displayDate(item.observed_at)} ·{" "}
                        {item.scene_id.slice(-5)}
                      </option>
                    ))}
                  </select>
                </label>
                <button
                  className="btn"
                  disabled={busy || !comparisonValid || !validRange}
                  onClick={() => analyze(true)}
                >
                  <ScanLine size={17} />
                  Comparer les dates
                </button>
              </div>
              {comparison && (
                <div className="satellite-comparison-metrics">
                  <div>
                    <span>Variation NDVI</span>
                    <strong>{number(comparison.ndvi_change, true)}</strong>
                  </div>
                  <div>
                    <span>Variation NDMI</span>
                    <strong>{number(comparison.ndmi_change, true)}</strong>
                  </div>
                  <div>
                    <span>Couverture commune</span>
                    <strong>
                      {report.spatial_difference?.shared_valid_pixel_pct == null
                        ? "—"
                        : `${Math.round(report.spatial_difference.shared_valid_pixel_pct)} %`}
                    </strong>
                  </div>
                </div>
              )}
            </section>
          )}
          <p className="satellite-source">
            Source Copernicus Sentinel-2 SR Harmonized · Google Earth Engine.
            Les indices décrivent un signal spectral et doivent être interprétés
            avec les observations de terrain.
          </p>
        </>
      )}
    </>
  );
}

function Trend({ acquisitions }: { acquisitions: SatelliteAcquisition[] }) {
  const [width, setWidth] = useState(960);
  const chartRef = useRef<SVGSVGElement | null>(null);
  useEffect(() => {
    if (!chartRef.current) return;
    const observer = new ResizeObserver(([entry]) =>
      setWidth(Math.max(300, Math.round(entry.contentRect.width))),
    );
    observer.observe(chartRef.current);
    return () => observer.disconnect();
  }, []);
  const height = 190,
    top = 15,
    bottom = 155;
  const first = new Date(acquisitions[0].observed_at).getTime();
  const last = new Date(
    acquisitions[acquisitions.length - 1].observed_at,
  ).getTime();
  const x = (item: SatelliteAcquisition) =>
    40 +
    (last === first
      ? 0.5
      : (new Date(item.observed_at).getTime() - first) / (last - first)) *
      (width - 60);
  const y = (value: number) => top + ((1 - value) / 2) * (bottom - top);
  function path(key: "ndvi" | "ndmi") {
    let connected = false;
    return acquisitions
      .map((item) => {
        const value = item[key];
        if (value == null) {
          connected = false;
          return "";
        }
        const point = `${connected ? "L" : "M"}${x(item)},${y(value)}`;
        connected = true;
        return point;
      })
      .join(" ");
  }
  return (
    <>
      <div className="satellite-trend-legend">
        <span>
          <i style={{ background: "#2e7d4f" }} />
          NDVI · Végétation
        </span>
        <span>
          <i style={{ background: "#1f6fd6" }} />
          NDMI · Humidité
        </span>
      </div>
      <svg
        ref={chartRef}
        className="satellite-trend"
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={`Évolution des indices NDVI et NDMI sur ${acquisitions.length} acquisitions entre ${displayDate(acquisitions[0].observed_at)} et ${displayDate(acquisitions[acquisitions.length - 1].observed_at)}`}
      >
        {[-1, 0, 1].map((value) => (
          <g key={value}>
            <line
              x1="40"
              x2={width - 20}
              y1={y(value)}
              y2={y(value)}
              stroke="#dde4df"
              strokeDasharray={value === 0 ? undefined : "4 5"}
            />
            <text x="12" y={y(value) + 4} fill="#44546a" fontSize="12">
              {value}
            </text>
          </g>
        ))}
        {(["ndvi", "ndmi"] as const).map((key) => (
          <g key={key} stroke={key === "ndvi" ? "#2e7d4f" : "#1f6fd6"}>
            <path d={path(key)} fill="none" strokeWidth="2.5" />
            {acquisitions
              .filter((item) => item[key] != null)
              .map((item) => (
                <circle
                  key={item.scene_id}
                  cx={x(item)}
                  cy={y(item[key]!)}
                  r="3.5"
                  fill="white"
                  strokeWidth="2"
                >
                  <title>
                    {displayDate(item.observed_at)} · {key.toUpperCase()}{" "}
                    {number(item[key])}
                  </title>
                </circle>
              ))}
          </g>
        ))}
        <text x="40" y="182" fill="#44546a" fontSize="12">
          {displayDate(acquisitions[0].observed_at)}
        </text>
        <text
          x={width - 20}
          y="182"
          textAnchor="end"
          fill="#44546a"
          fontSize="12"
        >
          {displayDate(acquisitions[acquisitions.length - 1].observed_at)}
        </text>
      </svg>
    </>
  );
}
