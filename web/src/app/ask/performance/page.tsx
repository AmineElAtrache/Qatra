"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { ArrowLeft, RefreshCw, Timer, MessageSquare, ShieldCheck, ThumbsUp } from "lucide-react";
import RequireRole from "@/components/ui/RequireRole";
import { ApiError, askPerformance, listPlots, type AskSample } from "@/lib/api";
import { useSession } from "@/lib/session";
import { withoutDemoPlot } from "@/lib/sample";
import { percent, reasonLabel, summarize } from "./metrics";
import styles from "./performance.module.css";

export default function PerformancePage() {
  return <RequireRole role="farmer">{session => <Dashboard key={session.token} token={session.token} />}</RequireRole>;
}

function Dashboard({ token }: { token: string }) {
  const { signOut } = useSession();
  const [plots, setPlots] = useState<string[]>();
  const [plot, setPlot] = useState("");
  const [days, setDays] = useState(7);
  const [refresh, setRefresh] = useState(0);
  const [data, setData] = useState<Awaited<ReturnType<typeof askPerformance>>>();
  const [error, setError] = useState("");
  const [updated, setUpdated] = useState("");

  useEffect(() => {
    let active = true;
    listPlots(token).then(list => {
      if (!active) return;
      const ids = withoutDemoPlot(list).map(p => p.public_id);
      const query = new URLSearchParams(window.location.search).get("plot");
      setPlots(ids);
      setPlot(query && ids.includes(query) ? query : ids[0] ?? "");
    }).catch(e => {
      if (!active) return;
      if (e instanceof ApiError && e.status === 401) signOut();
      else setError("Impossible de charger vos parcelles.");
    });
    return () => { active = false; };
  }, [token, signOut]);

  useEffect(() => {
    if (!plot) return;
    let active = true;
    let timer: number;
    async function load() {
      try {
        const report = await askPerformance(token, plot, days);
        if (!active) return;
        setData(report);
        setUpdated(new Date().toLocaleTimeString("fr-FR"));
        setError("");
      } catch (e) {
        if (!active) return;
        if (e instanceof ApiError && e.status === 401) signOut();
        else setError("Actualisation impossible. Les données affichées peuvent être anciennes.");
      } finally {
        if (active) timer = window.setTimeout(load, 30000);
      }
    }
    void load();
    return () => { active = false; window.clearTimeout(timer); };
  }, [plot, days, token, refresh, signOut]);

  function resetView() {
    setError("");
    setData(undefined);
    setUpdated("");
  }

  const chat = plot ? `/ask?plot=${encodeURIComponent(plot)}` : "/ask";
  return <main className={`page ${styles.wrap}`}>
    <Link href={chat} className={styles.back}><ArrowLeft size={16}/> Ask Qatra</Link>
    <header className={styles.masthead}>
      <h1>Performances de l’agent</h1>
      <p>Suivez votre utilisation d’Ask Qatra et vos avis par parcelle.</p>
      <div className={styles.tools}>
        <select className="select" aria-label="Parcelle" value={plot} disabled={!plots?.length}
          onChange={e => { resetView(); setPlot(e.target.value); }}>
          {!plots?.length && <option value="">Aucune parcelle</option>}
          {plots?.map(id => <option key={id}>{id}</option>)}
        </select>
        <select className="select" aria-label="Période" value={days}
          onChange={e => { resetView(); setDays(Number(e.target.value)); }}>
          <option value={1}>24 heures</option><option value={7}>7 jours</option><option value={30}>30 jours</option>
        </select>
        <button className="btn" onClick={() => plots ? setRefresh(n => n + 1) : window.location.reload()}
          aria-label="Actualiser"><RefreshCw size={16}/></button>
      </div>
    </header>
    {error && <div className="notice error" role="alert">{error}</div>}
    {updated && <p className="small muted">Mise à jour à {updated} · Toutes les 30 s · {data?.truncated ?
      "500 dernières réponses uniquement" : `${data?.samples.length} réponse(s) mesurée(s)`}</p>}
    {data?.samples.length ? <Report rows={data.samples}/> : !error && <section className="panel">
      {plots?.length === 0 ? <>Ajoutez une parcelle pour suivre vos échanges. <Link className="btn btn-primary" href="/farmer">Mes parcelles</Link></> : data ?
        <>Aucune réponse mesurée sur cette période. <Link href={chat}>Poser une question</Link></> :
        "Chargement des performances…"}
    </section>}
    <p className="small muted">Les mesures commencent à l’activation du suivi. Les statistiques et les avis restent
      disponibles après « Nouvelle discussion », sans le texte des échanges.</p>
  </main>;
}

