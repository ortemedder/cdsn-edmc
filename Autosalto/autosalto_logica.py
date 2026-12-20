"""
Autosalto · lógica pura del plugin de EDMC (sin Tk ni EDMC, se puede probar suelta).

Lee lo que el Autosalto Elite ya escribe en su carpeta y prepara las líneas del panel y del overlay.
Cada línea del overlay es (texto, tono, parpadea, tamaño). Tonos: "am" ámbar, "mu" gris, "fa" verde, "gr" rojo.
En el overlay nunca se usa blanco, azul ni lila: el Autosalto mira la luz y el azul del chorro en las esquinas.
"""
import csv
import json
import os
import time

REPOSTABLES = ("K", "G", "B", "F", "O", "A", "M")
VIVO_S = 5                 # el latido se escribe cada segundo: con más de 5 s sin cambiar, está parado
FASES_MAL = ("No veo la brujula", "Parada de emergencia", "Parado")


# ---------- formatos ----------
def mil(v):
    return f"{int(round(v or 0)):,}".replace(",", ".")


def c1(v):
    return f"{v:.1f}".replace(".", ",")


def dur(seg, largo=False):
    """48 s · 1:52 · 1 h 07 min (largo: 29 min en vez de 29:00)"""
    if seg is None:
        return "?"
    seg = int(round(seg))
    if seg < 60:
        return f"{seg} s"
    if seg < 3600:
        if largo:
            return f"{seg // 60} min"
        return f"{seg // 60}:{seg % 60:02d}"
    return f"{seg // 3600} h {seg % 3600 // 60:02d} min"


def repostable(clase):
    return str(clase or "")[:1] in REPOSTABLES


def es_neutron(clase):
    return str(clase or "").upper() == "N"


def marca(clase):
    if es_neutron(clase):
        return "⚡"
    return "⛽" if repostable(clase) else "✗"


