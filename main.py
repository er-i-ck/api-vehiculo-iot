from datetime import datetime, timezone
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from database.connection import Database
from routers import (
    vehiculo_router,
    movimiento_router,
    historial_router,
    ws_router,
    comando_router,
    demo_crud_router,
    estado_router,
    auth_router,
    admin_router,
    invitado_router,
)

app = FastAPI(
    title="API Vehículo IoT · Control, Monitoreo y Administración",
    description="API modular en AWS EC2 con Amazon RDS MySQL, WebSocket Seguro (WSS) y control de acceso por roles.",
    version="2.0.0",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "https://er-i-ck.github.io",
        "https://api-vehiculo-erick.duckdns.org",
    ],
    allow_origin_regex=r"^https?://(localhost|127\.0\.0\.1)(:\d+)?$",
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(auth_router.router)
app.include_router(admin_router.router)
app.include_router(invitado_router.router)

app.include_router(vehiculo_router.router)
app.include_router(movimiento_router.router)
app.include_router(historial_router.router)
app.include_router(ws_router.router)
app.include_router(comando_router.router)
app.include_router(demo_crud_router.router)
app.include_router(estado_router.router)


@app.get("/")
def read_root():
    return {"mensaje": "Servidor FastAPI funcionando con los 21 SPs integrados y módulo de Administración 4.3"}


@app.get("/salud", tags=["Diagnóstico"])
def verificar_salud():
    """Verifica disponibilidad real de la API AWS y conexión activa a Amazon RDS."""
    rds_ok = False
    conn = Database().get_connection()
    if conn:
        try:
            cur = conn.cursor()
            cur.execute("SELECT 1")
            cur.fetchone()
            cur.close()
            rds_ok = True
        except Exception:
            rds_ok = False
        finally:
            conn.close()

    return {
        "api": "DISPONIBLE",
        "rds": "DISPONIBLE" if rds_ok else "NO_DISPONIBLE",
        "timestamp_utc": datetime.now(timezone.utc).isoformat(),
    }
