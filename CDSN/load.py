"""
CDSN · plugin de EDMC para los comandantes de Caballeros de Sion.

Muestra en la ventana de EDMC el estado de CDSN según dónde estás: el sistema (influencia, alertas, la tarea del
parte de la IA, hotspots), si la estación es nuestra (vender aquí sube la influencia), dónde llevar lo que compras o
minas y el titular del último parte. Lee los datos públicos de GitHub (ortemedder/cdsn-datos). Solo envía algo al
servidor de CDSN si el CMDR lo activa en Ajustes; el botón «Ver qué se envía» lo enseña.
"""
import calendar
import json
import math
import random
import re
import logging
import threading
import time
import tkinter as tk
import webbrowser
from collections import deque
from queue import Queue, Empty

import myNotebook as nb
from tkinter import ttk
_Entrada = getattr(nb, "EntryMenu", None) or getattr(nb, "Entry", None) or ttk.Entry   # EDMC 5.x ya no trae nb.Entry
from config import appname, config
from theme import theme

try:
    import timeout_session
except ImportError:          # EDMC antiguo
    timeout_session = None
import requests

import os
import sys
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))   # para importar cdsn_logica.py de esta misma carpeta
import cdsn_logica as L

VERSION = "0.3.6"
NOMBRE = "CDSN"
plugin_name = __name__.split(".")[0] if "." in __name__ else "CDSN"
logger = logging.getLogger(f"{appname}.{plugin_name}")

COLORES = {"ok": "#5adc78", "bad": "#ff5a46", "am": "#ffd228", "mu": "#9a8a6a"}
# Tk en Windows no siempre dibuja los emojis de fuera del plano básico: se cambian por símbolos seguros
SIMB = {"🛰": "✦", "📦": "▣", "🔴": "●", "🟠": "●", "🟢": "●", "🔥": "✹", "📡": "↺", "🛡": "◈", "⭐": "★", "📰": "", "🔝": "▲", "🚀": "➤", "🔭": "◎", "🧳": "▤", "🔧": "✚", "🤝": ""}


def seguro(t):
    for a, b in SIMB.items():
        t = t.replace(a, b)
    return "".join(c for c in t if ord(c) < 0x10000).strip()   # v0.2.8: Tk no pinta bien los emoji fuera del plano básico
CADA = 10 * 60          # descarga de datos cada 10 minutos
SERVIDOR = "https://cdsn.ortemedder-de7.workers.dev"   # v0.2: servidor de contribuciones (Cloudflare)
PEND = []               # v0.2: acciones pendientes de enviar (v0.3.5: también en pendientes.json)
PL = threading.Lock()

D = {}                  # datos descargados
E = {"cargo": {}}       # estado del CMDR
UI = {}
Q = Queue()
HILO = None
PARAR = threading.Event()


# ---------- v0.2.5: se actualiza solo desde GitHub (ortemedder/cdsn-edmc, rama main) ----------
REPO = "https://raw.githubusercontent.com/ortemedder/cdsn-edmc/main/CDSN/"
ACT_FICHEROS = ("load.py", "cdsn_logica.py", "LEEME.txt", "MANUAL.txt")   # si se añade un .py nuevo, va aquí y en la versión ANTERIOR
ACT_CADA = 6 * 3600
AUTO = {"on": True, "ult": 0}


def num_version(v):
    try:
        return tuple(int(x) for x in v.strip().split("."))
    except Exception:
        return (0,)


