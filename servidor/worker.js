// Worker «cdsn» (Cloudflare) · recibe las acciones que comparten los CMDR desde el plugin de EDMC
// y publica un resumen para la web. Necesita: enlace D1 llamado DB (base «cdsn») y el secreto CLAVE.
const WEB = "https://ortemedder.github.io";
const TIPOS = new Set(["mision", "comercio", "mineria", "recompensa", "bonos", "exploracion", "zc"]);
const MAX = 200;   // acciones por envío
// Plazo de conservación: las acciones con más días que estos se borran solas cada madrugada (cron de wrangler.toml).
// Para cambiarlo, basta con este número. Nunca menos de 30: es lo que usa /resumen y lo que admite /accion.
const DIAS_GUARDAR = 90;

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
  await env.DB.prepare("CREATE TABLE IF NOT EXISTS instalados (cmdr TEXT PRIMARY KEY, version TEXT, grupo TEXT, compartir INTEGER DEFAULT 0, flota INTEGER DEFAULT 0, t INTEGER NOT NULL, primero INTEGER)").run();
  // flota de cada CMDR (opcional en el plugin; solo la leen almirante y estado mayor)
  await env.DB.prepare("CREATE TABLE IF NOT EXISTS flota (cmdr TEXT NOT NULL, id TEXT NOT NULL, tipo TEXT, nombre TEXT, sistema TEXT, estacion TEXT, valor INTEGER DEFAULT 0, actual INTEGER DEFAULT 0, rol TEXT, carga INTEGER DEFAULT 0, salto REAL DEFAULT 0, t INTEGER NOT NULL, grupo TEXT, PRIMARY KEY (cmdr, id))").run();
  LISTA = true;
}

// Una clave por grupo (secretos de Cloudflare). CLAVE sigue valiendo y es la del almirante.
const GRUPOS = [["CLAVE", "almirante"], ["CLAVE_ALMIRANTE", "almirante"], ["CLAVE_EM", "estado mayor"],
                ["CLAVE_PILOTOS", "pilotos"], ["CLAVE_NOVATOS", "novatos"], ["CLAVE_JUGADORES", "jugadores"]];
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
    // las bajas en zona de conflicto (zc) van aparte: cada baja no es una acción y sus créditos ya cuentan al cobrar los bonos
    q("SELECT cmdr, SUM(tipo<>'zc') n, SUM(CASE WHEN tipo<>'zc' THEN valor ELSE 0 END) v, SUM(inf) inf, SUM(tipo='zc') bajas FROM acciones WHERE t>=? GROUP BY cmdr", d30),
    q("SELECT sistema, SUM(tipo<>'zc') n, SUM(inf) inf, SUM(CASE WHEN tipo<>'zc' THEN valor ELSE 0 END) v, COUNT(DISTINCT cmdr) c, SUM(tipo='zc') bajas FROM acciones WHERE t>=? AND sistema<>'' GROUP BY sistema ORDER BY n DESC, bajas DESC LIMIT 30", d7),
    q("SELECT t, cmdr, tipo, sistema, valor, inf FROM acciones WHERE tipo<>'zc' ORDER BY t DESC LIMIT 20"),
    // por sistema y día (UTC), 14 días: para comparar lo que hacemos con lo que se mueve la influencia
    q("SELECT sistema, date(t, 'unixepoch') dia, SUM(tipo<>'zc') n, SUM(inf) inf, COUNT(DISTINCT cmdr) c, SUM(tipo='zc') bajas FROM acciones WHERE t>=? AND sistema<>'' GROUP BY sistema, dia ORDER BY dia", d14),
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

