"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import dynamic from "next/dynamic";
import {
  CircleAlert,
  Check,
  LoaderCircle,
  PenLine,
  RefreshCw,
  Settings2,
  Sprout,
  TriangleAlert,
  Undo2,
  X,
} from "lucide-react";
import RequireRole from "@/components/ui/RequireRole";
import StatusBadge from "@/components/ui/StatusBadge";
import TodayCard from "@/components/farmer/TodayCard";
import PlotForm, { type PlotFormValues } from "@/components/farmer/PlotForm";
import {
  ApiError,
  createPlot,
  checkPlotSuitability,
  createTelegramLink,
  disconnectTelegram,
  getTelegramLinkStatus,
  getSatelliteOverlay,
  listPlots,
  sharePlot,
  listRecommendations,
  pingNotifications,
  runRecommendation,
  updatePlot,
} from "@/lib/api";
import { closeRing, ringAreaHa, ringFromFeature } from "@/lib/geo";
import { fmtDate, fmtDateTime, fmtMm, methodLabel, stageLabel } from "@/lib/labels";
import { nextPlotId, withoutDemoPlot } from "@/lib/sample";
import { loadRings, saveRing, useSession } from "@/lib/session";
import type { Plot, PlotUpdate, Recommendation, Session } from "@/lib/types";

function AdvisorAccess({ plot, token, onChange }: {
  plot: Plot; token: string; onChange: (id: number | null) => void;
}) {
  const [email, setEmail] = useState("");
  const [busy, setBusy] = useState(false);
  const [note, setNote] = useState("");
  async function change(address: string | null) {
    if (busy) return;
    setBusy(true);
    setNote("");
    try {
      const result = await sharePlot(token, plot.public_id, address);
      onChange(result.advisor_id);
      setEmail("");
      setNote(address ? "Accès accordé à " + address : "Accès retiré.");
    } catch (error) {
      setNote(error instanceof Error ? error.message : "Modification impossible.");
    } finally {
      setBusy(false);
    }
  }
  return <details className="panel" style={{ marginTop: 12 }}>
    <summary style={{ cursor: "pointer" }}>Conseiller · {plot.advisor_id ? "Parcelle partagée" : "Accès privé"}</summary>
    <p className="small muted">Le conseiller peut consulter cette parcelle et ses résultats. Vous pouvez retirer son accès à tout moment.</p>
    {plot.advisor_id ? <button className="btn btn-sm" disabled={busy} onClick={() => change(null)}>Retirer l’accès</button> :
      <form onSubmit={e => { e.preventDefault(); void change(email.trim()); }}>
        <div className="field">
          <label htmlFor="advisor-address">E-mail du conseiller</label>
          <input id="advisor-address" className="input" type="email" required value={email} onChange={e => setEmail(e.target.value)} />
        </div>
        <button className="btn btn-primary btn-sm" disabled={busy}>Partager cette parcelle</button>
      </form>}
    {note && <p role="status" className="small">{note}</p>}
  </details>;
}

const PlotMap = dynamic(() => import("@/components/map/PlotMap"), {
  ssr: false,
  loading: () => (
    <div className="empty" style={{ height: "100%" }}>
      <LoaderCircle className="spin" size={22} />
    </div>
  ),
});

type HistoryRow = { id: number; status: string; created_at: string; payload: Recommendation };

export default function FarmerPage() {
  return <RequireRole role="farmer">{(s) => <Workspace session={s} />}</RequireRole>;
}

