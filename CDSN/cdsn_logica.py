"""
Lógica del plugin CDSN para EDMC (sin Tkinter, para poder probarla aparte).
Lee los datos públicos de Caballeros de Sion en GitHub (repo ortemedder/cdsn-datos) y decide qué enseñar
según dónde está el CMDR. Este fichero no envía nada a ningún sitio.
"""
import math
import re
import time
import unicodedata

FAC = "Caballeros de Sion"
BASE = "https://raw.githubusercontent.com/ortemedder/cdsn-datos/main/"
WEB = "https://ortemedder.github.io/cdsn-web/"
FICHEROS = {"F": "faccion.json", "A": "alertas.json", "C": "cronica_ia.json", "I": "imprescindibles.txt", "H": "hotspots_cerca.json"}

MINER = {"platinum": "platino", "painite": "painita", "osmium": "osmio", "lowtemperaturediamond": "diamantes de baja temperatura",
         "rhodplumsite": "rodplumsita", "serendibite": "serendibita", "monazite": "monacita", "musgravite": "musgravita",
         "grandidierite": "grandidierita", "benitoite": "benitoíta", "alexandrite": "alejandrita", "opal": "ópalos del vacío",
         "tritium": "tritio", "bromellite": "bromelita", "palladium": "paladio", "gold": "oro", "silver": "plata"}


def mil(v):
    return f"{int(round(v)):,}".replace(",", ".")


def c1(v):
    return f"{v:.1f}".replace(".", ",")


def niveles(txt):
    """imprescindibles.txt -> {sistema_minúsculas: nivel}"""
    out, nv = {}, 1
    for l in (txt or "").splitlines():
        l = l.strip()
        if not l or l.startswith("#"):
            m = re.search(r"nivel\s*(\d)", l, re.I)
            if m:
                nv = int(m.group(1))
            continue
        if l.lower().startswith("[nivel"):
            nv = int(re.sub(r"\D", "", l) or 1)
            continue
        if l.lower().startswith("[off]"):
            continue
        out[l.split("=")[0].strip().lower()] = nv
    return out


def inf_en(s, t):
    v = None
    for x, i in s.get("hinf") or []:
        if x <= t:
            v = i
        else:
            break
    return v


def ultimo_parte(C):
    P = [p for p in (C or {}).get("partes") or [] if not p.get("roto") and not p.get("perdido") and p.get("titular")]
    return max(P, key=lambda p: p.get("t") or 0) if P else None


def tarea_parte(C, sys):
    p = ultimo_parte(C)
    if not p:
        return None
    for h in p.get("hacer") or []:
        if f"[[{sys}]]" in str(h):
            t = re.sub(r"\[\[(.+?)\]\]", r"\1", str(h))
            return t.split(" · ", 1)[1] if " · " in t else t
    return None


def mercado_cdsn(F):
    """Estaciones de CDSN con lo que compran: [(sistema, estación, pos, {producto: (precio, demanda)}, t, sin_pad_L)]"""
    out = []
    for n, s in ((F or {}).get("sistemas") or {}).items():
        if s.get("fuera") or not s.get("pos"):
            continue
        for en, e in (s.get("estaciones") or {}).items():
            m = e.get("mer") or {}
            if e.get("f") != FAC or not m:
                continue
            comp = {}
            for c in (m.get("vende") or []) + (m.get("alta") or []):
                k = c["n"].lower()
                if k not in comp or c["p"] > comp[k][0]:
                    comp[k] = (c["p"], c.get("d"))
            for c in m.get("min") or []:
                k = (c.get("n") or "").lower().replace(" ", "").replace("voidopals", "opal").replace("ltd", "lowtemperaturediamond")
                if k and (k not in comp or c["p"] > comp[k][0]):
                    comp[k] = (c["p"], c.get("d"))
            sinL = "Outpost" in (e.get("tipo") or "") or not ((e.get("pads") or {}).get("Large", 1))
            out.append((n, en, s["pos"], comp, m.get("t") or 0, sinL))
    return out


