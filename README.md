# Seguimiento de contratos ART

Aplicación web para el reporte mensual de ejecución de contratos por parte de los supervisores y su seguimiento centralizado por el administrador.

## Qué hace

**Supervisores**
- Ingresan con su correo institucional y un **código de 6 dígitos que reciben por correo** (sin contraseñas). El código vence en 10 minutos, sirve una sola vez y se bloquea tras 5 intentos fallidos.
- Ven solo los contratos asociados a su correo, con su estado en el periodo (pendiente o reportado).
- Reportan el porcentaje de ejecución técnica y sus observaciones, y confirman o actualizan sus datos (nombre, identificación, teléfono, dirección, departamento y ciudad).
- Pueden corregir su reporte mientras el periodo esté abierto. Hay un único reporte por contrato y periodo.
- Si la ejecución baja frente al periodo anterior, el sistema exige justificarlo en observaciones.

**Administrador** (correos definidos en `ADMIN_EMAILS`)
- **Dashboard**: contratos activos, reportados, pendientes, sin supervisor, % de cumplimiento, ejecución promedio, cumplimiento por línea de acción, distribución de la ejecución, tendencia de 6 meses, supervisores con pendientes y alertas de retroceso. Permite consultar periodos anteriores.
- **Recordatorios**: envío por correo, con un clic, a todos los supervisores con reportes pendientes.
- **Contratos**: búsqueda y filtros, creación, edición (incluido el correo del supervisor), activación y desactivación, historial de reportes y corrección de reportes.
- **Periodo**: define el mes que se reporta, abre o cierra la recepción y fija la fecha límite.
- **Descargas en Excel**: reporte del periodo (con hojas de resumen y por línea), pendientes del periodo e historial completo (listo para Power BI).
- **Importación** de la base de contratos desde Excel: crea los nuevos y actualiza los existentes sin borrar lo que actualizaron los supervisores.
- **Auditoría**: registro de ingresos, reportes, cambios, importaciones y descargas.

## Seguridad

- Ningún secreto vive en el código: todo se configura con variables de entorno (ver `.env.example`).
- Los archivos Excel con datos personales están excluidos del repositorio (`.gitignore`).
- Sesiones firmadas con expiración, protección CSRF en todos los formularios, límite de intentos por IP, cabeceras de seguridad (CSP, HSTS, X-Frame-Options) y respuesta idéntica para correos registrados y no registrados.
- Un supervisor no puede ver ni modificar contratos de otro supervisor.

## Estructura

```
app.py                     Punto de entrada (uvicorn app:app)
seguimiento/
  config.py                Configuración desde variables de entorno
  database.py              Conexión y migraciones automáticas
  models.py                Contratos, reportes, códigos, configuración y auditoría
  security.py              Códigos por correo, sesión, CSRF y permisos
  emailer.py               Envío de correo (SMTP, Resend o consola)
  services.py              Periodos, indicadores, importación y Excel
  routes/                  auth, supervisor y admin
  templates/, static/      Pantallas
scripts/importar_contratos.py   Carga de contratos por línea de comandos
tests/                     Pruebas automáticas (pytest)
```

## Ejecutar en local

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements-dev.txt
cp .env.example .env        # complete ADMIN_EMAILS y deje EMAIL_BACKEND=console
uvicorn app:app --reload
```

Sin `DATABASE_URL` usa SQLite local. Con `EMAIL_BACKEND=console` el código de acceso aparece en la terminal.

Carga inicial de contratos:

```bash
python -m scripts.importar_contratos /ruta/segura/contratos.xlsx
```

Pruebas: `pytest -q`

## Despliegue en Render

1. Configure en el servicio web las variables de `.env.example`: como mínimo `DATABASE_URL`, `SECRET_KEY`, `ADMIN_EMAILS`, `APP_BASE_URL`, `COOKIE_SECURE=true` y las de correo.
2. Comando de inicio: `uvicorn app:app --host 0.0.0.0 --port $PORT --proxy-headers --forwarded-allow-ips="*"`. También puede usar `render.yaml`.
3. **Correo**: los servicios gratuitos de Render bloquean los puertos SMTP (25, 465 y 587). En plan gratuito use `EMAIL_BACKEND=resend` con un dominio verificado. En un plan pago puede usar `EMAIL_BACKEND=smtp` con el servidor institucional (Office 365, Gmail, etc.).
4. Al iniciar, la aplicación crea las tablas nuevas y agrega las columnas faltantes sin borrar los contratos ni los reportes existentes. También limpia los valores `nan` que dejó la carga anterior.

## Base de datos en Neon (gratuita, sin vencimiento)

La base gratuita de Render se borra a los 30 días. Para usar Neon:

1. Cree un proyecto en Neon en la región AWS US West 2 (Oregon, cerca de Render).
2. Copie los datos: `ORIGEN_URL=<URL externa de Render> DESTINO_URL=<URL de Neon> python -m scripts.copiar_base`.
   El script crea las tablas, copia contratos, reportes, configuración y auditoría, y compara los conteos.
3. En Render, cambie `DATABASE_URL` por la URL de Neon y vuelva a desplegar.

## App despierta durante la ventana de reporte

El workflow `.github/workflows/mantener-despierta.yml` visita `/salud` cada 13 minutos del día 1 al 9 de cada mes,
de 6:00 a. m. a 10:00 p. m. (hora Colombia), para que el plan gratuito de Render no duerma la app. Solo funciona
desde la rama principal. Para otra URL, defina la variable de repositorio `APP_URL`.

## Operación mensual sugerida

1. Día 1: en **Periodo**, active el mes, abra la recepción y fije la fecha límite.
2. A mitad de plazo: revise el dashboard y envíe recordatorios a los pendientes.
3. Cierre: cierre la recepción y descargue el Excel del periodo.
