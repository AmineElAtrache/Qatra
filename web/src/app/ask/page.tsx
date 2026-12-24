"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { BookOpen, ChartNoAxesCombined, Plus, Droplets, Wind, ScanSearch, Satellite, CircleAlert, Database, LoaderCircle, MessageCircleQuestion, MessageSquare, SendHorizontal, Sparkles } from "lucide-react";
import { fmtMm, fmtDateTime, fmtDate, stageLabel, methodLabel } from "@/lib/labels";
import styles from "./chat.module.css";
import RequireRole from "@/components/ui/RequireRole";
import { ApiError, askHistory, askQatra, clearAskContext, listPlots, listRecommendations, rateAsk } from "@/lib/api";
import { withoutDemoPlot } from "@/lib/sample";
import { useSession } from "@/lib/session";
import type { AskAnswer, AskLanguage, AskSource, GenerationMode, Plot, Session } from "@/lib/types";

const SUGGESTIONS = [
  "Pourquoi cette dose aujourd'hui ?",
  "Est-ce que je peux traiter ?",
  "Quelles données manquent ?",
  "Comment le NDVI et le NDMI ont-ils évolué ?",
];

const LANGUAGES: { value: AskLanguage | ""; label: string }[] = [
  { value: "", label: "Automatique" },
  { value: "darija", label: "Darija" },
  { value: "fr", label: "Français" },
  { value: "ar", label: "العربية" },
  { value: "en", label: "English" },
];

type Msg = Pick<AskAnswer, "metric_id" | "helpful"> & {
  id: number;
  from: "me" | "bot";
  text?: string;
  answer?: AskAnswer["answer"];
  sources?: AskSource[];
  mode?: GenerationMode | null;
  recommendationId?: number | null;
};

export default function AskPage() {
  return <RequireRole role="farmer">{(s) => <Chat session={s} />}</RequireRole>;
}

