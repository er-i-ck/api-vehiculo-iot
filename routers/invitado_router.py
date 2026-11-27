import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import APIRouter, Depends, HTTPException, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from database.connection import Database
from services.auth_service import get_current_actor, hash_token
from services.auditoria_service import registrar_auditoria

router = APIRouter(prefix="/invitado", tags=["Catálogo Público y Prueba de Invitados"])

COMANDOS_INVITADO_DEFAULT = [1, 2, 3, 4, 5, 8, 9, 12, 13]  # Avanzar, Retroceder, Izq, Der, Parar, Diag, Encender, Apagar
DURACION_MIN_SEG = 30
DURACION_MAX_SEG = 180


class SolicitudSesionInvitado(BaseModel):
    id_vehiculo: int = Field(..., ge=1, examples=[2])
    nombre_invitado: Optional[str] = Field(default="Invitado", max_length=80)
    duracion_segundos: int = Field(default=120, ge=DURACION_MIN_SEG, le=DURACION_MAX_SEG)


def _get_conn():
    conn = Database().get_connection()
    if not conn:
        raise HTTPException(status_code=503, detail="Base de datos Amazon RDS no disponible.")
    return conn


@router.get("/catalogo")
def obtener_catalogo_publico():
    """Catálogo público para invitados: expone únicamente modelos y unidades en EXHIBICION."""
    conn = _get_conn()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("UPDATE sesiones_invitado SET activa = 0 WHERE activa = 1 AND expira_en <= UTC_TIMESTAMP()")
        conn.commit()

        cur.execute("SELECT id_modelo, codigo_modelo, nombre, descripcion, imagen_url FROM modelos_comerciales WHERE activo = 1 ORDER BY id_modelo ASC")
        modelos = cur.fetchall()
        for m in modelos:
            cur.execute(
                "SELECT codigo_comando, nombre_comando FROM modelo_capacidades_comando WHERE id_modelo = %s AND habilitado = 1 ORDER BY codigo_comando ASC",
                (m["id_modelo"],),
            )
            m["capacidades"] = cur.fetchall()

        cur.execute(
            """
            SELECT v.id_vehiculo, v.codigo_serie, v.nombre, v.id_modelo, m.nombre AS modelo_nombre,
                   v.descripcion, v.estado_operativo,
                   s.id_sesion_invitado, s.expira_en
            FROM vehiculos v
            LEFT JOIN modelos_comerciales m ON m.id_modelo = v.id_modelo
            LEFT JOIN sesiones_invitado s
              ON s.id_vehiculo = v.id_vehiculo AND s.activa = 1 AND s.expira_en > UTC_TIMESTAMP()
            WHERE v.activo = 1 AND v.estado_operativo = 'EXHIBICION'
            ORDER BY v.id_vehiculo ASC
            """
        )
        filas = cur.fetchall()
        cur.close()

        ahora_utc = datetime.now(timezone.utc)
        unidades_exhibicion = []
        for f in filas:
            ocupada = f["id_sesion_invitado"] is not None
            segundos_restantes = 0
            if ocupada and f["expira_en"]:
                exp = f["expira_en"].replace(tzinfo=timezone.utc)
                segundos_restantes = max(0, int((exp - ahora_utc).total_seconds()))
            unidades_exhibicion.append({
                "id_vehiculo": f["id_vehiculo"],
                "codigo_serie": f["codigo_serie"],
                "nombre": f["nombre"],
                "id_modelo": f["id_modelo"],
                "modelo_nombre": f["modelo_nombre"],
                "descripcion": f["descripcion"],
                "disponible": not ocupada,
                "ocupada": ocupada,
                "segundos_restantes_reserva": segundos_restantes,
                "comandos_prueba_permitidos": COMANDOS_INVITADO_DEFAULT,
            })

        return jsonable_encoder({
            "modelos": modelos,
            "unidades_exhibicion": unidades_exhibicion,
            "limites_prueba": {
                "duracion_maxima_segundos": DURACION_MAX_SEG,
                "comandos_permitidos": COMANDOS_INVITADO_DEFAULT,
            },
        })
    finally:
        conn.close()


