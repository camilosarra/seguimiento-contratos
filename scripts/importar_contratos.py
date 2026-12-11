"""Carga inicial o actualización de contratos desde un Excel.

Uso:
    python -m scripts.importar_contratos ruta/al/archivo.xlsx [--sobrescribir]

Lee DATABASE_URL del entorno. El Excel no debe guardarse en el repositorio.
"""
import argparse

from seguimiento import database
from seguimiento.config import settings
from seguimiento.services import importar_excel


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("archivo")
    parser.add_argument("--sobrescribir", action="store_true", help="Reemplaza datos existentes con los del archivo")
    args = parser.parse_args()

    eng = database.configurar(settings.database_url)
    database.preparar_esquema(eng)
    db = database.SessionLocal()
    with open(args.archivo, "rb") as f:
        res = importar_excel(db, f.read(), sobrescribir=args.sobrescribir)
    db.close()
    print(f"Creados: {res.creados} | Actualizados: {res.actualizados} | Sin cambios: {res.sin_cambios}")
    if res.columnas_faltantes:
        print("Columnas no encontradas:", ", ".join(res.columnas_faltantes))
    for e in res.errores:
        print(" -", e)


if __name__ == "__main__":
    main()