function Chat({ session }: { session: Session }) {
  const { signOut } = useSession();
  const [plots, setPlots] = useState<Plot[]>([]);
  const [plotId, setPlotId] = useState("");
  const [q, setQ] = useState("");
  const [msgs, setMsgs] = useState<Msg[]>([]);
  const [busy, setBusy] = useState(false);
  const [language, setLanguage] = useState<AskLanguage | "">("");
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [plotsError, setPlotsError] = useState<string | null>(null);
  const [plotsAttempt, setPlotsAttempt] = useState(0);
  const end = useRef<HTMLDivElement>(null);
  // State updates are async: a ref blocks a second submit in the same tick (double tap, Enter + click).
  const inFlight = useRef(false);

  useEffect(() => {
    setPlotsError(null);
    listPlots(session.token)
      .then((list) => {
        const live = withoutDemoPlot(list);
        setPlots(live);
        const params = new URLSearchParams(window.location.search);
        const requested = params.get("plot");
        const requestedLanguage = params.get("language");
        if (requestedLanguage && ["en", "fr", "ar", "darija"].includes(requestedLanguage)) {
          setLanguage(requestedLanguage as AskLanguage);
        }
        setPlotId(cur => live.find(p => p.public_id === (cur || requested))?.public_id ?? live[0]?.public_id ?? "");
      })
      .catch((e) => (e instanceof ApiError && e.status === 401 ? signOut() : setPlotsError(e.message)));
  }, [session.token, signOut, plotsAttempt]);

  useEffect(() => {
    if (!plotId) return;
    let active = true;
    setLoading(true);
    setMsgs([]);
    askHistory(session.token, plotId)
      .then((turns) => {
        if (!active) return;
        setMsgs(turns.flatMap<Msg>(({ question, answer, metric_id, helpful }, i) => [
          { id: i * 2, from: "me", text: question },
          { id: i * 2 + 1, from: "bot", answer, metric_id, helpful },
        ]));
      })
      .catch((e) => {
        if (!active) return;
        if (e instanceof ApiError && e.status === 401) signOut();
        else setError("Impossible de charger la discussion. Actualisez la page.");
      })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [session.token, plotId, signOut]);

  useEffect(() => {
    const list = end.current?.parentElement;
    if (list) list.scrollTop = list.scrollHeight;
  }, [msgs]);

  async function clearChat() {
    if (!plotId || busy || loading) return;
    setBusy(true);
    setError(null);
    try {
      await clearAskContext(session.token, plotId);
      setMsgs([]);
      setQ("");
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) signOut();
      else setError("Impossible de réinitialiser la discussion.");
    } finally {
      setBusy(false);
    }
  }

  async function send(question: string) {
    const text = question.trim();
    if (!text || !plotId || busy || loading || inFlight.current) return;
    if (text.length > 1000) {
      setError("Question trop longue : 1 000 caractères au maximum.");
      return;
    }
    inFlight.current = true;
    setQ("");
    setError(null);
    setMsgs((m) => [...m, { id: Date.now(), from: "me", text }]);
    setBusy(true);
    try {
      const out = await askQatra(session.token, plotId, text, language || undefined);
      setMsgs((m) => [
        ...m,
        {
          id: Date.now() + 1,
          from: "bot",
          answer: out.answer,
          metric_id: out.metric_id,
          sources: out.sources ?? out.answer.sources ?? [],
          mode: out.generation_mode ?? out.answer.generation_mode ?? null,
          recommendationId: out.from_recommendation_id,
        },
      ]);
      if (out.answer.source === "fallback") {
        console.warn("[Ask Qatra] The configured LLM did not return a usable response; using the local grounded fallback.");
      }
    } catch (e) {
      // Give the question back so the farmer can retry without retyping it.
      setQ(text);
      if (e instanceof ApiError && e.status === 400) setError("Lancez d'abord le calcul du jour pour cette parcelle.");
      else if (e instanceof ApiError && e.status === 401) signOut();
      else if (e instanceof ApiError && e.status === 404) setError("Parcelle introuvable. Rechargez la page.");
      else if (e instanceof ApiError && (e.status === 429 || e.status === 503 || e.status === 504))
        setError("Qatra est occupé ou trop lent pour répondre. Réessayez dans un instant.");
      else setError(e instanceof Error ? e.message : "Erreur inattendue.");
    } finally {
      inFlight.current = false;
      setBusy(false);
    }
  }

  const selectedPlot = plots.find(p => p.public_id === plotId);
  return (
    <main className="page">
      <header className="page-heading">
        <div>
          <span className="overline"><MessageCircleQuestion size={18} /> Assistant</span>
          <h1>Ask Qatra</h1>
          <p>Comprendre les données de votre parcelle</p>
        </div>
        <div className={styles.controls}>
          <label>Parcelle
            <select
              className="select"
              value={plotId}
              disabled={busy}
              onChange={(e) => {
                setPlotId(e.target.value);
                setQ("");
                setMsgs([]);
                setError(null);
              }}
              aria-label="Parcelle"
            >
              {plots.length === 0 && <option value="">Aucune parcelle</option>}
              {plots.map((p) => (
                <option key={p.public_id} value={p.public_id}>
                  {p.public_id}
                </option>
              ))}
            </select>
          </label>
          <label>Langue de réponse
          <select
            className="select"
            value={language}
            disabled={busy}
            onChange={(e) => setLanguage(e.target.value as AskLanguage | "")}
            aria-label="Langue de la réponse"
          >
            {LANGUAGES.map((l) => (
              <option key={l.value || "auto"} value={l.value}>
                {l.label}
              </option>
            ))}
          </select>
          </label>
        </div>
      </header>
      <div className={styles.shell}>
        <aside className={styles.actions}>
          <button type="button" className="btn btn-primary" onClick={clearChat} disabled={busy || loading || !plotId || !msgs.length}>
            <Plus size={17} /> Nouvelle discussion
          </button>
          <div className={styles.thread}>
            <MessageSquare size={17} />
            <span>{msgs.find(m => m.from === "me")?.text || "Discussion en cours"}</span>
          </div>
          <Link href={`/ask/performance?plot=${encodeURIComponent(plotId)}`}>
            <ChartNoAxesCombined size={17} /> Performances
          </Link>
        </aside>
        <section className={styles.conversation} aria-label="Discussion">
          <div className="chat" aria-live="polite">
            {plotsError && (
              <div className="notice error" role="alert">
                <CircleAlert size={18} />
                <span style={{ flex: 1 }}>Vos parcelles n&apos;ont pas pu être chargées. {plotsError}</span>
                <button className="btn btn-sm" onClick={() => setPlotsAttempt((n) => n + 1)}>
                  Réessayer
                </button>
              </div>
            )}
            {!plotsError && !loading && msgs.length === 0 && (
              <div className={styles.welcome}>
                <Droplets size={32} />
                <h2>{plotId ? "Que souhaitez-vous savoir ?" : "Ajoutez une parcelle pour commencer"}</h2>
                {plotId ? <p>Les réponses s’appuient sur les derniers résultats enregistrés pour votre parcelle.</p>
                  : <Link href="/farmer">Mes parcelles</Link>}
              </div>
            )}
            {msgs.map((m) =>
              m.from === "me" ? (
                <div key={m.id} className="bubble me">
                  {m.text}
                </div>
              ) : (
                <div key={m.id} className="bubble bot">
                  {m.answer && <Reply result={m.answer} />}
                  <Provenance msg={m} />
                  {m.metric_id && <Rating key={m.metric_id} initial={m.helpful ?? null}
                    token={session.token} plot={plotId} id={m.metric_id} />}
                </div>
              ),
            )}
            {(busy || loading) && (
              <div className="bubble bot" role="status">
                <LoaderCircle className="spin" size={16} />
                <span className="small muted">{loading ? "Chargement de la discussion…" : "Qatra prépare la réponse…"}</span>
              </div>
            )}
            <div ref={end} />
          </div>

          {error && (
            <div className="notice error" role="alert" style={{ marginTop: 12 }}>
              <CircleAlert size={18} />
              <span>{error}</span>
            </div>
          )}

          <div className="suggestions">
            {SUGGESTIONS.map((question, i) => {
              const Icon = [Droplets, Wind, ScanSearch, Satellite][i];
              return <button key={question} type="button" onClick={() => send(question)} disabled={busy || loading || !plotId}>
                <Icon size={17} />{question}
              </button>;
            })}
          </div>

          <form
            className="composer"
            onSubmit={(e) => {
              e.preventDefault();
              send(q);
            }}
          >
            <input
              className="input"
              placeholder="Posez votre question…"
              value={q}
              maxLength={1000}
              disabled={busy}
              onChange={(e) => setQ(e.target.value)}
              aria-label="Votre question"
            />
            <button className="btn btn-primary" type="submit" disabled={busy || loading || !q.trim() || !plotId} aria-label="Envoyer">
              <SendHorizontal size={17} />
            </button>
          </form>
          <details className={styles.privacy}>
            <summary>Mémoire et confidentialité</summary>
            Votre nom et vos échanges sont conservés par parcelle jusqu’à « Nouvelle discussion ».
            Les 12 derniers échanges peuvent être transmis au modèle IA, avec les réponses agricoles résumées par sujet.
          </details>
        </section>
        {selectedPlot && <ParcelContext key={plotId} token={session.token} plot={selectedPlot} />}
      </div>
    </main>
  );
}

