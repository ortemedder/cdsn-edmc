"""
Autosalto · plugin de EDMC para quien usa el Autosalto Elite.

Enseña en la ventana de EDMC y encima del juego (overlay) lo que está haciendo el Autosalto: fase, salto, destino,
combustible, temperatura, tiempos, neutrones y avisos. Solo LEE los archivos que el Autosalto ya escribe en su
carpeta (autosalto_activo.json, registro_saltos.csv, ...). No envía nada a ningún sitio.
Los botones Pausa / Seguir (apagados por defecto) crean o borran pausa.flag, igual que el lanzador.
"""
import logging
import os
import re
import sys
import threading
import time
import tkinter as tk
from queue import Queue, Empty
from tkinter import ttk, filedialog

import myNotebook as nb
from config import appname, config
from theme import theme

_Entrada = getattr(nb, "EntryMenu", None) or getattr(nb, "Entry", None) or ttk.Entry
_Boton = getattr(nb, "Button", None) or ttk.Button

try:
    import timeout_session
except ImportError:
    timeout_session = None
import requests

DIR = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, DIR)
import autosalto_logica as L

VERSION = "0.1.0"
NOMBRE = "Autosalto"
plugin_name = __name__.split(".")[0] if "." in __name__ else "Autosalto"
logger = logging.getLogger(f"{appname}.{plugin_name}")

COLORES = {"ok": "#5adc78", "bad": "#ff5a46", "am": "#ffd228", "mu": "#9a8a6a"}
SIMB = {"🌡": "°", "🔥": "✹", "⛽": "⛽", "⏱": "◷", "🔧": "✚"}

# Estado compartido entre hilos
C = {"A": None, "carpeta": "", "ruta": [], "spansh": ([], 0), "R": {}, "rid": "", "mod": None,
     "sobre_rep": 0, "rep_cada": 25, "sis": "", "fuel": None, "fuel_max": None, "gastos": []}
UI = {}
PARAR = threading.Event()
MT = {}                # fecha de cada archivo ya leído
EV = {"antes": {}, "fin_mt": None, "neu": False, "ult_barra": 0}


def seguro(t):
    for a, b in SIMB.items():
        t = t.replace(a, b)
    return "".join(c for c in t if ord(c) < 0x10000).strip()


def opt(k, defecto):
    v = config.get_bool(f"as_{k}", default=defecto)
    return defecto if v is None else bool(v)


# ---------- se actualiza solo desde GitHub (igual que CDSN) ----------
REPO = "https://raw.githubusercontent.com/ortemedder/cdsn-edmc/main/Autosalto/"
ACT_FICHEROS = ("load.py", "autosalto_logica.py", "LEEME.txt")
ACT_CADA = 6 * 3600
AUTO = {"ult": 0, "lista": None}


def num_version(v):
    try:
        return tuple(int(x) for x in v.strip().split("."))
    except Exception:
        return (0,)


