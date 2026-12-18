"use client";

import { useEffect, useRef } from "react";

export default function WaterBackdrop() {
  const ref = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const canvas = ref.current;
    if (!canvas) return;
    let active = true;
    let dispose: (() => void) | undefined;
    import("./waterScene").then(({ mountWater }) => {
      if (active) dispose = mountWater(canvas);
    }).catch(error => console.warn("Qatra water scene could not start", error));
    return () => { active = false; dispose?.(); };
  }, []);
  return <canvas className="water-backdrop" ref={ref} aria-hidden="true" />;
}
