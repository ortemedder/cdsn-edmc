"""
Lógica del plugin CDSN para EDMC (sin Tkinter, para poder probarla aparte).
Lee los datos públicos de Caballeros de Sion en GitHub (repo ortemedder/cdsn-datos) y decide qué enseñar
según dónde está el CMDR. No envía nada a ningún sitio.
"""
import math
import re
import time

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
