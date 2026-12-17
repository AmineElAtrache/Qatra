"use client";

import { useEffect, useRef } from "react";

export default function Orchard() {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    let active = true;
    let dispose: (() => void) | undefined;
    import("./orchardScene").then(({ mountOrchard }) => {
      if (active && canvas.current) dispose = mountOrchard(canvas.current);
    }).catch(error => console.warn("Orchard preview unavailable", error));
    return () => { active = false; dispose?.(); };
  }, []);
  return <canvas ref={canvas} role="img" aria-label="Verger d’agrumes irrigué au goutte-à-goutte" />;
}
