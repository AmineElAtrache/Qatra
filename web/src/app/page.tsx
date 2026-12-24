import Link from "next/link";
import { ArrowRight, Check, CloudSun, Droplets, Layers3, MapPinned, MessageCircleQuestion, Play, Satellite, ShieldCheck, Sprout } from "lucide-react";
import PublicHeader from "@/components/ui/PublicHeader";
import Logo from "@/components/ui/Logo";
import { CONTRACT_SAMPLE } from "@/lib/sample";
import s from "./home.module.css";

const steps = [
  { icon: MapPinned, title: "Délimitez votre parcelle", text: "Dessinez les contours de votre parcelle sur la carte interactive." },
  { icon: Sprout, title: "Renseignez votre culture", text: "Précisez le stade de vos agrumes et votre méthode d’irrigation." },
  { icon: CloudSun, title: "Croisez les données", text: "Météo et observations satellitaires disponibles éclairent le calcul." },
  { icon: Droplets, title: "Décidez avec clarté", text: "Consultez le besoin estimé, son explication et les points à vérifier." },
];

export default function HomePage() {
  return <div className={s.home}>
    <a className={s.skip} href="#contenu">Aller au contenu</a>
    <PublicHeader />
    <main id="contenu">
      <section id="solution" className={s.hero}><div className={s.heroInner}>
        <div>
          <span className={s.eyebrow}><Sprout size={17} /> Agrumes · Irrigation · Maroc</span>
          <h1>L’eau juste,<br /><em>parcelle par<br className={s.desktopBreak} /> parcelle<span>.</span></em></h1>
          <p className={s.intro}>Estimez les besoins en eau de vos agrumes à partir de la météo locale, du stade de culture et des observations satellite disponibles.</p>
          <div className={s.heroActions}><Link href="/register" className={s.primary}>Créer mon compte <ArrowRight size={18} /></Link><Link href="/demo" className={s.secondary}><Play size={16} /> Voir la démo</Link></div>
          <p className={s.note}><ShieldCheck size={15} /> Calcul selon la méthode FAO-56</p>
        </div>
        <div className={s.visual}>
          <svg className={s.boundary} viewBox="0 0 600 360" aria-hidden="true">
            <path d="M25 199 264 123 566 148 357 298Z" stroke="#dafff1" strokeWidth="3" fill="#00c38142" strokeLinejoin="round" />
            <path d="M280 198 353 83H410" stroke="white" strokeWidth="2" fill="none" />
            <circle cx="280" cy="198" r="9" fill="#007354" stroke="white" strokeWidth="4" />
          </svg>
          <div className={s.estimate}><Droplets size={27} /><div><span>Besoin en eau · ETc</span><strong>{CONTRACT_SAMPLE.etc_mm?.toLocaleString("fr-FR") ?? "—"} <small>mm / jour</small></strong><p>Exemple · {CONTRACT_SAMPLE.plot_id}</p></div></div>
        </div>
      </div></section>
      <section className={s.benefits} aria-label="Les atouts de Qatra">{[{ icon: Droplets, title: "Estimation d’irrigation", text: "Les besoins en eau calculés selon FAO-56." }, { icon: Layers3, title: "Observations satellite", text: "Suivez l’évolution de la végétation." }, { icon: ShieldCheck, title: "Explications en trois langues", text: "Français, arabe et darija." }].map(({ icon: Icon, title, text }) => <div key={title}><Icon size={27} strokeWidth={1.6} /><div><h2>{title}</h2><p>{text}</p></div></div>)}</section>
      <section id="comment" className={s.how}><div className={s.heading}><span className={s.kicker}>SIMPLE SUR LE TERRAIN</span><h2>Votre parcelle. Vos données.<br />Une décision plus claire.</h2><p>De la carte au besoin en eau, Qatra vous accompagne à chaque étape.</p></div><div className={s.steps}>{steps.map(({ icon: Icon, title, text }, i) => <article key={title}><div className={s.stepTop}><span className={s.stepIcon}><Icon size={28} strokeWidth={1.5} /></span><span>0{i + 1}</span></div><h3>{title}</h3><p>{text}</p></article>)}</div></section>
      <section id="fonctionnalites" className={s.features}>
        <div className={s.dataVisual}><div className={s.dataHeading}><Logo size={24} /><strong>Les données de votre parcelle</strong><span>FAO-56</span></div>{[{ icon: MapPinned, title: "Parcelle & culture", text: "Contours, surface, stade des agrumes" }, { icon: CloudSun, title: "Météo & pluie", text: "Évapotranspiration et pluie utile" }, { icon: Satellite, title: "Observations satellite", text: "NDVI, NDMI et qualité des images" }].map(({ icon: Icon, title, text }) => <div className={s.dataRow} key={title}><span><Icon size={23} /></span><div><strong>{title}</strong><p>{text}</p></div><Check size={16} /></div>)}<div className={s.dataResult}><Droplets size={24} /><div><strong>Un besoin en eau expliqué</strong><p>Les données manquantes sont signalées.</p></div><ArrowRight size={19} /></div></div>
        <div className={s.featureCopy}><span className={s.kicker}>LA TECHNOLOGIE AU SERVICE DU TERRAIN</span><h2>Une vue d’ensemble.<br /><em>Pour chaque parcelle.</em></h2><p>Retrouvez les informations utiles au même endroit, avec des explications accessibles en français, en arabe et en darija.</p><ul><li><MapPinned size={18} /> Cartographie et suivi de vos parcelles</li><li><Droplets size={18} /> Besoin estimé et bilan d’irrigation</li><li><Satellite size={18} /> Indicateurs satellite, lorsqu’ils sont disponibles</li><li><MessageCircleQuestion size={18} /> Ask Qatra pour comprendre vos résultats</li></ul><Link href="/demo" className={s.textLink}>Explorer l’exemple MA-001 <ArrowRight size={17} /></Link></div>
      </section>
      <section className={s.cta}><div><span className={s.eyebrow}>CHAQUE GOUTTE COMPTE</span><h2>Mieux comprendre aujourd’hui.<br /><em>Mieux irriguer demain.</em></h2><p>Commencez par votre première parcelle.</p></div><Link href="/register" className={s.primary}>Créer mon compte <ArrowRight size={18} /></Link></section>
    </main>
    <footer className={s.footer}><Link href="/" className={s.brand}><Logo size={25} />Qatra.</Link><p>L’intelligence des données. Le bon sens du terrain.</p><div><Link href="/demo">Démonstration</Link><Link href="/login">Se connecter</Link></div><small>Qatra · Aide à la décision agricole</small></footer>
  </div>;
}
