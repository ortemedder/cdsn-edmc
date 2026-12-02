// Worker «cdsn» (Cloudflare) · recibe las acciones que comparten los CMDR desde el plugin de EDMC
// y publica un resumen para la web. Necesita: enlace D1 llamado DB (base «cdsn») y el secreto CLAVE.
const WEB = "https://ortemedder.github.io";
const TIPOS = new Set(["mision", "comercio", "mineria", "recompensa", "bonos", "exploracion", "zc"]);
const MAX = 200;   // acciones por envío

// La tabla se crea sola la primera vez (así no hace falta pegar schema.sql en la consola de D1)
let LISTA = false;
async function prepara(env) {
  if (LISTA) return;
  await env.DB.batch([
    env.DB.prepare("CREATE TABLE IF NOT EXISTS acciones (id INTEGER PRIMARY KEY AUTOINCREMENT, t INTEGER NOT NULL, recibido INTEGER NOT NULL, cmdr TEXT NOT NULL, tipo TEXT NOT NULL, sistema TEXT, estacion TEXT, valor INTEGER DEFAULT 0, inf INTEGER DEFAULT 0, detalle TEXT, huella TEXT UNIQUE)"),
    env.DB.prepare("CREATE INDEX IF NOT EXISTS i_t ON acciones(t)"),
    env.DB.prepare("CREATE INDEX IF NOT EXISTS i_cmdr ON acciones(cmdr)"),
  ]);
  try { await env.DB.prepare("ALTER TABLE acciones ADD COLUMN grupo TEXT").run(); } catch (e) { /* ya existe */ }
  LISTA = true;
}

// Una clave por grupo (secretos de Cloudflare). CLAVE sigue valiendo y es la del almirante.
const GRUPOS = [["CLAVE", "almirante"], ["CLAVE_ALMIRANTE", "almirante"], ["CLAVE_EM", "estado mayor"],
                ["CLAVE_PILOTOS", "pilotos"], ["CLAVE_NOVATOS", "novatos"]];
function grupoDe(env, d) {
  if (!d) return null;
  for (const [n, g] of GRUPOS) { const k = String(env[n] || "").trim(); if (k && k === d) return g; }
  return null;
}

const cors = (o) => ({
  "Access-Control-Allow-Origin": o && o.startsWith(WEB) ? o : WEB,
  "Access-Control-Allow-Methods": "GET, POST, OPTIONS",
  "Access-Control-Allow-Headers": "Content-Type, X-CDSN-Clave",
  "Vary": "Origin",
});
const json = (d, st, o, extra) => new Response(JSON.stringify(d), {status: st || 200,
  headers: {"Content-Type": "application/json; charset=utf-8", ...cors(o), ...(extra || {})}});
const txt = (s, n) => (typeof s === "string" ? s.slice(0, n).trim() : "");
const ent = (v, max) => { v = Math.round(Number(v) || 0); return Math.max(0, Math.min(v, max)); };

async function recibir(req, env, o) {
  const d = String(req.headers.get("X-CDSN-Clave") || "").trim();
  if (!GRUPOS.some(([n]) => String(env[n] || "").trim())) return json({error: "falta CLAVE en el servidor"}, 401, o);
  const grupo = grupoDe(env, d);
  if (!grupo) return json({error: "clave incorrecta"}, 401, o);
  let L;
  try { L = await req.json(); } catch { return json({error: "json"}, 400, o); }
  if (!Array.isArray(L)) L = [L];
  if (L.length > MAX) return json({error: "demasiadas"}, 413, o);
  const ahora = Math.floor(Date.now() / 1000), st = [];
  for (const a of L) {
    const cmdr = txt(a.cmdr, 40), tipo = txt(a.tipo, 20), t = ent(a.t, ahora + 3600);
    if (!cmdr || !TIPOS.has(tipo) || t < ahora - 30 * 86400) continue;   // nada de más de 30 días
    const huella = txt(a.huella, 80) || `${cmdr}|${tipo}|${t}|${a.valor}`;
    st.push(env.DB.prepare("INSERT OR IGNORE INTO acciones (t, recibido, cmdr, tipo, sistema, estacion, valor, inf, detalle, huella, grupo) VALUES (?,?,?,?,?,?,?,?,?,?,?)")
      .bind(t, ahora, cmdr, tipo, txt(a.sistema, 80), txt(a.estacion, 80), ent(a.valor, 2e9), ent(a.inf, 5), txt(a.detalle, 120), huella, grupo));
  }
  if (st.length) await env.DB.batch(st);
  return json({ok: true, guardadas: st.length, grupo}, 200, o);
}