def actualizar(s):
    """Si en GitHub hay una versión más nueva, la descarga, la comprueba y la deja lista para el próximo arranque."""
    AUTO["ult"] = time.time()
    if not AUTO["on"] or E.get("act_lista"):
        return
    try:
        r = s.get(REPO + "load.py", params={"v": int(time.time() // 300)}, timeout=20)
        r.raise_for_status()
        m = re.search(r'^VERSION = "([\d.]+)"', r.text, re.M)
        if not m or num_version(m.group(1)) <= num_version(VERSION):
            return
        nueva, txt = m.group(1), {"load.py": r.text}
        for f in ACT_FICHEROS[1:]:
            q = s.get(REPO + f, params={"v": int(time.time() // 300)}, timeout=20)
            q.raise_for_status()
            txt[f] = q.text
        for f, t in txt.items():            # si algo no compila, no se toca nada
            if f.endswith(".py"):
                compile(t, f, "exec")
        for f, t in txt.items():
            dst = os.path.join(DIR, f)
            tmp = dst + ".nuevo"
            with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(t)
            if os.path.exists(dst):
                try:
                    os.replace(dst, dst + ".anterior")
                except OSError:
                    pass
            os.replace(tmp, dst)
        E["act_lista"] = nueva
        logger.info(f"CDSN: v{nueva} descargada; se usará al reiniciar EDMC")
        avisa()
    except Exception as e:
        logger.warning(f"CDSN: no se pudo comprobar si hay versión nueva: {e}")


def plugin_start3(plugin_dir: str) -> str:
    global HILO
    AUTO["on"] = bool(config.get_bool("cdsn_auto", default=True))
    pos_carga()   # v0.2.8
    lo_carga()    # v0.2.10
    ovp_carga()   # v0.3.2
    bon_carga()   # v0.3.4
    pend_carga()  # v0.3.5
    ses_carga()   # v0.3.5
    HILO = threading.Thread(target=trabajador, name="CDSN-datos", daemon=True)
    HILO.start()
    threading.Thread(target=ov_hilo, name="CDSN-overlay", daemon=True).start()   # v0.3
    Q.put("descargar")
    return NOMBRE


def plugin_stop() -> None:
    try:
        enviar(sesion(), 5)                 # v0.2: lo pendiente, antes de cerrar (si falla, queda en pendientes.json)
    except Exception:
        pass
    PARAR.set()
    Q.put(None)
    if HILO:
        HILO.join(timeout=3)


def sesion():
    if timeout_session:
        return timeout_session.new_session()
    s = requests.Session()
    s.headers["User-Agent"] = f"{config.user_agent} CDSN/{VERSION}"
    return s


def trabajador():
    s, ult = sesion(), 0
    while not PARAR.is_set():
        try:
            orden = Q.get(timeout=30)
        except Empty:
            orden = "descargar" if time.time() - ult > CADA else None
        if orden is None and PARAR.is_set():
            return
        if time.time() - AUTO["ult"] > ACT_CADA:
            actualizar(s)
        if orden == "flota":
            flota_envia(s)
            continue
        if orden == "hola":
            hola(s)
            continue
        if orden == "coords":
            pos_edsm(s)
            continue
        if orden is None:
            naves_llegan()                          # v0.3.5: naves en traslado que ya han llegado
            if FLOTA["falta"] and not en_espera("flota"):
                flota_envia(s)
        if orden == "enviar" or (orden is None and PEND):
            enviar(s)
            continue
        if orden != "descargar":
            continue
        ult = time.time()
        nuevo = {}
        for k, f in L.FICHEROS.items():
            try:
                r = s.get(L.BASE + f, params={"v": int(time.time() // 300)}, timeout=20)
                r.raise_for_status()
                nuevo[k] = r.text if f.endswith(".txt") else r.json()
            except Exception as e:
                logger.warning(f"CDSN: no se pudo leer {f}: {e}")
        if nuevo:
            D.update(nuevo)
            avisa()
            if E.get("sys"):
                ov_hoy_dia()      # v0.3: si ya estás en el juego


DIR = os.path.dirname(os.path.abspath(__file__))


def clave_fichero():
    """v0.2.1: la clave también puede ir en un fichero clave.txt dentro de la carpeta CDSN (si la pestaña no sale)."""
    try:
        with open(os.path.join(DIR, "clave.txt"), encoding="utf-8-sig") as f:
            return f.read().strip()
    except OSError:
        return ""


def compartiendo():
    return bool(config.get_bool("cdsn_compartir", default=False) or clave_fichero())


def clave():
    return (config.get_str("cdsn_clave", default="") or "").strip() or clave_fichero()


# ---------- v0.3.5: reintentos espaciados, para no machacar al servidor cuando falla ----------
ESPERA = {}             # {"accion" | "flota" | "hola": [fallos seguidos, no reintentar antes de (reloj monotónico)]}


def en_espera(que):
    return time.monotonic() < ESPERA.get(que, (0, 0))[1]


def fallo(que):
    """Apunta un fallo y devuelve los minutos hasta el siguiente intento: 1, 2, 4, 8, 16 y, como mucho, 30."""
    n = ESPERA.get(que, (0, 0))[0] + 1
    m = min(30, 2 ** min(n - 1, 5))
    ESPERA[que] = [n, time.monotonic() + m * 60 * random.uniform(1, 1.2)]   # no todos los CMDR a la vez
    return m


def comprueba(r):
    """Si el servidor no acepta el envío, lanza un error con el motivo en palabras."""
    if r.status_code == 401:
        try:
            m = r.json().get("error") or "clave incorrecta"
        except Exception:
            m = "clave incorrecta"
        raise RuntimeError(m)
    if not r.ok:
        raise RuntimeError(f"el servidor falla ({r.status_code})")


def motivo(e):
    return str(e) if isinstance(e, RuntimeError) else "sin conexión"


# ---------- v0.3.5: ficheros propios (pendientes.json y sesion.json, en la carpeta del plugin) ----------
PEND_FICH = os.path.join(DIR, "pendientes.json")
PEND_MAX = 2000


def guarda_json(ruta, datos):
    try:
        tmp = ruta + ".nuevo"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(datos, f, ensure_ascii=False)
        os.replace(tmp, ruta)
    except Exception as e:
        logger.warning(f"CDSN: no se pudo guardar {os.path.basename(ruta)}: {e}")


def pend_guarda():
    """Con PL cogido. Sin nada pendiente, el fichero se borra."""
    if PEND:
        guarda_json(PEND_FICH, PEND)
    else:
        try:
            os.remove(PEND_FICH)
        except OSError:
            pass


def pend_borra():
    """Compartir apagado: lo que quedara sin enviar se borra."""
    with PL:
        PEND.clear()
        pend_guarda()
    for x in list(ULT):
        if x["est"] == "pend":
            x["est"] = "no"


def pend_carga():
    if not compartiendo():
        pend_borra()
        return
    try:
        with open(PEND_FICH, encoding="utf-8") as f:
            L0 = json.load(f)
    except OSError:
        return
    except Exception as e:
        logger.warning(f"CDSN: pendientes.json no se puede leer: {e}")
        return
    viejo = time.time() - 30 * 86400            # el servidor no admite acciones de más de 30 días
    L0 = [a for a in L0 if isinstance(a, dict) and a.get("huella") and (a.get("t") or 0) > viejo] if isinstance(L0, list) else []
    with PL:
        PEND[:0] = L0
        pend_guarda()
    ULT.extend({"a": a, "est": "pend"} for a in L0[-ULT.maxlen:])


ULT = deque(maxlen=40)                          # v0.3.5: últimas acciones, para «Ver qué se envía» (solo en memoria)


def enviar(s, espera=20):
    """v0.2: manda las acciones pendientes al servidor de CDSN (solo si el CMDR lo ha activado)."""
    if not compartiendo():
        pend_borra()
        return
    k = clave()
    if not PEND or en_espera("accion"):
        return
    if not k:
        E["envio"] = f"falta la clave ({len(PEND)} guardadas)"
        avisa()
        return
    with PL:
        lote = PEND[:200]           # siguen en la lista (y en el fichero) hasta que el servidor diga que las tiene
    try:
        r = s.post(SERVIDOR + "/accion", json=lote, headers={"X-CDSN-Clave": k}, timeout=espera)
        comprueba(r)
    except Exception as e:
        m = fallo("accion")
        logger.warning(f"CDSN: no se pudo enviar ({len(PEND)} acciones guardadas): {e}")
        E["envio"] = f"{motivo(e)} ({len(PEND)} guardadas), reintento en {m} min"
    else:
        ESPERA.pop("accion", None)
        hechas, hora = {a["huella"] for a in lote}, time.strftime("%H:%M")
        with PL:
            PEND[:] = [a for a in PEND if a["huella"] not in hechas]
            pend_guarda()
        for x in list(ULT):
            if x["est"] == "pend" and x["a"]["huella"] in hechas:
                x["est"] = hora
        E["envio"] = f"{len(lote)} acci{'ón enviada' if len(lote) == 1 else 'ones enviadas'} {hora}"
        ov_compartido(len(lote))        # v0.3
        if PEND:
            Q.put("enviar")
    avisa()


SEQ = {"n": 0}


def epoca(entry):
    """Hora (época) de un evento del diario, que viene en UTC."""
    try:
        return calendar.timegm(time.strptime((entry or {})["timestamp"], "%Y-%m-%dT%H:%M:%SZ"))
    except Exception:
        return int(time.time())


def comparte(cmdr, tipo, sistema, estacion, valor=0, inf=0, detalle="", entry=None):
    ses_suma(cmdr, tipo, valor, inf, entry)      # v0.3.5: «Hoy por CDSN», aunque no se comparta
    SEQ["n"] += 1   # v0.3.4: dos bajas en el mismo segundo y del mismo valor ya no se cuentan como una
    t = epoca(entry)
    a = {"cmdr": cmdr, "tipo": tipo, "t": t, "sistema": sistema or "", "estacion": estacion or "",
         "valor": int(valor or 0), "inf": int(inf or 0), "detalle": detalle[:120],
         "huella": f"{cmdr}|{tipo}|{(entry or {}).get('timestamp', t)}|{(entry or {}).get('MissionID', '')}|{valor}"
         + (f"|{int(time.time())}.{SEQ['n']}" if tipo == "zc" else "")}
    if not compartiendo():
        ULT.append({"a": a, "est": "no"})        # solo para enseñar en «Ver qué se envía» lo que se mandaría
        return
    ULT.append({"a": a, "est": "pend"})
    with PL:
        PEND.append(a)
        del PEND[:-PEND_MAX]
        pend_guarda()
    if len(PEND) >= 20:
        Q.put("enviar")


# ---------- v0.2.7: flota (opcional y aparte de «compartir acciones»; solo la ve el Almirantazgo) ----------
NAVES = {
    "sidewinder": "Sidewinder", "eagle": "Eagle", "hauler": "Hauler", "adder": "Adder", "empire_eagle": "Imperial Eagle",
    "viper": "Viper Mk III", "cobramkiii": "Cobra Mk III", "viper_mkiv": "Viper Mk IV", "diamondback": "Diamondback Scout",
    "cobramkiv": "Cobra Mk IV", "cobramkv": "Cobra Mk V", "type6": "Type-6 Transporter", "dolphin": "Dolphin",
    "diamondbackxl": "Diamondback Explorer", "empire_courier": "Imperial Courier", "independant_trader": "Keelback",
    "asp_scout": "Asp Scout", "vulture": "Vulture", "asp": "Asp Explorer", "federation_dropship": "Federal Dropship",
    "type7": "Type-7 Transporter", "typex": "Alliance Chieftain", "federation_dropship_mkii": "Federal Assault Ship",
    "empire_trader": "Imperial Clipper", "typex_2": "Alliance Crusader", "typex_3": "Alliance Challenger",
    "federation_gunship": "Federal Gunship", "krait_light": "Krait Phantom", "krait_mkii": "Krait Mk II",
    "orca": "Orca", "ferdelance": "Fer-de-Lance", "mamba": "Mamba", "python": "Python", "python_nx": "Python Mk II",
    "type9": "Type-9 Heavy", "belugaliner": "Beluga Liner", "type9_military": "Type-10 Defender",
    "anaconda": "Anaconda", "federation_corvette": "Federal Corvette", "cutter": "Imperial Cutter",
    "type8": "Type-8 Transporter", "mandalay": "Mandalay", "corsair": "Corsair", "panthermkii": "Panther Clipper Mk II",
    "explorer_nx": "Caspian Explorer", "smallcombat01_nx": "Kestrel Mk II", "type11": "Type-11 Prospector",
    "lakonminer": "Type-11 Prospector",
}
ROL_ICO = {"carga": "📦", "minería": "⛏", "combate": "⚔", "exploración": "🔭", "pasajeros": "🧳", "multiusos": "🔧"}
FLOTA = {"naves": {}, "cmdr": "", "huella": "", "enviada": 0, "fuente": "", "falta": False, "error": "", "ult": None}
NO_ARMA = ("heatsink", "shieldbooster", "chafflauncher", "plasmapointdefence", "cloudscanner", "crimescanner",
           "cargoscanner", "xenoscanner", "electroniccountermeasure", "mrascanner", "mining", "minelauncher")


def flota_on():
    return bool(config.get_bool("cdsn_flota", default=False)) and bool(clave())


def roles():
    try:
        return json.loads(config.get_str("cdsn_roles", default="") or "{}")
    except Exception:
        return {}


def rol_de(lo):
    """Rol de una nave por su equipamiento (evento Loadout del diario)."""
    it = [str(m.get("Item") or "").lower() for m in lo.get("Modules") or []]
    armas = sum(1 for x in it if x.startswith("hpt_") and not any(n in x for n in NO_ARMA))
    mina = any("mining" in x or "minelauncher" in x for x in it) and any("refinery" in x for x in it)
    carga = int(lo.get("CargoCapacity") or 0)
    if mina:
        return "minería"
    if any("passengercabin" in x for x in it):
        return "pasajeros"
    if armas >= 3 and carga < 64:
        return "combate"
    if carga >= 100:
        return "carga"
    if any("fuelscoop" in x for x in it) and any("detailedsurfacescanner" in x for x in it) and armas <= 1:
        return "exploración"
    return "multiusos"


def flota_loadout(entry):
    sid = str(entry.get("ShipID"))
    R = roles()
    R[sid] = {"rol": rol_de(entry), "carga": int(entry.get("CargoCapacity") or 0),
              "salto": round(float(entry.get("MaxJumpRange") or 0), 1)}
    config.set("cdsn_roles", json.dumps(R))
    lo_guarda(sid, entry)   # v0.2.10: módulos de cada nave (para su ficha)
    n = FLOTA["naves"].setdefault(sid, {"id": sid})
    n.update(tipo=NAVES.get(str(entry.get("Ship") or "").lower(), entry.get("Ship") or "?"),
             nombre=entry.get("ShipName") or n.get("nombre") or "", sistema=E.get("sys") or n.get("sistema") or "",
             estacion=E.get("station") or "", actual=True)
    if "Hot" in entry:      # v0.3.6: solo para «Mis naves»; no se envía
        n["hot"] = bool(entry["Hot"])
    n.pop("llega", None)
    for x in FLOTA["naves"].values():
        if x is not n:
            x["actual"] = False
    flota_pide()


def en_camino(n):
    """v0.3.5: ¿la nave está en traslado y aún no ha llegado?"""
    return (n.get("llega") or 0) > time.time()


def sigue_en_camino(n):
    """Una lista nueva de naves no trae la hora de llegada: se conserva la que ya se sabía."""
    v = FLOTA["naves"].get(n["id"]) or {}
    if en_camino(v):
        n.update(sistema=v.get("sistema") or "", estacion=v.get("estacion") or "", llega=v["llega"])


def naves_llegan():
    ya = [n for n in list(FLOTA["naves"].values()) if n.get("llega") and not en_camino(n)]
    for n in ya:
        n.pop("llega", None)
    if ya:
        flota_pide()


def flota_stored(entry):
    """Evento StoredShips (al abrir el astillero): las naves guardadas, aquí y en otros sitios."""
    act = {k: v for k, v in FLOTA["naves"].items() if v.get("actual")}
    N = dict(act)
    for x in entry.get("ShipsHere") or []:
        sid = str(x.get("ShipID"))
        N[sid] = {"id": sid, "tipo": NAVES.get(str(x.get("ShipType") or "").lower(), x.get("ShipType") or "?"),
                  "nombre": x.get("Name") or "", "sistema": entry.get("StarSystem") or "", "estacion": entry.get("StationName") or "",
                  "valor": int(x.get("Value") or 0), "hot": bool(x.get("Hot"))}
    for x in entry.get("ShipsRemote") or []:
        sid = str(x.get("ShipID"))
        N[sid] = {"id": sid, "tipo": NAVES.get(str(x.get("ShipType") or "").lower(), x.get("ShipType") or "?"),
                  "nombre": x.get("Name") or "", "sistema": x.get("StarSystem") or ("en tránsito" if x.get("InTransit") else ""),
                  "estacion": "", "valor": int(x.get("Value") or 0), "hot": bool(x.get("Hot"))}
        if x.get("InTransit"):
            sigue_en_camino(N[sid])
    FLOTA["naves"], FLOTA["fuente"] = N, "astillero"
    flota_pide()


def cmdr_data(data, is_beta):
    """Datos de Frontier (CAPI) que EDMC descarga al atracar: la flota completa."""
    if is_beta:
        return None
    try:
        sh = data.get("ships") or {}
        sh = sh.values() if isinstance(sh, dict) else sh
        cur = str((data.get("ship") or {}).get("id"))
        N = {}
        for x in sh:
            sid = str(x.get("id"))
            N[sid] = {"id": sid, "tipo": NAVES.get(str(x.get("name") or "").lower(), x.get("name") or "?"),
                      "nombre": x.get("shipName") or (FLOTA["naves"].get(sid) or {}).get("nombre", ""), "sistema": (x.get("starsystem") or {}).get("name") or "",
                      "estacion": (x.get("station") or {}).get("name") or "",
                      "valor": int(((x.get("value") or {}).get("total")) or 0), "actual": sid == cur,
                      "hot": bool((FLOTA["naves"].get(sid) or {}).get("hot"))}
            if sid != cur:
                sigue_en_camino(N[sid])
        if N:
            FLOTA["naves"], FLOTA["fuente"] = N, "frontier"
            FLOTA["cmdr"] = (data.get("commander") or {}).get("name") or FLOTA["cmdr"]
            flota_pide()
    except Exception:
        logger.exception("CDSN: no se pudo leer la flota de los datos de Frontier")
    return None


def flota_pide():
    naves_guarda()
    if flota_on() and FLOTA["naves"] and FLOTA["cmdr"]:
        Q.put("flota")
    avisa()


def flota_datos():
    """La flota tal como se envía."""
    R = roles()
    naves = []
    for sid, n in sorted(list(FLOTA["naves"].items())):
        r, va = R.get(sid) or {}, en_camino(n)
        naves.append({"id": sid, "tipo": n.get("tipo", "?"), "nombre": n.get("nombre", ""),
                      "sistema": "en tránsito" if va else n.get("sistema", ""),
                      "estacion": f"camino de {n.get('sistema') or '?'}" if va else n.get("estacion", ""),
                      "valor": int(n.get("valor") or 0), "actual": bool(n.get("actual")),
                      "rol": r.get("rol", ""), "carga": int(r.get("carga") or 0), "salto": float(r.get("salto") or 0),
                      "pos": None if va else pos_de(n.get("sistema"))})
    return naves


def flota_envia(s):
    if not flota_on() or not FLOTA["naves"] or not FLOTA["cmdr"]:
        FLOTA.update(falta=False, error="")
        return
    naves = flota_datos()
    h = json.dumps(naves, sort_keys=True)
    if h == FLOTA["huella"] and time.time() - FLOTA["enviada"] < 86400:
        FLOTA.update(falta=False, error="")
        return
    FLOTA["falta"] = True
    if en_espera("flota"):
        return
    try:
        r = s.post(SERVIDOR + "/flota", json={"cmdr": FLOTA["cmdr"], "naves": naves}, headers={"X-CDSN-Clave": clave()}, timeout=20)
        comprueba(r)
        ESPERA.pop("flota", None)
        FLOTA.update(huella=h, enviada=time.time(), falta=False, error="", ult=(time.strftime("%H:%M"), naves))
        logger.info(f"CDSN: flota enviada ({len(naves)} naves)")
    except Exception as e:
        m = fallo("flota")
        FLOTA["error"] = f"{motivo(e)}, reintento en {m} min"      # v0.3.5: sale en el panel
        logger.warning(f"CDSN: no se pudo enviar la flota: {e}")
    avisa()



# ---------- v0.2.8: «Mis naves»: dónde está cada nave y a qué distancia (todo en el ordenador del CMDR) ----------
POS = {}          # {sistema en minúsculas: [x, y, z]}
POS_PEND = set()  # sistemas sin coordenadas, para preguntar a EDSM
POS_NO = {}       # {sistema: cuándo se preguntó a EDSM por última vez}
VENT = {}


def pos_carga():
    try:
        POS.update(json.loads(config.get_str("cdsn_pos", default="") or "{}"))
    except Exception:
        pass
    try:
        for n in json.loads(config.get_str("cdsn_naves", default="") or "[]"):
            FLOTA["naves"].setdefault(str(n.get("id")), n)
    except Exception:
        pass


def pos_guarda(sistema, p):
    if not sistema or not p:
        return
    POS[sistema.lower()] = [round(float(x), 3) for x in p][:3]
    if len(POS) > 3000:
        for k in list(POS)[:500]:
            POS.pop(k, None)
    config.set("cdsn_pos", json.dumps(POS))


def pos_de(sistema):
    if not sistema:
        return None
    p = POS.get(sistema.lower())
    if p:
        return p
    for n, x in ((D.get("F") or {}).get("sistemas") or {}).items():   # los sistemas de CDSN traen sus coordenadas
        if n.lower() == sistema.lower() and x.get("pos"):
            return x["pos"]
    if sistema != "en tránsito" and time.time() - POS_NO.get(sistema, 0) > 3600:
        POS_PEND.add(sistema)
    return None


def pos_edsm(s):
    """Coordenadas que faltan, preguntando a EDSM (de una en una, sin prisa)."""
    for n in list(POS_PEND)[:5]:
        POS_PEND.discard(n)
        POS_NO[n] = time.time()     # v0.3.5: si EDSM no lo sabe, no se le vuelve a preguntar hasta dentro de una hora
        try:
            r = s.get("https://www.edsm.net/api-v1/system", params={"systemName": n, "showCoordinates": 1}, timeout=15)
            c = (r.json() or {}).get("coords") if r.ok else None
            if c:
                pos_guarda(n, [c["x"], c["y"], c["z"]])
        except Exception as e:
            logger.debug(f"CDSN: EDSM sin coordenadas de {n}: {e}")
    avisa()


def naves_guarda():
    try:
        config.set("cdsn_naves", json.dumps(list(FLOTA["naves"].values())[:80]))
    except Exception:
        pass


def flota_cambio(ev, e):
    """Compras, ventas, cambios y traslados en el astillero."""
    N = FLOTA["naves"]
    if ev in ("ShipyardSell", "SellShipOnRebuy"):
        N.pop(str(e.get("SellShipID") or e.get("SellShipId")), None)
    elif ev == "ShipyardTransfer":
        sid = str(e.get("ShipID"))
        n = N.setdefault(sid, {"id": sid, "tipo": NAVES.get(str(e.get("ShipType") or "").lower(), e.get("ShipType") or "?")})
        n.update(sistema=E.get("sys") or n.get("sistema"), estacion=E.get("station") or "",
                 llega=epoca(e) + int(e.get("TransferTime") or 0))      # v0.3.5: hasta esa hora está en camino
    elif ev == "ShipyardSwap":
        v = N.get(str(e.get("StoreShipID")))
        if v:
            v.update(sistema=E.get("sys") or v.get("sistema"), estacion=E.get("station") or "", actual=False)
            v.pop("llega", None)
    elif ev == "ShipyardBuy" and e.get("SellShipID"):
        N.pop(str(e.get("SellShipID")), None)
    flota_pide()


def hot_evento(ev, e, state):
    """v0.3.6: delitos de la nave que llevas. De las guardadas lo dice el astillero (StoredShips)."""
    if ev == "CommitCrime" and e.get("Bounty") and not (state or {}).get("OnFoot"):
        n, v = next((x for x in FLOTA["naves"].values() if x.get("actual")), None), True
    elif ev == "PayBounties" and e.get("AllFines"):
        n, v = FLOTA["naves"].get(str(e.get("ShipID"))), False
    else:
        return
    if n and bool(n.get("hot")) != v:
        n["hot"] = v
        naves_guarda()
        avisa()


def dist(sistema):
    a, b = E.get("pos"), pos_de(sistema)
    if not a or not b:
        return None
    return math.dist(a, b)


def llegada(n):
    """(«llega 18:42», «en 35 min»), en la hora del ordenador."""
    m = max(1, math.ceil((n["llega"] - time.time()) / 60))
    return f"llega {time.strftime('%H:%M', time.localtime(n['llega']))}", f"en {m // 60} h {m % 60} min" if m >= 60 else f"en {m} min"


ORDEN = {"col": "dist", "desc": False}      # v0.3.6: se recuerda mientras EDMC esté abierto
COLS = (("nave", "Nave", 190, "w"), ("rol", "Rol", 100, "w"), ("carga", "Carga", 70, "e"),
        ("salto", "Salto", 70, "e"), ("donde", "Dónde", 160, "w"), ("dist", "Distancia", 90, "e"))
TODOS, SIN_ROL, CON_DEL = "todos los roles", "sin rol aún", "con delitos"


def valor_nave(sid, n):
    """Valor en créditos (0 si no se sabe). El de la nave que llevas, de su último equipamiento."""
    lo = LO.get(sid) or {}
    h, m = int(lo.get("HullValue") or 0), int(lo.get("ModulesValue") or 0)
    if h and m and (n.get("actual") or not n.get("valor")):
        return h + m
    return int(n.get("valor") or 0)


def sitio_nave(n):
    """(sistema, estación): la que llevas está donde estés tú."""
    if n.get("actual") and E.get("sys"):
        return E["sys"], E.get("station") or ""
    return n.get("sistema") or "", n.get("estacion") or ""


def nombre_nave(n):
    return (n.get("tipo") or "?") + (f" «{n['nombre']}»" if n.get("nombre") else "")


def ly_txt(d):
    return f"{d:,.1f} ly".replace(",", "X").replace(".", ",").replace("X", ".")


def ventana():
    """Abre (o trae delante) la ventana «Mis naves»."""
    w = VENT.get("w")
    if w is not None:
        try:
            w.deiconify()
            w.lift()
            ventana_pinta()
            return
        except Exception:
            VENT.clear()
    w = tk.Toplevel(UI["frame"])
    w.title("CDSN · Mis naves")
    w.configure(bg="#0a0a0a")
    w.geometry("780x580")
    st = ttk.Style(w)
    st.configure("CDSN.Treeview", background="#0a0a0a", fieldbackground="#0a0a0a", foreground="#ff8c00", rowheight=20)
    st.configure("CDSN.Treeview.Heading", background="#1a1206", foreground="#b06000")
    st.map("CDSN.Treeview", background=[("selected", "#3a2a10")], foreground=[("selected", "#ffd228")])
    VENT["tit"] = tk.Label(w, text="", anchor="w", bg="#0a0a0a", fg="#ff8c00", font=("TkDefaultFont", 9, "bold"))
    VENT["tit"].pack(fill="x", padx=8, pady=(6, 2))
    # v0.3.6: «¿Qué nave uso?»
    VENT["que"] = tk.Frame(w, bg="#14100a")
    VENT["que"].pack(fill="x", padx=8, pady=(2, 4))
    # v0.3.6: buscador y filtro por rol
    b = tk.Frame(w, bg="#0a0a0a")
    b.pack(fill="x", padx=8, pady=(0, 4))
    VENT["busca"], VENT["rol"] = tk.StringVar(w), tk.StringVar(w, value=TODOS)
    tk.Label(b, text="Buscar:", bg="#0a0a0a", fg="#9a8a6a").pack(side="left")
    en = tk.Entry(b, textvariable=VENT["busca"], width=24, bg="#1a1206", fg="#ffd228", insertbackground="#ffd228", relief="flat")
    en.pack(side="left", padx=(4, 10), ipady=2)
    en.bind("<Escape>", lambda e: VENT["busca"].set(""))
    om = tk.OptionMenu(b, VENT["rol"], TODOS, *ROL_ICO, SIN_ROL, CON_DEL)
    om.configure(bg="#1a1206", fg="#ff8c00", activebackground="#3a2a10", activeforeground="#ffd228", relief="flat", highlightthickness=0)
    om["menu"].configure(bg="#1a1206", fg="#ff8c00", activebackground="#3a2a10", activeforeground="#ffd228")
    om.pack(side="left")
    VENT["cuenta"] = tk.Label(b, text="", bg="#0a0a0a", fg="#9a8a6a")
    VENT["cuenta"].pack(side="left", padx=10)
    VENT["nota"] = tk.Label(w, text="", anchor="w", justify="left", wraplength=730, bg="#0a0a0a", fg="#9a8a6a")
    VENT["nota"].pack(side="bottom", fill="x", padx=8, pady=(0, 6))
    t = ttk.Treeview(w, columns=[c[0] for c in COLS], show="headings", style="CDSN.Treeview", selectmode="browse")
    for c, txt, an, al in COLS:
        t.heading(c, text=txt, command=lambda c=c: ordena_por(c))
        t.column(c, width=an, anchor=al, stretch=c in ("nave", "donde"))
    t.tag_configure("aqui", foreground="#5adc78")
    t.tag_configure("sin", foreground="#9a8a6a")
    t.tag_configure("hot", foreground="#ff5a46")
    t.bind("<Double-1>", lambda e: ficha(t.identify_row(e.y)))   # v0.2.10: ficha con los módulos
    sb = ttk.Scrollbar(w, orient="vertical", command=t.yview)
    t.configure(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y")
    t.pack(fill="both", expand=True, padx=(8, 0), pady=(0, 4))
    VENT.update(w=w, t=t)
    for v in ("busca", "rol"):
        VENT[v].trace_add("write", lambda *a: ventana_pinta(True))
    w.protocol("WM_DELETE_WINDOW", lambda: (w.destroy(), VENT.clear()))
    ventana_pinta()


def ordena_por(c):
    """Pulsar una columna: ordena por ella; pulsarla otra vez, al revés. Carga y salto empiezan por lo más alto."""
    ORDEN.update(desc=not ORDEN["desc"] if ORDEN["col"] == c else c in ("carga", "salto"), col=c)
    ventana_pinta(True)


def ventana_filas():
    """Todas las naves, con lo que se enseña y las claves para ordenar."""
    R, filas = roles(), []
    for sid, n in list(FLOTA["naves"].items()):
        r, va = R.get(sid) or {}, en_camino(n)
        sis, est = sitio_nave(n)
        d = 0.0 if n.get("actual") else dist(sis)
        rol, donde = r.get("rol") or "", (sis or "?") + (f" · {est}" if est else "")
        filas.append({"id": sid, "n": n, "rol": rol, "carga": int(r.get("carga") or 0), "salto": r.get("salto"), "d": d, "va": va,
                      "donde": donde, "valor": valor_nave(sid, n), "hot": bool(n.get("hot")),
                      "k": {"nave": L.llano(nombre_nave(n)), "rol": L.llano(rol) or None, "carga": int(r.get("carga") or 0) or None,
                            "salto": r.get("salto") or None, "donde": L.llano(donde) if sis else None, "dist": d}})
    return filas


def ventana_pinta(arriba=False):
    """arriba=True: ha cambiado el filtro o el orden, así que se vuelve al principio de la lista."""
    t = VENT.get("t")
    if t is None:
        return
    todas = ventana_filas()
    busca, frol = VENT["busca"].get(), VENT["rol"].get()
    filas = [f for f in todas if L.casa(busca, nombre_nave(f["n"]), f["rol"], f["donde"])
             and (frol == TODOS or (f["hot"] if frol == CON_DEL else not f["rol"] if frol == SIN_ROL else f["rol"] == frol))]
    filas = L.ordena(filas, ORDEN["col"], ORDEN["desc"])
    for c, txt, _, _ in COLS:
        t.heading(c, text=txt + ((" ▼" if ORDEN["desc"] else " ▲") if ORDEN["col"] == c else ""))
    sel, y = t.selection(), t.yview()[0]
    t.delete(*t.get_children())
    for f in filas:
        n, d, va, rol, donde = f["n"], f["d"], f["va"], f["rol"], f["donde"]
        if va:
            donde = f"➤ {llegada(n)[0]} · {donde}"
        aqui_ya = n.get("actual") or (d is not None and d < 0.01 and not va)
        tag = "hot" if f["hot"] else "aqui" if aqui_ya else ("sin" if d is None else "")
        t.insert("", "end", iid=f["id"], tags=(tag,), values=(
            seguro(("★ " if n.get("actual") else "") + ("⚠ " if f["hot"] else "") + nombre_nave(n)),
            seguro((ROL_ICO.get(rol, "") + " " + rol).strip() if rol else SIN_ROL),
            f"{f['carga']} t" if f["carga"] else "—",
            f"{f['salto']:.1f} ly".replace(".", ",") if f["salto"] else "—",
            seguro(donde),
            "aquí" if aqui_ya else llegada(n)[1] if va else (ly_txt(d) if d is not None else "—")))
    sel = [i for i in sel if t.exists(i)]
    if sel:
        t.selection_set(sel)
    t.yview_moveto(0 if arriba else y)
    N, total, sin = len(todas), sum(f["valor"] for f in todas), sum(1 for f in todas if not f["valor"])
    VENT["tit"]["text"] = f"Estás en {E.get('sys') or '?'} · {N} nave{'s' if N != 1 else ''}" + (
        f" · valor de la flota: {cr(total)}" + (f" (sin contar {sin} de valor desconocido)" if sin else "") if total else "")
    VENT["cuenta"]["text"] = f"{len(filas)} de {N}" if len(filas) != N else ""
    VENT["nota"]["text"] = ("★ = la nave en la que vas. ⚠ = con delitos pendientes, según la última vez que abriste el astillero. "
                            "Pulsa una columna para ordenar. Doble clic en una nave: sus módulos. "
                            "La lista se completa al atracar y al abrir el astillero; el rol, al usar cada nave con el plugin puesto." if todas else
                            "Aún no hay naves: atraca en una estación (o abre el astillero) con EDMC abierto.")
    que_pinta(todas)
    if POS_PEND:
        Q.put("coords")


def que_lineas(filas):
    """v0.3.6: «¿Qué nave uso?»: [(texto, tono, id de la nave o None)]."""
    if not D.get("F") or not D.get("A"):
        return [("Cargando las alertas de CDSN…", "mu", None)]
    por = {f["id"]: f for f in filas}
    A = L.que_nave(D, [{"id": f["id"], "rol": f["rol"], "carga": f["carga"], "valor": f["valor"],
                        "pos": E.get("pos") if f["n"].get("actual") else pos_de(sitio_nave(f["n"])[0])} for f in filas], E.get("pos"))
    o = []
    for a in A:
        o.append((f"{a['tit']} · {a['sys']}" + ("" if a["ly"] is None else " · estás aquí" if a["ly"] < 0.01 else f" · a {ly_txt(a['ly'])} de ti"),
                  {"gr": "bad", "fa": "ok"}.get(a["tono"], "am"), None))
        para = "combate" if a["guerra"] else "misiones y comercio"
        f = por.get(a["nave"])
        if not f:
            o.append((f"    Para {para}: no sé de ninguna nave tuya adecuada" + (
                " (hay naves sin rol: úsalas una vez con el plugin puesto)" if any(not x["rol"] for x in filas) else ""), "mu", None))
            continue
        n = f["n"]
        o.append((f"    ➜ Para {para}: {nombre_nave(n)} · " + (
            "ya vas en ella" if n.get("actual") else f"{llegada(n)[0]} a {f['donde']}" if f["va"] else f"está en {f['donde']}")
            + (" · ya en el sistema" if a["nave_ly"] < 0.05 else f" · a {ly_txt(a['nave_ly'])} de la alerta") + (" · ⚠ con delitos" if f["hot"] else ""), "", f["id"]))
    return o or [("Ahora no hay alertas de CDSN en las que haga falta una nave.", "mu", None)]


def que_pinta(filas):
    q = VENT["que"]
    li = que_lineas(filas) if filas else []
    if li == VENT.get("que_ult"):
        return
    VENT["que_ult"] = li
    for x in q.winfo_children():
        x.destroy()
    tk.Label(q, text="¿Qué nave uso?" if li else "", anchor="w", bg="#14100a", fg="#ffd228", font=("TkDefaultFont", 9, "bold")).pack(fill="x", padx=6)
    for txt, tono, sid in li:
        lb = tk.Label(q, text="    " * txt.startswith("    ") + seguro(txt), anchor="w", justify="left", wraplength=720,
                      bg="#14100a", fg=COLORES.get(tono, "#ff8c00"), cursor="hand2" if sid else "")
        lb.pack(fill="x", padx=6)
        if sid:
            lb.bind("<Button-1>", lambda e, sid=sid: que_elige(sid))


def que_elige(sid):
    """Pulsar la nave propuesta: la marca en la lista (quitando el filtro si la tapa)."""
    t = VENT["t"]
    if not t.exists(sid):
        VENT["busca"].set("")
        VENT["rol"].set(TODOS)
    if t.exists(sid):
        t.selection_set(sid)
        t.see(sid)


# ---------- v0.2.9: «estoy instalado» (una vez al arrancar y cada 24 h; solo con clave puesta) ----------
HOLA = {"t": 0}


def hola_pide():
    if clave() and FLOTA.get("cmdr") and time.time() - HOLA["t"] > 86400 and not en_espera("hola"):
        HOLA["t"] = time.time()
        Q.put("hola")


def hola_datos():
    return {"cmdr": FLOTA["cmdr"], "version": VERSION, "compartir": compartiendo(),
            "flota": bool(config.get_bool("cdsn_flota", default=False))}


def hola(s):
    try:
        r = s.post(SERVIDOR + "/hola", json=hola_datos(), headers={"X-CDSN-Clave": clave()}, timeout=20)
        ESPERA.pop("hola", None)
        HOLA["ult"] = time.strftime("%H:%M") if r.ok else ""
        logger.info(f"CDSN: aviso de instalación ({r.status_code})")
    except Exception as e:
        HOLA["t"] = 0      # se reintenta más tarde
        fallo("hola")
        logger.debug(f"CDSN: no se pudo avisar de la instalación: {e}")



# ---------- v0.3.5: «Ver qué se envía»: las últimas acciones y la flota, tal como salen del ordenador ----------
VENV = {}


def envios_texto():
    """[(texto, estilo)] de la ventana. La clave nunca se enseña."""
    comp, con_clave = compartiendo(), bool(clave())
    o = [("LO QUE HACES POR CDSN\n", "h")]
    if not comp:
        o.append(("«Compartir» está DESACTIVADO: no se envía nada. Abajo ves lo que se enviaría.\n", "ok"))
    elif not con_clave:
        o.append(("Falta la clave de escuadrón: no se envía nada hasta que la pongas en Ajustes → CDSN.\n", "am"))
    else:
        o.append((f"«Compartir» está ACTIVADO. Pendientes de enviar: {len(PEND)}.\n", "ok"))
    if E.get("envio") and comp:
        o.append((f"Último envío: {E['envio']}\n", "mu"))
    U = list(ULT)[::-1]
    if not U:
        o.append(("\nDesde que abriste EDMC no has hecho nada a favor de CDSN que se pueda enviar.\n", "mu"))
    for x in U:
        a = x["a"]
        est, tono = {"no": ("NO enviada", "mu"), "pend": ("pendiente", "am")}.get(x["est"], (f"enviada {x['est']}", "ok"))
        o.append((f"\n{time.strftime('%d/%m %H:%M', time.localtime(a.get('t') or 0))} · {L.TIPO_NOM.get(a.get('tipo'), a.get('tipo'))}", ""))
        o.append((f"  [{est}]\n", tono))
        o.append((f"  CMDR {a.get('cmdr')} · {' / '.join(z for z in (a.get('sistema'), a.get('estacion')) if z) or 'sin sitio'}"
                  f" · {L.mil(a.get('valor') or 0)} cr · influencia {a.get('inf') or 0}" + (f" · {a['detalle']}" if a.get("detalle") else "") + "\n", "mu"))
        o.append((f"  huella (para no contarla dos veces): {a.get('huella')}\n", "mu"))
    o.append(("\nTU FLOTA\n", "h"))
    if FLOTA["ult"] and flota_on():
        hora, naves = FLOTA["ult"]
        o.append((f"Último envío: {hora} · {len(naves)} naves\n", "ok"))
    else:
        naves = flota_datos()
        if flota_on():
            o.append(("Aún no se ha enviado desde que abriste EDMC. Esto es lo que se enviará.\n", "am"))
        elif config.get_bool("cdsn_flota", default=False):
            o.append(("Falta la clave de escuadrón: no se envía. Esto es lo que se enviaría.\n", "am"))
        else:
            o.append(("«Compartir mi flota» está DESACTIVADO: no se envía. Esto es lo que se enviaría.\n", "ok"))
    if FLOTA["error"] and flota_on():
        o.append((f"✗ El último intento falló: {FLOTA['error']}\n", "bad"))
    for n in naves:
        o.append((f"  {'★ ' if n['actual'] else ''}{n['tipo']}" + (f" «{n['nombre']}»" if n["nombre"] else "")
                  + f" (n.º {n['id']}) · {' / '.join(z for z in (n['sistema'], n['estacion']) if z) or '?'}"
                  f" · {n['rol'] or 'sin rol'} · {n['carga']} t · {c_salto(n['salto'])} · {L.mil(n['valor'])} cr"
                  + (f" · coordenadas {' / '.join(L.c1(c) for c in n['pos'])}" if n["pos"] else "") + "\n", "mu"))
    o.append(("\nAVISO DIARIO DE INSTALACIÓN\n", "h"))
    if con_clave:
        h = hola_datos()
        o.append((("Enviado a las " + HOLA["ult"] if HOLA.get("ult") else "Se envía una vez al día, por tener la clave puesta")
                  + f": CMDR {h['cmdr'] or '?'} · versión {h['version']} · compartir {'sí' if h['compartir'] else 'no'}"
                  f" · flota {'sí' if h['flota'] else 'no'}\n", "mu"))
    else:
        o.append(("Sin clave puesta no se envía.\n", "mu"))
    o.append(("\nADEMÁS\n", "h"))
    o.append(("Con cada envío va tu clave, para que el servidor lo acepte. A EDSM se le pregunta, solo por el nombre del sistema, "
              "por las coordenadas que faltan de los sistemas donde tienes naves. De GitHub solo se descargan datos.\n", "mu"))
    return o


def c_salto(x):
    return f"{L.c1(x)} ly"


def envios():
    """Abre (o trae delante) la ventana «Ver qué se envía»."""
    w = VENV.get("w")
    if w is not None:
        try:
            w.deiconify()
            w.lift()
            envios_pinta()
            return
        except Exception:
            VENV.clear()
    w = tk.Toplevel(UI["frame"])
    w.title("CDSN · Qué se envía")
    w.configure(bg="#0a0a0a")
    w.geometry("680x480")
    tx = tk.Text(w, bg="#0a0a0a", fg="#ff8c00", relief="flat", wrap="word", font=("Consolas", 10), padx=10, pady=8, cursor="arrow")
    sb = ttk.Scrollbar(w, orient="vertical", command=tx.yview)
    tx.configure(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y")
    tx.pack(fill="both", expand=True)
    tx.tag_configure("h", foreground="#ffd228", font=("Consolas", 12, "bold"))
    for k, c in COLORES.items():
        tx.tag_configure(k, foreground=c)
    VENV.update(w=w, tx=tx)
    w.protocol("WM_DELETE_WINDOW", lambda: (w.destroy(), VENV.clear()))
    envios_pinta()


def envios_pinta():
    tx = VENV.get("tx")
    if tx is None:
        return
    o = envios_texto()
    if o == VENV.get("antes"):       # sin cambios: no se mueve lo que el CMDR está leyendo
        return
    VENV["antes"], y = o, tx.yview()[0]
    tx.configure(state="normal")
    tx.delete("1.0", "end")
    for t, tag in o:
        for a, b in SIMB.items():
            t = t.replace(a, b)
        tx.insert("end", "".join(c for c in t if ord(c) < 0x10000), (tag,) if tag else ())
    tx.configure(state="disabled")
    tx.yview_moveto(y)



# ---------- v0.3.5: lo de hoy, recompensas sin cobrar y misiones de CDSN (solo en este ordenador, no se envía) ----------
# sesion.json: {CMDR: {"dia", "mis", "inf", "cr", "bajas", "rec": {"pie": [n, cr], "nave": [n, cr]}, "misiones": {id: [nombre, t]}}}
SES_FICH = os.path.join(DIR, "sesion.json")
SES = {}
AVISO_DURA = 10 * 60


def ses_carga():
    try:
        with open(SES_FICH, encoding="utf-8") as f:
            d = json.load(f)
        SES.update({k: v for k, v in d.items() if isinstance(v, dict)})
    except OSError:
        pass
    except Exception as e:
        logger.warning(f"CDSN: sesion.json no se puede leer: {e}")


def ses_de(cmdr):
    return SES.setdefault(cmdr or "?", {})


def dia_de(t):
    return time.strftime("%Y-%m-%d", time.gmtime(t))      # el día del juego (UTC), como la web


def ses_suma(cmdr, tipo, valor, inf, entry):
    y, dia = ses_de(cmdr), dia_de(epoca(entry))
    if y.get("dia") != dia:
        y.update(dia=dia, mis=0, inf=0, cr=0, bajas=0)
    if tipo == "zc":
        y["bajas"] += 1             # sus créditos se cuentan al cobrar los bonos
    else:
        y["cr"] += int(valor or 0)
        y["inf"] += int(inf or 0)
        y["mis"] += tipo == "mision"
    guarda_json(SES_FICH, SES)


def rec_total(y):
    R = y.get("rec") or {}
    return [sum((R.get(m) or [0, 0])[i] for m in ("pie", "nave")) for i in (0, 1)]


def pon_aviso(txt, tono):
    E["aviso"] = (f"⚠ {txt}", "bad" if tono == "gr" else "am", time.time() + AVISO_DURA)
    ov_bloque("env", [(f"⚠ {txt}", tono, 1 if tono == "gr" else 0, "normal")], ttl=15)


def local_evento(cmdr, entry, state):
    """Recompensas de CDSN sin cobrar y avisos de «esto nos perjudica». Devuelve True si hay que repintar."""
    ev, y = entry.get("event"), ses_de(cmdr)
    if ev == "Bounty":
        v = L.recompensa_cdsn(entry)
        if not v:
            return False
        b = y.setdefault("rec", {}).setdefault("pie" if (state or {}).get("OnFoot") else "nave", [0, 0])
        b[0] += 1
        b[1] += v
    elif ev == "RedeemVoucher" and str(entry.get("Type") or "").lower() == "bounty":
        if not y.get("rec") or L.FAC not in [f.get("Faction") for f in entry.get("Factions") or [entry]]:
            return False
        y["rec"] = {}               # las de una facción se cobran todas juntas
    elif ev == "Died" and not (state or {}).get("OnFoot"):
        if not (y.get("rec") or {}).get("nave"):
            return False
        y["rec"].pop("nave")        # como los bonos: con la nave se pierden las ganadas en ella
    elif ev == "MissionAccepted":
        if entry.get("Faction") != L.FAC:
            return False
        y.setdefault("misiones", {})[str(entry.get("MissionID"))] = [entry.get("LocalisedName") or entry.get("Name") or "", epoca(entry)]
    elif ev in ("MissionCompleted", "MissionFailed", "MissionAbandoned"):
        m = (y.get("misiones") or {}).pop(str(entry.get("MissionID")), None)
        if not m:
            return False
        if ev != "MissionCompleted":
            pon_aviso(f"Esto nos perjudica: misión de CDSN {'fallada' if ev == 'MissionFailed' else 'abandonada'}"
                      + (f" («{L.corta(m[0], 60)}»)" if m[0] else ""), "gr")
    elif ev == "Missions":          # al entrar al juego: se olvidan las que ya no están en la lista
        ids = {str(x.get("MissionID")) for k in ("Active", "Failed", "Complete") for x in entry.get(k) or []}
        viejas = [i for i in y.get("misiones") or {} if i not in ids]
        if not viejas:
            return False
        for i in viejas:
            y["misiones"].pop(i)
    elif ev == "CommitCrime" and entry.get("Faction") == L.FAC:
        pon_aviso(*L.aviso_delito(entry))
        return True
    else:
        return False
    guarda_json(SES_FICH, SES)
    return True


def extras():
    """Líneas del panel que no dependen del sitio: [(texto, color)]."""
    y, o = SES.get(FLOTA["cmdr"]) or {}, []
    av = E.get("aviso")
    if av and time.time() < av[2]:
        o.append(av[:2])
    n, cr = rec_total(y)
    if n:
        o.append(L.linea_recompensas(D.get("F"), E, n, cr))
    if y.get("dia") == dia_de(time.time()):
        o.append((L.linea_hoy(y), "ok"))
    if config.get_bool("cdsn_flota", default=False):
        if not clave():
            o.append(("✗ Flota: falta la clave de escuadrón", "bad"))
        elif FLOTA["error"]:
            o.append((f"✗ Flota sin enviar: {FLOTA['error']}", "bad"))
    return o


# ---------- v0.2.10: ficha de cada nave con sus módulos (doble clic en «Mis naves») ----------
LO_FICH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "naves.json")
LO = {}
COSM = ("paintjob", "decal", "nameplate", "bobble", "voicepack", "weaponcustomisation", "enginecustomisation", "shipkit",
        "planetapproachsuite", "codexscanner", "stellarbodydiscoveryscanner", "modularcargobaydoor", "string_lights",
        "cockpit", "cargobaydoor", "buggybay_nameplate")
NUCLEO = {"Armour": "Blindaje", "PowerPlant": "Planta de energía", "MainEngines": "Propulsores", "FrameShiftDrive": "Motor de salto",
          "LifeSupport": "Soporte vital", "PowerDistributor": "Distribuidor", "Radar": "Sensores", "FuelTank": "Depósito"}
MOD = {
    "pulselaser": "Láser de pulsos", "burstlaser": "Láser de ráfaga", "beamlaser": "Láser de haz", "multicannon": "Multicañón",
    "cannon": "Cañón", "slugshot": "Escopeta de fragmentación", "plasmaaccelerator": "Acelerador de plasma", "railgun": "Cañón de riel",
    "dumbfiremissilerack": "Misiles sin guía", "basicmissilerack": "Misiles guiados", "minelauncher": "Lanzaminas",
    "mininglaser": "Láser de minería", "mining_abrblstr": "Desintegrador abrasivo", "mining_seismchrgwarhd": "Lanzador de cargas sísmicas",
    "mining_subsurfdispmisle": "Misil de desplazamiento subsuperficial", "advancedtorppylon": "Torpedos", "flakmortar": "Lanzador de metralla",
    "flechettelauncher": "Lanzador de dardos", "atdumbfiremissile": "Misiles AX", "atmulticannon": "Multicañón AX", "guardian": "Arma guardiana",
    "shieldbooster": "Potenciador de escudo", "heatsinklauncher": "Disipador de calor", "chafflauncher": "Señuelos (chaff)",
    "plasmapointdefence": "Defensa antimisiles", "electroniccountermeasure": "Contramedidas electrónicas", "mrascanner": "Escáner de anillo",
    "cloudscanner": "Escáner de estela", "crimescanner": "Escáner de delitos", "cargoscanner": "Escáner de carga", "xenoscanner": "Escáner xeno",
    "cargorack": "Bodega", "shieldgenerator": "Generador de escudo", "fuelscoop": "Recolector de combustible", "refinery": "Refinería",
    "dronecontrol_collection": "Drones de recogida", "dronecontrol_prospector": "Drones de prospección", "dronecontrol_repair": "Drones de reparación",
    "dronecontrol_fueltransfer": "Drones de combustible", "dronecontrol_resourcesiphon": "Drones de extracción", "dronecontrol_decontamination": "Drones de descontaminación",
    "dronecontrol_recon": "Drones de reconocimiento", "dronecontrol_unkvesselresearch": "Drones de investigación",
    "detailedsurfacescanner": "Escáner de superficie", "dockingcomputer": "Ordenador de atraque", "supercruiseassist": "Asistente de supercrucero",
    "fuelscoop": "Recolector de combustible", "hullreinforcement": "Refuerzo de casco", "modulereinforcement": "Refuerzo de módulos",
    "fsdinterdictor": "Interdictor", "passengercabin": "Cabina de pasajeros", "buggybay": "Hangar de vehículos", "fighterbay": "Hangar de cazas",
    "repairer": "Unidad de reparación", "guardianfsdbooster": "Impulsor de salto guardián", "guardianshieldreinforcement": "Refuerzo de escudo guardián",
    "guardianhullreinforcement": "Refuerzo de casco guardián", "guardianmodulereinforcement": "Refuerzo de módulos guardián",
    "shieldcellbank": "Celdas de escudo", "corrosionproofcargorack": "Bodega anticorrosión", "metaalloyhullreinforcement": "Refuerzo de metaaleación",
    "multidronecontrol": "Controlador multidron",
}
TAM = {"tiny": 0, "small": 1, "medium": 2, "large": 3, "huge": 4}
MONT = {"fixed": "fijo", "gimbal": "cardán", "turret": "torreta"}
LETRA = {"1": "E", "2": "D", "3": "C", "4": "B", "5": "A"}
RECETA = {"Efficient": "Eficiente", "LongRange": "Largo alcance", "ShortRange": "Corto alcance", "Overcharged": "Sobrecargado",
          "HighCapacity": "Alta capacidad", "RapidFire": "Disparo rápido", "Sturdy": "Robusto", "LightWeight": "Ligero",
          "Focused": "Enfocado", "DoubleShot": "Doble disparo", "Resistive": "Resistente", "HeavyDuty": "Reforzado", "Reinforced": "Reforzado",
          "Thermic": "Térmico", "Kinetic": "Cinético", "Explosive": "Explosivo", "Armoured": "Blindado", "LowEmissions": "Bajas emisiones",
          "Dirty": "Sucios", "Tuned": "Ajustados", "Clean": "Limpios", "EngineFocused": "Recarga de motores", "WeaponFocused": "Recarga de armas",
          "SystemFocused": "Recarga de sistemas", "ChargeEnhanced": "Carga mejorada", "Shielded": "Protegido", "Expanded": "Ampliado",
          "FastScan": "Escaneo rápido", "WideAngle": "Gran angular", "Ammo": "Munición", "FastCharge": "Carga rápida", "Kinetic_Resistant": "Resistencia cinética",
          "Thermic_Resistant": "Resistencia térmica", "Explosive_Resistant": "Resistencia explosiva", "Blast_Resistant": "Resistencia explosiva",
          "HeavyDutyPlus": "Muy reforzado", "Boosted": "Sobrecargada", "Hiccups": "Fiable"}


def lo_falta(state):
    sid = (state or {}).get("ShipID")
    return sid is not None and bool(state.get("Modules")) and str(sid) not in LO


def lo_estado(state, entry):
    """Un Loadout hecho con el estado de EDMC (cuando el juego ya mandó el suyo antes de abrir EDMC)."""
    M = state.get("Modules") or {}
    return {"timestamp": entry.get("timestamp") or time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "event": "Loadout",
            "Ship": state.get("ShipType") or "", "ShipID": state.get("ShipID"), "ShipName": state.get("ShipName") or "",
            "ShipIdent": state.get("ShipIdent") or "", "HullValue": state.get("HullValue") or 0,
            "ModulesValue": state.get("ModulesValue") or 0, "Rebuy": state.get("Rebuy") or 0,
            "CargoCapacity": state.get("CargoCapacity") or 0, "MaxJumpRange": 0,
            "Modules": list(M.values()) if isinstance(M, dict) else list(M)}


def lo_carga():
    try:
        with open(LO_FICH, encoding="utf-8") as f:
            LO.update(json.load(f))
    except Exception:
        pass


def lo_guarda(sid, entry):
    LO[str(sid)] = dict(entry)
    try:
        tmp = LO_FICH + ".nuevo"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(LO, f, ensure_ascii=False)
        os.replace(tmp, LO_FICH)
    except Exception as e:
        logger.warning(f"CDSN: no se pudo guardar naves.json: {e}")


def legible(c):
    c = re.sub(r"([a-z])([A-Z])", r"\1 \2", c).replace("_", " ").strip()
    return c[:1].upper() + c[1:].lower() if c else ""


def nombre_mod(item):
    it = str(item or "").lower()
    m = re.match(r"hpt_(.+?)_(fixed|gimbal|turret)_(tiny|small|medium|large|huge)", it)
    if m:
        base = MOD.get(m.group(1)) or next((v for k, v in MOD.items() if m.group(1).startswith(k)), legible(m.group(1)))
        return f"{base} {TAM[m.group(3)]} {MONT[m.group(2)]}"
    m = re.match(r"(?:hpt|int)_(.+?)_size(\d+)_class(\d)", it)
    if m:
        k = m.group(1)
        base = MOD.get(k) or next((v for kk, v in MOD.items() if k.startswith(kk)), legible(k))
        return f"{base} {m.group(2)}{LETRA.get(m.group(3), '?')}"
    k = re.sub(r"^(hpt|int)_", "", it)
    return MOD.get(k) or next((v for kk, v in MOD.items() if k.startswith(kk)), legible(k))


def ingenieria(m):
    g = m.get("Engineering") or {}
    if not g:
        return ""
    bp = str(g.get("BlueprintName") or "").split("_", 1)[-1]
    rec = RECETA.get(bp) or RECETA.get(bp.split("_")[0]) or legible(bp)
    exp = g.get("ExperimentalEffect_Localised") or ""
    return f"G{g.get('Level', '?')} {rec}" + (f" · {exp}" if exp else "")


def grupo_slot(slot, item):
    sl, it = str(slot or ""), str(item or "").lower()
    if any(c in it for c in COSM) or sl in ("ShipName0", "ShipName1", "ShipID0", "ShipID1", "PlanetaryApproachSuite", "CargoHatch",
                                             "DataLinkScanner", "CodexScanner", "DiscoveryScanner", "ShipCockpit", "VesselVoice", "WeaponColour", "EngineColour"):
        return None
    if sl in NUCLEO:
        return "nucleo"
    if sl.startswith("TinyHardpoint"):
        return "util"
    if "Hardpoint" in sl:
        return "armas"
    return "int"


def modulos(lo):
    """{grupo: [(texto, ingeniería, veces)]} con los módulos iguales juntos."""
    G = {"armas": [], "util": [], "nucleo": [], "int": []}
    for m in lo.get("Modules") or []:
        g = grupo_slot(m.get("Slot"), m.get("Item"))
        if not g:
            continue
        txt = nombre_mod(m.get("Item"))
        if g == "nucleo":
            it = str(m.get("Item")).lower()
            sc = re.search(r"size(\d+)_class(\d)", it)
            if sc:
                txt = f"{NUCLEO[m['Slot']]} {sc.group(1)}{LETRA.get(sc.group(2), '?')}"
            elif m["Slot"] == "Armour":
                gr = {"grade1": "ligero", "grade2": "reforzado", "grade3": "militar", "mirrored": "reflectante", "reactive": "reactivo"}
                txt = "Blindaje " + next((v for k, v in gr.items() if k in it), "")
            else:
                txt = NUCLEO[m["Slot"]]
            if "overcharge" in it:
                txt += " SCO"
            if "guardianpowerplant" in it or "guardianpowerdistributor" in it:
                txt += " guardián"
        if "cargorack" in str(m.get("Item")).lower():
            sz = re.search(r"size(\d+)", str(m.get("Item")).lower())
            txt += f" · {2 ** int(sz.group(1))} t" if sz else ""
        G[g].append((txt, ingenieria(m)))
    out = {}
    for g, L in G.items():
        c = {}
        for x in L:
            c[x] = c.get(x, 0) + 1
        out[g] = [(t, e, k) for (t, e), k in c.items()]
    return out


def enlace(lo, web):
    import base64, gzip, io
    s = json.dumps(lo, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    b = io.BytesIO()
    with gzip.GzipFile(fileobj=b, mode="w") as f:
        f.write(s.encode("utf-8"))
    d = base64.urlsafe_b64encode(b.getvalue()).decode().replace("=", "%3D")
    return ("https://edsy.org/#/I=" if web == "edsy" else "https://coriolis.io/import?data=") + d


def cr(x):
    return f"{x / 1e6:,.1f} M Cr".replace(",", "X").replace(".", ",").replace("X", ".") if x >= 1e6 else f"{int(x):,} Cr".replace(",", ".")


def ficha(sid):
    if not sid:
        return
    n, lo, r = FLOTA["naves"].get(sid) or {}, LO.get(sid), roles().get(sid) or {}
    w = tk.Toplevel(VENT.get("w") or UI["frame"])
    w.title(seguro(f"CDSN · {n.get('tipo', '?')}" + (f" «{n['nombre']}»" if n.get("nombre") else "")))
    w.configure(bg="#0a0a0a")
    w.geometry("560x520")
    tx = tk.Text(w, bg="#0a0a0a", fg="#ff8c00", insertbackground="#0a0a0a", relief="flat", wrap="word", font=("Consolas", 10),
                 padx=10, pady=8, cursor="arrow")
    sb = ttk.Scrollbar(w, orient="vertical", command=tx.yview)
    tx.configure(yscrollcommand=sb.set)
    sb.pack(side="right", fill="y")
    tx.pack(fill="both", expand=True)
    for tag, kw in (("h", {"foreground": "#ffd228", "font": ("Consolas", 12, "bold")}), ("mu", {"foreground": "#9a8a6a"}),
                    ("ok", {"foreground": "#5adc78"}), ("bad", {"foreground": "#ff5a46"}), ("ing", {"foreground": "#66cbff"}),
                    ("sec", {"foreground": "#b06000", "spacing1": 6}), ("btn", {"foreground": "#ffd228", "underline": True})):
        tx.tag_configure(tag, **kw)
    plegado = set()

    def pon(t, *tags):
        for a, b in SIMB.items():
            t = t.replace(a, b)
        tx.insert("end", "".join(c for c in t if ord(c) < 0x10000), tags)   # como seguro(), pero sin quitar los saltos de línea

    def pinta_f():
        tx.configure(state="normal")
        tx.delete("1.0", "end")
        pon(("★ " if n.get("actual") else "") + (n.get("tipo") or "?") + (f" «{n['nombre']}»" if n.get("nombre") else "") + "\n", "h")
        d = 0.0 if n.get("actual") else dist(n.get("sistema"))
        sis, est = sitio_nave(n)
        donde = (sis or "?") + (f" · {est}" if est else "")
        va = en_camino(n)
        pon(f"{(ROL_ICO.get(r.get('rol', ''), '') + ' ' + r['rol']).strip() if r.get('rol') else 'sin rol aún'} · {'camino de' if va else 'en'} {donde} · "
            f"{' '.join(llegada(n)) if va else 'aquí' if d is not None and d < 0.01 else (f'{d:.1f} ly'.replace('.', ',') if d is not None else 'distancia desconocida')}\n", "mu")
        if n.get("hot"):
            pon("⚠ Con delitos pendientes: pueden escanearte y multarte o atacarte\n", "bad")
        if not lo:
            pon("\nSin módulos registrados aún: sube a esta nave con EDMC abierto\n(si ya vas en ella, basta con saltar, atracar o tocar el equipamiento).\n", "mu")
        else:
            val = int(lo.get("HullValue") or 0) + int(lo.get("ModulesValue") or 0)
            pon(f"Carga {int(lo.get('CargoCapacity') or 0)} t · Salto {float(lo.get('MaxJumpRange') or 0):.1f} ly".replace(".", ",", 1)
                + (f" · Valor {cr(val)}" if val else "") + "\n")
            rb, cs = int(lo.get("Rebuy") or 0), E.get("creditos")
            if rb:
                pon(f"Seguro: {cr(rb)}  ")
                if cs is not None:
                    pon("✓ puedes pagarlo\n" if cs >= rb else f"✗ no llegas: tienes {cr(cs)}\n", "ok" if cs >= rb else "bad")
                else:
                    pon("\n")
            M = modulos(lo)
            for g, tit in (("armas", "ARMAS"), ("util", "UTILIDADES"), ("nucleo", "NÚCLEO"), ("int", "INTERNOS")):
                L = M.get(g) or []
                if not L:
                    continue
                k = sum(x[2] for x in L)
                tg = f"sec_{g}"
                tx.tag_configure(tg)
                tx.tag_bind(tg, "<Button-1>", lambda e, g=g: (plegado.symmetric_difference_update({g}), pinta_f()))
                pon(f"\n{'▸' if g in plegado else '▾'} {tit} ({k})\n", "sec", tg)
                if g in plegado:
                    continue
                for t, ing, veces in L:
                    pon(f"  {str(veces) + ' × ' if veces > 1 else ''}{t}")
                    pon(f"   ⚙ {ing}\n" if ing else "\n", "ing" if ing else "mu")
            pon("\n")
            for web, nom in (("edsy", "Abrir en EDSY ↗"), ("coriolis", "Abrir en Coriolis ↗")):
                tg = f"w_{web}"
                tx.tag_configure(tg)
                tx.tag_bind(tg, "<Button-1>", lambda e, web=web: webbrowser.open(enlace(lo, web)))
                pon(nom, "btn", tg)
                pon("   ")
        if n.get("sistema") and n.get("sistema") != "en tránsito":
            tx.tag_configure("w_copia")
            tx.tag_bind("w_copia", "<Button-1>", lambda e: (w.clipboard_clear(), w.clipboard_append(n["sistema"])))
            pon("Copiar sistema", "btn", "w_copia")
        if lo and lo.get("timestamp"):
            pon(f"\n\nMódulos registrados el {lo['timestamp'][8:10]}/{lo['timestamp'][5:7]} a las {lo['timestamp'][11:16]} (UTC)\n", "mu")
        tx.configure(state="disabled")

    pinta_f()


def avisa():
    """Pide al hilo de la ventana que repinte (nunca se toca Tk desde otro hilo)."""
    w = UI.get("frame")
    if w is not None and not config.shutting_down:
        try:
            w.event_generate("<<CDSNPinta>>", when="tail")
        except Exception:
            pass


FILAS = 13             # v0.3.5: 6 del sitio, salto, aviso, recompensas, hoy, flota, compartir y versión nueva


def plugin_app(parent: tk.Frame):
    f = tk.Frame(parent)
    f.columnconfigure(0, weight=1)
    UI["frame"] = f
    UI["tit"] = tk.Label(f, text="CDSN · cargando datos…", anchor="w", font=("TkDefaultFont", 9, "bold"), foreground="#66cbff")
    UI["tit"].grid(row=0, column=0, sticky="we")
    UI["lin"] = []
    for i in range(FILAS):
        lb = tk.Label(f, text="", anchor="w", justify="left", wraplength=260)
        lb.grid(row=i + 1, column=0, sticky="we")
        UI["lin"].append(lb)
    UI["btn"] = tk.Button(f, text="La Crónica de Sion ↗", command=lambda: webbrowser.open(L.WEB), cursor="hand2")
    UI["btn"].grid(row=FILAS + 1, column=0, sticky="w", pady=(2, 0))
    UI["btnN"] = tk.Button(f, text=seguro("🚀 Mis naves"), command=ventana, cursor="hand2")   # v0.2.8
    UI["btnN"].grid(row=FILAS + 1, column=0, sticky="e", pady=(2, 0))
    UI["btnV"] = tk.Button(f, text="Ver qué se envía", command=envios, cursor="hand2")   # v0.3.5
    UI["btnV"].grid(row=FILAS + 2, column=0, sticky="w", pady=(2, 0))
    f.bind_all("<<CDSNPinta>>", lambda e: pinta())
    theme.update(f)
    return f


def pinta():
    if not UI or not config.get_bool("cdsn_activo", default=True):
        if UI:
            UI["tit"]["text"] = "CDSN (desactivado en Ajustes)"
            for lb in UI["lin"]:
                lb["text"] = ""
        return
    if VENT.get("t") is not None:
        try:
            ventana_pinta()
        except Exception:
            logger.exception("CDSN: error al pintar «Mis naves»")
    try:
        envios_pinta()
    except Exception:
        logger.exception("CDSN: error al pintar «Ver qué se envía»")
    if not D.get("F"):
        return
    try:
        tit, lineas = L.panel(D, E)
    except Exception as e:
        logger.exception("CDSN: error al preparar el panel")
        tit, lineas = "CDSN", [(f"Error: {e}", "bad")]
    lineas = list(lineas)[:6]
    if E.get("salto"):                                                         # v0.3.3: siguiente salto
        lineas = [E["salto"]] + lineas
    try:
        lineas += extras()                                                     # v0.3.5
    except Exception:
        logger.exception("CDSN: error al preparar las líneas de hoy")
    if compartiendo() and E.get("envio"):
        lineas.append((f"↑ Compartir: {E['envio']}", "mu"))                    # v0.2
    if E.get("act_lista"):
        lineas.append((f"⟳ CDSN v{E['act_lista']} lista: reinicia EDMC para usarla", "am"))   # v0.2.5
    UI["tit"]["text"] = seguro(tit)
    for i, lb in enumerate(UI["lin"]):
        if i < len(lineas):
            t, c = lineas[i]
            lb["text"] = seguro(t)
            if c in COLORES:
                lb["foreground"] = COLORES[c]
            else:
                theme.update(lb)
            lb.grid()
        else:
            lb["text"] = ""
            lb.grid_remove()


def journal_entry(cmdr, is_beta, system, station, entry, state):
    ev = entry.get("event")
    cambia = False
    if ev in ("FSDJump", "Location", "CarrierJump"):
        E.update(sys=entry.get("StarSystem") or system, pos=entry.get("StarPos") or E.get("pos"))
        if ev != "Location" or not entry.get("Docked"):
            E.update(station=None, station_fac=None, station_type=None)
        else:
            E.update(station=entry.get("StationName"), station_fac=(entry.get("StationFaction") or {}).get("Name"),
                     station_type=entry.get("StationType"))
        cambia = True
    elif ev == "Docked":
        E.update(sys=entry.get("StarSystem") or system, station=entry.get("StationName"),
                 station_fac=(entry.get("StationFaction") or {}).get("Name"), station_type=entry.get("StationType"))
        cambia = True
    elif ev == "Undocked":
        E.update(station=None, station_fac=None, station_type=None)
        cambia = True
    elif ev == "MarketBuy":
        E["compra"] = (str(entry.get("Type") or "").lower(), entry.get("BuyPrice") or 0, time.time(), entry.get("Type_Localised"))
        cambia = True
    elif ev in ("Cargo", "MarketSell", "MiningRefined", "EjectCargo", "CollectCargo"):
        cambia = True
    # v0.2.7: flota (solo si el CMDR lo ha activado)
    if cmdr:
        FLOTA["cmdr"] = cmdr
        hola_pide()
    try:   # v0.2.8: la flota se recoge siempre (para «Mis naves»); solo se ENVÍA si el CMDR lo ha activado
        if ev in ("FSDJump", "Location", "CarrierJump") and entry.get("StarPos"):
            pos_guarda(entry.get("StarSystem") or system, entry["StarPos"])
        if ev == "Loadout":
            flota_loadout(entry)
        elif lo_falta(state):      # v0.3.1: EDMC abierto después del juego: se saca de lo que EDMC ya sabe
            flota_loadout(lo_estado(state, entry))
        elif ev == "StoredShips":
            flota_stored(entry)
        elif ev in ("ShipyardSwap", "ShipyardTransfer", "ShipyardSell", "SellShipOnRebuy", "ShipyardBuy"):
            flota_cambio(ev, entry)
        hot_evento(ev, entry, state)      # v0.3.6
    except Exception:
        logger.exception("CDSN: error al leer la flota")
    # v0.2: acciones a favor de CDSN (solo si el CMDR comparte)
    try:
        antes = SEQ["n"]
        registra(cmdr, system, station, entry)
        cambia = cambia or SEQ["n"] != antes      # v0.3.5: sube el contador de hoy
    except Exception:
        logger.exception("CDSN: error al registrar una acción")
    try:   # v0.3.5: lo de hoy, recompensas sin cobrar y «esto nos perjudica»
        cambia = local_evento(cmdr, entry, state) or cambia
    except Exception:
        logger.exception("CDSN: error al apuntar lo de hoy")
    if state and state.get("Credits") is not None:   # v0.2.10: para comparar con el seguro
        E["creditos"] = state.get("Credits")
    if state and state.get("Cargo") is not None:
        E["cargo"] = dict(state.get("Cargo") or {})
    try:
        ov_evento(ev, entry, state)    # v0.3: avisos dentro del juego
    except Exception:
        logger.exception("CDSN: error en el overlay")
    if cambia:
        pinta()
    return None


def registra(cmdr, system, station, entry):
    ev, en_cdsn = entry.get("event"), E.get("station_fac") == L.FAC
    if ev == "MissionCompleted":
        inf = 0
        for fe in entry.get("FactionEffects") or []:
            if fe.get("Faction") == L.FAC:
                for i in fe.get("Influence") or []:
                    if "Up" in (i.get("Trend") or "") or not i.get("Trend"):
                        inf = max(inf, len(i.get("Influence") or ""))
        if inf or entry.get("Faction") == L.FAC:
            comparte(cmdr, "mision", system, station, entry.get("Reward") or 0, inf, entry.get("LocalisedName") or entry.get("Name") or "", entry)
    elif ev == "MarketSell" and en_cdsn:
        cnt, pv, pc = entry.get("Count") or 0, entry.get("SellPrice") or 0, entry.get("AvgPricePaid") or 0
        if pv > pc:
            minado = pc == 0 and str(entry.get("Type") or "").lower() in L.MINER
            comparte(cmdr, "mineria" if minado else "comercio", system, station, (pv - pc) * cnt, 0,
                     f"{entry.get('Type_Localised') or entry.get('Type')} · {cnt} t", entry)
    elif ev == "RedeemVoucher":
        for f in entry.get("Factions") or []:
            if f.get("Faction") == L.FAC and f.get("Amount"):
                comparte(cmdr, "bonos" if entry.get("Type") == "CombatBond" else "recompensa", system, station, f["Amount"], 0, entry.get("Type") or "", entry)
        if entry.get("Faction") == L.FAC and entry.get("Amount") and not entry.get("Factions"):
            comparte(cmdr, "bonos" if entry.get("Type") == "CombatBond" else "recompensa", system, station, entry["Amount"], 0, entry.get("Type") or "", entry)
    elif ev in ("SellExplorationData", "MultiSellExplorationData") and en_cdsn:
        comparte(cmdr, "exploracion", system, station, entry.get("TotalEarnings") or entry.get("BaseValue") or 0, 0, "", entry)
    elif ev == "FactionKillBond" and entry.get("AwardingFaction") == L.FAC:
        comparte(cmdr, "zc", system, station, entry.get("Reward") or 0, 0, "baja en zona de conflicto", entry)


# ---------- v0.3: avisos dentro del juego (overlay). Necesita EDMCOverlay o EDMCModernOverlay instalado aparte ----------
OVC = {"fa": "#5adc78", "di": "#ffd228", "gr": "#ff5a46", "pu": "#b478ff", "av": "#ff8c00", "": "#ff8c00", "mu": "#c8b890", "bl": "#ffffff"}
OVD = {"fa": "#1e5a2a", "di": "#6a5810", "gr": "#6a2018", "pu": "#4a3070", "av": "#6a3a00", "": "#6a3a00", "mu": "#504838", "bl": "#606060"}   # color apagado al parpadear
OV = {"o": None, "prob": 0, "estado": "sin comprobar"}
OVQ = Queue()
# sitio de cada bloque en la pantalla del overlay (1280 x 960 virtual): x, y
SITIO = {"sis": (40, 90), "com": (40, 280), "hoy": (40, 450), "env": (40, 900)}
# v0.3.2: esquina elegida en Ajustes y ajuste fino (en puntos de la pantalla virtual del overlay, 1280 x 960)
ESQUINAS = ("arriba izquierda", "arriba derecha", "abajo izquierda", "abajo derecha")
ALTO = {"arriba": {"sis": 90, "com": 280, "hoy": 450, "env": 900}, "abajo": {"sis": 330, "com": 520, "hoy": 690, "env": 880}}
OVP = {"esq": "arriba izquierda", "dx": 0, "dy": 0}


def num(t):
    try:
        return max(-1200, min(1200, int(str(t).strip() or 0)))
    except ValueError:
        return 0


def ovp_carga():
    e = config.get_str("cdsn_ov_esq", default="") or ""
    OVP.update(esq=e if e in ESQUINAS else ESQUINAS[0], dx=num(config.get_str("cdsn_ov_dx", default="0")),
               dy=num(config.get_str("cdsn_ov_dy", default="0")))


def sitio(clave, lineas):
    """Dónde va cada bloque según la esquina elegida. A la derecha se calcula lo que ocupa el texto más largo."""
    arr, der = OVP["esq"].split()
    y = ALTO[arr][clave] + OVP["dy"]
    if der == "derecha":
        ancho = max((len(seguro(t)) * (12 if tam == "large" else 8.5) for t, _, _, tam in lineas), default=0)
        x = 1240 - int(ancho)
    else:
        x = 40
    return max(0, min(1260, x + OVP["dx"])), max(0, min(940, y))
# v0.3.4: contador de la batalla [bajas, cr, bajas CDSN, cr CDSN]. Una batalla = mismo sistema y mismo asentamiento,
# sin pasar 20 min sin bajas (morir y reaparecer no la corta).
COMB = {"sys": "", "sitio": "", "c": [0, 0, 0, 0], "ult": 0}
# v0.3.4: bonos sin cobrar, por facción: {facción: {"pie": [bajas, cr], "nave": [bajas, cr]}}. Se guardan en bonos.json.
# A pie no se pierden al morir; en nave sí (al destruir la nave).
BON_FICH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bonos.json")
BON = {}
HOY = {"dia": ""}


def ov_on():
    return bool(config.get_bool("cdsn_overlay", default=True))


def ov_cliente():
    """Busca el plugin de overlay (EDMCOverlay o EDMCModernOverlay). Si no está, lo vuelve a mirar cada minuto."""
    if OV["o"] is not None:
        return OV["o"]
    if time.time() - OV["prob"] < 60:
        return None
    OV["prob"] = time.time()
    import importlib
    plugins = os.path.dirname(DIR)
    for c in sorted(os.listdir(plugins)) if os.path.isdir(plugins) else []:   # carpetas que traen edmcoverlay.py
        for sub in (os.path.join(plugins, c), os.path.join(plugins, c, "EDMCOverlay")):
            if os.path.isfile(os.path.join(sub, "edmcoverlay.py")) and sub not in sys.path:
                sys.path.append(sub)
    for nom in ("EDMCOverlay.edmcoverlay", "edmcoverlay", "EDMCModernOverlay.edmcoverlay"):
        try:
            m = importlib.import_module(nom)
            if hasattr(m, "Overlay"):
                OV["o"], OV["estado"] = m.Overlay(), "detectado ✓"
                logger.info(f"CDSN: overlay encontrado ({nom})")
                return OV["o"]
        except Exception as e:
            logger.debug(f"CDSN: sin overlay en {nom}: {e}")
    OV["estado"] = "no encontrado (instala EDMCModernOverlay o EDMCOverlay)"
    return None


def ov_manda(i, txt, tono, x, y, ttl, tam, apagado=False):
    o = ov_cliente()
    if o is None:
        return
    try:
        o.send_message(i, re.sub(r"(?<=\S) {2,}", " ", seguro(txt)), (OVD if apagado else OVC).get(tono, OVC[""]), x, y, ttl=ttl, size=tam)
    except Exception as e:
        logger.debug(f"CDSN: el overlay no responde: {e}")
        OV["o"], OV["prob"] = None, 0          # se reconecta en el siguiente aviso


def ov_bloque(clave, lineas, ttl=12, forzar=False):
    """Pinta un bloque de líneas [(texto, tono, parpadea, tamaño)] en su sitio de la pantalla."""
    if not lineas or not (ov_on() or forzar):
        return
    OVQ.put((clave, lineas, ttl))


def ov_hilo():
    """Manda los avisos al overlay (fuera del hilo de la ventana) y hace parpadear los graves."""
    vivos, fase = {}, False
    while not PARAR.is_set():
        try:
            clave, lineas, ttl = OVQ.get(timeout=0.5)
            x, y = sitio(clave, lineas)
            fin = time.time() + ttl
            for k in [k for k in vivos if k.startswith(f"cdsn_{clave}_")]:
                vivos.pop(k)
            for n in range(7):
                i = f"cdsn_{clave}_{n}"
                if n < len(lineas):
                    t, tono, parp, tam = lineas[n]
                    ov_manda(i, t, tono, x, y, ttl, tam)
                    if parp:
                        vivos[i] = (t, tono, x, y, tam, fin)
                    y += 30 if tam == "large" else 22
                else:
                    ov_manda(i, "", "", x, y, 1, "normal")      # borra lo que quedara de antes
            continue
        except Empty:
            pass
        except Exception:
            logger.exception("CDSN: error en el overlay")
        fase, ahora = not fase, time.time()
        for i, (t, tono, x, y, tam, fin) in list(vivos.items()):
            if ahora >= fin:
                vivos.pop(i)
            else:
                ov_manda(i, t, tono, x, y, max(1, int(fin - ahora) + 1), tam, apagado=fase)


def ov_sistema(sys):
    lin = L.aviso_sistema(D, sys)
    if lin:
        ov_bloque("sis", lin, ttl=20 if any(p for _, _, p, _ in lin) else 12)


def ov_hoy(forzar=False):
    h = L.que_hacer_hoy(D, E.get("pos"), 3)
    lin = [("QUÉ HACER HOY POR CDSN", "", 0, "large")]
    for n, x in enumerate(h, 1):
        lin.append((f"{n}. {'◆ ' if x['niv'] == 1 else '◇ ' if x['niv'] else ''}{x['sys']} · {x['tit']}"
                    + (f" · {L.c1(x['ly'])} ly" if x["ly"] is not None else ""), x["tono"], x["parp"], "normal"))
        if x["txt"] and n == 1:
            lin.append(("   " + L.corta(x["txt"], 80), "mu", 0, "normal"))
    if not h:
        lin.append(("Todo tranquilo: ningún sistema necesita ayuda urgente ✓", "fa", 0, "normal"))
    ov_bloque("hoy", lin, ttl=25, forzar=forzar)


def ov_hoy_dia():
    """Una vez al día, al entrar al juego con los datos ya descargados."""
    hoy = time.strftime("%Y-%m-%d", time.gmtime())
    if D.get("F") and D.get("A") and HOY["dia"] != hoy:
        HOY["dia"] = hoy
        ov_hoy()


def bon_carga():
    try:
        with open(BON_FICH, encoding="utf-8") as f:
            BON.update(json.load(f))
    except Exception:
        pass


def bon_guarda():
    try:
        tmp = BON_FICH + ".nuevo"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(BON, f, ensure_ascii=False)
        os.replace(tmp, BON_FICH)
    except Exception as e:
        logger.warning(f"CDSN: no se pudo guardar bonos.json: {e}")


def bon_total():
    """(bajas, cr, cr de CDSN) sin cobrar."""
    n = cr = crc = 0
    for f, x in BON.items():
        for m in ("pie", "nave"):
            b = x.get(m) or [0, 0]
            n, cr = n + b[0], cr + b[1]
            crc += b[1] if f == L.FAC else 0
    return n, cr, crc


def bon_suma(fac, a_pie, v):
    b = BON.setdefault(fac or "?", {}).setdefault("pie" if a_pie else "nave", [0, 0])
    b[0] += 1
    b[1] += v
    bon_guarda()


def bon_cobra(fac, cant):
    """Al cobrar bonos de una facción: se descuentan (primero los de a pie)."""
    x = BON.get(fac or "?")
    if not x:
        return
    for m in ("pie", "nave"):
        b = x.get(m) or [0, 0]
        if cant <= 0 or not b[1]:
            continue
        if cant >= b[1] * 0.99:
            cant -= b[1]
            x[m] = [0, 0]
        else:
            q = cant / b[1]
            x[m] = [max(0, round(b[0] * (1 - q))), b[1] - cant]
            cant = 0
    if not any((x.get(m) or [0, 0])[1] for m in ("pie", "nave")):
        BON.pop(fac or "?", None)
    bon_guarda()


def bon_evento(ev, entry, state):
    if ev == "RedeemVoucher" and entry.get("Type") == "CombatBond":
        if entry.get("Factions"):
            for f in entry["Factions"]:
                bon_cobra(f.get("Faction"), int(f.get("Amount") or 0))
        else:
            bon_cobra(entry.get("Faction"), int(entry.get("Amount") or 0))
        n, cr, crc = bon_total()
        ov_bloque("env", [(f"✓ Bonos cobrados · quedan {n} bajas · {L.mil(cr)} cr sin cobrar" if n else "✓ Bonos cobrados · no queda nada sin cobrar",
                           "fa", 0, "normal")], ttl=8)
    elif ev == "Died" and not (state or {}).get("OnFoot"):      # nave destruida: se pierden los bonos de nave
        for f in list(BON):
            BON[f]["nave"] = [0, 0]
            if not (BON[f].get("pie") or [0, 0])[1]:
                BON.pop(f)
        bon_guarda()


def ov_combate(entry, a_pie):
    sys, sitio = E.get("sys") or "", E.get("asent") or ""
    if (sys != COMB["sys"] or a_pie != COMB.get("pie") or (a_pie and sitio != COMB["sitio"])
            or time.time() - COMB["ult"] > 20 * 60):
        COMB.update(sys=sys, pie=a_pie, sitio=sitio if a_pie else "", c=[0, 0, 0, 0])      # batalla nueva
    COMB["ult"] = time.time()
    c = COMB["c"]
    v = int(entry.get("Reward") or 0)
    c[0] += 1
    c[1] += v
    if entry.get("AwardingFaction") == L.FAC:
        c[2] += 1
        c[3] += v
    bon_suma(entry.get("AwardingFaction"), a_pie, v)
    contra = entry.get("VictimFaction") == L.FAC
    lin = [(f"⚔ {'BATALLA A PIE' if a_pie else 'ZONA DE CONFLICTO'} · {sys}" + (f" · {COMB['sitio']}" if COMB["sitio"] else ""), "", 0, "large"),
           (f"Esta batalla: {c[0]} bajas · {L.mil(c[1])} cr" + (f" (CDSN {c[2]})" if c[2] != c[0] else ""), "", 0, "normal")]
    a = L.alerta_de(D.get("A"), sys)
    if a and a["tono"] in ("fa", "di", "gr", "pu"):
        lin.append((a["tit"] + (" · " + " · ".join(a["txt"].split(" · ")[1:3]) if a["txt"].count(" · ") >= 2 else ""), a["tono"], a["parp"], "normal"))
    n, cr, crc = bon_total()
    lin.append((f"Sin cobrar: {n} bajas · {L.mil(cr)} cr" + (f" (CDSN {L.mil(crc)})" if crc and crc != cr else ""), "av", 0, "normal"))
    if contra:
        lin.append(("⚠ ¡ESA BAJA ERA DE CDSN! Estás en el bando contrario", "gr", 1, "normal"))
    elif c[0] > c[2] and L.es_nuestro(((D.get("F") or {}).get("sistemas") or {}).get(sys)) and a:
        lin.append(("Tus bonos no son de CDSN: elige el bando de Caballeros de Sion", "av", 0, "normal"))
    ov_bloque("com", lin, ttl=30)


def ov_compartido(n):
    if compartiendo():
        ov_bloque("env", [(f"✓ CDSN · {n} acci{'ón' if n == 1 else 'ones'} compartida{'s' if n != 1 else ''}", "fa", 0, "normal")], ttl=6)


TONO_PANEL = {"fa": "ok", "gr": "bad", "av": "am", "di": "am", "pu": "am", "mu": "mu", "": ""}


def combustible(ev, entry):
    """v0.3.3: lo que gasta cada salto, el depósito y la ruta trazada (para avisar de estrellas no repostables)."""
    if ev == "FSDJump":
        if entry.get("FuelUsed"):
            G = (E.get("gastos") or [])[-4:] + [float(entry["FuelUsed"])]
            E["gastos"] = G
        if entry.get("FuelLevel") is not None:
            E["fuel"] = float(entry["FuelLevel"])
    elif ev == "Loadout" and isinstance(entry.get("FuelCapacity"), dict):
        E["fuel_max"] = float(entry["FuelCapacity"].get("Main") or 0) or None
    elif ev == "FuelScoop" and entry.get("Total") is not None:
        E["fuel"] = float(entry["Total"])
    elif ev == "NavRoute" and entry.get("Route"):
        E["ruta"] = [(x.get("StarSystem"), x.get("StarClass")) for x in entry["Route"]]
    elif ev == "NavRouteClear":
        E["ruta"] = []


def salto_aviso(destino, clase):
    ruta = E.get("ruta") or []
    nombres = [r[0] for r in ruta]
    sig = [c for _, c in ruta[nombres.index(destino) + 1:]] if destino in nombres else []
    G = E.get("gastos") or []
    return L.aviso_salto(D, destino, clase, E.get("fuel"), E.get("fuel_max"), max(G) if G else None, sig)


def ov_evento(ev, entry, state):
    """Lo que el overlay hace con cada evento del diario."""
    combustible(ev, entry)
    if ev == "ApproachSettlement":
        E["asent"] = entry.get("Name_Localised") or entry.get("Name") or ""
    bon_evento(ev, entry, state)
    if ev == "FactionKillBond":          # cuenta aunque aún no se hayan descargado los datos
        ov_combate(entry, bool((state or {}).get("OnFoot")))
    if ev in ("FSDTarget", "StartJump") and (ev == "FSDTarget" or entry.get("JumpType") == "Hyperspace"):
        destino = entry.get("Name") or entry.get("StarSystem") or ""
        lin = salto_aviso(destino, entry.get("StarClass"))
        lin_p = [x for x in lin if x[3] != "large"]
        E["salto"] = (f"➤ {destino}: " + lin_p[0][0].lstrip("📡⛽⚠ "), TONO_PANEL.get(lin_p[0][1], "")) if lin_p else None
        if ev == "StartJump" and lin:
            ov_bloque("sis", lin, ttl=20)      # en el sitio del aviso del sistema: al llegar se cambia por el del sistema
        pinta()
        return
    if ev in ("FSDJump", "CarrierJump", "Location") and E.get("salto"):
        E["salto"] = None
    if not D.get("F"):
        return
    if ev in ("Location", "FSDJump", "CarrierJump"):
        ov_hoy_dia()
    if ev in ("FSDJump", "CarrierJump", "Location"):
        sys = entry.get("StarSystem") or ""
        if ev != "Location":
            ov_sistema(sys)
    elif ev == "Disembark" and L.alerta_de(D.get("A"), E.get("sys")):
        ov_sistema(E.get("sys"))


def ov_prueba():
    """Botón «Probar» de Ajustes: enseña los 4 avisos en el juego."""
    OV["prob"] = 0
    if "esq" in VAR:          # v0.3.2: prueba con lo que hay puesto en la pestaña, aunque no se haya guardado
        e = VAR["esq"].get()
        OVP.update(esq=e if e in ESQUINAS else ESQUINAS[0], dx=num(VAR["dx"].get()), dy=num(VAR["dy"].get()))
    sys = E.get("sys") or ""
    if not L.aviso_sistema(D, sys):
        h = L.que_hacer_hoy(D, E.get("pos"), 1)
        sys = h[0]["sys"] if h else next(iter(((D.get("F") or {}).get("sistemas") or {})), "")
    ov_bloque("sis", L.aviso_sistema(D, sys) or [("CDSN · PRUEBA", "", 0, "large"), ("Sin datos aún", "mu", 0, "normal")], ttl=20, forzar=True)
    ov_bloque("com", [("⚔ BATALLA A PIE · PRUEBA", "", 0, "large"), ("Esta batalla: 7 bajas · 245.000 cr", "", 0, "normal"),
                      ("Sin cobrar: 23 bajas · 805.000 cr", "av", 0, "normal"), ("⚔ DEFENSA EN CURSO · 2-1", "fa", 1, "normal")], ttl=20, forzar=True)
    ov_hoy(forzar=True)
    ov_bloque("env", [("✓ CDSN · 3 acciones compartidas (prueba)", "fa", 0, "normal")], ttl=20, forzar=True)
    if VAR.get("ovest") is not None:
        UI["frame"].after(1500, lambda: VAR["ovest"].configure(text=f"Overlay: {OV['estado']}"))


def dashboard_entry(cmdr, is_beta, entry):
    """v0.3.3: Status.json (combustible en tiempo real)."""
    f = (entry or {}).get("Fuel")
    if isinstance(f, dict) and f.get("FuelMain") is not None:
        E["fuel"] = float(f["FuelMain"])


# ---------- Pestaña CDSN en Ajustes ----------
VAR = {}


def plugin_prefs(parent, cmdr, is_beta):
    try:
        return _prefs(parent)
    except Exception:
        logger.exception("CDSN: no se pudo crear la pestaña de ajustes")
        f = nb.Frame(parent)
        nb.Label(f, text="CDSN: error al crear esta pestaña (mira el registro de EDMC).\n"
                         "Para compartir, pon la clave en un fichero clave.txt dentro de la carpeta del plugin CDSN.").grid(padx=10, pady=10)
        return f


def _prefs(parent):
    f = nb.Frame(parent)
    VAR["activo"] = tk.BooleanVar(value=bool(config.get_bool("cdsn_activo", default=True)))
    VAR["comp"] = tk.BooleanVar(value=bool(config.get_bool("cdsn_compartir", default=False)))
    VAR["clave"] = tk.StringVar(value=(config.get_str("cdsn_clave", default="") or ""))
    VAR["auto"] = tk.BooleanVar(value=bool(config.get_bool("cdsn_auto", default=True)))
    VAR["flota"] = tk.BooleanVar(value=bool(config.get_bool("cdsn_flota", default=False)))
    VAR["ov"] = tk.BooleanVar(value=ov_on())
    r = 0
    for w in (nb.Label(f, text=f"CDSN · Caballeros de Sion · v{VERSION}"),
              nb.Checkbutton(f, text="Mostrar el panel de CDSN", variable=VAR["activo"]),
              nb.Checkbutton(f, text="Actualizar el plugin solo (se descarga de GitHub y se usa al reiniciar EDMC)", variable=VAR["auto"]),
              nb.Label(f, text="Para que tus saltos actualicen los datos de CDSN, en la pestaña EDDN deja marcadas «Send station data»\n"
                               "y «Send system and scan data», y DESMARCADA «Delay sending until docked»."),
              nb.Checkbutton(f, text="Compartir con CDSN lo que hago por la facción (misiones, comercio, minería, recompensas, exploración, combate)",
                             variable=VAR["comp"]),
              nb.Label(f, text="Clave de escuadrón (te la da el almirante):"),
              _Entrada(f, textvariable=VAR["clave"], width=32),
              nb.Label(f, text="Solo se envía lo que haces A FAVOR DE CDSN y tu nombre de CMDR; nunca dónde estás ni nada más.\n"
                               "Para verlo tal cual: botón «Ver qué se envía» del panel."),
              nb.Checkbutton(f, text="Compartir mi flota con el Almirantazgo (naves, valor, rol, capacidad y dónde está cada una, también la que llevas)",
                             variable=VAR["flota"]),
              nb.Label(f, text="Sirve para planificar operaciones. Solo la ven el almirante y el estado mayor, no la web pública.\n"
                               "Usa la misma clave. Se actualiza al atracar, al abrir el astillero y al cambiar de nave."),
              nb.Checkbutton(f, text="Avisos dentro del juego (overlay): sistema de CDSN, combate, qué hacer hoy y «compartido»",
                             variable=VAR["ov"]),
              nb.Label(f, text="Necesita el plugin EDMCModernOverlay (o EDMCOverlay) instalado aparte. Elite en ventana sin bordes."),
              getattr(nb, "Button", ttk.Button)(f, text="Probar avisos en el juego", command=ov_prueba)):
        w.grid(row=r, column=0, sticky="w", padx=10, pady=3)
        r += 1
    VAR["ovest"] = nb.Label(f, text=f"Overlay: {OV['estado']}")
    VAR["ovest"].grid(row=r, column=0, sticky="w", padx=10, pady=3)
    r += 1
    # v0.3.2: sitio de los avisos
    VAR["esq"] = tk.StringVar(value=OVP["esq"])
    VAR["dx"] = tk.StringVar(value=str(OVP["dx"]))
    VAR["dy"] = tk.StringVar(value=str(OVP["dy"]))
    g = nb.Frame(f)
    nb.Label(g, text="Sitio de los avisos:").grid(row=0, column=0, padx=(0, 6))
    ttk.Combobox(g, textvariable=VAR["esq"], values=ESQUINAS, state="readonly", width=16).grid(row=0, column=1)
    nb.Label(g, text="  mover → (+ derecha, − izquierda):").grid(row=0, column=2)
    _Entrada(g, textvariable=VAR["dx"], width=6).grid(row=0, column=3)
    nb.Label(g, text="  ↓ (+ abajo, − arriba):").grid(row=0, column=4)
    _Entrada(g, textvariable=VAR["dy"], width=6).grid(row=0, column=5)
    g.grid(row=r, column=0, sticky="w", padx=10, pady=3)
    nb.Label(f, text="La pantalla del overlay mide 1280 × 960 puntos: prueba con 50 o 100 y pulsa «Probar» para verlo.").grid(
        row=r + 1, column=0, sticky="w", padx=10, pady=(0, 3))
    return f


def prefs_changed(cmdr, is_beta):
    if "activo" in VAR:
        config.set("cdsn_activo", bool(VAR["activo"].get()))
    if "auto" in VAR:
        AUTO["on"] = bool(VAR["auto"].get())
        config.set("cdsn_auto", AUTO["on"])
    HOLA["t"] = 0   # v0.2.9: al cambiar ajustes, se vuelve a avisar
    if "comp" in VAR:       # lo primero: la flota y el envío ya usan la clave nueva
        config.set("cdsn_compartir", bool(VAR["comp"].get()))
        config.set("cdsn_clave", VAR["clave"].get().strip())
    ESPERA.clear()          # v0.3.5: con la clave cambiada se prueba ya
    if "ov" in VAR:
        config.set("cdsn_overlay", bool(VAR["ov"].get()))   # v0.3
    if "esq" in VAR:                                        # v0.3.2
        config.set("cdsn_ov_esq", VAR["esq"].get() if VAR["esq"].get() in ESQUINAS else ESQUINAS[0])
        config.set("cdsn_ov_dx", str(num(VAR["dx"].get())))
        config.set("cdsn_ov_dy", str(num(VAR["dy"].get())))
        ovp_carga()
    if "flota" in VAR:
        config.set("cdsn_flota", bool(VAR["flota"].get()))
        FLOTA.update(falta=False, error="")
        if VAR["flota"].get():
            flota_pide()
    if not compartiendo():
        pend_borra()        # v0.3.5
        E.pop("envio", None)
    elif PEND:
        Q.put("enviar")
    pinta()
