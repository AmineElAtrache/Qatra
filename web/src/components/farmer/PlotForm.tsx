"use client";

import { useState } from "react";
import { CircleAlert, Droplets, LoaderCircle, PenLine, Sprout, Waves, X } from "lucide-react";
import { METHODS, STAGES } from "@/lib/labels";
import { MAX_PLOT_HA, MIN_PLOT_HA } from "@/lib/geo";
import type { PlotCreate } from "@/lib/types";

export type PlotFormValues = Omit<PlotCreate, "coordinates">;

type Props = {
  areaHa: number;
  suggestedId: string;
  busy: boolean;
  error: string | null;
  onCancel: () => void;
  onSubmit: (body: PlotFormValues) => void;
  /** Edit mode: fields start from the stored plot; the name cannot change. */
  initial?: { public_id: string; stage: string; irrigation_method: string; last_irrigation_on?: string | null };
  /** Edit mode: true when a new outline was drawn and is not saved yet. */
  outlineChanged?: boolean;
  /** Edit mode: start drawing a new outline on the map. */
  onRedraw?: () => void;
};

export default function PlotForm({
  areaHa,
  suggestedId,
  busy,
  error,
  onCancel,
  onSubmit,
  initial,
  outlineChanged = false,
  onRedraw,
}: Props) {
  const editing = Boolean(initial);
  const [publicId, setPublicId] = useState(() => {
    if (initial) return initial.public_id;
    const suffix = crypto.getRandomValues(new Uint32Array(1))[0].toString(36).toUpperCase();
    return suggestedId + "-" + suffix;
  });
  const [stage, setStage] = useState(initial?.stage ?? "");
  const [method, setMethod] = useState(initial?.irrigation_method ?? "drip");
  const [last, setLast] = useState(initial?.last_irrigation_on ?? "");
  const tooBig = areaHa > MAX_PLOT_HA;
  const tooSmall = areaHa < MIN_PLOT_HA;
  const unchanged =
    editing &&
    !outlineChanged &&
    stage === initial!.stage &&
    method === initial!.irrigation_method &&
    (last || "") === (initial!.last_irrigation_on || "");
  const titleId = editing ? "edit-form-title" : "form-title";

  return (
    <section className="panel" aria-labelledby={titleId}>
      <div className="today-head">
        <h2 id={titleId}>{editing ? `Modifier ${initial!.public_id}` : "Nouvelle parcelle"}</h2>
        <button type="button" className="btn btn-ghost btn-sm" onClick={onCancel} aria-label="Fermer le formulaire">
          <X size={16} />
        </button>
      </div>

      <div className="notice" role="note" style={{ marginBottom: 14 }}>
        <Sprout size={18} />
        <span>Qatra vérifie des observations récentes de couverture du sol pour repérer les contours surtout bâtis ou en eau. Vergers, sols nus, jachères et végétation saisonnière restent possibles. Une vérification incertaine demande votre confirmation. Aucune ancienne parcelle ni analyse n’est supprimée.</span>
      </div>
      {!editing && publicId.trim().toUpperCase() === "MA-001" && <p className="small muted">MA-001 est une démonstration urbaine et ne représente pas une exploitation agricole.</p>}

      <form
        onSubmit={(e) => {
          e.preventDefault();
          if (busy) return;
          if (!editing && (!publicId.trim() || publicId.trim().toUpperCase() === "MA-001")) return;
          onSubmit({
            public_id: publicId.trim(),
            crop: "citrus",
            stage,
            irrigation_method: method,
            area_ha: +areaHa.toFixed(2),
            last_irrigation_on: last || null,
          });
        }}
      >
        <div className="field">
          <label htmlFor="pid">Nom de la parcelle</label>
          <input
            id="pid"
            className="input"
            required
            maxLength={64}
            pattern={editing ? undefined : "(?![Mm][Aa]-001$)[^/\\\\?#]+"}
            title="Choisissez un nom sans barre oblique, point d’interrogation ou dièse. MA-001 est réservé à la démonstration."
            value={publicId}
            readOnly={editing}
            aria-describedby={editing ? "pid-help" : undefined}
            onChange={(e) => setPublicId(e.target.value)}
          />
          {editing && (
            <span id="pid-help" className="small muted">
              Le nom ne peut pas être changé.
            </span>
          )}
        </div>

        <div className="field">
          <span className="field-label">{editing && outlineChanged ? "Nouvelle surface dessinée" : "Surface"}</span>
          <p className="num" style={{ margin: 0, fontWeight: 600 }}>
            {areaHa.toLocaleString("fr-FR", { maximumFractionDigits: 2 })} ha, agrumes
          </p>
          {editing && onRedraw && (
            <button type="button" className="btn btn-sm" style={{ marginTop: 8 }} onClick={onRedraw} disabled={busy}>
              <PenLine size={15} /> {outlineChanged ? "Redessiner encore" : "Redessiner le contour"}
            </button>
          )}
        </div>

        <div className="field">
          <label htmlFor="stage">Stade de la culture</label>
          <select id="stage" className="select" required value={stage} onChange={(e) => setStage(e.target.value)}>
            <option value="" disabled>
              Choisir le stade
            </option>
            {STAGES.map((s) => (
              <option key={s.value} value={s.value}>
                {s.label}
              </option>
            ))}
          </select>
        </div>

        <div className="field">
          <span className="field-label" id="method-label">
            Irrigation
          </span>
          <div className="segmented" role="group" aria-labelledby="method-label">
            {METHODS.map((m) => (
              <button key={m.value} type="button" aria-pressed={method === m.value} onClick={() => setMethod(m.value)}>
                {m.value === "drip" ? <Droplets size={16} /> : <Waves size={16} />}
                {m.label}
              </button>
            ))}
          </div>
        </div>

        <div className="field">
          <label htmlFor="last">Dernière irrigation</label>
          <input
            id="last"
            className="input"
            type="date"
            value={last}
            max={new Date().toISOString().slice(0, 10)}
            onChange={(e) => setLast(e.target.value)}
          />
        </div>

        {(tooBig || tooSmall) && (
          <div className="notice" role="alert" style={{ marginBottom: 14 }}>
            <CircleAlert size={18} />
            <span>
              {tooBig
                ? `Surface de ${Math.round(areaHa).toLocaleString("fr-FR")} ha : c'est une région, pas un verger. Fermez, zoomez jusqu'à voir les arbres et redessinez.`
                : "Surface trop petite : redessinez en plaçant les coins plus loin."}
            </span>
          </div>
        )}

        {error && (
          <div className="notice error" role="alert" style={{ marginBottom: 14 }}>
            <CircleAlert size={18} />
            <span>{error}</span>
          </div>
        )}

        {editing && (
          <p className="small muted" style={{ margin: "0 0 12px" }}>
            Les anciens résultats restent dans l&apos;historique. Recalculez après l&apos;enregistrement pour obtenir un
            conseil avec les nouvelles données.
          </p>
        )}

        <button
          className="btn btn-drop"
          type="submit"
          disabled={busy || !stage || !publicId.trim() || tooBig || tooSmall || unchanged}
          style={{ width: "100%" }}
        >
          {busy && <LoaderCircle className="spin" size={18} />}
          {editing ? "Enregistrer les modifications" : "Enregistrer la parcelle"}
        </button>
      </form>
    </section>
  );
}
