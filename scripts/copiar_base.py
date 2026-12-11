"""Copia todos los datos de una base de datos a otra (por ejemplo, de Render a Neon).

Uso:
    python -m scripts.copiar_base --origen URL_ORIGEN --destino URL_DESTINO

- Crea las tablas en el destino con el esquema actual de la aplicación.
- Copia contratos, reportes, configuración y auditoría conservando los id.
  No copia los códigos de acceso (son temporales).
- Se detiene si el destino ya tiene contratos, para no mezclar datos.
- Al final compara el número de filas de cada tabla en origen y destino.

Las URL se pueden pasar también en las variables ORIGEN_URL y DESTINO_URL para
no dejarlas en el historial de la terminal.
"""
from __future__ import annotations

import argparse
import os
import sys

from sqlalchemy import MetaData, create_engine, func, select, text

from seguimiento import database

TABLAS = ["contratos", "reportes_mensuales", "configuracion", "auditoria"]
LOTE = 500


def _url(valor: str) -> str:
    if valor.startswith("postgres://"):
        valor = "postgresql://" + valor[len("postgres://"):]
    if valor.startswith("postgresql://"):
        valor = "postgresql+psycopg2://" + valor[len("postgresql://"):]
    return valor


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--origen", default=os.getenv("ORIGEN_URL"))
    parser.add_argument("--destino", default=os.getenv("DESTINO_URL"))
    args = parser.parse_args()
    if not args.origen or not args.destino:
        parser.error("Indique --origen y --destino (o ORIGEN_URL y DESTINO_URL).")

    origen = create_engine(_url(args.origen), pool_pre_ping=True)
    destino = create_engine(_url(args.destino), pool_pre_ping=True)

    # Esquema del destino igual al de la aplicación.
    database.preparar_esquema(destino)

    meta_o, meta_d = MetaData(), MetaData()
    meta_o.reflect(bind=origen, only=[t for t in TABLAS])
    meta_d.reflect(bind=destino, only=TABLAS)

    with destino.connect() as c:
        if c.scalar(select(func.count()).select_from(meta_d.tables["contratos"])):
            print("El destino ya tiene contratos. No se copió nada para no mezclar datos.")
            return 1

    for nombre in TABLAS:
        t_o, t_d = meta_o.tables[nombre], meta_d.tables[nombre]
        columnas = [c.name for c in t_o.columns if c.name in t_d.columns]
        with origen.connect() as co, destino.begin() as cd:
            filas = [dict(r._mapping) for r in co.execute(select(*[t_o.c[c] for c in columnas]))]
            for i in range(0, len(filas), LOTE):
                cd.execute(t_d.insert(), filas[i:i + LOTE])
            if destino.dialect.name == "postgresql" and "id" in t_d.columns:
                cd.execute(text(
                    f"SELECT setval(pg_get_serial_sequence('{nombre}', 'id'), "
                    f"COALESCE((SELECT MAX(id) FROM {nombre}), 0) + 1, false)"
                ))
        print(f"{nombre}: {len(filas)} filas copiadas")

    ok = True
    for nombre in TABLAS:
        with origen.connect() as co, destino.connect() as cd:
            n_o = co.scalar(select(func.count()).select_from(meta_o.tables[nombre]))
            n_d = cd.scalar(select(func.count()).select_from(meta_d.tables[nombre]))
        estado = "OK" if n_o == n_d else "DIFERENTE"
        ok &= n_o == n_d
        print(f"Verificación {nombre}: origen {n_o} · destino {n_d} · {estado}")
    return 0 if ok else 2


if __name__ == "__main__":
    sys.exit(main())
