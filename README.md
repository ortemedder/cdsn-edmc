# CDSN · plugin de EDMC para Caballeros de Sion

Panel de **Caballeros de Sion (CDSN)** dentro de la ventana de [EDMC](https://github.com/EDCD/EDMarketConnector).
Cambia solo según dónde estás:

- **En un sistema de CDSN:** influencia, si es bastión, la alerta del momento, la tarea del último parte de la IA y los hotspots de minería.
- **Atracado en una estación de CDSN:** «vender aquí sube nuestra influencia», lo que mejor paga y la demanda (no vender más del 5 % de golpe).
- **Atracado en un portanaves con minerales:** aviso de que vender ahí **no** sube a CDSN.
- **Al comprar mercancía:** a qué estación de CDSN llevarla y cuánto se gana por tonelada.
- **Con minerales en la bodega:** la estación de CDSN que mejor los paga.
- **En cualquier otro sitio:** el titular del último parte de La Crónica de Sion.

**Desde la v0.3.5**, solo en tu ordenador: lo que llevas hecho **hoy por CDSN**, tus **recompensas de CDSN sin cobrar** y dónde cobrarlas, y un aviso si algo **nos perjudica** (misión de CDSN fallada o abandonada, delito contra CDSN). En «Mis naves», la hora de llegada de las que están en traslado.

**Desde la v0.3.6**, «Mis naves» tiene buscador, filtro por rol y orden por columnas; «¿Qué nave uso?» propone tu nave adecuada más cercana a cada alerta de CDSN; marca las naves con delitos pendientes y suma el valor de la flota. Nada de esto se envía.

**Avisos dentro del juego (v0.3):** con el plugin [EDMCModernOverlay](https://github.com/SweetJonnySauce/EDMCModernOverlay) (o EDMCOverlay) instalado, salen encima de Elite: el sistema de CDSN al llegar, el marcador de combate (a pie o en nave), qué hacer hoy y «acciones compartidas». Se prueba en Ajustes → CDSN.

El panel solo **lee** los datos públicos de CDSN en GitHub (`ortemedder/cdsn-datos`).

**Compartir (opcional, desde la v0.2):** en la pestaña **CDSN** de los ajustes puedes activar «Compartir con CDSN lo que hago por la facción» y poner la **clave de escuadrón** que te da el almirante. Entonces se envía al servidor de CDSN solo lo que haces **a favor de Caballeros de Sion** (misiones con su influencia, ventas con beneficio y minería en sus estaciones, recompensas y bonos de CDSN, exploración vendida en sus estaciones y bajas en zonas de conflicto) con tu nombre de CMDR. Nunca dónde estás ni nada más. Viene **desactivado**. El botón **«Ver qué se envía»** enseña exactamente qué sale de tu ordenador (o qué saldría). Si falla la conexión, lo pendiente se guarda en un fichero y se reintenta.

📘 **Manual completo para los CMDR:** [CDSN/MANUAL.txt](CDSN/MANUAL.txt)

## Instalación (2 minutos)

Para actualizar, igual: sustituye la carpeta `CDSN` por la nueva y reinicia EDMC.

1. Descarga este repositorio: botón verde **Code → Download ZIP**.
2. En EDMC: **File → Settings → Plugins → Open** (abre la carpeta de plugins).
3. Copia dentro la carpeta **`CDSN`** del ZIP (la que tiene `load.py`).
4. Cierra y vuelve a abrir EDMC. Verás el panel debajo de System / Station y una pestaña **CDSN** en los ajustes.

## Importante para que tus saltos cuenten

En EDMC, **File → Settings → EDDN**:
- ✅ *Send station data to the Elite Dangerous Data Network*
- ✅ *Send system and scan data to the Elite Dangerous Data Network*
- ❌ *Delay sending until docked* (**desmarcada**: así basta con saltar y hacer el escáner, sin atracar)

---
Creado por ortemedder@gmail.com (almirante ORTEM ED DER) con Claude.

## Servidor
El código del servidor de contribuciones (Cloudflare) está en la carpeta `servidor/`; los CMDR no lo necesitan.
