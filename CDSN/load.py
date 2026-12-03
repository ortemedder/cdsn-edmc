"""
CDSN · plugin de EDMC para los comandantes de Caballeros de Sion.

Muestra en la ventana de EDMC el estado de CDSN según dónde estás: el sistema (influencia, alertas, la tarea del
parte de la IA, hotspots), si la estación es nuestra (vender aquí sube la influencia), dónde llevar lo que compras o
minas y el titular del último parte. Lee los datos públicos de GitHub (ortemedder/cdsn-datos); NO envía nada.
"""
import json
import re
import logging
import threading
import time
import tkinter as tk
import webbrowser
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

VERSION = "0.2.7"
NOMBRE = "CDSN"
plugin_name = __name__.split(".")[0] if "." in __name__ else "CDSN"
logger = logging.getLogger(f"{appname}.{plugin_name}")

COLORES = {"ok": "#5adc78", "bad": "#ff5a46", "am": "#ffd228", "mu": "#9a8a6a"}
# Tk en Windows no siempre dibuja los emojis de fuera del plano básico: se cambian por símbolos seguros
SIMB = {"🛰": "✦", "📦": "▣", "🔴": "●", "🟠": "●", "🟢": "●", "🔥": "✹", "📡": "↺", "🛡": "◈", "⭐": "★", "📰": "", "🔝": "▲"}


def seguro(t):
    for a, b in SIMB.items():
        t = t.replace(a, b)
    return t.strip()
CADA = 10 * 60          # descarga de datos cada 10 minutos
SERVIDOR = "https://cdsn.ortemedder-de7.workers.dev"   # v0.2: servidor de contribuciones (Cloudflare)
PEND = []               # v0.2: acciones pendientes de enviar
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
    HILO = threading.Thread(target=trabajador, name="CDSN-datos", daemon=True)
    HILO.start()
    Q.put("descargar")
    return NOMBRE


def plugin_stop() -> None:
    try:
        enviar(sesion())                    # v0.2: lo pendiente, antes de cerrar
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


def enviar(s):
    """v0.2: manda las acciones pendientes al servidor de CDSN (solo si el CMDR lo ha activado)."""
    k = clave()
    if not compartiendo() or not k:
        with PL:
            PEND.clear()
        return
    with PL:
        lote, PEND[:] = PEND[:200], PEND[200:]
    if not lote:
        return
    try:
        r = s.post(SERVIDOR + "/accion", json=lote, headers={"X-CDSN-Clave": k}, timeout=20)
        if r.status_code == 401:
            try:
                motivo = r.json().get("error", "clave incorrecta")
            except Exception:
                motivo = "clave incorrecta"
            logger.warning(f"CDSN: el servidor rechaza el envío: {motivo}")
            with PL:
                PEND[:0] = lote[-500:]      # no se pierden: se reenvían cuando la clave esté bien
            E["envio"] = f"{motivo} ({len(lote)} guardadas)"
        else:
            r.raise_for_status()
            E["envio"] = f"{len(lote)} acciones enviadas {time.strftime('%H:%M')}"
    except Exception as e:
        logger.warning(f"CDSN: no se pudo enviar: {e}")
        with PL:
            PEND[:0] = lote[-500:]          # se reintenta más tarde (como mucho 500)
        E["envio"] = "sin conexión, se reintentará"
    avisa()