def mejor_venta(F, prod, pos, compra=0, max_ly=60, niv=None):
    """Mejor estación de CDSN (<= max_ly) para vender prod. Devuelve dict o None."""
    prod, best = prod.lower(), None
    for n, en, p, comp, t, sinL in mercado_cdsn(F):
        if prod not in comp:
            continue
        d = math.dist(pos, p) if pos else 0
        if d > max_ly:
            continue
        g = comp[prod][0] - (compra or 0)
        if g <= 0:
            continue
        sc = (g, -(niv or {}).get(n.lower(), 9))
        if not best or sc > best["sc"]:
            best = {"sc": sc, "sys": n, "est": en, "precio": comp[prod][0], "dem": comp[prod][1], "gan": g, "ly": d,
                    "dias": int((time.time() - t) / 86400), "sinL": sinL}
    return best


def hotspots_en(H, sys):
    out = []
    for m, L in ((H or {}).get("m") or {}).items():
        for d, s, an, tipo, n, ls, pri, ovr in L:
            if s == sys:
                out.append((ovr, n, MINER.get(m, m), an))
    return [f"{'⭐ ' if o else ''}{mn} ×{n} ({an})" for o, n, mn, an in sorted(out, reverse=True)]


def panel(D, E):
    """
    D: datos descargados {"F","A","C","I","H"}; E: estado del CMDR
       {"sys","pos","station","station_fac","station_type","cargo":{prod:t},"compra":(prod,precio,t)}
    Devuelve (titulo, [(texto, color)]) con color en: "ok", "bad", "am", "mu", "" (normal)
    """
    F, A, C = D.get("F") or {}, D.get("A") or {}, D.get("C") or {}
    niv = niveles(D.get("I"))
    S = F.get("sistemas") or {}
    sys, st = E.get("sys"), E.get("station")
    cargo = {k.lower(): v for k, v in (E.get("cargo") or {}).items() if v}
    L = []

    # 1) Atracado en estación de CDSN
    if st and E.get("station_fac") == FAC:
        L.append(("Vender aquí sube nuestra influencia", "ok"))
        est = ((S.get(sys) or {}).get("estaciones") or {}).get(st) or {}
        m = est.get("mer") or {}
        comp = {}
        for c in (m.get("vende") or []) + (m.get("alta") or []) + (m.get("min") or []):
            k = (c.get("n") or "").lower().replace(" ", "")
            comp.setdefault(k, (c["p"], c.get("d")))
        lleva = [(k, v) for k, v in cargo.items() if k in comp]
        for k, v in lleva[:2]:
            p, d = comp[k]
            L.append((f"{MINER.get(k, k)}: {mil(p)} cr/t" + (f" · demanda {mil(d)} t" if d else ""), "am"))
            if d and v > d * 0.05:
                L.append((f"No vendas más de ~{mil(d * 0.05)} t de golpe", "mu"))
        if not lleva:
            mins = sorted(((p, k, d) for k, (p, d) in comp.items() if k in MINER), reverse=True)[:1]
            for p, k, d in mins:
                L.append((f"Paga bien: {MINER[k]} {mil(p)} cr/t", "am"))
        for h in hotspots_en(D.get("H"), sys)[:1]:
            L.append((f"🔥 En este sistema: {h}", "ok"))
        return "✅ ESTACIÓN DE CDSN", L

    # 2) Atracado en un portanaves con minerales
    if st and E.get("station_type") == "FleetCarrier" and any(k in MINER for k in cargo):
        return "⚠ PORTANAVES", [("Vender aquí no sube a CDSN", "bad"),
                                ("Véndelo en una estación de Caballeros de Sion", "am")]

    # 3) Acaba de comprar algo con ruta a CDSN
    cp = E.get("compra")
    if cp and time.time() - cp[2] < 3 * 3600 and cp[0].lower() in cargo:
        b = mejor_venta(F, cp[0], E.get("pos"), cp[1], niv=niv)
        if b:
            L += [(f"{cp[3] if len(cp) > 3 and cp[3] else cp[0]} · {mil(cargo[cp[0].lower()])} t", ""),
                  (f"➜ {b['est']} ({'◆ ' if niv.get(b['sys'].lower()) else ''}{b['sys']})", "am"),
                  (f"+{mil(b['gan'])} cr/t · {c1(b['ly'])} ly" + (" · sin plataforma grande" if b["sinL"] else ""), "ok"),
                  (f"Precio de hace {b['dias']} días", "mu")]
            return "📦 RUTA A CDSN", L

    # 4) Minerales en la bodega fuera de estación: dónde venderlos
    mins = [k for k in cargo if k in MINER]
    if mins and not st:
        k = max(mins, key=lambda k: cargo[k])
        b = mejor_venta(F, k, E.get("pos"), 0, max_ly=80, niv=niv)
        if b:
            L += [(f"{MINER[k]} · {mil(cargo[k])} t", ""),
                  (f"➜ {b['est']} ({b['sys']})", "am"),
                  (f"{mil(b['precio'])} cr/t · {c1(b['ly'])} ly" + (f" · demanda {mil(b['dem'])} t" if b["dem"] else ""), "ok")]
            return "⛏ DÓNDE VENDER", L

    # 5) En un sistema de CDSN
    s = S.get(sys) if sys else None
    if s and not s.get("fuera") and s.get("inf") is not None:
        n = niv.get(sys.lower())
        a = ((A.get("sistemas") or {}).get(sys)) or {}
        d = s["inf"] - (inf_en(s, time.time() - 86400) or s["inf"])
        L.append((f"{'Bastión nivel ' + str(n) + ' · ' if n else ''}CDSN {c1(s['inf'])} %"
                  + (f" ({'+' if d >= 0 else ''}{c1(d)})" if abs(d) >= 0.1 else "") + (" · controla" if s.get("ctrl") else ""), ""))
        if a.get("niv"):
            L.append((f"{'🔴' if a['niv'] >= 2 else '🟠'} {a.get('tit', '').capitalize()}", "bad" if a["niv"] >= 2 else "am"))
        t = tarea_parte(C, sys)
        if t:
            L.append((f"➜ {t[:110]}", "am"))
        for h in hotspots_en(D.get("H"), sys)[:1]:
            L.append((f"🔥 {h}", "ok"))
        edad = (time.time() - (s.get("t") or 0)) / 86400
        L.append(("📡 Datos enviados: el sistema queda al día ✓" if edad > 2 else "📡 Datos del sistema al día", "mu"))
        return f"{'◆' if n == 1 else '◇' if n else '🛡'} CDSN · {sys.upper()}", L

    # 6) Fuera: el titular del último parte
    p = ultimo_parte(C)
    if p:
        L.append((re.sub(r"\[\[(.+?)\]\]", r"\1", p["titular"])[:140], ""))
        L.append(({"alto": "🔴 riesgo alto", "medio": "🟠 riesgo medio", "bajo": "🟢 riesgo bajo"}.get(p.get("riesgo"), ""), "mu"))
    return "🛰 LA CRÓNICA DE SION", L


