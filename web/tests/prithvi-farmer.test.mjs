// Run with node --test tests/prithvi-farmer.test.mjs on Node 22.18+.
import test from "node:test";
import assert from "node:assert/strict";
import { farmerAnalysisSummary } from "../src/lib/prithvi-farmer.ts";

test("farmer summary describes real sensitivity without scores or diagnoses", () => {
  const summary = farmerAnalysisSummary({
    anomaly_detection: { anomalous_patches: 2 },
    spectral_xai: { status: "complete", band_influence: [
      { band: "Blue", mean_signed_influence: 3.25 },
      { band: "SWIR1", mean_signed_influence: -1.5 },
      { band: "Red", mean_signed_influence: 0.2 },
    ] },
    ndvi_ndmi_comparison: { status: "experimental" },
  });
  assert.match(summary, /2 zones de contexte/);
  assert.match(summary, /lumière bleue/);
  assert.match(summary, /renforcé sa réponse/);
  assert.match(summary, /infrarouge liée à la réponse de la surface/);
  assert.match(summary, /atténué sa réponse/);
  assert.match(summary, /n’identifie pas la cause/);
  assert.match(summary, /sans confirmer à eux seuls un stress agricole/);
  assert.doesNotMatch(summary, /3\.25|-1\.5|irrigation nécessaire|maladie/);
});

test("old reports without spectral XAI remain readable", () => {
  const summary = farmerAnalysisSummary({ anomaly_detection: { anomalous_patches: 0 } });
  assert.match(summary, /Aucun signal inhabituel marqué/);
  assert.match(summary, /explication spectrale n’est pas disponible/);
  assert.match(summary, /NDVI\/NDMI est indisponible ou partielle/);
});

test("unavailable report does not invent a result", () => {
  assert.match(farmerAnalysisSummary({ status: "unavailable" }), /ne permettent pas de conclure/);
});

test("missing anomaly counts are not presented as no anomalies", () => {
  assert.match(farmerAnalysisSummary({ anomaly_detection: { status: "unavailable", reason: "insufficient_historical_references" } }), /Pas assez d’observations historiques/);
  assert.match(farmerAnalysisSummary({ anomaly_detection: { status: "unavailable", reason: "no_valid_shared_patches" } }), /ne permettent pas de conclure sur les changements inhabituels/);
});