# ---------- lectura de archivos ----------
def _json(ruta):
    try:
        with open(ruta, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return None


def latido(carpeta):
    """autosalto_activo.json (o None si no está)."""
    return _json(os.path.join(carpeta, "autosalto_activo.json")) if carpeta else None


def vivo(A, ahora=None):
    return bool(A) and (ahora or time.time()) - float(A.get("t") or 0) < VIVO_S


def ruta_id(carpeta):
    d = _json(os.path.join(carpeta, "ruta_id.json")) or {}
    return d.get("id") or ""


def registro(carpeta, rid=""):
    """Totales de registro_saltos.csv para la ruta rid (o la última sesión si no hay ruta)."""
    r = {"saltos": 0, "dist": 0.0, "seg": 0, "peor": None, "sobre": 0, "fallos": 0, "rep": 0, "repost": 0, "sesiones": 0}
    try:
        with open(os.path.join(carpeta, "registro_saltos.csv"), encoding="utf-8", newline="") as f:
            filas = list(csv.DictReader(f, delimiter=";"))
    except Exception:
        return r
    if rid:
        filas = [x for x in filas if (x.get("ruta") or "") == rid]
    elif filas:
        v = filas[-1].get("viaje")
        filas = [x for x in filas if x.get("viaje") == v]
    ses = set()
    for x in filas:
        try:
            s = float(x.get("segundos") or 0)
        except ValueError:
            s = 0
        try:
            r["dist"] += float(x.get("al") or 0)
        except ValueError:
            pass
        r["saltos"] += 1
        r["seg"] += s
        r["peor"] = s if r["peor"] is None else max(r["peor"], s)
        r["sobre"] += x.get("sobrecarga") == "si"
        r["fallos"] += x.get("fallo") == "si"
        r["repost"] += x.get("repostado") == "si"
        try:
            r["rep"] += int(x.get("reparados") or 0)
        except ValueError:
            pass
        ses.add(x.get("viaje"))
    r["sesiones"] = len(ses)
    return r


def spansh(carpeta):
    """[(sistema, neutron)] de ruta_spansh.csv y cuántos puntos están hechos."""
    try:
        with open(os.path.join(carpeta, "ruta_spansh.csv"), encoding="utf-8-sig", newline="") as f:
            filas = [x for x in csv.reader(f) if x and x[0].strip()]
    except Exception:
        return [], 0
    cab = [c.strip().lower() for c in filas[0]] if filas else []
    if cab and cab[0] in ("system name", "sistema"):
        filas = filas[1:]
    i = cab.index("neutron star") if "neutron star" in cab else None
    lista = [(x[0].strip(), i is not None and len(x) > i and x[i].strip().lower() in ("yes", "si", "sí", "true", "1"))
             for x in filas]
    ult = ((_json(os.path.join(carpeta, "spansh_progreso.json")) or {}).get("ultimo") or "").strip().lower()
    bajas = [n.lower() for n, _ in lista]
    return lista, (bajas.index(ult) + 1 if ult in bajas else 0)


def sobrecargas_rep(carpeta):
    try:
        return int((_json(os.path.join(carpeta, "reparacion.json")) or {}).get("sobrecargas") or 0)
    except Exception:
        return 0


def modulo_bajo(carpeta):
    d = _json(os.path.join(carpeta, "modulos.json")) or {}
    m = [x for x in d.get("modulos") or [] if isinstance(x.get("pct"), (int, float))]
    return min(m, key=lambda x: x["pct"]) if m else None


def fin_viaje(carpeta):
    return _json(os.path.join(carpeta, "viaje_fin.json"))


# ---------- cálculos ----------
def pct(fuel, cap):
    return 100.0 * fuel / cap if fuel is not None and cap else None


def falta_s(A):
    hechos, total, media = A.get("saltos") or 0, A.get("total") or 0, A.get("media")
    return (total - hechos) * media if media and total > hechos else None


def da_para(A):
    g = A.get("gasto")
    return int(A["fuel"] // g) if g and A.get("fuel") is not None else None


def siguientes(ruta, dest, n=3):
    """Las n estrellas de la ruta del juego después del destino: [(sistema, clase)]."""
    nombres = [x[0] for x in ruta or []]
    if dest in nombres:
        return list(ruta[nombres.index(dest) + 1:nombres.index(dest) + 1 + n])
    return list((ruta or [])[1:1 + n])


def neutrones_quedan(C):
    lista, h = C.get("spansh") or ([], 0)
    if lista:
        return sum(1 for _, n in lista[h:] if n)
    ruta, dest = C.get("ruta") or [], (C.get("A") or {}).get("dest")
    nombres = [x[0] for x in ruta]
    resto = ruta[nombres.index(dest):] if dest in nombres else ruta
    return sum(1 for _, c in resto if es_neutron(c))


def en_neutrones(A):
    return (A or {}).get("proc") == 5 or str((A or {}).get("fase") or "").startswith("Proceso 5")


# ---------- overlay ----------
def barra(C):
    """Barra fija (abajo a la derecha). C = {"A": latido, "ruta", "spansh", "sobre_rep", "rep_cada"}."""
    A = C["A"]
    fase = str(A.get("fase") or "").upper()
    hechos, total = A.get("saltos") or 0, A.get("total") or 0
    dest, clase = A.get("dest") or "?", A.get("clase") or "?"
    num = f"{hechos + 1}/{total}" if total else f"{hechos} saltos"
    if A.get("pausa"):
        return [(f"⏸ AUTOSALTO EN PAUSA · {num} · se para al llegar al siguiente sistema", "am", 0, "normal")]
    neu = es_neutron(clase)
    l1 = f"AUTOSALTO · {fase} · {num} ➤ {dest} ({clase}{' ⚡ NEUTRÓN' if neu else ' ⛽' if repostable(clase) else ''})"
    p = pct(A.get("fuel"), A.get("fuel_max"))
    trozos = []
    if p is not None:
        trozos.append(f"⛽ {p:.0f} %")
    if A.get("temp") is not None:
        trozos.append(f"🌡 {A['temp']} %")
    if neu:
        q = neutrones_quedan(C)
        trozos.append("⚡ siguiente: neutrón" + (f" · quedan {q} N en la ruta" if q else ""))
    else:
        if A.get("media"):
            trozos.append(f"⏱ {dur(A['media'])}/salto")
        f = falta_s(A)
        if f:
            trozos.append(f"faltan ~{dur(f, True)}")
    tono = "gr" if p is not None and p < 25 else "am"
    return [(l1, "am", 0, "normal"), (" · ".join(trozos), tono, 0, "normal")]


def linea_neutron(C):
    s, cada = C.get("sobre_rep") or 0, C.get("rep_cada") or 25
    return [(f"⚡ NEUTRÓN · proceso 5 en marcha · sobrecargas {s}/{cada}", "mu", 0, "normal")]


def sobrecarga(valor, sig):
    return [(f"⚡ SOBRECARGA ✓ · alcance x{c1(valor) if valor % 1 else int(valor)}" + (f" · siguiente: {sig[0]} ({sig[1]})" if sig else ""),
             "fa", 0, "normal")]


def llegada(A, sistema, clase, al, seg):
    l1 = f"➤ {sistema} · {clase or '?'} " + ("⚡ neutrón" if es_neutron(clase) else "⛽ repostable" if repostable(clase) else "✗ no repostable")
    t = []
    if seg:
        t.append(f"{dur(seg)} este salto")
    if al:
        t.append(f"{c1(al)} al")
    if A.get("sis_cuerpos"):
        t.append(f"{A['sis_cuerpos']} cuerpos")
    if A.get("sis_valiosos"):
        t.append(f"{A['sis_valiosos']} valiosos")
    if A.get("sis_carg"):
        t.append(f"{A['sis_carg']} FC")
    return [(l1, "am", 0, "normal")] + ([(" · ".join(t), "mu", 0, "normal")] if t else [])


def fin(F, R):
    return [(f"✓ VIAJE TERMINADO · {F.get('destino') or '?'}", "fa", 0, "large"),
            (f"{R['saltos']} saltos · {mil(R['dist'])} al · {dur(F.get('segundos') or R['seg'], True)}"
             + (f" · media {dur(R['seg'] / R['saltos'])}" if R["saltos"] else ""), "am", 0, "normal"),
            (f"{R['repost']} repostajes · {R['sobre']} sobrecargas · {R['rep']} módulos reparados · {R['fallos']} fallos", "mu", 0, "normal")]


def avisos(antes, A, C):
    """Avisos al cambiar algo en el latido: [(clave, líneas, ttl)]. antes = latido anterior (o {})."""
    out = []
    antes = antes or {}
    fase = A.get("fase") or ""
    if fase != antes.get("fase") and fase in FASES_MAL:
        out.append(("aviso", [(f"⚠ AUTOSALTO PARADO: «{fase}» (salto {(A.get('saltos') or 0) + 1}/{A.get('total') or '?'})", "gr", 1, "normal")], 20))
    if fase != antes.get("fase") and fase == "Huyendo del calor":
        out.append(("aviso", [(f"🔥 CALOR {A.get('temp') or '?'} % · huyendo de la estrella", "gr", 1, "normal")], 15))
    t, t0 = A.get("temp"), antes.get("temp")
    if t is not None and t >= 100 and (t0 is None or t0 < 100) and fase != "Huyendo del calor":
        out.append(("aviso", [(f"🔥 CALOR {t} %", "gr", 1, "normal")], 12))
    p, p0 = pct(A.get("fuel"), A.get("fuel_max")), pct(antes.get("fuel"), antes.get("fuel_max"))
    if p is not None and p < 25 and (p0 is None or p0 >= 25):
        out.append(("aviso", [(f"⚠ COMBUSTIBLE {p:.0f} % · el autosalto se desviará a repostar si hace falta", "gr", 1, "normal")], 15))
    if A.get("dis") == 0 and antes.get("dis") not in (0, None):
        out.append(("aviso", [("⚠ Disipadores: quedan 0", "gr", 1, "normal")], 12))
    return out


def aviso_salto(destino, clase, fuel, fuel_salto, sig_clases):
    """De la v0.3.4 de CDSN: estrella no repostable y combustible justo."""
    if fuel is None or repostable(clase) or not fuel_salto:
        return []
    sin = 1
    for c in sig_clases:
        if repostable(c):
            break
        sin += 1
    hace_falta = sin + 1 if sig_clases or sin > 1 else 2
    puedo = int(fuel // fuel_salto)
    if puedo < hace_falta:
        return [(f"⚠ ESTRELLA NO REPOSTABLE ({clase}) · combustible para {puedo} salto{'s' if puedo != 1 else ''}"
                 f" y la próxima repostable está a {hace_falta}", "gr", 1, "normal")]
    if puedo == hace_falta:
        return [(f"⚠ Estrella no repostable ({clase}) · vas justo de combustible ({c1(fuel)} t)", "am", 0, "normal")]
    return []


# ---------- panel de EDMC ----------
def panel(C, version_as=None):
    """(título, [(texto, color)]) para la ventana de EDMC. Colores: ok, bad, am, mu, ''."""
    A = C.get("A")
    if not C.get("carpeta"):
        return "AUTOSALTO · sin configurar", [("Pon la carpeta del Autosalto en Ajustes → Autosalto", "am")]
    if not vivo(A):
        lin = [("Autosalto parado", "mu")]
        sig = siguientes(C.get("ruta"), C.get("sis"), 4) if C.get("ruta") else []
        if sig:
            lin.append(("Ruta: " + " · ".join(f"{s} {c} {marca(c)}" for s, c in sig), ""))
        if C.get("fuel") is not None:
            lin.append((f"Combustible {c1(C['fuel'])} t", ""))
        return "AUTOSALTO", lin
    fase = str(A.get("fase") or "")
    tit = f"AUTOSALTO {A.get('v') or version_as or ''} ● {'EN PAUSA' if A.get('pausa') else fase.upper()}".replace("  ", " ")
    lin = []
    R = C.get("R") or {}
    rid = C.get("rid")
    if rid:
        lin.append((f"Ruta: {rid}" + (f" · sesión {R['sesiones']}" if R.get("sesiones", 0) > 1 else ""), "mu"))
    hechos, total = A.get("saltos") or 0, A.get("total") or 0
    lista, h = C.get("spansh") or ([], 0)
    if lista:
        n = len(lista)
        b = int(20 * h / n) if n else 0
        lin.append((f"[{'█' * b}{'░' * (20 - b)}] Spansh {h}/{n} · {hechos} saltos esta sesión", ""))
    elif total:
        b = int(20 * hechos / total)
        lin.append((f"[{'█' * b}{'░' * (20 - b)}] {hechos}/{total}", ""))
    clase = A.get("clase")
    lin.append((f"Siguiente: {A.get('dest') or '?'}  {clase or '?'} {marca(clase)}" + (" (neutrón)" if es_neutron(clase) else ""),
                "am" if es_neutron(clase) else ""))
    sig = siguientes(C.get("ruta"), A.get("dest"), 3)
    if sig:
        lin.append(("Luego: " + " · ".join(f"{s} {c} {marca(c)}" for s, c in sig), "mu"))
    p = pct(A.get("fuel"), A.get("fuel_max"))
    if p is not None:
        dp = da_para(A)
        lin.append((f"Combustible {c1(A['fuel'])}/{c1(A['fuel_max'])} t ({p:.0f} %)" + (f" · da para ~{dp} saltos" if dp is not None else ""),
                    "bad" if p < 25 else "am" if p < 50 else ""))
    t = []
    if A.get("temp") is not None:
        t.append(f"Temperatura {A['temp']} %")
    if A.get("dis") is not None:
        t.append(f"Disipadores {A['dis']}/{A.get('dis_total') or '?'}")
    if t:
        lin.append((" · ".join(t), "bad" if (A.get("temp") or 0) >= 100 else ""))
    lin.append((f"Tiempo: este {dur(A.get('este'))} · media {dur(A.get('media'))} · mejor {dur(A.get('mejor'))}"
                + (f" · peor {dur(R['peor'])}" if R.get("peor") else ""), ""))
    f = falta_s(A)
    lin.append((f"Viaje: {mil(A.get('dist'))} al · {dur(A.get('viaje_s'), True)}" + (f" · ~{dur(f, True)} para llegar" if f else ""), ""))
    q = neutrones_quedan(C)
    if q or A.get("neu") or es_neutron(clase):
        lin.append((f"Neutrones: {q} en la ruta · sobrecargas {C.get('sobre_rep') or 0} (reparar a las {C.get('rep_cada') or 25})", "am"))
    m = C.get("mod")
    lin.append((f"Repostajes {A.get('repostajes') or 0} · Sobrecargas {R.get('sobre') or 0}"
                + (f" · Módulo más bajo {m['nombre']} {m['pct']:.0f} %" if m else ""), "bad" if m and m["pct"] < 90 else ""))
    return tit, lin
