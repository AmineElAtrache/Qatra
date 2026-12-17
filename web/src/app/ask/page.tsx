"use client";

import { useEffect, useRef, useState } from "react";
import { BookOpen, CircleAlert, LoaderCircle, MessageCircleQuestion, SendHorizontal } from "lucide-react";
import RequireRole from "@/components/ui/RequireRole";
import { ApiError, askQatra, listPlots } from "@/lib/api";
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
  { value: "", label: "Langue : automatique" },
  { value: "darija", label: "Darija" },
  { value: "fr", label: "Français" },
  { value: "ar", label: "العربية" },
  { value: "en", label: "English" },
];

type Msg = {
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
  const [error, setError] = useState<string | null>(null);
  const end = useRef<HTMLDivElement>(null);
  // State updates are async: a ref blocks a second submit in the same tick (double tap, Enter + click).
  const inFlight = useRef(false);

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
    end.current?.scrollIntoView({ behavior: "smooth", block: "end" });
  }, [msgs]);

  async function send(question: string) {
    const text = question.trim();
    if (!text || !plotId || inFlight.current) return;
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
          sources: out.sources ?? out.answer.sources ?? [],
          mode: out.generation_mode ?? out.answer.generation_mode ?? null,
          recommendationId: out.from_recommendation_id,
        },
      ]);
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
        </p>
        <select
          className="select"
          style={{ width: "auto", minHeight: 36, marginBottom: 10 }}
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

        <div className="chat" aria-live="polite">
          {msgs.length === 0 && (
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
                <Provenance msg={m} />
              </div>
            ),
          )}
          {busy && (
            <div className="bubble bot" role="status">
              <LoaderCircle className="spin" size={16} /> <span className="small muted">Qatra prépare la réponse…</span>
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
          {SUGGESTIONS.map((s) => (
            <button key={s} className="chip" onClick={() => send(s)} disabled={busy || !plotId}>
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
            value={q}
            maxLength={1000}
            disabled={busy}
            onChange={(e) => setQ(e.target.value)}
            aria-label="Votre question"
          />
          <button className="btn btn-primary" type="submit" disabled={busy || !q.trim() || !plotId} aria-label="Envoyer">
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

/** Where the answer comes from: stored result, approved sources, and how the text was produced. */
function Provenance({ msg }: { msg: Msg }) {
  const sources = msg.sources ?? [];
  return (
    <div className="small muted" style={{ marginTop: 8 }}>
      {msg.mode === "template" && <p style={{ margin: "0 0 4px" }}>Réponse type (modèle de langue indisponible ou réponse refusée).</p>}
      {msg.mode === "llm" && <p style={{ margin: "0 0 4px" }}>Réponse rédigée par le modèle de langue, vérifiée avant affichage.</p>}
      {msg.recommendationId == null && <p style={{ margin: "0 0 4px" }}>Aucun calcul enregistré pour cette parcelle.</p>}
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