const ms = (n: number) => n >= 1000 ? (n / 1000).toLocaleString("fr-FR", {maximumFractionDigits: 2}) + " s" :
  n.toLocaleString("fr-FR", {maximumFractionDigits: 1}) + " ms";
const sources: Record<string,string> = { gemini: "Gemini", local: "Ollama", grok: "Grok", template: "Locale", fallback: "Secours" };

function Report({ rows }: { rows: AskSample[] }) {
  const s = summarize(rows);
  const recent = rows.slice(0, 36).reverse();
  const max = Math.max(1, ...recent.map(r => r.latency_ms));
  return <>
    <div className={styles.cards}>
      <article><Timer/><h2>Latence médiane</h2><strong>{ms(s.median)}</strong><small>95ᵉ percentile · {ms(s.p95)}</small></article>
      <article><MessageSquare/><h2>Réponses mesurées</h2><strong>{rows.length}</strong>
        <small>{s.rated} avec un avis</small></article>
      <article><ShieldCheck/><h2>Réponses de secours</h2><strong>{percent(s.fallback, rows.length)}</strong>
        <small>{s.fallback} sur {rows.length} réponses</small></article>
      <article><ThumbsUp/><h2>Avis utiles</h2><strong>{percent(s.positive, s.rated)}</strong>
        <small>{s.positive} avis positifs sur {s.rated} avis</small></article>
    </div>
    <div className={styles.columns}>
      <section><h2>Temps de traitement</h2>
        <small>{recent.length} dernières réponses · de la plus ancienne à la plus récente</small>
        <div className={styles.bars} role="img" aria-label={`Latences récentes, maximum ${ms(max)}`}>
          {recent.map((r, i) => <div key={i} title={`${sources[r.source]} · ${ms(r.latency_ms)}`}
            style={{ height: Math.max(2, r.latency_ms / max * 100) + "%",
              background: r.source === "fallback" ? "var(--drop)" : r.source === "template" ? "var(--leaf)" : "var(--water)" }}/>)}
        </div>
        <div className={styles.legend}><span>Modèle</span><span>Locale</span><span>Secours</span></div>
        <small>Du début du traitement API à la réponse validée, hors écriture finale et réseau du navigateur.</small>
      </section>
      <section>
        <h2>Retours sur les réponses</h2>
        <div className={styles.feedback}>
          <div className={styles.ring} aria-hidden="true" style={{
            background: `conic-gradient(var(--leaf) 0 ${100 * s.positive / rows.length}%, var(--drop) 0 ${100 * s.rated / rows.length}%, #e0e5e4 0)`
          }}><strong>{rows.length}</strong></div>
          <div>Utiles · {s.positive}<br/>Pas utiles · {s.rated - s.positive}<br/>Sans avis · {rows.length - s.rated}</div>
        </div>
        <hr/><h2>Causes de secours</h2>
        <small>{s.reported ? s.tokens.toLocaleString("fr-FR") : "—"} tokens déclarés sur {s.reported} tentative(s) avec décompte.<br/>{s.attempts} tentatives auprès du modèle · {s.retries} nouvelles tentatives</small>
        {s.causes.length === 0 && <p>Aucun recours à une réponse de secours.</p>}
        {s.causes.map(([label,count]) => <div key={label} className={styles.cause}>
          <div>{label}<b>{count}</b></div><meter min={0} max={s.fallback} value={count} aria-label={label}/>
        </div>)}
        <hr/><h2>Contrôle des réponses</h2>
        <p>{s.blocked} brouillon(s) refusé(s) par les contrôles automatiques.</p>
        <small>Les avis mesurent l’utilité perçue. L’exactitude agronomique nécessite une vérification indépendante.</small>
      </section>
    </div>
    <section><h2>Dernières réponses</h2>
      <div className={styles.scroll}><table><thead><tr>
        {["Date et heure", "Source", "Durée", "Tokens", "Cause de secours", "Avis"].map(h => <th key={h}>{h}</th>)}
      </tr></thead><tbody>{rows.slice(0, 15).map((r,i) => <tr key={i}>
        <td>{new Date(r.time).toLocaleString("fr-FR")}</td>
        <td>{sources[r.source]}{r.provider && r.provider !== r.source ? " · " + sources[r.provider] : ""}</td>
        <td>{ms(r.latency_ms)}</td><td>{r.reported ? r.total_tokens + (r.reported < r.attempts ? " (partiel)" : "") : "—"}</td>
        <td>{r.reason ? reasonLabel(r.reason) : "—"}</td><td>{r.helpful === null ? "—" : r.helpful ? "Utile" : "Pas utile"}</td>
      </tr>)}</tbody></table></div>
    </section>
  </>;
}
