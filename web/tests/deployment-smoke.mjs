// Node 22+, no user credentials, no writes.
import assert from "node:assert/strict";

const origin = new URL(process.argv[2] || "http://127.0.0.1:3000");
const routes = ["/", "/demo", "/register", "/login", "/farmer", "/advisor",
  "/satellite", "/ask", "/ask/performance", "/api/v1/health", "/api/v1/plots"];
for (const route of routes) {
  const r = await fetch(new URL(route, origin), {
    redirect: "error",
    signal: AbortSignal.timeout(15000),
  });
  console.log(route, r.status);
  assert.equal(r.status, route === "/api/v1/plots" ? 401 : 200, route);
  assert.equal(r.headers.get("x-content-type-options"), "nosniff", route);
  if (route === "/api/v1/health") {
    assert.equal((await r.json()).status, "ok");
  } else if (!route.startsWith("/api/")) {
    assert.match(await r.text(), /Qatra/i, route);
  } else {
    await r.body?.cancel();
  }
}
