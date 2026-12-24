"use client";

import { useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowRight, CircleAlert, Eye, EyeOff, LoaderCircle, Sprout, Users } from "lucide-react";
import Logo from "./Logo";
import { login, register } from "@/lib/api";
import { useSession } from "@/lib/session";
import type { Session } from "@/lib/types";

export default function AuthScreen({ initialMode = "login" }: { initialMode?: "login" | "register" }) {
  const { session, ready, signIn } = useSession();
  const router = useRouter();
  const mode = initialMode;
  const [visible, setVisible] = useState(false);
  const [role, setRole] = useState<Session["role"]>("farmer");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [name, setName] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (ready && session) router.replace(session.role === "advisor" ? "/advisor" : "/farmer");
  }, [ready, session, router]);

  async function submit(e: React.FormEvent) {
    e.preventDefault();
    setBusy(true);
    setError(null);
    try {
      const s = mode === "login" ? await login(email, password) : await register(email, password, name, role);
      signIn(s);
      router.replace(s.role === "advisor" ? "/advisor" : "/farmer");
    } catch (err) {
      setError(err instanceof Error ? err.message : "Connexion impossible.");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="auth">
      <div className="auth-art">
        <Link className="logo" href="/" aria-label="Qatra, accueil"><Logo size={32} />Qatra</Link>
        <div className="auth-landscape">
          <p>L’eau juste,<br /><strong>parcelle par parcelle.</strong></p>
          <span>Estimez les besoins en eau de vos agrumes et suivez vos vergers au fil de la saison.</span>
        </div>
      </div>
      <section className="auth-form">
        <div>
          {mode === "register" ? (
            <ol className="join-steps" aria-label="Premiers pas">
              <li aria-current="step">Compte</li>
              <li>{role === "farmer" ? "Parcelle" : "Attribution"}</li>
              <li>{role === "farmer" ? "Résultats" : "Suivi"}</li>
            </ol>
          ) : <span className="overline"><Sprout size={16} /> Agriculteur ou conseiller</span>}
          <h1>{mode === "login" ? "Se connecter" : "Créer un compte"}</h1>
          <p className="muted small" style={{ margin: "0 0 20px" }}>
            {mode === "login" ? "Pas encore de compte ? " : "Déjà inscrit ? "}
            <Link href={mode === "login" ? "/register" : "/login"}>
              {mode === "login" ? "Créer un compte" : "Se connecter"}
            </Link>
          </p>

          <form onSubmit={submit}>
            {mode === "register" && (
              <>
                <div className="field">
                  <span className="field-label">Je suis</span>
                  <div className="segmented" role="group" aria-label="Rôle">
                    <button type="button" aria-pressed={role === "farmer"} onClick={() => setRole("farmer")}>
                      <Sprout size={22} /><span>Agriculteur<small>Je gère mes parcelles</small></span>
                    </button>
                    <button type="button" aria-pressed={role === "advisor"} onClick={() => setRole("advisor")}>
                      <Users size={22} /><span>Conseiller<small>Je suis les vergers</small></span>
                    </button>
                  </div>
                </div>
                <div className="field">
                  <label htmlFor="name">Nom complet</label>
                  <input placeholder="Votre nom et prénom" id="name" className="input" value={name} onChange={(e) => setName(e.target.value)} autoComplete="name" />
                </div>
              </>
            )}
            <div className="field">
              <label htmlFor="email">E-mail</label>
              <input
                placeholder="Votre adresse e-mail"
                id="email"
                className="input"
                type="email"
                required
                value={email}
                onChange={(e) => setEmail(e.target.value)}
                autoComplete="email"
              />
            </div>
            <div className="field">
              <label htmlFor="password">Mot de passe</label>
              <div className="password-field">
              <input
                placeholder="Votre mot de passe"
                  id="password"
                className="input"
                type={visible ? "text" : "password"}
                required
                minLength={mode === "register" ? 10 : undefined}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                autoComplete={mode === "login" ? "current-password" : "new-password"}
              />
                <button type="button" onClick={() => setVisible(!visible)}
                  aria-label={visible ? "Masquer le mot de passe" : "Afficher le mot de passe"}>
                  {visible ? <EyeOff size={18} /> : <Eye size={18} />}
                </button>
              </div>
              {mode === "register" && <small className="muted">10 caractères minimum, 72 octets maximum</small>}
            </div>

            {error && (
              <div className="notice error" role="alert" style={{ marginBottom: 14 }}>
                <CircleAlert size={18} />
                <span>{error}</span>
              </div>
            )}

            <button className="btn btn-primary" type="submit" disabled={busy} style={{ width: "100%" }}>
              {busy && <LoaderCircle className="spin" size={18} />}
              {mode === "login" ? "Se connecter" : "Créer mon compte"} {!busy && <ArrowRight size={17} />}
            </button>
          </form>

          <div className="auth-demo small">
            <Link href="/demo">Explorer la démo sans compte <ArrowRight size={15} /></Link>
            {process.env.NODE_ENV === "development" && <details>
              <summary>Comptes de démonstration</summary>
              Agriculteur · farmer@example.com<br />
              Conseiller · advisor@example.com<br />
              Mot de passe · demo-demo
            </details>}
          </div>
        </div>
      </section>
    </main>
  );
}
