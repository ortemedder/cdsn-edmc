-- Base de datos D1 «cdsn» · acciones de los CMDR a favor de Caballeros de Sion
CREATE TABLE IF NOT EXISTS acciones (
  id        INTEGER PRIMARY KEY AUTOINCREMENT,
  t         INTEGER NOT NULL,          -- hora de la acción en el juego (segundos)
  recibido  INTEGER NOT NULL,          -- hora en que llegó al servidor
  cmdr      TEXT    NOT NULL,
  tipo      TEXT    NOT NULL,          -- mision | comercio | mineria | recompensa | bonos | exploracion | zc
  sistema   TEXT,
  estacion  TEXT,
  valor     INTEGER DEFAULT 0,         -- créditos (beneficio, recompensa…) o número (bajas)
  inf       INTEGER DEFAULT 0,         -- influencia de la misión: número de «+» (0-5)
  detalle   TEXT,
  huella    TEXT UNIQUE,               -- para no contar dos veces la misma acción
  grupo     TEXT                       -- almirante | estado mayor | pilotos | novatos | jugadores (según la clave usada)
);
CREATE INDEX IF NOT EXISTS i_t ON acciones(t);
CREATE INDEX IF NOT EXISTS i_cmdr ON acciones(cmdr);