# ---------- v0.3: avisos dentro del juego (overlay). Mismas reglas de conflictos que el escucha, el radar y la web ----------
DIAS_CONF = 7
# tono: fa = a favor (verde), di = disputado (amarillo), gr = grave (rojo), pu = pendiente (morado), av = aviso (naranja)
FASES = {"victoria": ("VICTORIA SEGURA", "fa", 0), "a_un_dia": ("A UN DÍA DE GANAR", "fa", 1), "defensa": ("DEFENSA EN CURSO", "fa", 1),
         "disputado": ("DISPUTADO", "di", 0), "igualado": ("DISPUTADO", "di", 1), "decisivo": ("DÍA DECISIVO", "gr", 1),
         "derrota": ("SISTEMA EN DERROTA", "gr", 1), "sin_remedio": ("SISTEMA EN DERROTA", "gr", 1)}
PIERDE_HOY = ("decisivo", "derrota", "sin_remedio")
CRIT = re.compile(r"DECISIVO|DERROTA|RETIRADA INMINENTE|^RETIRADA$|POSIBLE ATAQUE|^HUECO")   # lo que se puede perder ya (como la web)


def corta(t, n):
    return t if len(t) <= n else t[:n].rsplit(" ", 1)[0].rstrip(" ,·") + "…"