def actualizar():
    AUTO["ult"] = time.time()
    if not opt("auto", True) or AUTO["lista"]:
        return
    try:
        s = timeout_session.new_session() if timeout_session else requests.Session()
        r = s.get(REPO + "load.py", params={"v": int(time.time() // 300)}, timeout=20)
        r.raise_for_status()
        m = re.search(r'^VERSION = "([\d.]+)"', r.text, re.M)
        if not m or num_version(m.group(1)) <= num_version(VERSION):
            return
        txt = {"load.py": r.text}
        for f in ACT_FICHEROS[1:]:
            q = s.get(REPO + f, params={"v": int(time.time() // 300)}, timeout=20)
            q.raise_for_status()
            txt[f] = q.text
        for f, t in txt.items():
            if f.endswith(".py"):
                compile(t, f, "exec")
        for f, t in txt.items():
            dst = os.path.join(DIR, f)
            with open(dst + ".nuevo", "w", encoding="utf-8", newline="\n") as fh:
                fh.write(t)
            if os.path.exists(dst):
                try:
                    os.replace(dst, dst + ".anterior")
                except OSError:
                    pass
            os.replace(dst + ".nuevo", dst)
        AUTO["lista"] = m.group(1)
        logger.info(f"Autosalto: v{AUTO['lista']} descargada; se usará al reiniciar EDMC")
        avisa()
    except Exception as e:
        logger.warning(f"Autosalto: no se pudo comprobar si hay versión nueva: {e}")


# ---------- overlay (motor de la v0.3.4 de CDSN) ----------
OVC = {"fa": "#5adc78", "am": "#ff8c00", "gr": "#ff5a46", "mu": "#a09888", "": "#ff8c00"}
OVD = {"fa": "#1e5a2a", "am": "#6a3a00", "gr": "#6a2018", "mu": "#484440", "": "#6a3a00"}   # apagado al parpadear
OV = {"o": None, "prob": 0, "estado": "sin comprobar"}
OVQ = Queue()
ESQUINAS = ("abajo derecha", "abajo izquierda", "arriba derecha", "arriba izquierda")
ALTO = {"abajo": {"fin": 680, "info": 770, "aviso": 822, "barra": 880},
        "arriba": {"barra": 40, "aviso": 92, "info": 150, "fin": 210}}
OVP = {"esq": "abajo derecha", "dx": 0, "dy": 0}
BLOQUES = {"barra": "Barra fija (fase, salto, destino, combustible, temperatura, tiempos)",
           "aviso": "Avisos en rojo (parado, calor, combustible, no repostable, interdicción, disipadores)",
           "info": "Al llegar a cada sistema, neutrones y sobrecargas",
           "fin": "Resumen al terminar el viaje"}


def num(t):
    try:
        return max(-1200, min(1200, int(str(t).strip() or 0)))
    except ValueError:
        return 0


def ovp_carga():
    e = config.get_str("as_ov_esq", default="") or ""
    OVP.update(esq=e if e in ESQUINAS else ESQUINAS[0], dx=num(config.get_str("as_ov_dx", default="0")),
               dy=num(config.get_str("as_ov_dy", default="0")))


def sitio(clave, lineas):
    arr, der = OVP["esq"].split()
    y = ALTO[arr][clave] + OVP["dy"]
    if der == "derecha":
        ancho = max((len(seguro(t)) * (12 if tam == "large" else 8.5) for t, _, _, tam in lineas), default=0)
        x = 1260 - int(ancho)
    else:
        x = 20
    return max(0, min(1260, x + OVP["dx"])), max(0, min(940, y))


def ov_cliente():
    if OV["o"] is not None:
        return OV["o"]
    if time.time() - OV["prob"] < 60:
        return None
    OV["prob"] = time.time()
    import importlib
    plugins = os.path.dirname(DIR)
    for c in sorted(os.listdir(plugins)) if os.path.isdir(plugins) else []:
        for sub in (os.path.join(plugins, c), os.path.join(plugins, c, "EDMCOverlay")):
            if os.path.isfile(os.path.join(sub, "edmcoverlay.py")) and sub not in sys.path:
                sys.path.append(sub)
    for nom in ("EDMCOverlay.edmcoverlay", "edmcoverlay", "EDMCModernOverlay.edmcoverlay"):
        try:
            m = importlib.import_module(nom)
            if hasattr(m, "Overlay"):
                OV["o"], OV["estado"] = m.Overlay(), "detectado ✓"
                return OV["o"]
        except Exception as e:
            logger.debug(f"Autosalto: sin overlay en {nom}: {e}")
    OV["estado"] = "no encontrado (instala EDMCModernOverlay o EDMCOverlay)"
    return None


def ov_manda(i, txt, tono, x, y, ttl, tam, apagado=False):
    o = ov_cliente()
    if o is None:
        return
    try:
        o.send_message(i, re.sub(r"(?<=\S) {2,}", " ", seguro(txt)), (OVD if apagado else OVC).get(tono, OVC[""]),
                       x, y, ttl=ttl, size=tam)
    except Exception as e:
        logger.debug(f"Autosalto: el overlay no responde: {e}")
        OV["o"], OV["prob"] = None, 0


def ov_bloque(clave, lineas, ttl=12, forzar=False):
    if not lineas or not forzar and not (opt("overlay", True) and opt(f"b_{clave}", True)):
        return
    OVQ.put((clave, lineas, ttl))


def ov_borra(clave):
    OVQ.put((clave, [], 0))


def ov_hilo():
    vivos, fase = {}, False
    while not PARAR.is_set():
        try:
            clave, lineas, ttl = OVQ.get(timeout=0.5)
            x, y = sitio(clave, lineas or [("", "", 0, "normal")])
            fin = time.time() + ttl
            for k in [k for k in vivos if k.startswith(f"as_{clave}_")]:
                vivos.pop(k)
            for n in range(5):
                i = f"as_{clave}_{n}"
                if n < len(lineas):
                    t, tono, parp, tam = lineas[n]
                    ov_manda(i, t, tono, x, y, ttl, tam)
                    if parp:
                        vivos[i] = (t, tono, x, y, tam, fin)
                    y += 30 if tam == "large" else 22
                else:
                    ov_manda(i, "", "", x, y, 1, "normal")
            continue
        except Empty:
            pass
        except Exception:
            logger.exception("Autosalto: error en el overlay")
        fase, ahora = not fase, time.time()
        for i, (t, tono, x, y, tam, fin) in list(vivos.items()):
            if ahora >= fin:
                vivos.pop(i)
            else:
                ov_manda(i, t, tono, x, y, max(1, int(fin - ahora) + 1), tam, apagado=fase)


# ---------- lectura de la carpeta del Autosalto ----------
def carpeta():
    return (config.get_str("as_carpeta", default="") or "").strip()


def cambiado(nombre):
    """True si el archivo cambió desde la última vez (o desapareció)."""
    try:
        m = os.path.getmtime(os.path.join(C["carpeta"], nombre))
    except OSError:
        m = None
    if MT.get(nombre, "x") == m:
        return False
    MT[nombre] = m
    return True


def rep_cada():
    d = L._json(os.path.join(C["carpeta"], "mis_ajustes.json")) or {}
    try:
        return int(d.get("REPARAR_CADA") or 25)
    except (TypeError, ValueError):
        return 25


def lee_todo(primera=False):
    C["carpeta"] = carpeta()
    if not C["carpeta"]:
        return
    A = L.latido(C["carpeta"])
    C["A"] = A
    if cambiado("ruta_id.json") or primera:
        C["rid"] = L.ruta_id(C["carpeta"])
    if cambiado("registro_saltos.csv") or primera:
        C["R"] = L.registro(C["carpeta"], C["rid"])
    if cambiado("ruta_spansh.csv") | cambiado("spansh_progreso.json") or primera:
        C["spansh"] = L.spansh(C["carpeta"])
    if cambiado("modulos.json") or primera:
        C["mod"] = L.modulo_bajo(C["carpeta"])
    if cambiado("reparacion.json") or primera:
        C["sobre_rep"] = L.sobrecargas_rep(C["carpeta"])
    if cambiado("mis_ajustes.json") or primera:
        C["rep_cada"] = rep_cada()
    f_cambio = cambiado("viaje_fin.json")
    if primera:
        return
    vivo = L.vivo(A)
    if f_cambio and MT.get("viaje_fin.json"):
        F = L.fin_viaje(C["carpeta"])
        if F:
            C["R"] = L.registro(C["carpeta"], C["rid"])
            ov_borra("barra")
            ov_bloque("fin", L.fin(F, C["R"]), ttl=30)
    if not vivo:
        if EV["antes"]:
            EV["antes"] = {}
            ov_borra("barra")
        return
    for clave, lin, ttl in L.avisos(EV["antes"], A, C):
        ov_bloque(clave, lin, ttl)
    neu = L.en_neutrones(A)
    if neu and not EV["neu"]:
        ov_borra("barra")                       # en el proceso 5 la barra se quita: no molesta al buscar el chorro
        ov_bloque("info", L.linea_neutron(C), ttl=15)
    EV["neu"] = neu
    if not neu and time.time() - EV["ult_barra"] >= 2:
        EV["ult_barra"] = time.time()
        ov_bloque("barra", L.barra(C), ttl=4)
    EV["antes"] = dict(A)


def lector():
    lee_todo(primera=True)
    avisa()
    while not PARAR.wait(1):
        try:
            lee_todo()
        except Exception:
            logger.exception("Autosalto: error leyendo la carpeta")
        avisa()
        if time.time() - AUTO["ult"] > ACT_CADA:
            threading.Thread(target=actualizar, daemon=True).start()
            AUTO["ult"] = time.time()


# ---------- EDMC ----------
def plugin_start3(plugin_dir: str) -> str:
    ovp_carga()
    threading.Thread(target=lector, name="Autosalto-lee", daemon=True).start()
    threading.Thread(target=ov_hilo, name="Autosalto-overlay", daemon=True).start()
    return NOMBRE


def plugin_stop() -> None:
    PARAR.set()


def avisa():
    w = UI.get("frame")
    if w is not None and not config.shutting_down:
        try:
            w.event_generate("<<AutosaltoPinta>>", when="tail")
        except Exception:
            pass


def pausa(on):
    c = carpeta()
    if not c:
        return
    p = os.path.join(c, "pausa.flag")
    try:
        if on:
            open(p, "w").close()
        elif os.path.exists(p):
            os.remove(p)
    except OSError as e:
        logger.warning(f"Autosalto: no se pudo {'crear' if on else 'borrar'} pausa.flag: {e}")


def plugin_app(parent: tk.Frame):
    f = tk.Frame(parent)
    f.columnconfigure(0, weight=1)
    UI["frame"] = f
    UI["tit"] = tk.Label(f, text="AUTOSALTO", anchor="w", font=("TkDefaultFont", 9, "bold"), foreground="#ff8c00")
    UI["tit"].grid(row=0, column=0, sticky="we")
    UI["lin"] = []
    for i in range(12):
        lb = tk.Label(f, text="", anchor="w", justify="left", wraplength=300)
        lb.grid(row=i + 1, column=0, sticky="we")
        UI["lin"].append(lb)
    g = tk.Frame(f)
    UI["bP"] = tk.Button(g, text="⏸ Pausa", command=lambda: pausa(True), cursor="hand2")
    UI["bS"] = tk.Button(g, text="▶ Seguir", command=lambda: pausa(False), cursor="hand2")
    UI["bP"].grid(row=0, column=0, padx=(0, 4))
    UI["bS"].grid(row=0, column=1)
    g.grid(row=13, column=0, sticky="w", pady=(2, 0))
    UI["botones"] = g
    f.bind_all("<<AutosaltoPinta>>", lambda e: pinta())
    theme.update(f)
    pinta()
    return f


def pinta():
    if not UI:
        return
    if not opt("panel", True):
        UI["tit"]["text"] = "Autosalto (panel apagado en Ajustes)"
        for lb in UI["lin"]:
            lb.grid_remove()
        UI["botones"].grid_remove()
        return
    try:
        tit, lineas = L.panel(C)
    except Exception as e:
        logger.exception("Autosalto: error al preparar el panel")
        tit, lineas = "AUTOSALTO", [(f"Error: {e}", "bad")]
    if AUTO["lista"]:
        lineas = list(lineas) + [(f"⟳ Autosalto v{AUTO['lista']} lista: reinicia EDMC para usarla", "am")]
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
    if opt("botones", False) and L.vivo(C.get("A")):
        UI["botones"].grid()
    else:
        UI["botones"].grid_remove()


def journal_entry(cmdr, is_beta, system, station, entry, state):
    ev = entry.get("event")
    try:
        if ev in ("FSDJump", "Location", "CarrierJump"):
            C["sis"] = entry.get("StarSystem") or system or ""
            if entry.get("FuelLevel") is not None:
                C["fuel"] = float(entry["FuelLevel"])
            if ev == "FSDJump" and entry.get("FuelUsed"):
                C["gastos"] = (C["gastos"] + [float(entry["FuelUsed"])])[-5:]
            if ev == "FSDJump" and L.vivo(C.get("A")):
                cls = next((c for s, c in C["ruta"] if s == C["sis"]), None) or (C.get("A") or {}).get("clase")
                ov_bloque("info", L.llegada(C["A"], C["sis"], cls, entry.get("JumpDist"),
                                            (C["A"] or {}).get("este")), ttl=8)
        elif ev == "Loadout" and isinstance(entry.get("FuelCapacity"), dict):
            C["fuel_max"] = float(entry["FuelCapacity"].get("Main") or 0) or None
        elif ev == "FuelScoop" and entry.get("Total") is not None:
            C["fuel"] = float(entry["Total"])
        elif ev == "NavRoute" and entry.get("Route"):
            C["ruta"] = [(x.get("StarSystem"), x.get("StarClass")) for x in entry["Route"]]
        elif ev == "NavRouteClear":
            C["ruta"] = []
        elif ev == "StartJump" and entry.get("JumpType") == "Hyperspace":
            dest, cls = entry.get("StarSystem") or "", entry.get("StarClass")
            sig = [c for _, c in L.siguientes(C["ruta"], dest, 10)]
            fuel = C["fuel"] if C["fuel"] is not None else (C.get("A") or {}).get("fuel")
            gasto = max(C["gastos"]) if C["gastos"] else (C.get("A") or {}).get("gasto")
            lin = L.aviso_salto(dest, cls, fuel, gasto, sig)
            if lin:
                ov_bloque("aviso", lin, ttl=15)
        elif ev == "JetConeBoost":
            sig = L.siguientes(C["ruta"], C["sis"], 1)
            ov_bloque("info", L.sobrecarga(float(entry.get("BoostValue") or 4), sig[0] if sig else None), ttl=5)
        elif ev == "Interdicted":
            ov_bloque("aviso", [("⚠ INTERDICCIÓN · el autosalto se somete y sale saltando", "gr", 1, "normal")], ttl=15)
        elif ev == "HeatWarning" and not L.vivo(C.get("A")):
            ov_bloque("aviso", [("🔥 CALOR · cuidado con la estrella", "gr", 1, "normal")], ttl=8)
    except Exception:
        logger.exception("Autosalto: error con un evento del diario")
    avisa()


def dashboard_entry(cmdr, is_beta, entry):
    f = (entry or {}).get("Fuel")
    if isinstance(f, dict) and f.get("FuelMain") is not None:
        C["fuel"] = float(f["FuelMain"])


# ---------- pestaña Autosalto en Ajustes ----------
VAR = {}


def ov_prueba():
    OV["prob"] = 0
    if "esq" in VAR:
        e = VAR["esq"].get()
        OVP.update(esq=e if e in ESQUINAS else ESQUINAS[0], dx=num(VAR["dx"].get()), dy=num(VAR["dy"].get()))
    A = {"fase": "Saltando", "saltos": 36, "total": 112, "dest": "Col 285 Sector AB-C d12", "clase": "K",
         "fuel": 25.0, "fuel_max": 32.0, "temp": 64, "media": 48, "t": time.time()}
    ov_bloque("barra", L.barra({"A": A}), ttl=20, forzar=True)
    ov_bloque("aviso", [("⚠ ESTRELLA NO REPOSTABLE (L) · combustible para 1 salto y la próxima está a 2", "gr", 1, "normal")],
              ttl=20, forzar=True)
    ov_bloque("info", L.linea_neutron({"sobre_rep": 14, "rep_cada": 25}), ttl=20, forzar=True)
    ov_bloque("fin", L.fin({"destino": "Colonia (PRUEBA)", "segundos": 5460},
                           {"saltos": 112, "dist": 4205, "seg": 5460, "repost": 3, "sobre": 14, "rep": 2, "fallos": 0}),
              ttl=20, forzar=True)
    if VAR.get("ovest") is not None:
        UI["frame"].after(1500, lambda: VAR["ovest"].configure(text=f"Overlay: {OV['estado']}"))


def buscar():
    d = filedialog.askdirectory(title="Carpeta del Autosalto (la que tiene autosalto.py o el .exe)",
                                initialdir=VAR["carpeta"].get() or os.path.expanduser("~"))
    if d:
        VAR["carpeta"].set(os.path.normpath(d))


def plugin_prefs(parent, cmdr, is_beta):
    f = nb.Frame(parent)
    VAR["carpeta"] = tk.StringVar(value=carpeta())
    for k, d in (("panel", True), ("overlay", True), ("botones", False), ("auto", True)):
        VAR[k] = tk.BooleanVar(value=opt(k, d))
    for k in BLOQUES:
        VAR[f"b_{k}"] = tk.BooleanVar(value=opt(f"b_{k}", True))
    r = 0

    def fila(w, **kw):
        nonlocal r
        w.grid(row=r, column=0, sticky="w", padx=10, pady=kw.get("pady", 3))
        r += 1

    fila(nb.Label(f, text=f"Autosalto · v{VERSION} · solo lee los archivos del Autosalto, no envía nada"))
    g = nb.Frame(f)
    nb.Label(g, text="Carpeta del Autosalto:").grid(row=0, column=0, padx=(0, 6))
    _Entrada(g, textvariable=VAR["carpeta"], width=48).grid(row=0, column=1)
    _Boton(g, text="Buscar…", command=buscar).grid(row=0, column=2, padx=6)
    fila(g)
    fila(nb.Checkbutton(f, text="Mostrar el panel en la ventana de EDMC", variable=VAR["panel"]))
    fila(nb.Checkbutton(f, text="Botones Pausa / Seguir en el panel (hacen lo mismo que los del lanzador)", variable=VAR["botones"]))
    fila(nb.Checkbutton(f, text="Actualizar el plugin solo (se descarga de GitHub y se usa al reiniciar EDMC)", variable=VAR["auto"]))
    fila(nb.Checkbutton(f, text="Avisos dentro del juego (overlay). Necesita EDMCModernOverlay o EDMCOverlay", variable=VAR["overlay"]))
    for k, t in BLOQUES.items():
        fila(nb.Checkbutton(f, text="    " + t, variable=VAR[f"b_{k}"]), pady=0)
    VAR["esq"] = tk.StringVar(value=OVP["esq"])
    VAR["dx"] = tk.StringVar(value=str(OVP["dx"]))
    VAR["dy"] = tk.StringVar(value=str(OVP["dy"]))
    g = nb.Frame(f)
    nb.Label(g, text="Sitio:").grid(row=0, column=0, padx=(0, 6))
    ttk.Combobox(g, textvariable=VAR["esq"], values=ESQUINAS, state="readonly", width=16).grid(row=0, column=1)
    nb.Label(g, text="  mover → (+ derecha, − izquierda):").grid(row=0, column=2)
    _Entrada(g, textvariable=VAR["dx"], width=6).grid(row=0, column=3)
    nb.Label(g, text="  ↓ (+ abajo, − arriba):").grid(row=0, column=4)
    _Entrada(g, textvariable=VAR["dy"], width=6).grid(row=0, column=5)
    fila(g)
    fila(nb.Label(f, text="Recomendado: abajo derecha (no tapa lo que lee el Autosalto). En neutrones la barra se oculta sola."))
    fila(_Boton(f, text="Probar avisos en el juego", command=ov_prueba))
    VAR["ovest"] = nb.Label(f, text=f"Overlay: {OV['estado']}")
    fila(VAR["ovest"])
    return f


def prefs_changed(cmdr, is_beta):
    if "carpeta" in VAR:
        config.set("as_carpeta", VAR["carpeta"].get().strip())
        MT.clear()
        try:
            lee_todo(primera=True)
        except Exception:
            logger.exception("Autosalto: error leyendo la carpeta")
    for k in ("panel", "overlay", "botones", "auto") + tuple(f"b_{k}" for k in BLOQUES):
        if k in VAR:
            config.set(f"as_{k}", bool(VAR[k].get()))
    if "esq" in VAR:
        config.set("as_ov_esq", VAR["esq"].get() if VAR["esq"].get() in ESQUINAS else ESQUINAS[0])
        config.set("as_ov_dx", str(num(VAR["dx"].get())))
        config.set("as_ov_dy", str(num(VAR["dy"].get())))
        ovp_carga()
    pinta()
