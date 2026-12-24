"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { LogOut, MessageCircleQuestion, Map as MapIcon, Users, Satellite } from "lucide-react";
import PublicHeader from "./PublicHeader";
import Logo from "./Logo";
import NotificationBell from "./NotificationBell";
import { useSession } from "@/lib/session";

const LINKS = [
  { href: "/farmer", label: "Mes parcelles", icon: MapIcon, role: "farmer" },
  { href: "/satellite", label: "Satellite", icon: Satellite, role: "both" },
  { href: "/ask", label: "Ask Qatra", icon: MessageCircleQuestion, role: "farmer" },
  { href: "/advisor", label: "Conseiller", icon: Users, role: "advisor" },
] as const;

export default function TopBar() {
  const path = usePathname();
  const router = useRouter();
  const { session, signOut } = useSession();
  if (path === "/" || path === "/login" || path === "/register") return null;

  if (path === "/demo") return <PublicHeader />;
  const links = LINKS.filter((l) => !session || l.role === "both" || l.role === session.role);

  return (
    <header className="rail">
      <div className="topbar-inner">
        <Link href="/" className="logo" aria-label="Qatra, accueil">
          <Logo size={37} />
          Qatra
        </Link>
        <p className="rail-caption">Irrigation des agrumes<br />au Maroc</p>
        <nav className="tabs" aria-label="Navigation principale">
          {links.map(({ href, label, icon: Icon }) => (
            <Link key={href} href={href} className="tab" aria-current={path.startsWith(href) ? "page" : undefined}>
              <Icon size={17} strokeWidth={1.8} />
              {label}
            </Link>
          ))}
        </nav>
        <div className="account">
          {session ? (
            <>
              <NotificationBell />
              <span className="email" title={session.email}>{session.email}</span>
              <button
                className="btn btn-ghost btn-sm"
                aria-label="Se déconnecter"
                onClick={() => {
                  signOut();
                  router.push("/login");
                }}
              >
                <LogOut size={16} strokeWidth={1.8} />
                <span>Se déconnecter</span>
              </button>
            </>
          ) : (
            <Link href="/login" className="btn btn-sm">
              Se connecter
            </Link>
          )}
        </div>
      </div>
    </header>
  );
}