def fase_conf(g, p, dia):
    q = DIAS_CONF + 1 - dia
    if p + q < g:
        return "victoria"
    if g + q < p:
        return "sin_remedio"
    if p == 3 or (dia >= DIAS_CONF and abs(g - p) <= 1):
        return "decisivo"
    if g == 3 and p <= 1:
        return "a_un_dia"
    if g > p:
        return "defensa"
    if g < p:
        return "derrota"
    return "disputado" if g == 0 and dia <= 3 else "igualado"


def conflicto(c):
    """Un conflicto de faccion.json -> dict con tit, tono, parp, ico, texto (igual que la web)."""
    g, p, t = c.get("ganados") or 0, c.get("perdidos") or 0, (c.get("tipo") or "").lower()
    ico = "✉" if t == "election" else "⚔"
    if c.get("estado") == "pending" or c.get("fase") == "pendiente":
        tit = "ELECCIONES PENDIENTES" if t == "election" else "GUERRA PENDIENTE"
        return {"fase": "pendiente", "tit": tit, "tono": "pu", "parp": 0, "ico": ico,
                "texto": f"{ico} {tit} contra {c.get('contra') or '?'} · empieza tras el tick"}
    dia, exacto = c.get("dia") or 0, bool(c.get("dia_exacto"))
    if not dia:
        dia, exacto = min(DIAS_CONF, g + p + 1), False
    fase = c.get("fase") if c.get("fase") in FASES else fase_conf(g, p, dia)
    tit, tono, parp = FASES[fase]
    return {"fase": fase, "tit": tit, "tono": tono, "parp": parp, "ico": ico,
            "texto": f"{ico} {tit} · {g}-{p} · día {'' if exacto else '≥'}{dia}/{DIAS_CONF} · contra {c.get('contra') or '?'}"}


def conflictos_de(s):
    return [conflicto(c) for c in (s or {}).get("conflictos") or []]


def es_nuestro(s):
    return bool(s) and not s.get("fuera") and (s.get("inf") or 0) > 0


def alerta_de(A, sys):
    """La alerta del sistema tal como la calcula el escucha para la web y el radar (alertas.json)."""
    a = ((A or {}).get("sistemas") or {}).get(sys) or {}
    if not a.get("niv") or not a.get("tit") or a.get("tono") == "no":
        return None
    return {"tit": f"{a.get('ico') or ''} {a['tit']}".strip(), "txt": a.get("txt") or "", "tono": a.get("tono") or "av",
            "parp": 1 if a.get("parp") or a.get("alarma") else 0, "critico": bool(a.get("critico")),
            "grupo": a.get("grupo") or 99, "raw": a}