type Calculation = Awaited<ReturnType<typeof listRecommendations>>[number];

function ParcelContext({ token, plot }: { token: string; plot: Plot }) {
  const [row, setRow] = useState<Calculation | null>();
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    listRecommendations(token, plot.public_id)
      .then(rows => { if (active) setRow(rows[0] ?? null); })
      .catch(() => { if (active) setFailed(true); });
    return () => { active = false; };
  }, [token, plot.public_id]);
  const rec = row?.payload;
  const id = encodeURIComponent(plot.public_id);
  const dose = rec?.status === "show_dose" ? rec.display_dose ?? rec.gross_irrigation_mm : null;
  return (
    <aside className={styles.context}>
      <h2>Contexte de la parcelle</h2>
      <strong>{plot.public_id} · {fmtMm(plot.area_ha)} ha</strong>
      <p>{stageLabel(plot.stage)} · {methodLabel(plot.irrigation_method)}</p>
      {row && rec ? <>
        <h3>Dernier calcul enregistré</h3>
        <p>{fmtDateTime(row.created_at)}</p>
        <dl>
          {([["ETc", rec.etc_mm], ["Pluie utile", rec.effective_rain_mm], ["Dose indicative", dose]] as const).map(([label, value]) =>
            <div key={label}><dt>{label}</dt><dd>{value == null ? "—" : `${fmtMm(value)} mm`}</dd></div>
          )}
        </dl>
        {rec.status === "needs_check" && <p>Résultat à vérifier</p>}
        <h3>Image du calcul</h3>
        <p>{rec.ndvi_observed_at ? fmtDate(rec.ndvi_observed_at) : "Aucune image disponible"}</p>
      </> : <p>{failed ? "Historique indisponible" : row === null ? "Aucun calcul enregistré" : "Chargement…"}</p>}
      <Link className="btn btn-primary" href={`/farmer?plot=${id}`}>Voir la parcelle</Link>
      <Link className="btn" href={`/satellite?plot=${id}`}>Observations satellite</Link>
    </aside>
  );
}