function Workspace({ session }: { session: Session }) {
  const { signOut } = useSession();
  const [plots, setPlots] = useState<Plot[]>([]);
  const [rings, setRings] = useState<Record<string, number[][]>>({});
  const [history, setHistory] = useState<Record<string, HistoryRow[]>>({});
  const [selected, setSelected] = useState<string | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  // The plot list itself could not be loaded: never show it as an empty account.
  const [loadError, setLoadError] = useState<string | null>(null);
  const [running, setRunning] = useState(false);
  const [satelliteOverlay, setSatelliteOverlay] = useState<{
    url: string;
    bounds: [[number, number], [number, number]];
  } | null>(null);

  const [drawing, setDrawing] = useState(false);
  const [draft, setDraft] = useState<number[][]>([]);
  const [formRing, setFormRing] = useState<number[][] | null>(null);
  const [saving, setSaving] = useState(false);
  const [formError, setFormError] = useState<string | null>(null);
  const [telegramStatus, setTelegramStatus] = useState<{ connected: boolean; notifications_enabled: boolean } | null>(null);
  const [telegramLink, setTelegramLink] = useState<string | null>(null);
  const [telegramBusy, setTelegramBusy] = useState(false);
  const [telegramMessage, setTelegramMessage] = useState<string | null>(null);

  // Parcel edit: which plot, an optional new outline, and plots edited since their last result.
  const [editing, setEditing] = useState<string | null>(null);
  const [editRing, setEditRing] = useState<number[][] | null>(null);
  const [editedSinceRun, setEditedSinceRun] = useState<Record<string, string>>({});

  const handleError = useCallback(
    (e: unknown, set: (m: string) => void) => {
      if (e instanceof ApiError && e.status === 401) {
        signOut();
        return;
      }
      set(e instanceof Error ? e.message : "Erreur inattendue.");
    },
    [signOut],
  );

  const load = useCallback(async () => {
    setLoading(true);
    setError(null);
    setLoadError(null);
    try {
      const list = withoutDemoPlot(await listPlots(session.token));
      setPlots(list);
      setRings(loadRings());
      const entries = await Promise.all(
        list.map(async (p) => [p.public_id, await listRecommendations(session.token, p.public_id).catch(() => [])] as const),
      );
      setHistory(Object.fromEntries(entries));
      const requested = new URLSearchParams(window.location.search).get("plot");
      setSelected((cur) => list.find(p => p.public_id === (cur ?? requested))?.public_id ?? list[0]?.public_id ?? null);
    } catch (e) {
      handleError(e, setLoadError);
    } finally {
      setLoading(false);
    }
  }, [session.token, handleError]);

  useEffect(() => {
    load();
  }, [load]);

  const loadTelegramStatus = useCallback(async () => {
    try {
      setTelegramStatus(await getTelegramLinkStatus(session.token));
    } catch (e) {
      handleError(e, setError);
    }
  }, [session.token, handleError]);

  useEffect(() => {
    loadTelegramStatus();
  }, [loadTelegramStatus]);

  async function connectTelegram() {
    setTelegramBusy(true);
    setTelegramMessage(null);
    setError(null);
    try {
      const result = await createTelegramLink(session.token);
      setTelegramLink(result.url);
      setTelegramMessage(`Le lien expire dans ${Math.ceil(result.expires_in_seconds / 60)} minutes.`);
    } catch (e) {
      handleError(e, setError);
    } finally {
      setTelegramBusy(false);
    }
  }

  async function removeTelegram() {
    setTelegramBusy(true);
    setTelegramMessage(null);
    setError(null);
    try {
      setTelegramStatus(await disconnectTelegram(session.token));
      setTelegramLink(null);
      setTelegramMessage("Telegram déconnecté. Les notifications Telegram sont désactivées.");
    } catch (e) {
      handleError(e, setError);
    } finally {
      setTelegramBusy(false);
    }
  }

  const mapPlots = useMemo(
    () =>
      plots.map((p) => ({
        id: p.public_id,
        ring: ringFromFeature(p.geojson) ?? rings[p.public_id] ?? null,
        status: (history[p.public_id]?.[0]?.payload.status ?? null) as Recommendation["status"] | null,
        overlayUrl: p.public_id === selected ? satelliteOverlay?.url : null,
        overlayBounds: p.public_id === selected ? satelliteOverlay?.bounds : null,
      })),
    [plots, rings, history, selected, satelliteOverlay],
  );

  const current = plots.find((p) => p.public_id === selected) ?? null;
  const rows = selected ? history[selected] ?? [] : [];
  const latestRowId = rows[0]?.id;
  const latest = rows[0]?.payload ?? null;
  const editingPlot = plots.find((p) => p.public_id === editing) ?? null;

  // The latest result was computed with other inputs than the plot has now.
  const resultOutdated = Boolean(
    current &&
      latest &&
      (editedSinceRun[current.public_id] ||
        (latest.stage != null && latest.stage !== current.stage) ||
        (latest.irrigation_method != null && latest.irrigation_method !== current.irrigation_method) ||
        (latest.area_ha != null && Math.abs(latest.area_ha - current.area_ha) > 0.005)),
  );

  useEffect(() => {
    let active = true;
    let objectUrl: string | null = null;
    setSatelliteOverlay(null);
    if (!selected || !latestRowId) return;

    getSatelliteOverlay(session.token, selected)
      .then((overlay) => {
        objectUrl = overlay.url;
        if (active) setSatelliteOverlay(overlay);
        else URL.revokeObjectURL(overlay.url);
      })
      .catch((error) => {
        if (active && error instanceof ApiError && error.status === 401) signOut();
        // A missing overlay is valid when imagery was unavailable.
      });

    return () => {
      active = false;
      if (objectUrl) URL.revokeObjectURL(objectUrl);
    };
  }, [latestRowId, selected, session.token, signOut]);

  async function run() {
    if (!current || running) return;
    setRunning(true);
    setError(null);
    try {
      if (!current.geojson) throw new Error("Ajoutez d’abord le contour de cette parcelle.");
      const assessment = await checkPlotSuitability(session.token, current.geojson as unknown as Record<string, unknown>);
      if (assessment.status === "incompatible") throw new Error("Cette zone paraît principalement bâtie ou recouverte d’eau. Le conseil agricole est suspendu; vérifiez le contour de la parcelle.");
      const confirmed = assessment.status === "uncertain" || assessment.status === "unavailable"
        ? window.confirm("Les observations récentes ne permettent pas de confirmer la nature agricole de cette parcelle. Confirmez-vous qu’il s’agit bien d’un terrain agricole pour continuer ?")
        : false;
      if ((assessment.status === "uncertain" || assessment.status === "unavailable") && !confirmed) return;
      const out = await runRecommendation(session.token, current.public_id, confirmed);
      const row: HistoryRow = {
        id: out.id,
        status: out.recommendation.status,
        created_at: new Date().toISOString(),
        payload: out.recommendation,
      };
      setHistory((h) => ({ ...h, [current.public_id]: [row, ...(h[current.public_id] ?? [])] }));
      setEditedSinceRun(({ [current.public_id]: _done, ...rest }) => rest);
      pingNotifications(); // a status change may have sent a notification
    } catch (e) {
      handleError(e, setError);
    } finally {
      setRunning(false);
    }
  }

  function finishDrawing() {
    if (draft.length < 3) return;
    if (editing) {
      setEditRing(closeRing(draft));
      setDraft([]);
    } else {
      setFormRing(closeRing(draft));
    }
    setDrawing(false);
    setFormError(null);
  }

  function cancelDrawing() {
    setDrawing(false);
    setDraft([]);
    if (!editing) setFormRing(null);
  }

  function startEdit() {
    if (!current || drawing || formRing) return;
    setEditing(current.public_id);
    setEditRing(null);
    setFormError(null);
  }

  function closeEdit() {
    setEditing(null);
    setEditRing(null);
    setDrawing(false);
    setDraft([]);
    setFormError(null);
  }

  async function saveEdit(values: PlotFormValues) {
    if (!editingPlot || saving) return;
    const body: PlotUpdate = {};
    if (values.stage !== editingPlot.stage) body.stage = values.stage;
    if (values.irrigation_method !== editingPlot.irrigation_method) body.irrigation_method = values.irrigation_method;
    if ((values.last_irrigation_on ?? null) !== (editingPlot.last_irrigation_on ?? null)) {
      body.last_irrigation_on = values.last_irrigation_on ?? null;
    }
    if (editRing) {
      body.coordinates = [editRing];
      body.area_ha = values.area_ha;
    }
    if (Object.keys(body).length === 0) {
      closeEdit();
      return;
    }
    setSaving(true);
    setFormError(null);
    try {
      if (editRing) {
        const assessment = await checkPlotSuitability(session.token, { type: "Polygon", coordinates: [editRing] });
        if (assessment.status === "incompatible") {
          if (!window.confirm("Ce nouveau contour paraît surtout bâti ou recouvert d’eau. Il sera enregistré, mais les analyses agricoles seront bloquées. Continuer ?")) return;
        } else if (assessment.status === "uncertain" || assessment.status === "unavailable") {
          const confirmed = window.confirm("Les observations récentes sont incertaines pour ce nouveau contour. Confirmez-vous qu’il s’agit d’un terrain agricole ?");
          if (!confirmed) return;
          body.confirm_uncertain_suitability = true;
        }
      }
      const updated = await updatePlot(session.token, editingPlot.public_id, body);
      setPlots((list) => list.map((p) => (p.public_id === updated.public_id ? updated : p)));
      if (editRing) {
        saveRing(updated.public_id, editRing);
        setRings((r) => ({ ...r, [updated.public_id]: editRing }));
        setSatelliteOverlay(null); // the old overlay belongs to the old outline
      }
      setEditedSinceRun((m) => ({ ...m, [updated.public_id]: new Date().toISOString() }));
      setSelected(updated.public_id);
      closeEdit();
    } catch (e) {
      if (e instanceof ApiError && e.status === 404) {
        setFormError("Parcelle introuvable : elle a peut-être été supprimée. Rechargez la page.");
      } else if (e instanceof ApiError && e.status === 422) {
        setFormError(`Modification refusée : ${e.message}`);
      } else {
        handleError(e, setFormError);
      }
    } finally {
      setSaving(false);
    }
  }

  async function save(body: Parameters<typeof createPlot>[1]) {
    if (!formRing) return;
    setSaving(true);
    setFormError(null);
    try {
      const assessment = await checkPlotSuitability(session.token, { type: "Polygon", coordinates: [formRing] });
      let confirmed = false;
      if (assessment.status === "incompatible") {
        confirmed = window.confirm("Cette zone paraît principalement bâtie ou recouverte d’eau. Vous pouvez enregistrer le contour, mais les analyses agricoles seront bloquées. Continuer ?");
        if (!confirmed) return;
      } else if (assessment.status === "uncertain" || assessment.status === "unavailable") {
        confirmed = window.confirm("Les observations récentes ne permettent pas de confirmer la nature agricole. Confirmez-vous qu’il s’agit d’un terrain agricole ?");
        if (!confirmed) return;
      }
      const plot = await createPlot(session.token, { ...body, coordinates: [formRing], confirm_uncertain_suitability: confirmed });
      saveRing(plot.public_id, formRing);
      setRings((r) => ({ ...r, [plot.public_id]: formRing }));
      setPlots((p) => [...p, plot]);
      setSelected(plot.public_id);
      setDraft([]);
      setFormRing(null);
    } catch (e) {
      handleError(e, setFormError);
    } finally {
      setSaving(false);
    }
  }

  const suggestedId = nextPlotId(plots.map((plot) => plot.public_id));

  return (
    <main className="page farmer-page">
      <header className="page-heading">
        <div>
          <span className="overline"><Sprout size={16} /> Espace agriculteur</span>
          <h1>{editing ? "Modifier la parcelle" : formRing || drawing ? "Nouvelle parcelle" : current ? "Mes parcelles" : "Mon verger"}</h1>
          {current && <p>{stageLabel(current.stage)} · {fmtMm(current.area_ha)} ha · {methodLabel(current.irrigation_method)}</p>}
        </div>
        {current && !editing && !formRing && (
          <div className="action-row">
            <select className="select" aria-label="Parcelle active" value={current.public_id} disabled={drawing || running}
              onChange={event => setSelected(event.target.value)}>
              {plots.map(plot => <option key={plot.public_id}>{plot.public_id}</option>)}
            </select>
            <Link className="btn" href={`/satellite?plot=${encodeURIComponent(current.public_id)}`}>Satellite ↗</Link>
            <Link className="btn btn-primary" href={`/ask?plot=${encodeURIComponent(current.public_id)}`}>Ask Qatra ↗</Link>
          </div>
        )}
      </header>
      <div className="workspace">
        <div className="workspace-map">
          <div className="mapbox">
            <PlotMap
              plots={mapPlots}
              selected={selected}
              onSelect={(id) => !drawing && !editing && !running && !formRing && setSelected(id)}
              drawing={drawing}
              draft={formRing ? formRing.slice(0, -1) : editRing && !drawing ? editRing.slice(0, -1) : draft}
              onAddPoint={(p) => setDraft((d) => [...d, p])}
            />
            <div className="map-toolbar">
              {drawing ? (
                <>
                  <span className="hint">
                    {draft.length < 3
                      ? `Touchez chaque coin de la parcelle (${draft.length} sur 3 minimum)`
                      : `${draft.length} coins, ${fmtMm(ringAreaHa(closeRing(draft)))} ha`}
                  </span>
                  <button className="btn btn-sm" onClick={() => setDraft((d) => d.slice(0, -1))} disabled={!draft.length}>
                    <Undo2 size={15} /> Annuler
                  </button>
                  <button className="btn btn-ghost btn-sm" onClick={cancelDrawing} aria-label="Abandonner le dessin">
                    <X size={15} />
                  </button>
                  <button className="btn btn-drop btn-sm" onClick={finishDrawing} disabled={draft.length < 3}>
                    <Check size={15} /> Terminer
                  </button>
                </>
              ) : (
                <>
                  <span className="hint">
                    {formRing
                      ? "Complétez le formulaire pour enregistrer."
                      : editing
                        ? editRing
                          ? "Nouveau contour prêt : enregistrez les modifications."
                          : "Modifiez les champs, ou redessinez le contour."
                        : "Zoomez sur votre verger puis dessinez son contour."}
                  </span>
                  {!formRing && !editing && (
                    <button className="btn btn-primary btn-sm" onClick={() => setDrawing(true)}>
                      <PenLine size={15} /> Dessiner une parcelle
                    </button>
                  )}
                </>
              )}
            </div>
          </div>
        </div>

        <div>
          {editingPlot ? (
            <PlotForm
              key={editingPlot.public_id}
              areaHa={editRing ? ringAreaHa(editRing) : editingPlot.area_ha}
              suggestedId={editingPlot.public_id}
              busy={saving}
              error={formError}
              onCancel={closeEdit}
              onSubmit={saveEdit}
              initial={editingPlot}
              outlineChanged={Boolean(editRing)}
              onRedraw={() => {
                setDraft([]);
                setDrawing(true);
              }}
            />
          ) : formRing ? (
            <PlotForm
              areaHa={ringAreaHa(formRing)}
              suggestedId={suggestedId}
              busy={saving}
              error={formError}
              onCancel={cancelDrawing}
              onSubmit={save}
            />
          ) : (
            <>
              {error && (
                <div className="notice error" role="alert" style={{ marginBottom: 14 }}>
                  <CircleAlert size={18} />
                  <span>{error}</span>
                </div>
              )}

              {(!current || loadError) && (
                <section className="panel">
                  <h2 className="panel-title">
                    <Sprout size={18} /> Mes parcelles
                  </h2>
                  {loading ? (
                    <div className="empty">
                      <LoaderCircle className="spin" size={22} />
                    </div>
                  ) : loadError ? (
                    <div className="empty" role="alert">
                      <CircleAlert size={26} />
                      <strong>Vos parcelles n&apos;ont pas pu être chargées</strong>
                      <span className="small">{loadError}</span>
                      <button className="btn btn-sm" onClick={load}>
                        <RefreshCw size={15} /> Réessayer
                      </button>
                    </div>
                  ) : (
                    <div className="first-plot">
                      <h3>Ajoutez votre première parcelle</h3>
                      <ol>
                        <li>Zoomez sur votre verger et tracez son contour.</li>
                        <li>Précisez la culture et le mode d’irrigation.</li>
                        <li>Lancez le calcul pour obtenir une estimation.</li>
                      </ol>
                      <Link className="btn" href="/demo">Voir un exemple →</Link>
                    </div>
                  )}
                </section>
              )}
              {current && !loadError && (
                <>
                  <div className="panel run-bar" style={{ display: "flex", gap: 10, alignItems: "center", flexWrap: "wrap" }}>
                    <span style={{ flex: 1, minWidth: 180 }}>
                      <strong>{current.public_id}</strong>
                      <span className="small muted" style={{ display: "block" }}>
                        {rows[0] ? `Dernier calcul ${fmtDate(rows[0].created_at)}` : "Jamais calculée"}
                      </span>
                    </span>
                    <button className="btn" onClick={startEdit} disabled={running || drawing}>
                      <Settings2 size={17} /> Modifier
                    </button>
                    <button className="btn btn-drop" onClick={run} disabled={running} aria-busy={running}>
                      {running ? <LoaderCircle className="spin" size={17} /> : <RefreshCw size={17} />}
                      {running ? "Calcul en cours…" : resultOutdated ? "Recalculer" : "Calculer aujourd'hui"}
                    </button>
                  </div>

                  <AdvisorAccess key={current.public_id} plot={current} token={session.token}
                    onChange={advisor_id => setPlots(list => list.map(p =>
                      p.id === current.id ? { ...p, advisor_id } : p))} />

                  {latest && resultOutdated && (
                    <div className="notice" role="status" style={{ marginTop: 14, alignItems: "center", flexWrap: "wrap" }}>
                      <TriangleAlert size={18} />
                      <span style={{ flex: 1, minWidth: 200 }}>
                        Parcelle modifiée après ce calcul du {fmtDate(rows[0].created_at)}. Ce résultat utilise les
                        anciennes données : recalculez pour un conseil à jour.
                      </span>
                      <button className="btn btn-drop btn-sm" onClick={run} disabled={running}>
                        <RefreshCw size={15} /> Recalculer
                      </button>
                    </div>
                  )}

                  {latest && !resultOutdated ? (
                    <div style={{ marginTop: 14 }}>
                      <TodayCard rec={latest} computedAt={rows[0].created_at} />
                    </div>
                  ) : !resultOutdated && (
                    <div className="panel empty">
                      <RefreshCw size={24} />
                      <span className="small">Lancez le calcul pour obtenir la recommandation du jour.</span>
                    </div>
                  )}

                  {rows.length > 1 && <History rows={rows} />}
                </>
              )}
              {plots.length > 1 && !loadError && (
                <details className="panel telegram">
                  <summary>Toutes mes parcelles ({plots.length})</summary>
                  <div className="plot-list">
                    {plots.map((p) => (
                      <button
                        key={p.public_id}
                        className="plot-row" disabled={running || drawing}
                        aria-pressed={p.public_id === selected}
                        onClick={() => setSelected(p.public_id)}
                      >
                        <span className="plot-icon">
                          <Sprout size={17} />
                        </span>
                        <span>
                          <span className="id">{p.public_id}</span>
                          <span className="small muted" style={{ display: "block" }}>
                            {stageLabel(p.stage)}, {methodLabel(p.irrigation_method).toLowerCase()},{" "}
                            <span className="num">{fmtMm(p.area_ha)} ha</span>
                          </span>
                        </span>
                        <StatusBadge status={(history[p.public_id]?.[0]?.payload.status ?? null)} />
                      </button>
                    ))}
                  </div>

                </details>
              )}
              <details className="panel telegram">
                <summary id="telegram-title">Notifications Telegram</summary>
                <p className="small muted">
                  {telegramStatus?.connected && telegramStatus.notifications_enabled
                    ? "Ce compte Telegram est associé à votre compte Qatra et reçoit ses alertes."
                    : telegramStatus?.connected
                      ? "Telegram est associé, mais les notifications sont désactivées."
                    : "Associez votre compte Telegram pour recevoir vos propres alertes de recommandation."}
                </p>
                {telegramMessage && <p className="small" role="status">{telegramMessage}</p>}
                <div style={{ display: "flex", gap: 10, flexWrap: "wrap" }}>
                  {telegramStatus?.connected && telegramStatus.notifications_enabled ? (
                    <button className="btn" onClick={removeTelegram} disabled={telegramBusy}>
                      {telegramBusy ? <LoaderCircle className="spin" size={17} /> : <X size={17} />}
                      Déconnecter Telegram
                    </button>
                  ) : (
                    <button className="btn btn-drop" onClick={connectTelegram} disabled={telegramBusy}>
                      {telegramBusy ? <LoaderCircle className="spin" size={17} /> : <Check size={17} />}
                      Créer le lien de connexion
                    </button>
                  )}
                  {telegramLink && (
                    <a className="btn" href={telegramLink} target="_blank" rel="noopener noreferrer">
                      Ouvrir Telegram
                    </a>
                  )}
                  {telegramStatus?.connected && telegramStatus.notifications_enabled && (
                    <button className="btn" onClick={loadTelegramStatus} disabled={telegramBusy}>
                      Vérifier la connexion
                    </button>
                  )}
                </div>
              </details>
            </>
          )}
        </div>
      </div>
    </main>
  );
}

