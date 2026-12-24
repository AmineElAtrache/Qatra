"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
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
  checkPlotSuitability,
  createSatelliteExplanation,
  getSatelliteOverlay,
  listPlots,
  createPrithviAnalysis, getPrithviAnalysis, getPrithviReport, listPrithviAnalyses,
  reconcilePrithviAnalysis,
  getPrithviArtifacts, getPrithviRasterPreview,
  getAuthenticatedImage, downloadAuthenticatedArtifact,
  getPrithviArtifactJson,
} from "@/lib/api";
import { daysSince } from "@/lib/labels";
import { ringFromFeature } from "@/lib/geo";
import { farmerAnalysisSummary } from "@/lib/prithvi-farmer";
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
    label: "État apparent",
    name: "Végétation",
    icon: Sprout,
    palette: "#440154, #21918c, #fde725",
  },
  {
    key: "ndmi",
    label: "Humidité de la végétation",
    name: "Humidité",
    icon: Droplets,
    palette: "#8c510a, #f6e8c3, #5ab4ac, #01665e",
  },
  {
    key: "ndvi_delta",
    label: "Évolution de la végétation",
    name: "Végétation · évolution",
    icon: ScanLine,
    palette: "#b2182b, #f7f7f7, #2166ac",
  },
  {
    key: "ndmi_delta",
    label: "Évolution de l’humidité apparente",
    name: "Humidité · évolution",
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
const FARMER_MAP_LAYERS = new Set([
  "change_map", "prithvi_anomaly_mask",
  "ndvi_anomaly_zscore", "ndmi_anomaly_zscore",
]);
const FARMER_MAP_NAMES: Record<string, string> = {
  change_map: "Changements détectés dans le contexte",
  prithvi_anomaly_mask: "Zones de contexte inhabituelles",
  ndvi_anomaly_zscore: "Écart de végétation (NDVI)",
  ndmi_anomaly_zscore: "Écart d’humidité de surface (NDMI)",
};
type SatelliteLanguage = "fr" | "ar" | "en";
const SATELLITE_LANGUAGES: Record<SatelliteLanguage, {
  label: string;
  heading: string;
  observed: string;
  why: string;
  actions: string;
  limits: string;
  unavailable: string;
  retry: string;
  ask: string;
  generated: string;
  fallback: string;
}> = {
  fr: {
    label: "Français", heading: "Comprendre mes résultats", observed: "Qu’a observé Qatra ?",
    why: "Pourquoi cette zone est-elle signalée ?", actions: "Que puis-je vérifier ?",
    limits: "Ce que les images ne permettent pas de savoir",
    unavailable: "L’explication détaillée est temporairement indisponible.",
    retry: "Réessayer l’explication", ask: "Poser une question à Ask Qatra",
    generated: "Explication Gemini", fallback: "Explication de secours",
  },
  ar: {
    label: "العربية", heading: "فهم نتائج حقلي", observed: "ماذا رصدت قطرة؟",
    why: "لماذا تم التنبيه إلى هذه المنطقة؟", actions: "ما الذي يمكنني التحقق منه؟",
    limits: "ما الذي لا توضحه الصور؟", unavailable: "التفسير المفصل غير متاح مؤقتاً.",
    retry: "إعادة المحاولة", ask: "اسأل قطرة", generated: "تفسير Gemini", fallback: "تفسير احتياطي",
  },
  en: {
    label: "English", heading: "Understand my results", observed: "What did Qatra observe?",
    why: "Why was this area flagged?", actions: "What can I check?",
    limits: "What the images cannot tell us", unavailable: "The detailed explanation is temporarily unavailable.",
    retry: "Retry explanation", ask: "Ask Qatra a question",
    generated: "Gemini explanation", fallback: "Fallback explanation",
  },
};
const TECHNICAL_ARTIFACTS: Record<string, { label: string; group: "json" | "maps" | "visuals" | "xai" }> = {
  advanced_satellite_analysis: { label: "Visualisation scientifique à neuf panneaux", group: "visuals" },
  change_map: { label: "Carte des changements Prithvi", group: "maps" },
  change_patch_coverage: { label: "Couverture des zones de changement", group: "maps" },
  prithvi_anomaly_mask: { label: "Masque des changements inhabituels", group: "maps" },
  prithvi_anomaly_zscore: { label: "Carte du score d’anomalie", group: "maps" },
  anomaly_quality_class: { label: "Classes de qualité des zones", group: "maps" },
  anomaly_patch_coverage: { label: "Couverture des zones analysées", group: "maps" },
  neighborhood_quality: { label: "Qualité du voisinage observé", group: "maps" },
  ndvi_anomaly_zscore: { label: "Comparaison avec l’évolution de la végétation", group: "maps" },
  ndmi_anomaly_zscore: { label: "Comparaison avec l’humidité apparente", group: "maps" },
  anomaly_comparison: { label: "Comparaison des méthodes", group: "maps" },
  anomaly_explanation: { label: "Éléments d’observation des zones signalées", group: "xai" },
  prithvi_spectral_influence: { label: "Sensibilité aux bandes spectrales (JSON)", group: "xai" },
  prithvi_spectral_influence_plot: { label: "Graphique de sensibilité spectrale", group: "xai" },
};
function farmerStatus(value: string | null | undefined): string {
  const labels: Record<string, string> = {
    pending: "Analyse en préparation", submitting: "Envoi en cours", accepted: "Demande acceptée",
    unknown: "État à vérifier", not_transmitted: "Demande non transmise", queued: "Analyse en attente",
    running: "Analyse en cours", acquiring: "Recherche des images satellites", analyzing: "Analyse des changements",
    completed: "Analyse terminée", failed: "Analyse interrompue", interrupted: "Analyse interrompue",
    complete: "résultats expérimentaux disponibles", partial: "résultats partiels",
    unavailable: "résultats indisponibles", experimental: "résultats expérimentaux",
  };
    return value ? labels[value] || "État enregistré" : "En attente";
}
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
  const [language, setLanguage] = useState<SatelliteLanguage>("fr");
  const [languageReady, setLanguageReady] = useState(false);
  const [attempt, setAttempt] = useState(0);
  useEffect(() => {
    const stored = window.localStorage.getItem("qatra.satellite.language");
    if (stored === "fr" || stored === "ar" || stored === "en") setLanguage(stored);
    setLanguageReady(true);
  }, []);
  useEffect(() => {
    window.localStorage.setItem("qatra.satellite.language", language);
  }, [language]);
  useEffect(() => {
    let active = true;
    setError("");
    setLoading(true);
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
  }, [session.token, session.role, signOut, attempt]);
  const plot = plots.find((item) => item.public_id === selected);
  return (
    <main className="page satellite-page">
      <header className="satellite-page-heading">
        <div>
          <span className="satellite-eyebrow">
            <Satellite size={16} /> SENTINEL-2
          </span>
          <h1>Observations satellite</h1>
          <p>
            Comparez la végétation et l’humidité spectrale de votre parcelle.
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
        <label className="satellite-plot-select">
          Langue
          <select
            value={language}
            onChange={(event) => setLanguage(event.target.value as SatelliteLanguage)}
            aria-label="Langue de l’explication"
          >
            {Object.entries(SATELLITE_LANGUAGES).map(([code, value]) => (
              <option key={code} value={code}>{value.label}</option>
            ))}
          </select>
        </label>
      </header>
      {error && (
        <div className="notice error" role="alert">
          <CircleAlert size={20} />
          <span style={{ flex: 1 }}>{error}</span>
          <button className="btn btn-sm" onClick={() => setAttempt((n) => n + 1)}>
            Réessayer
          </button>
        </div>
      )}
      {error ? null : loading ? (
        <div className="panel empty">
          <LoaderCircle className="spin" />
          Chargement des parcelles…
        </div>
      ) : plot ? (
        <Analysis
          key={plot.public_id + JSON.stringify(plot.geojson)}
          plot={plot}
          session={session}
          language={language}
          languageReady={languageReady}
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
  language,
  languageReady,
}: {
  plot: Plot | AdvisorPlot;
  session: Session;
  language: SatelliteLanguage;
  languageReady: boolean;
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
  const [prithviLayer, setPrithviLayer] = useState<{ url: string; bounds: [[number, number], [number, number]]; observedAt: string; artifactId: string } | null>(null);
  const [periodMode, setPeriodMode] = useState<"current" | "30" | "90" | "180" | "custom">("90");
  const [launchRequest, setLaunchRequest] = useState<{ id: number; start_date: string; end_date: string; confirm_uncertain_suitability: boolean } | null>(null);
  const [orchestrationBusy, setOrchestrationBusy] = useState(false);
  const [prithviPending, setPrithviPending] = useState(false);
  const [prithviHistoryLoaded, setPrithviHistoryLoaded] = useState(false);
  const markPrithviHistoryLoaded = useCallback(() => setPrithviHistoryLoaded(true), []);
  const [suitabilityMessage, setSuitabilityMessage] = useState("");
  const requestRef = useRef<AbortController | null>(null);
  const orchestrationRef = useRef(false);
  const launchIdRef = useRef(0);
  useEffect(() => () => requestRef.current?.abort(), []);
  useEffect(() => { setPrithviHistoryLoaded(false); }, [plot.public_id]);
  useEffect(() => () => { if (prithviLayer?.url) URL.revokeObjectURL(prithviLayer.url); }, [prithviLayer?.url]);
  const ring = useMemo(() => ringFromFeature(plot.geojson), [plot.geojson]);
  const days = (new Date(end).getTime() - new Date(start).getTime()) / 86400000;
  const validRange = Boolean(
    start && end && Number.isFinite(days) && days >= 0 && days <= 364,
  );
  const acquisitions = useMemo(
    () => report?.available_acquisitions ?? [],
    [report?.available_acquisitions],
  );
  const farmerAcquisitions = useMemo(() => {
    const byDay = new Map<string, SatelliteAcquisition>();
    for (const item of acquisitions) {
      const day = item.observed_at.slice(0, 10);
      const previous = byDay.get(day);
      const score = (value: SatelliteAcquisition) => value.valid_pixel_pct ?? -1;
      if (!previous || score(item) > score(previous)
        || (score(item) === score(previous) && item.scene_id.localeCompare(previous.scene_id) < 0)) byDay.set(day, item);
    }
    return [...byDay.values()].sort((a, b) => a.observed_at.localeCompare(b.observed_at));
  }, [acquisitions]);
  const comparison = report?.temporal_comparison;
  const observed =
    acquisitions.find((item) => item.scene_id === comparison?.later_scene_id) ??
    acquisitions[acquisitions.length - 1];
  const imageAge = daysSince(observed?.observed_at);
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

  async function analyze(compare = false, confirmedSuitability = false) {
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
          confirm_uncertain_suitability: confirmedSuitability,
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
      else if (err instanceof ApiError && err.message === "suitability_confirmation_required") {
        if (window.confirm("Les observations récentes ne suffisent pas à confirmer la nature agricole du contour. Confirmez-vous qu’il s’agit bien d’une parcelle agricole ?")) {
          setSuitabilityMessage("Vérification incertaine confirmée — relance de Sentinel-2 et Prithvi");
          setLaunchRequest({ id: ++launchIdRef.current, start_date: start, end_date: end,
            confirm_uncertain_suitability: true });
          window.setTimeout(() => void analyze(compare, true), 0);
        } else setError("Analyse annulée. Aucune analyse n’a été créée.");
      } else if (err instanceof ApiError && err.message === "plot_not_agricultural") {
        setError("Cette zone paraît principalement bâtie ou recouverte d’eau. Vérifiez le contour avant l’analyse agricole.");
      } else
        setError(
          err instanceof Error ? err.message : "L’analyse a échoué. Réessayez.",
        );
    } finally {
      if (!controller.signal.aborted) setBusy(false);
    }
  }

  function choosePeriod(mode: "current" | "30" | "90" | "180" | "custom") {
    setPeriodMode(mode);
    if (mode === "custom") return;
    const endDate = new Date();
    const days = mode === "current" ? 14 : mode === "30" ? 30 : mode === "180" ? 180 : 90;
    const startDate = new Date(endDate.getTime() - (days - 1) * 86400000);
    setStart(dateValue(startDate));
    setEnd(dateValue(endDate));
    setReport(null);
    setOverlay(null);
    setPrithviLayer(null);
  }

  async function analyzeAll(compare = false) {
    if (orchestrationRef.current || busy || !validRange || !ring || !plot.geojson) return;
    orchestrationRef.current = true;
    setOrchestrationBusy(true);
    setError("");
    setReport(null);
    setOverlay(null);
    setPrithviLayer(null);
    setSuitabilityMessage("Vérification de la couverture du sol…");
    try {
      const assessment = await checkPlotSuitability(session.token, plot.geojson);
      if (assessment.status === "incompatible") {
        setSuitabilityMessage(assessment.reason === "predominantly_built_up"
          ? "Cette zone semble principalement occupée par des bâtiments. Choisissez une zone cultivée pour obtenir une analyse agricole pertinente."
          : "Cette zone semble principalement recouverte d’eau. Choisissez une zone cultivée pour obtenir une analyse agricole pertinente.");
        return;
      }
      let confirmed = false;
      if (assessment.status === "uncertain" || assessment.status === "unavailable") {
        const unavailable = assessment.status === "unavailable";
        const accepted = window.confirm(unavailable
          ? "La couverture du sol n’est pas disponible. Confirmez-vous que ce contour correspond à une parcelle agricole ?"
          : "Les observations de couverture du sol sont incertaines. Confirmez-vous que ce contour correspond à une parcelle agricole ?");
        if (!accepted) {
          setSuitabilityMessage("Vérification annulée");
          return;
        }
        confirmed = true;
      }
      setSuitabilityMessage(confirmed
        ? "Vérification incertaine confirmée — lancement de Sentinel-2 et Prithvi"
        : "Terrain compatible — lancement de Sentinel-2 et Prithvi");
      setLaunchRequest({ id: ++launchIdRef.current, start_date: start, end_date: end,
        confirm_uncertain_suitability: confirmed });
      await analyze(compare, confirmed);
    } catch (failure) {
      setSuitabilityMessage("");
      setError(failure instanceof Error ? failure.message : "La couverture du sol n’a pas pu être vérifiée.");
    } finally {
      orchestrationRef.current = false;
      setOrchestrationBusy(false);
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
      <section
        className="satellite-period"
      >
        <label className="satellite-period-select"><span><CalendarDays size={16} /> Période d’observation</span><select value={periodMode} disabled={busy || orchestrationBusy} onChange={event => choosePeriod(event.target.value as typeof periodMode)}><option value="current">Dernière observation</option><option value="30">30 derniers jours</option><option value="90">90 derniers jours (recommandé)</option><option value="180">6 derniers mois</option><option value="custom">Période personnalisée</option></select></label>
        {periodMode === "custom" && <><label>Du<input type="date" value={start} max={end} required disabled={busy || orchestrationBusy} onChange={event => { setStart(event.target.value); setReport(null); }} /></label><label>Au<input type="date" value={end} min={start} max={dateValue(new Date())} required disabled={busy || orchestrationBusy} onChange={event => { setEnd(event.target.value); setReport(null); }} /></label></>}
        <button
          type="button"
          className="btn btn-primary"
          disabled={busy || orchestrationBusy || prithviPending || !prithviHistoryLoaded || !ring || !validRange}
          onClick={() => void analyzeAll()}
        >
          {busy || orchestrationBusy ? (
            <LoaderCircle size={18} className="spin" />
          ) : (
            <Satellite size={18} />
          )}
          {busy || orchestrationBusy ? "Analyses en cours…" : prithviPending ? "Analyse avancée en cours…" : !prithviHistoryLoaded ? "Vérification de l’historique…" : "Analyser ma parcelle"}
        </button>
        {periodMode === "current" && <p className="small muted">Recherche de la photo la plus récente sur 14 jours. Si l’historique est insuffisant pour Prithvi, Qatra vous proposera une période plus longue sans la changer à votre place.</p>}
        {!validRange && (
          <p className="satellite-form-error" role="alert">
            Choisissez une période ordonnée de 365 jours maximum.
          </p>
        )}
      </section>
      {suitabilityMessage && <p className="notice" role="status">{suitabilityMessage}</p>}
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
      {busy && <p className="notice" role="status"><LoaderCircle size={16} className="spin" /> Analyse des acquisitions Sentinel-2 et préparation des tendances…</p>}
      {observed && (
        <div className="image-summary">
          <CalendarDays size={19} />
          <strong>Image analysée · {displayDate(observed.observed_at)}</strong>
          {imageAge !== null && <span>{imageAge === 0 ? "Aujourd’hui" : `Il y a ${imageAge} j`}</span>}
          {observed.valid_pixel_pct != null && <span>{Math.round(observed.valid_pixel_pct)} % de pixels valides</span>}
          {imageAge !== null && imageAge > 14 && <strong className="badge check">Image de plus de deux semaines</strong>}
          {session.role === "farmer" && <Link className="btn btn-sm" href={`/ask?plot=${encodeURIComponent(plot.public_id)}&language=${language}`}>Ask Qatra ↗</Link>}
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
              {prithviLayer?.observedAt || (report?.overlays[layer]
                ? displayDate(report.overlays[layer]!.observed_at)
                : "Fond de carte Esri")}
            </span>
          </div>
          <div className="satellite-map">
            <PlotMap
              plots={mapPlots}
              selected={plot.public_id}
              overlayOpacity={opacity / 100}
              rasterOverlay={prithviLayer}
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
              {prithviLayer
                ? `Prithvi · ${FARMER_MAP_NAMES[prithviLayer.artifactId] || "Couche du contexte"}`
                : activeOverlay
                ? `Sentinel-2 · ${currentLayer.name}`
                : "Fond Esri uniquement — aucune couche d’analyse chargée"}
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
                  onClick={() => {
                    setLayer(item.key);
                    setPrithviLayer(null);
                  }}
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
                Cette couche n’a pas été produite pour la période retenue. Cela ne signifie pas qu’aucun changement n’a eu lieu.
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
                    <span>Végétation · NDVI</span>
                    <strong>{number(observed.ndvi)}</strong>
                  </div>
                  <div>
                    <span>Humidité spectrale · NDMI</span>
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
      <PrithviPanel key={`prithvi-${plot.public_id}`} token={session.token} plotId={plot.public_id} language={language} languageReady={languageReady} onRasterLayer={setPrithviLayer} launchRequest={launchRequest} onActiveJob={setPrithviPending} onHistoryLoaded={markPrithviHistoryLoaded} onExtendPeriod={() => { choosePeriod("custom"); const endDate = new Date(); setStart(dateValue(new Date(endDate.getTime() - 364 * 86400000))); setEnd(dateValue(endDate)); }} />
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
                  {acquisitions.length} photos satellites
                  {report.acquisition_selection.truncated ? " récentes" : ""}
                </span>
              </div>
              {farmerAcquisitions.length ? <Trend acquisitions={farmerAcquisitions} /> : <p className="notice">Aucune observation exploitable ne permet d’afficher l’évolution pour cette période.</p>}
              <details className="satellite-expert-section">
                <summary>Comparer des acquisitions précises</summary>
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
                  onClick={() => void analyze(true)}
                  disabled={busy || orchestrationBusy || prithviPending || !comparisonValid || !validRange}
                >
                  <ScanLine size={17} />
                  Comparer les dates
                </button>
              </div>
              {comparison && (
                <div className="satellite-comparison-metrics">
                  <div>
                    <span>Variation de la végétation</span>
                    <strong>{number(comparison.ndvi_change, true)}</strong>
                  </div>
                  <div>
                    <span>Variation de l’humidité apparente</span>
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
              </details>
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

function PrithviPanel({ token, plotId, language, languageReady, onRasterLayer, launchRequest, onActiveJob, onHistoryLoaded, onExtendPeriod }: { token: string; plotId: string; language: SatelliteLanguage; languageReady: boolean; onRasterLayer: (layer: { url: string; bounds: [[number, number], [number, number]]; observedAt: string; artifactId: string } | null) => void; launchRequest: { id: number; start_date: string; end_date: string; confirm_uncertain_suitability: boolean } | null; onActiveJob: (active: boolean) => void; onHistoryLoaded: () => void; onExtendPeriod: () => void }) {
  const { signOut } = useSession();
  const [history, setHistory] = useState<import("@/lib/api").PrithviHistory | null>(null);
  const [job, setJob] = useState<import("@/lib/api").PrithviJob | null>(null);
  const [report, setReport] = useState<import("@/lib/api").PrithviReport | null>(null);
  const [artifacts, setArtifacts] = useState<{ artifact_id: string; display_name: string; media_type: string; retrieval_url: string }[]>([]);
  const [spectralChart, setSpectralChart] = useState("");
  const [advancedVisualization, setAdvancedVisualization] = useState("");
  const [scientificFullscreen, setScientificFullscreen] = useState(false);
  const [spectralXai, setSpectralXai] = useState<Record<string, any> | null>(null);
  const [selectedRaster, setSelectedRaster] = useState("");
  const [rasterBusy, setRasterBusy] = useState(false);
  const [page, setPage] = useState(1);
  const [busy, setBusy] = useState(false);
  const [pdfBusy, setPdfBusy] = useState(false);
  const [error, setError] = useState("");
  const [historyError, setHistoryError] = useState("");
  const [pollError, setPollError] = useState(false);
  const [explanation, setExplanation] = useState<Awaited<ReturnType<typeof createSatelliteExplanation>> | null>(null);
  const [explanationBusy, setExplanationBusy] = useState(false);
  const [explanationError, setExplanationError] = useState(false);
  const submittedLaunch = useRef(0);
  const historySelection = useRef(0);
  const rasterRequest = useRef(0);
  useEffect(() => { let live = true; setHistory(null); setHistoryError(""); listPrithviAnalyses(token, plotId).then(v => { if (live) { setHistory(v); if (v.items[0]) setJob(v.items[0]); onHistoryLoaded(); } }).catch(e => { if (!live) return; setHistoryError(e instanceof ApiError && e.message === "prithvi_disabled" ? "Le suivi Prithvi est désactivé sur ce serveur." : "L’historique Prithvi est temporairement indisponible."); onHistoryLoaded(); }); return () => { live = false; }; }, [token, plotId, onHistoryLoaded]);
  useEffect(() => () => { if (spectralChart) URL.revokeObjectURL(spectralChart); }, [spectralChart]);
  useEffect(() => () => { if (advancedVisualization) URL.revokeObjectURL(advancedVisualization); }, [advancedVisualization]);
  useEffect(() => {
    if (!job || !["pending", "submitting", "accepted"].includes(job.submission_status) || ["completed", "failed", "interrupted"].includes(job.technical_status || "")) return;
    let live = true;
    let timer = 0;
    let nextDelay = 3500;
    const poll = async () => {
      try { const next = await getPrithviAnalysis(token, plotId, job.analysis_id); nextDelay = 3500; if (live) { setJob(next); setPollError(false); } }
      catch { nextDelay = 8000; if (live) setPollError(true); }
      if (live) timer = window.setTimeout(poll, nextDelay);
    };
    timer = window.setTimeout(poll, 3500);
    return () => { live = false; window.clearTimeout(timer); };
  }, [job, token, plotId]);
  useEffect(() => {
    onActiveJob(Boolean(job && (["pending", "submitting", "accepted", "unknown", "not_transmitted"].includes(job.submission_status)
      && !["completed", "failed", "interrupted"].includes(job.technical_status || ""))));
  }, [job, onActiveJob]);
  useEffect(() => {
    let live = true;
    rasterRequest.current += 1;
    setRasterBusy(false);
    setReport(null); setArtifacts([]); setSpectralChart(""); setAdvancedVisualization(""); setSpectralXai(null);
    setSelectedRaster(""); onRasterLayer(null);
    if (job?.technical_status === "completed" && job.scientific_status !== "unavailable") {
      getPrithviReport(token, plotId, job.analysis_id).then(async value => {
        if (!live) return; setReport(value);
        const catalog = await getPrithviArtifacts(token, plotId, job.analysis_id);
        if (live) {
          setArtifacts(catalog.artifacts);
          const availableIds = new Set(catalog.artifacts.map(item => item.artifact_id));
          const preferredLayer = ["prithvi_anomaly_mask", "change_map", "ndvi_anomaly_zscore", "ndmi_anomaly_zscore"].find(id => availableIds.has(id));
          if (preferredLayer) {
            setSelectedRaster(preferredLayer);
            setRasterBusy(true);
            getPrithviRasterPreview(token, plotId, job.analysis_id, preferredLayer).then(layer => {
              if (live) onRasterLayer({ ...layer, artifactId: preferredLayer }); else URL.revokeObjectURL(layer.url);
            }).catch(() => { if (live) setError("La carte géographique n’est pas disponible. Cela ne signifie pas qu’aucun changement n’a été détecté."); }).finally(() => { if (live) setRasterBusy(false); });
          }
          if (availableIds.has("advanced_satellite_analysis")) {
            getAuthenticatedImage(token, `/plots/${encodeURIComponent(plotId)}/prithvi-analyses/${encodeURIComponent(job.analysis_id)}/artifacts/advanced_satellite_analysis`).then(url => { if (live) setAdvancedVisualization(url); else URL.revokeObjectURL(url); }).catch(() => { if (live) setAdvancedVisualization(""); });
          }
          if (catalog.artifacts.some(item => item.artifact_id === "prithvi_spectral_influence")) {
            getPrithviArtifactJson(token, plotId, job.analysis_id, "prithvi_spectral_influence").then(value => { if (live) setSpectralXai(value); }).catch(() => { if (live) setSpectralXai(null); });
          }
          if (catalog.artifacts.some(item => item.artifact_id === "prithvi_spectral_influence_plot")) {
            getAuthenticatedImage(token, `/plots/${encodeURIComponent(plotId)}/prithvi-analyses/${encodeURIComponent(job.analysis_id)}/artifacts/prithvi_spectral_influence_plot`).then(url => { if (live) setSpectralChart(url); else URL.revokeObjectURL(url); }).catch(() => { if (live) setSpectralChart(""); });
          }
        }
      }).catch(e => { if (live) setError(e.message); });
    }
    return () => { live = false; };
  }, [job?.analysis_id, job?.technical_status, job?.scientific_status, token, plotId, onRasterLayer]);
  useEffect(() => {
    let active = true;
    setExplanation(null);
    setExplanationError(false);
    if (!languageReady || !report?.analysis_id || !job?.analysis_id
      || report.analysis_id !== job.analysis_id) return;
    setExplanationBusy(true);
    createSatelliteExplanation(token, plotId, job.analysis_id, language)
      .then((value) => { if (active) setExplanation(value); })
      .catch((failure) => {
        if (!active) return;
        if (failure instanceof ApiError && failure.status === 401) signOut();
        setExplanationError(true);
      })
      .finally(() => { if (active) setExplanationBusy(false); });
    return () => { active = false; };
  }, [report?.analysis_id, job?.analysis_id, language, languageReady, token, plotId, signOut]);
  const refreshHistory = useCallback(async (nextPage = page) => {
    setHistory(await listPrithviAnalyses(token, plotId, nextPage));
    setPage(nextPage);
  }, [page, plotId, token]);
  async function selectHistoryAnalysis(id: string) {
    const requestId = ++historySelection.current;
    try {
      const selectedJob = await getPrithviAnalysis(token, plotId, id);
      if (requestId === historySelection.current) { setJob(selectedJob); setError(""); }
    } catch (failure) {
      if (requestId === historySelection.current) setError(failure instanceof Error ? failure.message : "Historique indisponible");
    }
  }
  async function showRaster(artifactId: string) {
    const requestId = ++rasterRequest.current;
    onRasterLayer(null); setSelectedRaster(artifactId);
    if (!artifactId || !job) return;
    setRasterBusy(true);
    try {
      const layer = await getPrithviRasterPreview(token, plotId, job.analysis_id, artifactId);
      if (requestId === rasterRequest.current) onRasterLayer({ ...layer, artifactId });
      else URL.revokeObjectURL(layer.url);
    } catch (e) {
      if (requestId === rasterRequest.current) setError(e instanceof Error ? e.message : "Couche cartographique indisponible");
    } finally { if (requestId === rasterRequest.current) setRasterBusy(false); }
  }
  async function retryExplanation() {
    if (!job || !report || explanationBusy) return;
    setExplanationBusy(true);
    setExplanationError(false);
    try {
      setExplanation(await createSatelliteExplanation(token, plotId, job.analysis_id, language, true));
    } catch (failure) {
      if (failure instanceof ApiError && failure.status === 401) signOut();
      setExplanationError(true);
    } finally {
      setExplanationBusy(false);
    }
  }
  const submit = useCallback(async (request: NonNullable<typeof launchRequest>) => {
    setBusy(true); setError(""); onActiveJob(true);
    const startedAt = Date.now();
    try {
      const value = await createPrithviAnalysis(token, plotId, {
        start_date: request.start_date, end_date: request.end_date,
        max_acquisitions: 20, min_parcel_valid_pct: 90, min_context_valid_pct: 90,
        confirm_uncertain_suitability: request.confirm_uncertain_suitability,
      });
      setJob(value);
      await refreshHistory(1);
    } catch (failure) {
      const apiFailure = failure instanceof ApiError ? failure : null;
      if (apiFailure?.status === 409 && apiFailure.message === "suitability_confirmation_required") {
        setError("La vérification de terrain doit être confirmée avant l’analyse Prithvi.");
        onActiveJob(false);
      } else if (apiFailure?.message === "plot_not_agricultural") {
        setError("Cette zone paraît principalement bâtie ou recouverte d’eau; l’analyse agricole est bloquée.");
        onActiveJob(false);
      } else {
        setError(apiFailure?.message === "prithvi_disabled"
          ? "Le suivi Prithvi est désactivé sur ce serveur. Sentinel-2 peut tout de même être utilisé."
          : "La demande Prithvi n’a pas abouti. Vérifiez l’historique avant de relancer pour éviter une demande en double.");
        try {
          const latest = await listPrithviAnalyses(token, plotId, 1);
          setHistory(latest);
          const recovered = latest.items.find(item => item.start_date === request.start_date && item.end_date === request.end_date && new Date(item.created_at).getTime() >= startedAt - 5000);
          if (recovered) setJob(recovered);
          else onActiveJob(apiFailure?.status === 0 || !apiFailure);
        } catch { onActiveJob(apiFailure?.status === 0 || !apiFailure); }
      }
    } finally { setBusy(false); }
  }, [onActiveJob, plotId, refreshHistory, token]);
  useEffect(() => {
    if (!launchRequest || submittedLaunch.current === launchRequest.id) return;
    submittedLaunch.current = launchRequest.id;
    void submit(launchRequest);
  }, [launchRequest, submit]);
  return <section className="panel satellite-prithvi" style={{ marginTop: 24, padding: 24 }}>
    <span className="satellite-eyebrow"><Satellite size={16} /> OBSERVATION DU CONTEXTE</span>
    <h2>Changements inhabituels à proximité</h2>
    <p>La comparaison des photos satellites porte sur de grandes zones d’environ 480 m, qui peuvent couvrir plusieurs parcelles. Elle ne donne ni diagnostic ni conseil d’arrosage.</p>
    {busy && <p className="notice" role="status"><LoaderCircle size={16} className="spin" /> Analyse en cours : recherche et comparaison des images satellites…</p>}
    {error && <p className="notice error" role="alert">{error}</p>}
    {job && <p className="satellite-job-status" role="status">{farmerStatus(job.current_stage || job.technical_status || job.submission_status)}</p>}
    {job?.submission_status === "unknown" && <p className="notice" role="status">La réponse du service est incertaine. Consultez l’état avant de relancer; utilisez la réconciliation explicite ci-dessous.</p>}
    {job?.technical_status === "failed" && <p className="notice error" role="alert">Le traitement n’a pas abouti. Vérifiez les dates et la qualité des images avant un nouvel essai.</p>}
    {job?.technical_status === "interrupted" && <p className="notice" role="status">Le traitement a été interrompu. Consultez l’historique ou relancez une nouvelle analyse.</p>}
    {job?.technical_status === "completed" && job.scientific_status === "unavailable" && <p className="notice" role="status">Le traitement technique est terminé, mais les observations ne permettent pas de produire des résultats scientifiques pour cette période.</p>}
    {historyError && <p className="notice" role="status">{historyError}</p>}
    {history && history.total === 0 && <p className="small muted">Aucune analyse Prithvi enregistrée pour cette parcelle.</p>}
    {history && history.total > 0 && <div className="field" style={{ marginTop: 18 }}><label htmlFor="prithvi-history">Analyses précédentes ({history.total})</label><select id="prithvi-history" className="select" value={job?.analysis_id || ""} onChange={e => { if (e.target.value) void selectHistoryAnalysis(e.target.value); }}><option value="">Choisir une analyse enregistrée</option>{history.items.map(item => <option key={item.analysis_id} value={item.analysis_id}>{new Date(item.created_at).toLocaleDateString("fr-FR")} · {farmerStatus(item.submission_status)} · {farmerStatus(item.technical_status)}</option>)}</select><div style={{ display: "flex", gap: 8, alignItems: "center", marginTop: 8 }}><button className="btn btn-sm" type="button" disabled={page <= 1} onClick={() => void refreshHistory(page - 1)}>Précédente</button><span className="small muted">Page {history.page} / {Math.max(1, history.total_pages)}</span><button className="btn btn-sm" type="button" disabled={page >= history.total_pages} onClick={() => void refreshHistory(page + 1)}>Suivante</button></div></div>}
    {pollError && job && <p className="notice" role="status">Connexion interrompue temporairement. Le dernier état enregistré est conservé. <button className="btn btn-sm" type="button" onClick={() => { setPollError(false); setJob({ ...job }); }}>Reprendre le suivi</button></p>}
    {job && <p>{new Date(job.created_at).toLocaleString("fr")} · dur\u00e9e {job.execution_duration_seconds == null ? "indisponible" : `${job.execution_duration_seconds.toFixed(1)} s`} · {job.geometry_staleness === "stale" ? "Le contour a chang\u00e9 depuis cette analyse" : "Contour enregistr\u00e9"}</p>}
    {job && ["unknown", "not_transmitted"].includes(job.submission_status) && <button className="btn" onClick={async () => { try { setJob(await reconcilePrithviAnalysis(token, plotId, job.analysis_id)); } catch (e) { setError(e instanceof Error ? e.message : "Réconciliation impossible"); } }}>Réconcilier explicitement</button>}
    {report && <FarmerPrithviReport report={report} spectralXai={spectralXai} stale={job?.geometry_staleness === "stale"} truncated={Boolean(job?.acquisition_selection_truncated)} onExtendPeriod={onExtendPeriod} />}
    {report && <section className="panel" aria-labelledby="satellite-explanation-title" dir={language === "ar" ? "rtl" : "ltr"} style={{ marginTop: 16 }}>
      <div className="satellite-section-heading">
        <h2 id="satellite-explanation-title">{SATELLITE_LANGUAGES[language].heading}</h2>
        {explanation && <span className="small muted">{explanation.content.mode === "gemini" ? SATELLITE_LANGUAGES[language].generated : SATELLITE_LANGUAGES[language].fallback}</span>}
      </div>
      {explanationBusy && <p className="notice" role="status"><LoaderCircle size={16} className="spin" />{language === "fr" ? "Préparation de votre explication…" : language === "ar" ? "جارٍ إعداد التفسير…" : "Preparing your explanation…"}</p>}
      {explanationError && <p className="notice" role="status">{SATELLITE_LANGUAGES[language].unavailable}</p>}
      {explanation && <div>
        <h3>{SATELLITE_LANGUAGES[language].observed}</h3>
        <p>{explanation.content.observed}</p>
        {explanation.content.flag_reason && <><h3>{SATELLITE_LANGUAGES[language].why}</h3><p>{explanation.content.flag_reason}</p></>}
        <h3>{SATELLITE_LANGUAGES[language].actions}</h3>
        <ul>{explanation.content.actions.map((action, index) => <li key={`${index}-${action}`}>{action}</li>)}</ul>
        <h3>{SATELLITE_LANGUAGES[language].limits}</h3>
        <p>{explanation.content.limitations}</p>
      </div>}
      {(explanationError || explanation?.content.retryable) && <button className="btn" type="button" disabled={explanationBusy} onClick={() => void retryExplanation()}>{explanationBusy ? <LoaderCircle size={16} className="spin" /> : <ScanLine size={16} />}{SATELLITE_LANGUAGES[language].retry}</button>}
      <Link className="btn" href={`/ask?plot=${encodeURIComponent(plotId)}&language=${language}`} style={{ marginInlineStart: 8 }}>{SATELLITE_LANGUAGES[language].ask}</Link>
    </section>}
    {report && <details className="satellite-expert-section">
      <summary>D&#233;tails scientifiques</summary>
      {job?.technical_status === "completed" && job.scientific_status !== "unavailable" && <button className="btn" type="button" disabled={pdfBusy} onClick={async () => { setPdfBusy(true); setError(""); try { await downloadAuthenticatedArtifact(token, `/plots/${encodeURIComponent(plotId)}/prithvi-analyses/${encodeURIComponent(job.analysis_id)}/report/pdf`, `Qatra_Rapport_${plotId}_${new Date().toISOString().slice(0, 10)}.pdf`, "application/pdf"); } catch { setError("Le rapport n’a pas pu être téléchargé. Veuillez réessayer."); } finally { setPdfBusy(false); } }}>{pdfBusy ? <LoaderCircle size={16} className="spin" /> : <ArrowDownToLine size={16} />}{pdfBusy ? "Préparation du rapport…" : "Télécharger le rapport PDF technique"}</button>}
      <p>Cette vue pr&#233;sente les r&#233;sultats enregistr&#233;s de cette analyse. Les panneaux ne remplacent pas la carte g&#233;ographique.</p>
      <h3>Visualisation scientifique &#224; neuf panneaux</h3>
      {advancedVisualization ? <figure className="satellite-scientific-figure">
        <img src={advancedVisualization} alt={`Visualisation scientifique pour ${plotId}, dates ${report.acquisition_dates?.[0] || "indisponibles"} au ${report.target_date || report.acquisition_dates?.at(-1) || "indisponible"}`} />
        <figcaption>Images et cartes de cette analyse. {report.acquisition_dates?.length || 0} dates utilis&#233;es, du {report.acquisition_dates?.[0] || "indisponible"} au {report.target_date || report.acquisition_dates?.at(-1) || "indisponible"}. La planche conserve ses coordonn&#233;es scientifiques et n&#8217;est pas une couche g&#233;ographique interactive.</figcaption>
        <div className="satellite-expert-downloads"><button className="btn btn-sm" type="button" onClick={() => setScientificFullscreen(true)}>Agrandir</button><button className="btn btn-sm" type="button" onClick={() => void downloadAuthenticatedArtifact(token, `/plots/${encodeURIComponent(plotId)}/prithvi-analyses/${encodeURIComponent(job!.analysis_id)}/artifacts/advanced_satellite_analysis`, `Qatra_${plotId}_visualisation_scientifique.png`, "image/png").catch(() => setError("Le telechargement a echoue. Veuillez reessayer."))}>T&#233;l&#233;charger la planche</button></div>
      </figure> : <p className="satellite-layer-missing">La visualisation enregistr&#233;e n&#8217;est pas disponible. Aucune autre parcelle n&#8217;est utilis&#233;e en remplacement.</p>}
      {spectralChart && <figure><img src={spectralChart} alt="Graphique de sensibilit&#233; sign&#233;e du mod&#232;le" style={{ maxWidth: "100%", height: "auto" }} /><figcaption>Cette comparaison d&#8217;informations d&#233;crit la sensibilit&#233; du mod&#232;le. Elle ne d&#233;montre ni une cause ni un diagnostic agricole.</figcaption></figure>}
      <button className="btn btn-sm" type="button" onClick={() => { const url = URL.createObjectURL(new Blob([JSON.stringify(report, null, 2)], { type: "application/json" })); const link = document.createElement("a"); link.href = url; link.download = `qatra-prithvi-${job?.analysis_id}-report.json`; link.click(); window.setTimeout(() => URL.revokeObjectURL(url), 1000); }}>Rapport scientifique JSON</button>
      {([ ["json", "Explications et donnees JSON"], ["maps", "Cartes geographiques GeoTIFF"], ["visuals", "Visualisations scientifiques"], ["xai", "Explications XAI"] ] as const).map(([group, label]) => <section key={group}><h4>{label}</h4>{artifacts.filter(item => TECHNICAL_ARTIFACTS[item.artifact_id]?.group === group).map(item => <button key={item.artifact_id} className="btn btn-sm" type="button" onClick={() => void downloadAuthenticatedArtifact(token, item.retrieval_url, `Qatra_${plotId}_${item.artifact_id}.${item.media_type === "image/png" ? "png" : item.media_type === "application/json" ? "json" : "tif"}`, item.media_type).catch(() => setError("Le telechargement a echoue. Veuillez reessayer."))}>{TECHNICAL_ARTIFACTS[item.artifact_id].label}</button>)}</section>)}
      {scientificFullscreen && advancedVisualization && <dialog className="satellite-scientific-dialog" open aria-label="Visualisation scientifique agrandie"><button className="btn btn-sm" type="button" onClick={() => setScientificFullscreen(false)}>Fermer</button><img src={advancedVisualization} alt="Visualisation scientifique agrandie" /></dialog>}
    </details>}
    {report && <section className="satellite-result-gallery" aria-label="Cartes des observations">
      <h3>Cartes des observations</h3>
      <p>Choisissez une carte pour l&#8217;afficher sur la carte principale avec le contour de la parcelle.</p>
      <div className="satellite-result-gallery-grid">
        {[{ id: "ndvi_anomaly_zscore", title: "Evolution vegetation", detail: "Ecart par rapport aux observations historiques", date: report.target_date }, { id: "ndmi_anomaly_zscore", title: "Evolution de l\u2019humidit\u00e9 apparente", detail: "Signal spectral de la v\u00e9g\u00e9tation et de la surface", date: report.target_date }, { id: "change_map", title: "Changements entre observations", detail: "Variation dans le contexte observ&#233;", date: report.target_date }, { id: "prithvi_anomaly_mask", title: "Changements inhabituels", detail: "Zones valides, signaux inhabituels et informations manquantes", date: report.target_date }].map(layer => {
          const available = artifacts.some(item => item.artifact_id === layer.id && item.media_type === "image/tiff");
          return <button className="satellite-result-card" type="button" key={layer.id} disabled={!available || rasterBusy} aria-pressed={selectedRaster === layer.id} onClick={() => void showRaster(layer.id)}>
            <strong>{layer.title}</strong><span>{layer.detail}</span><small>{layer.date ? `Photo satellite : ${layer.date}` : "Date indisponible"}</small>{!available && <em>Carte non disponible pour cette analyse</em>}
          </button>;
        })}
        <div className="satellite-result-card satellite-result-card-unavailable"><strong>Photo satellite initiale</strong><span>Visible dans la planche scientifique enregistr&#233;e.</span><small>Pas de couche g&#233;ographique s&#233;par&#233;e disponible.</small></div>
        <div className="satellite-result-card satellite-result-card-unavailable"><strong>Photo satellite la plus r&#233;cente</strong><span>Visible dans la planche scientifique enregistr&#233;e.</span><small>Pas de couche g&#233;ographique s&#233;par&#233;e disponible.</small></div>
      </div>
      {rasterBusy && <p role="status">Pr&#233;paration de la carte g&#233;or&#233;f&#233;renc&#233;e&#8230;</p>}
      {selectedRaster && <><p className="small muted">R&#233;solution native d&#8217;environ 480 m : chaque carr&#233; repr&#233;sente une grande zone autour du champ et peut couvrir plusieurs parcelles. Les signaux contextuels ne sont pas d&#233;coup&#233;s artificiellement &#224; la parcelle.</p>{selectedRaster === "prithvi_anomaly_mask" && <div className="satellite-trend-legend"><span><i style={{ background: "#34915b" }} />Zone valide sans signal inhabituel</span><span><i style={{ background: "#d64541" }} />Changement inhabituel</span><span><i style={{ background: "repeating-conic-gradient(#c9d1d9 0 25%, transparent 0 50%) 50% / 8px 8px", border: "1px solid #aeb8c2" }} />Informations manquantes</span></div>}</>}
      {!artifacts.some(item => item.media_type === "image/tiff" && FARMER_MAP_LAYERS.has(item.artifact_id)) && <p className="notice">Aucune couche g&#233;ographique exploitable n&#8217;est disponible. Cela ne signifie pas qu&#8217;aucun changement inhabituel n&#8217;a &#233;t&#233; d&#233;tect&#233;.</p>}
    </section>}

  </section>;
}

function FarmerPrithviReport({ report, spectralXai, stale, truncated, onExtendPeriod }: { report: Record<string, any>; spectralXai: Record<string, any> | null; stale: boolean; truncated: boolean; onExtendPeriod: () => void }) {
  const location = report.anomaly_location_summary as { total_anomalies?: number | null; intersecting_parcel?: number; surrounding_context?: number; geographically_unresolved?: number; accounting_complete?: boolean } | undefined;
  const intersects = location?.intersecting_parcel;
  const contextOnly = location?.surrounding_context;
  const unresolved = location?.geographically_unresolved;
  const insufficientHistory = ["insufficient_historical_references", "insufficient_reference_acquisitions"].includes(report.anomaly_detection?.reason);
  return <div>
    <h3>Ce que montrent les observations</h3>
    <p>{farmerAnalysisSummary(report)}{stale ? " Le contour a chang\u00e9 depuis le lancement; ces r\u00e9sultats d\u00e9crivent l\u2019ancien contour." : ""}</p>
    <p>P&#233;riode demand&#233;e : {report.requested_start_date || "?"} au {report.requested_end_date || "?"}. Photos satellites r&#233;ellement utilis&#233;es : {report.acquisition_dates?.length || 0}, du {report.acquisition_dates?.[0] || "inconnue"} au {report.acquisition_dates?.at(-1) || "inconnue"}. {truncated ? "La s&#233;lection a &#233;t&#233; limit&#233;e; certaines dates peuvent manquer." : ""}</p>
    <p>Qualit&#233; des donn&#233;es : {report.anomaly_detection?.valid_patch_pct == null ? "insuffisante ou indisponible" : `${Math.round(report.anomaly_detection.valid_patch_pct)} % des zones analysables ont une couverture suffisante`}. La r&#233;solution native est d’environ 480 m : les alertes d&#233;crivent le contexte et ne localisent pas un probl&#232;me pr&#233;cis dans la parcelle.</p>
    {location?.accounting_complete && (intersects || contextOnly || unresolved) && <p>{intersects} zone(s) inhabituelle(s) recouvrent une partie du contour, {contextOnly} se trouvent uniquement autour et {unresolved} ne peuvent pas &#234;tre localis&#233;es. Chaque zone couvre environ 480 m et peut inclure plusieurs parcelles; un recouvrement ne constitue pas un diagnostic pr&#233;cis de votre champ.</p>}
    {location && !location.accounting_complete && <p>La position de certaines zones inhabituelles n’est pas disponible. Le total d&#233;tect&#233; reste {location.total_anomalies ?? "indisponible"}; les emplacements manquants ne sont pas compt&#233;s comme z&#233;ro.</p>}
    {insufficientHistory && <div className="notice"><span>Il faut au moins 8 observations historiques valides pour rechercher les anomalies. La p&#233;riode choisie n?en fournit pas assez; les seuils de qualit&#233; restent inchang&#233;s.</span><button className="btn btn-sm" type="button" onClick={onExtendPeriod}>Proposer une p&#233;riode plus longue</button></div>}
    {report.anomaly_detection?.anomalous_patches > 0 && !report.artifact_urls?.prithvi_anomaly_mask && <p className="notice">La carte des anomalies n’est pas disponible. Son absence ne signifie pas qu’aucun changement inhabituel n’a été détecté.</p>}
    {(report.missing_data_reasons || []).length > 0 && <p className="notice">Certaines informations manquent : {report.missing_data_reasons.join(", ")}.</p>}
  </div>;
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
          Végétation
        </span>
        <span>
          <i style={{ background: "#1f6fd6" }} />
          Humidité apparente
        </span>
      </div>
      <svg
        ref={chartRef}
        className="satellite-trend"
        viewBox={`0 0 ${width} ${height}`}
        role="img"
        aria-label={`Évolution de la végétation et de l’humidité apparente sur ${acquisitions.length} observations entre ${displayDate(acquisitions[0].observed_at)} et ${displayDate(acquisitions[acquisitions.length - 1].observed_at)}`}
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
