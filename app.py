"""Compatibilidad con el comando de inicio existente: `uvicorn app:app`."""
from seguimiento.main import crear_app

app = crear_app()