def comparte(cmdr, tipo, sistema, estacion, valor=0, inf=0, detalle="", entry=None):
    if not compartiendo():
        return
    t = int(time.time())
    if entry and entry.get("timestamp"):
        try:
            t = int(time.mktime(time.strptime(entry["timestamp"], "%Y-%m-%dT%H:%M:%SZ")) - time.timezone)
        except Exception:
            pass
    with PL:
        PEND.append({"cmdr": cmdr, "tipo": tipo, "t": t, "sistema": sistema or "", "estacion": estacion or "",
                     "valor": int(valor or 0), "inf": int(inf or 0), "detalle": detalle[:120],
                     "huella": f"{cmdr}|{tipo}|{(entry or {}).get('timestamp', t)}|{(entry or {}).get('MissionID', '')}|{valor}"})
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
FLOTA = {"naves": {}, "cmdr": "", "huella": "", "enviada": 0, "fuente": ""}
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
    n = FLOTA["naves"].setdefault(sid, {"id": sid})
    n.update(tipo=NAVES.get(str(entry.get("Ship") or "").lower(), entry.get("Ship") or "?"),
             nombre=entry.get("ShipName") or n.get("nombre") or "", sistema=E.get("sys") or n.get("sistema") or "",
             estacion=E.get("station") or "", actual=True)
    for x in FLOTA["naves"].values():
        if x is not n:
            x["actual"] = False
    flota_pide()


def flota_stored(entry):
    """Evento StoredShips (al abrir el astillero): las naves guardadas, aquí y en otros sitios."""
    act = {k: v for k, v in FLOTA["naves"].items() if v.get("actual")}
    N = dict(act)
    for x in entry.get("ShipsHere") or []:
        sid = str(x.get("ShipID"))
        N[sid] = {"id": sid, "tipo": NAVES.get(str(x.get("ShipType") or "").lower(), x.get("ShipType") or "?"),
                  "nombre": x.get("Name") or "", "sistema": entry.get("StarSystem") or "", "estacion": entry.get("StationName") or "",
                  "valor": int(x.get("Value") or 0)}
    for x in entry.get("ShipsRemote") or []:
        sid = str(x.get("ShipID"))
        N[sid] = {"id": sid, "tipo": NAVES.get(str(x.get("ShipType") or "").lower(), x.get("ShipType") or "?"),
                  "nombre": x.get("Name") or "", "sistema": x.get("StarSystem") or ("en tránsito" if x.get("InTransit") else ""),
                  "estacion": "", "valor": int(x.get("Value") or 0)}
    FLOTA["naves"], FLOTA["fuente"] = N, "astillero"
    flota_pide()


def cmdr_data(data, is_beta):
    """Datos de Frontier (CAPI) que EDMC descarga al atracar: la flota completa."""
    if is_beta or not config.get_bool("cdsn_flota", default=False):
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
                      "valor": int(((x.get("value") or {}).get("total")) or 0), "actual": sid == cur}
        if N:
            FLOTA["naves"], FLOTA["fuente"] = N, "frontier"
            FLOTA["cmdr"] = (data.get("commander") or {}).get("name") or FLOTA["cmdr"]
            flota_pide()
    except Exception:
        logger.exception("CDSN: no se pudo leer la flota de los datos de Frontier")
    return None


def flota_pide():
    if flota_on() and FLOTA["naves"] and FLOTA["cmdr"]:
        Q.put("flota")


def flota_envia(s):
    if not flota_on() or not FLOTA["naves"] or not FLOTA["cmdr"]:
        return
    R = roles()
    naves = []
    for sid, n in sorted(FLOTA["naves"].items()):
        r = R.get(sid) or {}
        naves.append({"id": sid, "tipo": n.get("tipo", "?"), "nombre": n.get("nombre", ""), "sistema": n.get("sistema", ""),
                      "estacion": n.get("estacion", ""), "valor": int(n.get("valor") or 0), "actual": bool(n.get("actual")),
                      "rol": r.get("rol", ""), "carga": int(r.get("carga") or 0), "salto": float(r.get("salto") or 0)})
    h = json.dumps(naves, sort_keys=True)
    if h == FLOTA["huella"] and time.time() - FLOTA["enviada"] < 86400:
        return
    try:
        r = s.post(SERVIDOR + "/flota", json={"cmdr": FLOTA["cmdr"], "naves": naves}, headers={"X-CDSN-Clave": clave()}, timeout=20)
        r.raise_for_status()
        FLOTA["huella"], FLOTA["enviada"] = h, time.time()
        logger.info(f"CDSN: flota enviada ({len(naves)} naves)")
    except Exception as e:
        logger.warning(f"CDSN: no se pudo enviar la flota: {e}")


