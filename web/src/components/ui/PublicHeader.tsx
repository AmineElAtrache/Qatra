import Link from "next/link";
import { ArrowRight, UserRound } from "lucide-react";
import Logo from "./Logo";
import s from "@/app/home.module.css";

export default function PublicHeader() {
  return (
    <header className={s.header}>
      <div className={s.navbar}>
        <Link href="/" className={s.brand} aria-label="Qatra, accueil"><Logo size={39} />Qatra</Link>
        <nav className={s.nav} aria-label="Navigation principale">
          <Link href="/#solution">Solution</Link>
          <Link href="/#fonctionnalites">Fonctionnalités</Link>
          <Link href="/#comment">Comment ça marche</Link>
        </nav>
        <div className={s.actions}>
          <Link href="/login" className={s.login}><UserRound size={17} />Se connecter</Link>
          <Link href="/register" className={s.primary}>Commencer <ArrowRight size={16} /></Link>
        </div>
      </div>
    </header>
  );
}