@router.post("/sesiones", status_code=status.HTTP_201_CREATED)
def iniciar_sesion_invitado(datos: SolicitudSesionInvitado):
    """Otorga reserva temporal exclusiva a una unidad de EXHIBICION y bloquea sesiones simultáneas (409)."""
    conn = _get_conn()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("UPDATE sesiones_invitado SET activa = 0 WHERE activa = 1 AND expira_en <= UTC_TIMESTAMP()")
        conn.commit()

        cur.execute("SELECT id_vehiculo, codigo_serie, nombre, activo, estado_operativo FROM vehiculos WHERE id_vehiculo = %s", (datos.id_vehiculo,))
        veh = cur.fetchone()
        if not veh or not veh["activo"]:
            raise HTTPException(status_code=404, detail="Unidad no encontrada o inactiva.")

        if veh["estado_operativo"] != "EXHIBICION":
            registrar_auditoria(
                accion="INTENTO_INVITADO_UNIDAD_PRIVADA",
                recurso=f"vehiculo:{datos.id_vehiculo}",
                resultado="RECHAZADO",
                id_vehiculo=datos.id_vehiculo,
                detalle={"estado_operativo": veh["estado_operativo"]},
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Esta unidad no está disponible para pruebas públicas de invitados.",
            )

        cur.execute(
            """
            SELECT id_sesion_invitado, expira_en
            FROM sesiones_invitado
            WHERE id_vehiculo = %s AND activa = 1 AND expira_en > UTC_TIMESTAMP()
            LIMIT 1
            """,
            (datos.id_vehiculo,),
        )
        activa = cur.fetchone()
        if activa:
            ahora_utc = datetime.now(timezone.utc)
            exp = activa["expira_en"].replace(tzinfo=timezone.utc)
            rest = max(1, int((exp - ahora_utc).total_seconds()))
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Unidad de exhibición ocupada por otro invitado. Intenta de nuevo en {rest} segundos.",
            )

        raw_token = secrets.token_urlsafe(32)
        t_hash = hash_token(raw_token)
        expira_utc = datetime.now(timezone.utc) + timedelta(seconds=datos.duracion_segundos)
        expira_str = expira_utc.strftime("%Y-%m-%d %H:%M:%S")
        cmds_csv = ",".join(str(c) for c in COMANDOS_INVITADO_DEFAULT)

        cur.execute(
            """
            INSERT INTO sesiones_invitado (id_vehiculo, nombre_invitado, token_hash, comandos_permitidos, expira_en, activa)
            VALUES (%s, %s, %s, %s, %s, 1)
            """,
            (datos.id_vehiculo, (datos.nombre_invitado or "Invitado").strip(), t_hash, cmds_csv, expira_str),
        )
        id_sesion = cur.lastrowid
        conn.commit()
        cur.close()

        registrar_auditoria(
            accion="INICIO_SESION_INVITADO",
            recurso=f"vehiculo:{datos.id_vehiculo}",
            id_vehiculo=datos.id_vehiculo,
            id_sesion_invitado=id_sesion,
            detalle={"duracion_segundos": datos.duracion_segundos, "nombre_invitado": datos.nombre_invitado},
        )

        return {
            "access_token": raw_token,
            "token_type": "bearer",
            "rol": "INVITADO",
            "id_sesion_invitado": id_sesion,
            "id_vehiculo": datos.id_vehiculo,
            "unidad_nombre": veh["nombre"],
            "codigo_serie": veh["codigo_serie"],
            "expira_en": expira_utc.isoformat(),
            "duracion_segundos": datos.duracion_segundos,
            "comandos_permitidos": COMANDOS_INVITADO_DEFAULT,
        }
    finally:
        conn.close()


@router.post("/sesiones/finalizar")
def finalizar_sesion_invitado(actor: dict = Depends(get_current_actor)):
    if actor["rol"] != "INVITADO":
        raise HTTPException(status_code=403, detail="Solo una sesión de invitado activa puede finalizarse aquí.")

    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE sesiones_invitado SET activa = 0 WHERE id_sesion_invitado = %s",
            (actor["id_sesion_invitado"],),
        )
        conn.commit()
        cur.close()

        registrar_auditoria(
            accion="FIN_SESION_INVITADO",
            recurso=f"vehiculo:{actor['id_vehiculo_reservado']}",
            id_vehiculo=actor["id_vehiculo_reservado"],
            id_sesion_invitado=actor["id_sesion_invitado"],
        )
        return {"status": "ok", "mensaje": "Sesión temporal de invitado finalizada y unidad liberada."}
    finally:
        conn.close()