# Servidor de contribuciones de CDSN (Cloudflare Worker + D1) · v1

Recibe lo que los CMDR comparten desde el plugin de EDMC (solo si lo activan) y publica un resumen para la web.
Dirección: https://cdsn.ortemedder-de7.workers.dev · base de datos D1: `cdsn`.

## Montarlo (una vez, desde el panel de Cloudflare)

Cloudflare coge el código de este repositorio y lo vuelve a desplegar solo cada vez que se fusiona algo en `main`.

1. **Conectar con GitHub:** Workers → `cdsn` → **Settings → Build → Connect** (Git repository).
   Autoriza la app de Cloudflare en GitHub (solo el repositorio `cdsn-edmc`) y elige:
   - *Repository*: `ortemedder/cdsn-edmc` · *Branch*: `main`
   - *Root directory* (o *Path*): `servidor`
   - *Build command*: vacío · *Deploy command*: `npx wrangler deploy`
   Guarda. Hará el primer despliegue solo (la base de datos D1 ya va enlazada en `wrangler.toml`).
2. **Claves (una por grupo):** Workers → `cdsn` → **Settings → Variables and Secrets → Add** · *Type* **Secret** (nunca *Text*, ni en *Build*):
   - `CLAVE` → almirante · `CLAVE_EM` → estado mayor · `CLAVE_PILOTOS` → pilotos · `CLAVE_NOVATOS` → novatos · `CLAVE_JUGADORES` → jugadores (mismos permisos que pilotos).
   - Cada acción se guarda con su grupo. Para echar a un grupo, cambia o borra solo su clave.
   Es la que los CMDR ponen en EDMC (pestaña CDSN). Si se filtra, cámbiala aquí y avisa en Discord.
3. **Prueba:** abre https://cdsn.ortemedder-de7.workers.dev/resumen → debe salir un JSON (vacío al principio). La tabla se crea sola la primera vez.

`schema.sql` queda como referencia; no hace falta pegarlo.

## Direcciones
- `POST /accion` (cabecera `X-CDSN-Clave`): lista de acciones `{cmdr, tipo, t, sistema, estacion, valor, inf, detalle, huella}`.
  Tipos: `mision`, `comercio`, `mineria`, `recompensa`, `bonos`, `exploracion`, `zc`. Se ignoran repetidas (huella) y las de más de 30 días.
- `GET /resumen`: totales por CMDR y tipo (7 días), por CMDR (30 días), por sistema (7 días) y las 20 últimas. Caché de 5 minutos.
  Las bajas en zona de conflicto (`zc`) no cuentan como acciones ni suman créditos (ya cuentan al cobrar los bonos): salen aparte como `bajas`.

## Cuánto se guardan las acciones
Cada día a las 4:15 UTC se borran solas las acciones de más de **90 días** (según la fecha de la acción en el juego).
El plazo es `DIAS_GUARDAR`, al principio de `worker.js`; no puede bajar de 30, que es lo que usa el resumen.
La flota y la lista de instalados no se borran con esto.

Plan gratuito de Cloudflare: 100.000 peticiones al día y 5 GB de D1, muy por encima de lo que necesita el escuadrón.