function History({ rows }: { rows: HistoryRow[] }) {
  const last = rows.slice(0, 14).reverse();
  const max = Math.max(...last.map((r) => r.payload.display_dose ?? r.payload.gross_irrigation_mm ?? 0), 1);
  return (
    <section className="panel" style={{ marginTop: 14 }}>
      <h2 className="panel-title">Historique des doses</h2>
      <div className="history" role="img" aria-label="Doses des derniers calculs">
        {last.map((r) => {
          const dose = r.payload.status === "show_dose" ? r.payload.display_dose ?? r.payload.gross_irrigation_mm : null;
          return (
            <span
              key={r.id}
              className={dose == null ? "check" : ""}
              style={{ height: dose == null ? "100%" : `${Math.max((dose / max) * 100, 6)}%` }}
              title={`${fmtDate(r.created_at)} : ${dose == null ? "à vérifier" : `${fmtMm(dose)} mm`}`}
            />
          );
        })}
      </div>
      <div className="legend">
        <span>
          <span className="dot" style={{ background: "var(--drop)" }} /> Dose affichée
        </span>
        <span>
          <span className="dot" style={{ background: "#e6c27a" }} /> À vérifier
        </span>
      </div>
      <ul className="history-list" aria-label="Derniers calculs">
        {rows.slice(0, 5).map((r) => {
          const dose = r.payload.status === "show_dose" ? r.payload.display_dose ?? r.payload.gross_irrigation_mm : null;
          return (
            <li key={r.id}>
              <span className="small muted">{fmtDateTime(r.created_at)}</span>
              <span className="num">{dose == null ? "À vérifier" : `${fmtMm(dose)} mm`}</span>
            </li>
          );
        })}
      </ul>
    </section>
  );
}