function Rating({ token, plot, id, initial }: { token: string; plot: string; id: number; initial: boolean | null }) {
  const [value, setValue] = useState(initial);
  const [saving, setSaving] = useState(false);
  const [failed, setFailed] = useState(false);
  async function vote(choice: boolean) {
    setSaving(true);
    setFailed(false);
    try {
      setValue((await rateAsk(token, plot, id, choice === value ? null : choice)).helpful);
    } catch {
      setFailed(true);
    } finally {
      setSaving(false);
    }
  }
  return (
    <div className="ask-rating" role="group" aria-label="Cette réponse vous a-t-elle aidé ?">
      {[true, false].map(choice => (
        <button type="button" key={String(choice)} className="chip" aria-pressed={value === choice}
          disabled={saving} onClick={() => vote(choice)}>
          {value === choice ? "✓ " : ""}{choice ? "Utile" : "Pas utile"}
        </button>
      ))}
      {failed && <span role="alert">Avis non enregistré</span>}
    </div>
  );
}

function Reply({ result }: { result: AskAnswer["answer"] }) {
  const languages = ["darija", "fr", "ar", "en"] as const;
  const paragraph = (lang: (typeof languages)[number]) => (
    <p key={lang} className={lang === "ar" ? "ar" : undefined}
       dir={lang === "ar" ? "rtl" : "ltr"} lang={lang === "darija" ? "ary-Latn" : lang}>
      {result[lang]}
    </p>
  );
  return (
    <>
      {paragraph(result.language)}
      <details>
        <summary className="small">Autres langues</summary>
        {languages.filter((lang) => lang !== result.language).map(paragraph)}
      </details>
      <AnswerSource result={result} />
    </>
  );
}

/** Where the answer comes from: stored result, approved sources, and how the text was produced. */
function Provenance({ msg }: { msg: Msg }) {
  const sources = msg.sources ?? [];
  return (
    <div className="small muted" style={{ marginTop: 8 }}>
      {msg.mode === "template" && <p style={{ margin: "0 0 4px" }}>Réponse type (modèle de langue indisponible ou réponse refusée).</p>}
      {msg.mode === "llm" && <p style={{ margin: "0 0 4px" }}>Réponse rédigée par le modèle de langue, vérifiée avant affichage.</p>}
      {msg.recommendationId === null && msg.answer?.evidence === "unavailable" && <p style={{ margin: "0 0 4px" }}>Aucun calcul enregistré pour cette parcelle.</p>}
      {sources.length > 0 && (
        <details>
          <summary style={{ display: "inline-flex", alignItems: "center", gap: 6 }}>
            <BookOpen size={14} /> Sources ({sources.length})
          </summary>
          <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
            {sources.map((src) => (
              <li key={src.id}>
                {src.url && /^https?:\/\//.test(src.url) ? (
                  <a href={src.url} target="_blank" rel="noopener noreferrer">
                    {src.title || src.id}
                  </a>
                ) : (
                  src.title || src.id
                )}
                {src.section ? ` — ${src.section}` : ""}
              </li>
            ))}
          </ul>
        </details>
      )}
    </div>
  );
}

const providerNames = { gemini: "Gemini", grok: "Grok", local: "Ollama" };

function AnswerSource({ result }: { result: AskAnswer["answer"] }) {
  const { source, provider, model, model_lookup: lookup, evidence } = result;
  const generated = source === "gemini" || source === "grok" || source === "local";
  const engine = provider ?? (generated ? source : null);
  const name = engine ? providerNames[engine] : null;
  const label = model?.startsWith("gemini-")
    ? model.split("-").map((part) => part.charAt(0).toUpperCase() + part.slice(1)).join(" ")
    : model && name ? `${name} (${model})` : name;
  const fallback = source === "fallback";
  const Icon = fallback ? CircleAlert : evidence === "stored" ? Database : generated ? Sparkles : MessageSquare;
  const color = fallback ? "amber" : evidence === "stored" ? "water" : generated ? "leaf" : "ink-2";
  const parts = [];
  if (lookup && label && !generated) parts.push(`Question interprétée par ${label}`);
  if (fallback) parts.push(label ? `Réponse de secours (${label})` : "Réponse de secours");
  else if (generated) parts.push(label);
  else if (source === "template") parts.push("Réponse locale");
  else parts.push("Source inconnue");
  if (evidence === "stored") parts.push("Données enregistrées");
  if (evidence === "unavailable") parts.push("Données indisponibles");
  return (
    <small className="answer-source" title={fallback ? "Le modèle n’a pas fourni de réponse exploitable." : undefined}>
      <Icon size={14} color={`var(--${color})`} aria-hidden="true" />
      {parts.join(" · ")}
    </small>
  );
}