async function resumen(env, o, ctx, req) {
  const cache = caches.default, clave = new Request(new URL("/resumen", req.url).toString());
  const c = await cache.match(clave);
  if (c) { const r = new Response(c.body, c); for (const [k, v] of Object.entries(cors(o))) r.headers.set(k, v); return r; }
  const ahora = Math.floor(Date.now() / 1000), d7 = ahora - 7 * 86400, d14 = ahora - 14 * 86400, d30 = ahora - 30 * 86400;
  const q = (sql, ...b) => env.DB.prepare(sql).bind(...b).all().then(r => r.results);
  const [cm7, cm30, sis7, ult, dias] = await Promise.all([
    q("SELECT cmdr, tipo, COUNT(*) n, SUM(valor) v, SUM(inf) inf FROM acciones WHERE t>=? GROUP BY cmdr, tipo", d7),
    q("SELECT cmdr, COUNT(*) n, SUM(valor) v, SUM(inf) inf FROM acciones WHERE t>=? GROUP BY cmdr", d30),
    q("SELECT sistema, COUNT(*) n, SUM(inf) inf, SUM(valor) v, COUNT(DISTINCT cmdr) c FROM acciones WHERE t>=? AND sistema<>'' GROUP BY sistema ORDER BY n DESC LIMIT 30", d7),
    q("SELECT t, cmdr, tipo, sistema, valor, inf FROM acciones ORDER BY t DESC LIMIT 20"),
    // por sistema y día (UTC), 14 días: para comparar lo que hacemos con lo que se mueve la influencia
    q("SELECT sistema, date(t, 'unixepoch') dia, COUNT(*) n, SUM(inf) inf, COUNT(DISTINCT cmdr) c FROM acciones WHERE t>=? AND sistema<>'' GROUP BY sistema, dia ORDER BY dia", d14),
  ]);
  const d = {t: ahora, semana: cm7, mes: cm30, sistemas: sis7, ultimas: ult, dias};
  const r = json(d, 200, o, {"Cache-Control": "public, max-age=300"});
  ctx.waitUntil(cache.put(clave, r.clone()));
  return r;
}

// Visitas de la web (GoatCounter): el navegador no puede leerlas directamente (CORS), así que las pide el servidor.
const GC = "https://cdsngoatcountercom.goatcounter.com/counter/TOTAL.json";
async function visitas(o, ctx, req) {
  const cache = caches.default, clave = new Request(new URL("/visitas", req.url).toString());
  const c = await cache.match(clave);
  if (c) { const r = new Response(c.body, c); for (const [k, v] of Object.entries(cors(o))) r.headers.set(k, v); return r; }
  const hoy = new Date().toISOString().slice(0, 10);
  const pide = async p => {
    try {
      const r = await fetch(GC + p, {headers: {"User-Agent": "cdsn-worker"}});
      if (!r.ok) return null;
      const n = parseInt(String((await r.json()).count || "").replace(/\D/g, ""), 10);
      return Number.isFinite(n) ? n : null;
    } catch (e) { return null; }
  };
  const [d, s, m, t] = await Promise.all([pide(`?start=${hoy}`), pide("?start=week"), pide("?start=month"), pide("")]);
  const r = json({t: Math.floor(Date.now() / 1000), d, s, m, total: t}, 200, o, {"Cache-Control": "public, max-age=1800"});
  ctx.waitUntil(cache.put(clave, r.clone()));
  return r;
}

export default {
  async fetch(req, env, ctx) {
    const u = new URL(req.url), o = req.headers.get("Origin") || "";
    if (req.method === "OPTIONS") return new Response(null, {headers: cors(o)});
    try {
      if (u.pathname === "/accion" || u.pathname === "/resumen") await prepara(env);
      if (u.pathname === "/accion" && req.method === "POST") return await recibir(req, env, o);
      if (u.pathname === "/resumen" && req.method === "GET") return await resumen(env, o, ctx, req);
      if (u.pathname === "/visitas" && req.method === "GET") return await visitas(o, ctx, req);
      return new Response("CDSN · Caballeros de Sion · servidor de contribuciones", {headers: {"Content-Type": "text/plain; charset=utf-8"}});
    } catch (e) {
      return json({error: String(e && e.message || e)}, 500, o);
    }
  },
};
