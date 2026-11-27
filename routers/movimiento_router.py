from fastapi import APIRouter, Depends, HTTPException, status
from database.connection import Database
from models.schemas import MovimientoIndividual
from services.auth_service import get_current_actor, verificar_permiso_vehiculo
from services.demo_service import DemoService
from services.movimiento_service import MovimientoService
from services.ws_manager import manager

router = APIRouter(prefix="/movimientos", tags=["Movimientos"])
servicio = MovimientoService()
servicio_demo = DemoService()


@router.post("/")
async def registrar_movimiento(
    movimiento: MovimientoIndividual,
    actor: dict = Depends(get_current_actor),
):
    """Ejecuta y persiste un movimiento validando rol, propiedad, modelo y límites de invitado."""
    verificar_permiso_vehiculo(actor, movimiento.id_vehiculo, modo="operar")

    conn = Database().get_connection()
    if not conn:
        raise HTTPException(status_code=503, detail="Base de datos Amazon RDS no disponible.")

    try:
        cur = conn.cursor(dictionary=True)
        # Resolver el comando priorizando codigo exacto sobre id_comando dentro del vehículo
        cur.execute(
            """
            SELECT c.id_comando, c.codigo, c.nombre, v.id_modelo
            FROM comandos c
            JOIN vehiculos v ON v.id_vehiculo = c.id_vehiculo
            WHERE c.id_vehiculo = %s AND c.activo = 1 AND (c.codigo = %s OR c.id_comando = %s)
            ORDER BY (c.codigo = %s) DESC
            LIMIT 1
            """,
            (movimiento.id_vehiculo, movimiento.id_comando, movimiento.id_comando, movimiento.id_comando),
        )
        cmd = cur.fetchone()
        if not cmd:
            cur.close()
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Comando no soportado o inactivo para este vehículo.",
            )

        # Validar contra capacidades del modelo comercial
        cur.execute(
            """
            SELECT habilitado FROM modelo_capacidades_comando
            WHERE id_modelo = %s AND codigo_comando = %s
            LIMIT 1
            """,
            (cmd["id_modelo"] or 1, cmd["codigo"]),
        )
        cap = cur.fetchone()
        cur.close()
        if cap is not None and not cap["habilitado"]:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Este comando está deshabilitado para el modelo del vehículo.",
            )
    finally:
        conn.close()

    # Restricción de comandos en modo INVITADO
    if actor["rol"] == "INVITADO":
        permitidos = actor.get("comandos_permitidos") or [1, 2, 3, 4, 5]
        if cmd["codigo"] not in permitidos:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail=f"Comando '{cmd['nombre']}' no permitido en sesión de invitado.",
            )

    # Prioridad de DETENER (código 5): cancela cualquier DEMO en curso
    if cmd["codigo"] == 5:
        servicio_demo.cancelar_demo(movimiento.id_vehiculo)

    # Asegurar que el SP reciba el id_comando válido de la unidad
    movimiento.id_comando = cmd["id_comando"]
    respuesta = servicio.registrar_movimiento(movimiento)

    mensaje_ws = {
        "evento": "NUEVO_MOVIMIENTO",
        "id_vehiculo": movimiento.id_vehiculo,
        "id_comando": movimiento.id_comando,
        "codigo_comando": cmd["codigo"],
        "nombre_comando": cmd["nombre"],
        "origen": movimiento.origen,
    }
    await manager.send_message(mensaje_ws, movimiento.id_vehiculo)
    return respuesta