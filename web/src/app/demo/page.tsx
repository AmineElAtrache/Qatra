"use client";

import dynamic from "next/dynamic";
import Link from "next/link";
import { Info, LoaderCircle } from "lucide-react";
import TodayCard from "@/components/farmer/TodayCard";
import { CONTRACT_SAMPLE, MA001_RING } from "@/lib/sample";

const PlotMap = dynamic(() => import("@/components/map/PlotMap"), {
  ssr: false,
  loading: () => (
    <div className="empty" style={{ height: "100%" }}>
      <LoaderCircle className="spin" size={22} />
    </div>
  ),
});

/** Public preview of the result card, fed by docs/contract.json. Clearly labelled as an example. */
export default function DemoPage() {
  return (
    <main className="demo-page">
      <div className="demo-banner">
        <h1>Démonstration MA-001</h1>
        <p><Info size={18} /> Ces données sont un exemple, pas une mesure du jour.</p>
        <Link className="btn btn-drop" href="/register">Créer mon compte →</Link>
      </div>
      <div className="workspace page">
        <div className="workspace-map">
          <div className="mapbox">
            <PlotMap plots={[{ id: "MA-001", ring: MA001_RING, status: "show_dose" }]} selected="MA-001" />
          </div>
          <section className="panel demo-guide">
            <h2 className="panel-title">Comment lire le résultat ?</h2>
            Le besoin de la culture est estimé à 3,15 mm. Après 1,5 mm de pluie utile, il reste 1,65 mm.
            Avec une efficience de 90 % en goutte-à-goutte, la dose brute est de 1,83 mm.
          </section>
        </div>
        <TodayCard rec={CONTRACT_SAMPLE} sample />
      </div>
      <footer className="demo-footer">Estimez le besoin en eau de votre verger.
        <Link href="/login" className="btn btn-drop">Suivre ma parcelle →</Link>
      </footer>
    </main>
  );
}
