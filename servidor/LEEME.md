# Servidor de contribuciones de CDSN (Cloudflare Worker + D1)

Recibe lo que los CMDR comparten desde el plugin de EDMC (solo si lo activan) y publica un resumen para la web.
Dirección: https://cdsn.ortemedder-de7.workers.dev · base de datos D1: `cdsn`.

## Montarlo (una vez, desde el panel de Cloudflare)

1. **Tabla:** Storage & Databases → D1 → `cdsn` → **Console** → pega el contenido de `schema.sql` → **Execute**.
2. **Código:** Workers → `cdsn` → **Edit code** → borra lo que hay, pega `worker.js` → **Deploy**.
3. **Base de datos al Worker:** Workers → `cdsn` → **Settings → Bindings → Add → D1 database** · *Variable name* `DB` · *D1 database* `cdsn` → **Save/Deploy**.
4. **Clave de escuadrón:** Workers → `cdsn` → **Settings → Variables and Secrets → Add** · *Type* **Secret** · *Name* `CLAVE` · *Value* la clave que inventes → **Deploy**.
   Es la que los CMDR ponen en EDMC (pestaña CDSN). Si se filtra, cámbiala aquí y avisa en Discord.
5. **Prueba:** abre https://cdsn.ortemedder-de7.workers.dev/resumen → debe salir un JSON (vacío al principio).

## Direcciones
- `POST /accion` (cabecera `X-CDSN-Clave`): lista de acciones `{cmdr, tipo, t, sistema, estacion, valor, inf, detalle, huella}`.
  Tipos: `mision`, `comercio`, `mineria`, `recompensa`, `bonos`, `exploracion`, `zc`. Se ignoran repetidas (huella) y las de más de 30 días.
- `GET /resumen`: totales por CMDR y tipo (7 días), por CMDR (30 días), por sistema (7 días) y las 20 últimas. Caché de 5 minutos.

Plan gratuito de Cloudflare: 100.000 peticiones al día y 5 GB de D1, muy por encima de lo que necesita el escuadrón.