def aviso_sistema(D, sys):
    """Al llegar a un sistema de CDSN: [(texto, tono, parpadea, tamaño)] o [] si no es nuestro."""
    F, A, C = D.get("F") or {}, D.get("A") or {}, D.get("C") or {}
    s = (F.get("sistemas") or {}).get(sys) if sys else None
    if not es_nuestro(s):
        return []
    n = niveles(D.get("I")).get(sys.lower())
    d = s["inf"] - (inf_en(s, time.time() - 86400) or s["inf"])
    out = [(f"{'◆ BASTIÓN ' + str(n) + ' · ' if n else 'CDSN · '}{sys.upper()}", "", 0, "large"),
           (f"Caballeros de Sion {c1(s['inf'])} %" + (f" ({'+' if d >= 0 else ''}{c1(d)} en 24 h)" if abs(d) >= 0.1 else "")
            + (" · controla" if s.get("ctrl") else ""), "", 0, "normal")]
    a = alerta_de(A, sys)
    if a:
        out.append((a["tit"], a["tono"], a["parp"], "normal"))
        if a["txt"]:
            out.append((corta(a["txt"], 90), "mu", 0, "normal"))
    else:
        for k in conflictos_de(s):          # por si alertas.json va atrasado
            out.append((k["texto"], k["tono"], k["parp"], "normal"))
    t = tarea_parte(C, sys)
    if t:
        out.append((f"➜ {corta(t, 90)}", "av", 0, "normal"))
    return out[:6]


def que_hacer_hoy(D, pos=None, n=3, defensas=False):
    """Los sistemas que más necesitan ayuda hoy: [{sys, tit, txt, tono, parp, ly, niv}].
    Orden (como la web): lo que se puede perder hoy → bastiones nivel 1 → nivel 2 → CMDRs de CDSN → históricos → resto;
    dentro, de más a menos grave y lo más cerca. defensas=True: también las guerras y elecciones en curso que vamos ganando."""
    F, A = D.get("F") or {}, D.get("A") or {}
    niv = niveles(D.get("I"))
    cand = []
    for sys, s in (F.get("sistemas") or {}).items():
        if not es_nuestro(s):
            continue
        a = alerta_de(A, sys)
        if not a:
            continue
        t = a["tono"]
        sev = 0 if a["critico"] else 1 if t == "gr" else 2 if t in ("di", "pu") else 3 if t == "av" and "EXPANSIÓN" not in a["tit"] else None
        if sev is None and defensas and t == "fa" and any(k["fase"] in ("defensa", "a_un_dia") for k in conflictos_de(s)):
            sev = 3
        if sev is None:
            continue
        ly = math.dist(pos, s["pos"]) if pos and s.get("pos") else None
        nv = niv.get(sys.lower())
        g = nv or a["grupo"]
        cand.append(((0 if a["critico"] else 1, g, sev, ly if ly is not None else 1e9),
                     {"sys": sys, "tit": a["tit"], "txt": a["txt"], "tono": t, "parp": a["parp"], "ly": ly, "niv": nv}))
    cand.sort(key=lambda x: x[0])
    return [c for _, c in cand[:n]]


# ---------- v0.3.3: aviso del siguiente salto (datos viejos y estrella para repostar) ----------
def repostable(clase):
    return str(clase or "").split("_")[0] in ("K", "G", "B", "F", "O", "A", "M")