def avisa():
    """Pide al hilo de la ventana que repinte (nunca se toca Tk desde otro hilo)."""
    w = UI.get("frame")
    if w is not None and not config.shutting_down:
        try:
            w.event_generate("<<CDSNPinta>>", when="tail")
        except Exception:
            pass


def plugin_app(parent: tk.Frame):
    f = tk.Frame(parent)
    f.columnconfigure(0, weight=1)
    UI["frame"] = f
    UI["tit"] = tk.Label(f, text="CDSN · cargando datos…", anchor="w", font=("TkDefaultFont", 9, "bold"), foreground="#66cbff")
    UI["tit"].grid(row=0, column=0, sticky="we")
    UI["lin"] = []
    for i in range(6):
        lb = tk.Label(f, text="", anchor="w", justify="left", wraplength=260)
        lb.grid(row=i + 1, column=0, sticky="we")
        UI["lin"].append(lb)
    UI["btn"] = tk.Button(f, text="La Crónica de Sion ↗", command=lambda: webbrowser.open(L.WEB), cursor="hand2")
    UI["btn"].grid(row=7, column=0, sticky="w", pady=(2, 0))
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
    if not D.get("F"):
        return
    try:
        tit, lineas = L.panel(D, E)
    except Exception as e:
        logger.exception("CDSN: error al preparar el panel")
        tit, lineas = "CDSN", [(f"Error: {e}", "bad")]
    if compartiendo() and E.get("envio"):
        lineas = list(lineas)[:5] + [(f"↑ Compartir: {E['envio']}", "mu")]   # v0.2
    if E.get("act_lista"):
        lineas = list(lineas)[:5] + [(f"⟳ CDSN v{E['act_lista']} lista: reinicia EDMC para usarla", "am")]   # v0.2.5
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
    if config.get_bool("cdsn_flota", default=False):
        try:
            if ev == "Loadout":
                flota_loadout(entry)
            elif ev == "StoredShips":
                flota_stored(entry)
        except Exception:
            logger.exception("CDSN: error al leer la flota")
    # v0.2: acciones a favor de CDSN (solo si el CMDR comparte)
    try:
        registra(cmdr, system, station, entry)
    except Exception:
        logger.exception("CDSN: error al registrar una acción")
    if state and state.get("Cargo") is not None:
        E["cargo"] = dict(state.get("Cargo") or {})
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
              nb.Label(f, text="Solo se envía lo que haces A FAVOR DE CDSN y tu nombre de CMDR; nunca dónde estás ni nada más."),
              nb.Checkbutton(f, text="Compartir mi flota con el Almirantazgo (naves, rol, capacidad y dónde está cada una, también la que llevas)",
                             variable=VAR["flota"]),
              nb.Label(f, text="Sirve para planificar operaciones. Solo la ven el almirante y el estado mayor, no la web pública.\n"
                               "Usa la misma clave. Se actualiza al atracar, al abrir el astillero y al cambiar de nave.")):
        w.grid(row=r, column=0, sticky="w", padx=10, pady=3)
        r += 1
    return f


def prefs_changed(cmdr, is_beta):
    if "activo" in VAR:
        config.set("cdsn_activo", bool(VAR["activo"].get()))
    if "auto" in VAR:
        AUTO["on"] = bool(VAR["auto"].get())
        config.set("cdsn_auto", AUTO["on"])
    if "flota" in VAR:
        config.set("cdsn_flota", bool(VAR["flota"].get()))
        if VAR["flota"].get():
            flota_pide()
    if "comp" in VAR:
        config.set("cdsn_compartir", bool(VAR["comp"].get()))
        config.set("cdsn_clave", VAR["clave"].get().strip())
    pinta()
