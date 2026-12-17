"use client";

import { useEffect, useRef, useState } from "react";
import { CircleAlert, LoaderCircle, MessageCircleQuestion, SendHorizontal } from "lucide-react";
import RequireRole from "@/components/ui/RequireRole";
import { ApiError, askHistory, askQatra, clearAskContext, listPlots } from "@/lib/api";
import { withoutDemoPlot } from "@/lib/sample";
import { useSession } from "@/lib/session";
import type { AskAnswer, Plot, Session } from "@/lib/types";

const SUGGESTIONS = [
  "Pourquoi cette dose aujourd'hui ?",
  "Est-ce que je peux traiter ?",
  "Quelles données manquent ?",
  "Comment le NDVI et le NDMI ont-ils évolué ?",
];

type Msg = { id: number; from: "me" | "bot"; text?: string; answer?: AskAnswer["answer"] };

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
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);

  useEffect(() => {
    listPlots(session.token)
      .then((list) => {
        const live = withoutDemoPlot(list);
        setPlots(live);
        setPlotId((cur) => (live.some((plot) => plot.public_id === cur) ? cur : live[0]?.public_id ?? ""));
      })
      .catch((e) => (e instanceof ApiError && e.status === 401 ? signOut() : setError(e.message)));
  }, [session.token, signOut]);

  useEffect(() => {
    if (!plotId) return;
    let active = true;
    setLoading(true);
    setMsgs([]);
    askHistory(session.token, plotId)
      .then((turns) => {
        if (!active) return;
        setMsgs(turns.flatMap<Msg>(({ question, answer }, i) => [
          { id: i * 2, from: "me", text: question },
          { id: i * 2 + 1, from: "bot", answer },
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
    end.current?.scrollIntoView({ behavior: "smooth", block: "end" });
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
    if (!text || !plotId || busy || loading) return;
    setQ("");
    setError(null);
    setMsgs((m) => [...m, { id: Date.now(), from: "me", text }]);
    setBusy(true);
    try {
      const out = await askQatra(session.token, plotId, text);
      if (out.answer.source === "fallback") {
        console.warn("[Ask Qatra] The configured LLM did not return a usable response; using the local grounded fallback.");
      }
      setMsgs((m) => [...m, { id: Date.now() + 1, from: "bot", answer: out.answer }]);
    } catch (e) {
      if (e instanceof ApiError && e.status === 400) setError("Lancez d'abord le calcul du jour pour cette parcelle.");
      else if (e instanceof ApiError && e.status === 401) signOut();
      else setError(e instanceof Error ? e.message : "Erreur inattendue.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="page" style={{ maxWidth: 760 }}>
      <section className="panel">
        <div className="today-head">
          <h2 style={{ display: "flex", alignItems: "center", gap: 8 }}>
            <MessageCircleQuestion size={20} color="var(--drop)" /> Ask Qatra
          </h2>
          <select
            className="select"
            style={{ width: "auto", minHeight: 36 }}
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
        </div>
        <p className="small muted" style={{ marginTop: -6 }}>
          Les réponses utilisent les derniers résultats enregistrés pour cette parcelle.
          {" "}Votre nom et vos échanges sont conservés par parcelle jusqu’à « Nouvelle discussion ».
          {" "}Les 12 derniers échanges peuvent être transmis au modèle IA, avec les réponses agricoles résumées par sujet.
        </p>

        <div className="chat" aria-live="polite">
          {!loading && msgs.length === 0 && (
            <div className="empty">
              <MessageCircleQuestion size={26} />
              <span className="small">Posez une question sur la recommandation du jour.</span>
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
              </div>
            ),
          )}
          {(busy || loading) && (
            <div className="bubble bot">
              <LoaderCircle className="spin" size={16} />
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
          <button type="button" className="chip" onClick={clearChat} disabled={busy || loading || !plotId}>
            Nouvelle discussion
          </button>
          {SUGGESTIONS.map((s) => (
            <button key={s} className="chip" onClick={() => send(s)} disabled={busy || loading || !plotId}>
              {s}
            </button>
          ))}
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
            placeholder="Votre question en darija, français, arabe ou anglais"
            maxLength={2000}
            value={q}
            onChange={(e) => setQ(e.target.value)}
            aria-label="Votre question"
          />
          <button className="btn btn-primary" type="submit" disabled={busy || loading || !q.trim() || !plotId} aria-label="Envoyer">
            <SendHorizontal size={17} />
          </button>
        </form>
      </section>
    </main>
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
    </>
  );
}