// ---------- flota ----------
async function flotaRecibe(req, env, o) {
  const d = String(req.headers.get("X-CDSN-Clave") || "").trim(), grupo = grupoDe(env, d);
  if (!grupo) return json({error: "clave incorrecta"}, 401, o);
  let b;
  try { b = await req.json(); } catch (e) { return json({error: "json inválido"}, 400, o); }
  const txt = (x, n) => String(x == null ? "" : x).slice(0, n), cmdr = txt(b && b.cmdr, 40).trim();
  const N = Array.isArray(b && b.naves) ? b.naves.slice(0, 80) : null;
  if (!cmdr || !N) return json({error: "faltan datos"}, 400, o);
  const t = Math.floor(Date.now() / 1000);
  const st = [env.DB.prepare("DELETE FROM flota WHERE cmdr=?").bind(cmdr)];
  for (const n of N) {
    st.push(env.DB.prepare("INSERT OR REPLACE INTO flota (cmdr, id, tipo, nombre, sistema, estacion, valor, actual, rol, carga, salto, t, grupo) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)")
      .bind(cmdr, txt(n.id, 20), txt(n.tipo, 40), txt(n.nombre, 40), txt(n.sistema, 80), txt(n.estacion, 80),
            Math.max(0, Math.min(2e10, parseInt(n.valor) || 0)), n.actual ? 1 : 0, txt(n.rol, 20),
            Math.max(0, Math.min(2000, parseInt(n.carga) || 0)), Math.max(0, Math.min(500, parseFloat(n.salto) || 0)), t, grupo));
  }
  await env.DB.batch(st);
  return json({ok: true, naves: N.length}, 200, o);
}
// ---------- quién tiene el plugin instalado (con clave) ----------
async function holaRecibe(req, env, o) {
  const grupo = grupoDe(env, String(req.headers.get("X-CDSN-Clave") || "").trim());
  if (!grupo) return json({error: "clave incorrecta"}, 401, o);
  let b; try { b = await req.json(); } catch (e) { return json({error: "json inválido"}, 400, o); }
  const cmdr = String((b && b.cmdr) || "").slice(0, 40).trim(), t = Math.floor(Date.now() / 1000);
  if (!cmdr) return json({error: "falta cmdr"}, 400, o);
  await env.DB.prepare("INSERT INTO instalados (cmdr, version, grupo, compartir, flota, t, primero) VALUES (?,?,?,?,?,?,?) ON CONFLICT(cmdr) DO UPDATE SET version=excluded.version, grupo=excluded.grupo, compartir=excluded.compartir, flota=excluded.flota, t=excluded.t")
    .bind(cmdr, String(b.version || "").slice(0, 12), grupo, b.compartir ? 1 : 0, b.flota ? 1 : 0, t, t).run();
  return json({ok: true}, 200, o);
}
async function holaLee(req, env, o) {
  const g = grupoDe(env, String(req.headers.get("X-CDSN-Clave") || "").trim());
  if (g !== "almirante" && g !== "estado mayor") return json({error: "solo almirante y estado mayor"}, 401, o);
  const r = await env.DB.prepare("SELECT cmdr, version, grupo, compartir, flota, t, primero FROM instalados ORDER BY t DESC").all();
  return json({t: Math.floor(Date.now() / 1000), instalados: r.results || []}, 200, o, {"Cache-Control": "no-store"});
}
async function flotaLee(req, env, o) {
  const g = grupoDe(env, String(req.headers.get("X-CDSN-Clave") || "").trim());
  if (g !== "almirante" && g !== "estado mayor") return json({error: "solo almirante y estado mayor"}, 401, o);
  const r = await env.DB.prepare("SELECT cmdr, id, tipo, nombre, sistema, estacion, valor, actual, rol, carga, salto, t FROM flota ORDER BY cmdr, carga DESC").all();
  return json({t: Math.floor(Date.now() / 1000), naves: r.results || []}, 200, o, {"Cache-Control": "no-store"});
}

// ---------- borrado de lo antiguo (solo la tabla «acciones»; flota e instalados no se tocan) ----------
async function borraAntiguas(env, ahora) {
  if (!(DIAS_GUARDAR >= 30)) throw new Error("DIAS_GUARDAR no puede ser menor de 30");
  const r = await env.DB.prepare("DELETE FROM acciones WHERE t<?").bind(ahora - DIAS_GUARDAR * 86400).run();
  console.log(`borradas ${r.meta.changes} acciones de más de ${DIAS_GUARDAR} días`);
}

export default {
  async scheduled(ev, env) {
    await prepara(env);
    await borraAntiguas(env, Math.floor(ev.scheduledTime / 1000));
  },
  async fetch(req, env, ctx) {
    const u = new URL(req.url), o = req.headers.get("Origin") || "";
    if (req.method === "OPTIONS") return new Response(null, {headers: cors(o)});
    try {
      if (u.pathname === "/accion" || u.pathname === "/resumen" || u.pathname === "/flota" || u.pathname === "/hola") await prepara(env);
      if (u.pathname === "/accion" && req.method === "POST") return await recibir(req, env, o);
      if (u.pathname === "/resumen" && req.method === "GET") return await resumen(env, o, ctx, req);
      if (u.pathname === "/hola" && req.method === "POST") return await holaRecibe(req, env, o);
      if (u.pathname === "/hola" && req.method === "GET") return await holaLee(req, env, o);
      if (u.pathname === "/flota" && req.method === "POST") return await flotaRecibe(req, env, o);
      if (u.pathname === "/flota" && req.method === "GET") return await flotaLee(req, env, o);
      if (u.pathname === "/visitas" && req.method === "GET") return await visitas(o, ctx, req);
      return new Response("CDSN · Caballeros de Sion · servidor de contribuciones", {headers: {"Content-Type": "text/plain; charset=utf-8"}});
    } catch (e) {
      return json({error: String(e && e.message || e)}, 500, o);
    }
  },
};