def aviso_salto(D, destino, clase, fuel=None, fuel_max=None, fuel_salto=None, siguientes=()):
    """Antes de llegar: [(texto, tono, parpadea, tamaño)]. siguientes = clases de estrella de la ruta después del destino."""
    out = []
    s = ((D.get("F") or {}).get("sistemas") or {}).get(destino) if destino else None
    if es_nuestro(s):
        dias = (time.time() - (s.get("t") or 0)) / 86400
        n = niveles(D.get("I")).get(destino.lower())
        tit = f"➤ {'◆ BASTIÓN ' + str(n) + ' · ' if n else 'CDSN · '}{destino}"
        if dias >= 1:
            out.append((tit, "", 0, "large"))
            out.append((f"📡 Sus datos tienen {int(dias)} día{'s' if int(dias) != 1 else ''}: al llegar se actualizan ✓", "fa", 0, "normal"))
    # combustible
    if fuel is not None:
        ok = repostable(clase)
        if ok and fuel_max and fuel < fuel_max * 0.5:
            out.append((f"⛽ Estrella repostable ({clase}): llena el depósito · te quedan {c1(fuel)} t", "fa", 0, "normal"))
        elif not ok:
            sin = 1
            for c in siguientes:
                if repostable(c):
                    break
                sin += 1
            hace_falta = sin + 1 if siguientes or sin > 1 else 2      # saltos hasta una estrella repostable (contando este)
            if fuel_salto:
                puedo = int(fuel // fuel_salto)
                if puedo < hace_falta:
                    out.append((f"⚠ ESTRELLA NO REPOSTABLE ({clase}) · combustible para {puedo} salto{'s' if puedo != 1 else ''}"
                                f" y la próxima repostable está a {hace_falta}", "gr", 1, "normal"))
                elif puedo == hace_falta:
                    out.append((f"⚠ Estrella no repostable ({clase}) · vas justo de combustible ({c1(fuel)} t)", "av", 0, "normal"))
            elif fuel_max and fuel < fuel_max * 0.25:
                out.append((f"⚠ Estrella no repostable ({clase}) y te queda poco combustible ({c1(fuel)} t)", "gr", 1, "normal"))
    return out


# ---------- v0.3.5: lo de hoy, recompensas sin cobrar y «esto nos perjudica» (todo en el ordenador del CMDR) ----------
TIPO_NOM = {"mision": "Misión", "comercio": "Comercio", "mineria": "Minería", "recompensa": "Recompensas cobradas",
            "bonos": "Bonos cobrados", "exploracion": "Exploración vendida", "zc": "Baja en zona de conflicto"}
DELITOS = {"murder": "asesinato", "onfoot_murder": "asesinato", "assault": "agresión", "onfoot_assault": "agresión", "piracy": "piratería",
           "interdiction": "interdicción ilegal", "theft": "robo", "onfoot_theft": "robo", "trespass": "allanamiento",
           "onfoot_trespass": "allanamiento"}
CON_COBRO = ("Coriolis", "Orbis", "Ocellus", "Dodec", "AsteroidBase", "Outpost", "CraterPort", "CraterOutpost", "SurfaceStation")


def plural(n, uno, varios):
    return f"{mil(n)} {uno if n == 1 else varios}"


def linea_hoy(y):
    p = []
    if y.get("mis"):
        p.append(plural(y["mis"], "misión", "misiones"))
    if y.get("inf"):
        p.append(f"influencia +{y['inf']}")
    if y.get("cr"):
        p.append(f"{mil(y['cr'])} cr")
    if y.get("bajas"):
        p.append(plural(y["bajas"], "baja", "bajas"))
    return "Hoy por CDSN: " + (" · ".join(p) or "1 acción")


def recompensa_cdsn(entry):
    """Lo que CDSN paga por un evento Bounty (0 si nada)."""
    if entry.get("Rewards"):
        return sum(int(x.get("Reward") or 0) for x in entry["Rewards"] if x.get("Faction") == FAC)
    return int(entry.get("Reward") or 0) if entry.get("Faction") == FAC else 0


def donde_cobrar(F, pos):
    """La estación de CDSN más cercana (sin asentamientos a pie ni obras): (sistema, estación, ly) o None."""
    best = None
    for n, s in ((F or {}).get("sistemas") or {}).items():
        if s.get("fuera") or not s.get("pos") or not pos:
            continue
        for en, e in (s.get("estaciones") or {}).items():
            if e.get("f") != FAC or e.get("tipo") not in CON_COBRO or e.get("estado") == "Construction":
                continue
            k = (math.dist(pos, s["pos"]), e.get("ls") or 0)
            if not best or k < best[0]:
                best = (k, n, en)
    return (best[1], best[2], best[0][0]) if best else None


def linea_recompensas(F, E, n, cr):
    t = f"Recompensas de CDSN sin cobrar: {mil(cr)} cr ({n})"
    if E.get("station") and E.get("station_fac") == FAC and E.get("station_type") in CON_COBRO:
        return (t + " · cóbralas aquí", "ok")
    b = donde_cobrar(F, E.get("pos"))
    return (t + (f" ➜ {b[1]} ({b[0]}) · {c1(b[2])} ly" if b else ""), "am")


def aviso_delito(entry):
    """Delito contra la ley de CDSN: (texto, tono). Con recompensa por tu cabeza es grave; una multa, no."""
    c = str(entry.get("CrimeType") or "").lower()
    nom = DELITOS.get(c)
    if entry.get("Bounty") or "murder" in c:
        return f"Esto nos perjudica: delito contra CDSN{f' ({nom})' if nom else ''}", "gr"
    return f"Multa de CDSN{f' ({nom})' if nom else ''}: {mil(entry.get('Fine') or 0)} cr", "av"


# ---------- v0.3.6: «Mis naves»: buscar, ordenar y «¿Qué nave uso?» (todo en el ordenador del CMDR) ----------
ROLES_GUERRA = ("combate",)
ROLES_INF = ("carga", "multiusos", "minería")      # misiones, comercio y minería: lo que sube la influencia sin guerra


def llano(t):
    """Minúsculas y sin tildes, para buscar."""
    return "".join(c for c in unicodedata.normalize("NFD", str(t or "").lower()) if not unicodedata.combining(c))


def casa(busca, *textos):
    """¿Están todas las palabras buscadas en alguno de los textos?"""
    t = llano(" ".join(str(x or "") for x in textos))
    return all(p in t for p in llano(busca).split())


def ordena(filas, col, desc):
    """filas: [{"k": {columna: valor o None}}]. Lo que no se sabe va siempre al final; a igualdad, lo más cercano primero."""
    con = [f for f in filas if f["k"].get(col) is not None]
    sin = [f for f in filas if f["k"].get(col) is None]
    cerca = lambda f: (f["k"]["dist"] if f["k"].get("dist") is not None else 1e9, f["k"].get("nave") or "")
    con.sort(key=cerca)
    sin.sort(key=cerca)
    con.sort(key=lambda f: f["k"][col], reverse=desc)
    return con + sin


def alertas_nave(D, pos=None):
    """Alertas de CDSN en las que una nave ayuda, con los roles que sirven. Mismo orden que «Qué hacer hoy», pero también
    las guerras que vamos ganando; sin operaciones propias (a veces se baja la influencia a propósito)."""
    S, out = (D.get("F") or {}).get("sistemas") or {}, []
    for c in que_hacer_hoy(D, pos, None, defensas=True):
        if c["tit"].endswith("OPERACIÓN PROPIA") or not S[c["sys"]].get("pos"):
            continue
        c["guerra"] = "⚔" in c["tit"]
        c["roles"] = ROLES_GUERRA if c["guerra"] else ROLES_INF
        c["pos"] = S[c["sys"]]["pos"]
        out.append(c)
    return out


def que_nave(D, naves, pos=None, n=3):
    """Para las n alertas más urgentes, la nave adecuada más cercana al sistema.
    naves: [{"id", "rol", "carga", "valor", "pos"}]. Añade a cada alerta "nave" (id o None) y "nave_ly".
    Varias en el mismo sitio: la del rol que mejor encaja y, entre esas, la más valiosa (guerra) o la de más carga (resto)."""
    out = alertas_nave(D, pos)[:n]
    for a in out:
        c = [(round(math.dist(x["pos"], a["pos"]), 1), a["roles"].index(x["rol"]), -(x["valor"] if a["guerra"] else x["carga"]), x["id"])
             for x in naves if x["rol"] in a["roles"] and x["pos"]]
        a["nave"], a["nave_ly"] = (min(c)[3], min(c)[0]) if c else (None, None)
    return out
