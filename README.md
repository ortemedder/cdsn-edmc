# CDSN · plugin de EDMC para Caballeros de Sion

Panel de **Caballeros de Sion (CDSN)** dentro de la ventana de [EDMC](https://github.com/EDCD/EDMarketConnector).
Cambia solo según dónde estás:

- **En un sistema de CDSN:** influencia, si es bastión, la alerta del momento, la tarea del último parte de la IA y los hotspots de minería.
- **Atracado en una estación de CDSN:** «vender aquí sube nuestra influencia», lo que mejor paga y la demanda (no vender más del 5 % de golpe).
- **Atracado en un portanaves con minerales:** aviso de que vender ahí **no** sube a CDSN.
- **Al comprar mercancía:** a qué estación de CDSN llevarla y cuánto se gana por tonelada.
- **Con minerales en la bodega:** la estación de CDSN que mejor los paga.
- **En cualquier otro sitio:** el titular del último parte de La Crónica de Sion.

Solo **lee** los datos públicos de CDSN en GitHub (`ortemedder/cdsn-datos`). **No envía nada.**

## Instalación (2 minutos)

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
