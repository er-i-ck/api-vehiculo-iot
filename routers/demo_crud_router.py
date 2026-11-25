from typing import List, Optional
from fastapi import APIRouter, BackgroundTasks, Depends, HTTPException, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from database.connection import Database
from models.schemas import DemoCreate, DemoUpdate, MovimientoDemoCreate
from services.auditoria_service import registrar_auditoria
from services.auth_service import get_current_actor, require_usuario_o_admin, verificar_permiso_vehiculo
from services.demo_service import DemoService

router = APIRouter(prefix="/gestion-demos", tags=["Gestión de DEMOs"])
db = Database()
servicio_demo = DemoService()

MAX_PASOS_DEMO = 15
MIN_DURACION_MS = 200
MAX_DURACION_MS = 5000
MAX_PAUSA_MS = 3000
MAX_TOTAL_MS = 30000


class MovimientoDemoUpdate(BaseModel):
    id_comando: int
    orden: int
    duracion_ms: int = Field(..., ge=MIN_DURACION_MS, le=MAX_DURACION_MS)
    pausa_ms: int = Field(default=300, ge=0, le=MAX_PAUSA_MS)


class PasoEditorDemo(BaseModel):
    id_comando: int = Field(..., ge=1)
    orden: int = Field(..., ge=1)
    duracion_ms: int = Field(..., ge=MIN_DURACION_MS, le=MAX_DURACION_MS)
    pausa_ms: int = Field(default=300, ge=0, le=MAX_PAUSA_MS)


class DemoCompletaRequest(BaseModel):
    id_demo: Optional[int] = None
    id_vehiculo: int = Field(..., ge=1)
    nombre: str = Field(..., min_length=2, max_length=100)
    descripcion: Optional[str] = Field(default="", max_length=255)
    tipo_demo: Optional[str] = Field(default=None)  # FABRICA (solo Admin) o PRIVADA (Usuario)
    pasos: List[PasoEditorDemo] = Field(..., min_length=1, max_length=MAX_PASOS_DEMO)


class IniciarDemoRequest(BaseModel):
    id_vehiculo: int
    id_demo: int


class CancelarDemoRequest(BaseModel):
    id_vehiculo: int


def _get_conn():
    conn = db.get_connection()
    if not conn:
        raise HTTPException(status_code=503, detail="Base de datos no disponible.")
    return conn


def _obtener_demo_y_validar_edicion(cur, id_demo: int, actor: dict) -> dict:
    cur.execute(
        "SELECT id_demo, id_vehiculo, nombre, descripcion, activo, tipo_demo, id_usuario_creador FROM demos WHERE id_demo = %s",
        (id_demo,),
    )
    demo = cur.fetchone()
    if not demo:
        raise HTTPException(status_code=404, detail="DEMO no encontrada.")

    if actor["rol"] == "ADMIN":
        return demo

    verificar_permiso_vehiculo(actor, demo["id_vehiculo"], modo="leer")
    if demo["tipo_demo"] == "FABRICA" or demo["id_usuario_creador"] != actor["id_usuario"]:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo puedes modificar o eliminar tus propias demos privadas.",
        )
    return demo


def _resolver_comando_valido(cur, id_vehiculo: int, comando_ref: int) -> int:
    cur.execute(
        """
        SELECT c.id_comando, c.codigo, v.id_modelo
        FROM comandos c
        JOIN vehiculos v ON v.id_vehiculo = c.id_vehiculo
        WHERE c.id_vehiculo = %s AND c.activo = 1 AND (c.id_comando = %s OR c.codigo = %s)
        ORDER BY (c.id_comando = %s) DESC
        LIMIT 1
        """,
        (id_vehiculo, comando_ref, comando_ref, comando_ref),
    )
    cmd = cur.fetchone()
    if not cmd:
        raise HTTPException(
            status_code=400,
            detail=f"El comando ({comando_ref}) no es compatible con este vehículo/modelo.",
        )
    cur.execute(
        "SELECT habilitado FROM modelo_capacidades_comando WHERE id_modelo = %s AND codigo_comando = %s LIMIT 1",
        (cmd["id_modelo"] or 1, cmd["codigo"]),
    )
    cap = cur.fetchone()
    if cap is not None and not cap["habilitado"]:
        raise HTTPException(status_code=400, detail=f"El comando ({comando_ref}) está deshabilitado para este modelo.")
    return cmd["id_comando"]


@router.get("/vehiculo/{id_vehiculo}")
def obtener_demos(id_vehiculo: int, actor: dict = Depends(get_current_actor)):
    verificar_permiso_vehiculo(actor, id_vehiculo, modo="leer")
    conexion = _get_conn()
    try:
        cursor = conexion.cursor(dictionary=True)
        if actor["rol"] == "ADMIN":
            cursor.execute(
                """
                SELECT d.id_demo, d.id_vehiculo, d.nombre, d.descripcion, d.activo,
                       d.tipo_demo, d.id_usuario_creador, d.id_modelo,
                       u.nombre AS creador_nombre,
                       (SELECT COUNT(*) FROM demo_movimientos dm WHERE dm.id_demo = d.id_demo) AS total_pasos,
                       (SELECT COALESCE(SUM(dm.duracion_ms + dm.pausa_ms), 0) FROM demo_movimientos dm WHERE dm.id_demo = d.id_demo) AS duracion_total_ms
                FROM demos d
                LEFT JOIN usuarios u ON u.id_usuario = d.id_usuario_creador
                WHERE d.id_vehiculo = %s AND d.activo = 1
                ORDER BY d.tipo_demo ASC, d.id_demo ASC
                """,
                (id_vehiculo,),
            )
        elif actor["rol"] == "USUARIO":
            cursor.execute(
                """
                SELECT d.id_demo, d.id_vehiculo, d.nombre, d.descripcion, d.activo,
                       d.tipo_demo, d.id_usuario_creador, d.id_modelo,
                       u.nombre AS creador_nombre,
                       (SELECT COUNT(*) FROM demo_movimientos dm WHERE dm.id_demo = d.id_demo) AS total_pasos,
                       (SELECT COALESCE(SUM(dm.duracion_ms + dm.pausa_ms), 0) FROM demo_movimientos dm WHERE dm.id_demo = d.id_demo) AS duracion_total_ms
                FROM demos d
                LEFT JOIN usuarios u ON u.id_usuario = d.id_usuario_creador
                WHERE d.id_vehiculo = %s AND d.activo = 1
                  AND (d.tipo_demo = 'FABRICA' OR d.id_usuario_creador = %s)
                ORDER BY d.tipo_demo ASC, d.id_demo ASC
                """,
                (id_vehiculo, actor["id_usuario"]),
            )
        else:
            cursor.execute(
                """
                SELECT d.id_demo, d.id_vehiculo, d.nombre, d.descripcion, d.activo, d.tipo_demo,
                       (SELECT COUNT(*) FROM demo_movimientos dm WHERE dm.id_demo = d.id_demo) AS total_pasos
                FROM demos d
                WHERE d.id_vehiculo = %s AND d.activo = 1 AND d.tipo_demo = 'FABRICA'
                ORDER BY d.id_demo ASC
                """,
                (id_vehiculo,),
            )
        filas = cursor.fetchall()
        cursor.close()
        return jsonable_encoder(filas)
    finally:
        conexion.close()


@router.post("/guardar-completa")
def guardar_demo_completa(datos: DemoCompletaRequest, actor: dict = Depends(require_usuario_o_admin)):
    """Crea o actualiza una DEMO con toda su secuencia ordenada de pasos en una sola operación validada."""
    verificar_permiso_vehiculo(actor, datos.id_vehiculo, modo="leer")

    duracion_total = sum(p.duracion_ms + p.pausa_ms for p in datos.pasos)
    if duracion_total > MAX_TOTAL_MS:
        raise HTTPException(
            status_code=400,
            detail=f"La duración total ({duracion_total} ms) supera el límite seguro de {MAX_TOTAL_MS} ms.",
        )

    tipo_final = "FABRICA" if (actor["rol"] == "ADMIN" and (datos.tipo_demo or "FABRICA").upper() == "FABRICA") else "PRIVADA"

    conexion = _get_conn()
    try:
        cur = conexion.cursor(dictionary=True)
        cur.execute("SELECT id_modelo FROM vehiculos WHERE id_vehiculo = %s", (datos.id_vehiculo,))
        veh = cur.fetchone()
        if not veh:
            raise HTTPException(status_code=404, detail="Vehículo no encontrado.")

        pasos_ordenados = sorted(datos.pasos, key=lambda x: x.orden)
        pasos_validados = []
        for idx, p in enumerate(pasos_ordenados, start=1):
            id_cmd_real = _resolver_comando_valido(cur, datos.id_vehiculo, p.id_comando)
            pasos_validados.append((id_cmd_real, idx, p.duracion_ms, p.pausa_ms))

        if datos.id_demo:
            _obtener_demo_y_validar_edicion(cur, datos.id_demo, actor)
            cur.execute(
                """
                UPDATE demos
                SET nombre = %s, descripcion = %s, tipo_demo = %s, id_modelo = %s
                WHERE id_demo = %s
                """,
                (datos.nombre.strip(), datos.descripcion or "", tipo_final, veh["id_modelo"] or 1, datos.id_demo),
            )
            cur.execute("DELETE FROM demo_movimientos WHERE id_demo = %s", (datos.id_demo,))
            id_demo = datos.id_demo
            accion = "ACTUALIZAR_DEMO"
        else:
            cur.execute(
                """
                INSERT INTO demos (id_vehiculo, nombre, descripcion, activo, tipo_demo, id_usuario_creador, id_modelo)
                VALUES (%s, %s, %s, 1, %s, %s, %s)
                """,
                (datos.id_vehiculo, datos.nombre.strip(), datos.descripcion or "", tipo_final, actor["id_usuario"], veh["id_modelo"] or 1),
            )
            id_demo = cur.lastrowid
            accion = "CREAR_DEMO"

        for id_cmd_real, orden, dur_ms, pau_ms in pasos_validados:
            cur.execute(
                """
                INSERT INTO demo_movimientos (id_demo, id_comando, orden, duracion_ms, pausa_ms)
                VALUES (%s, %s, %s, %s, %s)
                """,
                (id_demo, id_cmd_real, orden, dur_ms, pau_ms),
            )

        conexion.commit()
        cur.close()

        registrar_auditoria(
            accion=accion,
            recurso=f"demo:{id_demo}",
            id_usuario=actor["id_usuario"],
            id_vehiculo=datos.id_vehiculo,
            detalle={"nombre": datos.nombre.strip(), "tipo_demo": tipo_final, "pasos": len(pasos_validados), "duracion_total_ms": duracion_total},
        )
        return {
            "status": "success",
            "id_demo": id_demo,
            "tipo_demo": tipo_final,
            "total_pasos": len(pasos_validados),
            "duracion_total_ms": duracion_total,
            "mensaje": "DEMO guardada correctamente en RDS.",
        }
    finally:
        conexion.close()


@router.post("/")
def crear_demo(demo: DemoCreate, actor: dict = Depends(require_usuario_o_admin)):
    verificar_permiso_vehiculo(actor, demo.id_vehiculo, modo="leer")
    tipo_demo = "FABRICA" if actor["rol"] == "ADMIN" else "PRIVADA"
    conexion = _get_conn()
    try:
        cur = conexion.cursor(dictionary=True)
        cur.execute("SELECT id_modelo FROM vehiculos WHERE id_vehiculo = %s", (demo.id_vehiculo,))
        veh = cur.fetchone()
        cur.execute(
            """
            INSERT INTO demos (id_vehiculo, nombre, descripcion, activo, tipo_demo, id_usuario_creador, id_modelo)
            VALUES (%s, %s, %s, 1, %s, %s, %s)
            """,
            (demo.id_vehiculo, demo.nombre, demo.descripcion, tipo_demo, actor["id_usuario"], (veh["id_modelo"] if veh else 1)),
        )
        id_demo = cur.lastrowid
        conexion.commit()
        cur.close()
        registrar_auditoria(accion="CREAR_DEMO", recurso=f"demo:{id_demo}", id_usuario=actor["id_usuario"], id_vehiculo=demo.id_vehiculo)
        return {"status": "success", "id_demo": id_demo, "mensaje": "DEMO creada"}
    finally:
        conexion.close()


@router.post("/eliminar/{id_demo}")
def eliminar_demo(id_demo: int, actor: dict = Depends(require_usuario_o_admin)):
    conexion = _get_conn()
    try:
        cur = conexion.cursor(dictionary=True)
        demo = _obtener_demo_y_validar_edicion(cur, id_demo, actor)
        cur.execute("UPDATE demos SET activo = 0 WHERE id_demo = %s", (id_demo,))
        conexion.commit()
        cur.close()
        registrar_auditoria(accion="ELIMINAR_DEMO", recurso=f"demo:{id_demo}", id_usuario=actor["id_usuario"], id_vehiculo=demo["id_vehiculo"])
        return {"status": "success", "mensaje": "DEMO desactivada correctamente."}
    finally:
        conexion.close()


@router.post("/movimientos")
def agregar_movimiento(mov: MovimientoDemoCreate, actor: dict = Depends(require_usuario_o_admin)):
    conexion = _get_conn()
    try:
        cur = conexion.cursor(dictionary=True)
        demo = _obtener_demo_y_validar_edicion(cur, mov.id_demo, actor)
        id_cmd = _resolver_comando_valido(cur, demo["id_vehiculo"], mov.id_comando)
        cur.callproc("sp_agregar_movimiento_demo", (mov.id_demo, id_cmd, mov.orden, mov.duracion_ms, mov.pausa_ms))
        conexion.commit()
        cur.close()
        return {"status": "success"}
    finally:
        conexion.close()


@router.get("/movimientos/{id_demo}")
def obtener_movimientos_demo(id_demo: int, actor: dict = Depends(get_current_actor)):
    conexion = _get_conn()
    try:
        cur = conexion.cursor(dictionary=True)
        cur.execute("SELECT id_demo, id_vehiculo, tipo_demo, id_usuario_creador FROM demos WHERE id_demo = %s", (id_demo,))
        demo = cur.fetchone()
        if not demo:
            raise HTTPException(status_code=404, detail="DEMO no encontrada.")
        verificar_permiso_vehiculo(actor, demo["id_vehiculo"], modo="leer")
        if actor["rol"] == "USUARIO" and demo["tipo_demo"] != "FABRICA" and demo["id_usuario_creador"] != actor["id_usuario"]:
            raise HTTPException(status_code=403, detail="No puedes consultar pasos de una demo privada ajena.")

        cur.execute(
            """
            SELECT dm.id_demo_movimiento, dm.id_demo, dm.id_comando, c.codigo AS codigo_comando,
                   c.nombre AS nombre_comando, dm.orden, dm.duracion_ms, dm.pausa_ms
            FROM demo_movimientos dm
            JOIN comandos c ON c.id_comando = dm.id_comando
            WHERE dm.id_demo = %s
            ORDER BY dm.orden ASC
            """,
            (id_demo,),
        )
        pasos = cur.fetchall()
        cur.close()
        return jsonable_encoder(pasos)
    finally:
        conexion.close()


@router.post("/actualizar/{id_demo}")
def actualizar_demo(id_demo: int, demo: DemoUpdate, actor: dict = Depends(require_usuario_o_admin)):
    conexion = _get_conn()
    try:
        cur = conexion.cursor(dictionary=True)
        actual = _obtener_demo_y_validar_edicion(cur, id_demo, actor)
        cur.callproc("sp_actualizar_demo", (id_demo, demo.nombre, demo.descripcion, demo.activo))
        conexion.commit()
        cur.close()
        registrar_auditoria(accion="ACTUALIZAR_DEMO", recurso=f"demo:{id_demo}", id_usuario=actor["id_usuario"], id_vehiculo=actual["id_vehiculo"])
        return {"status": "success"}
    finally:
        conexion.close()


@router.post("/movimientos/actualizar/{id_demo_movimiento}")
def actualizar_movimiento(id_demo_movimiento: int, mov: MovimientoDemoUpdate, actor: dict = Depends(require_usuario_o_admin)):
    conexion = _get_conn()
    try:
        cur = conexion.cursor(dictionary=True)
        cur.execute("SELECT id_demo FROM demo_movimientos WHERE id_demo_movimiento = %s", (id_demo_movimiento,))
        fila = cur.fetchone()
        if not fila:
            raise HTTPException(status_code=404, detail="Paso de DEMO no encontrado.")
        demo = _obtener_demo_y_validar_edicion(cur, fila["id_demo"], actor)
        id_cmd = _resolver_comando_valido(cur, demo["id_vehiculo"], mov.id_comando)
        cur.callproc("sp_actualizar_movimiento_demo", (id_demo_movimiento, id_cmd, mov.orden, mov.duracion_ms, mov.pausa_ms))
        conexion.commit()
        cur.close()
        return {"status": "success"}
    finally:
        conexion.close()


@router.post("/movimientos/eliminar/{id_demo_movimiento}")
def eliminar_movimiento(id_demo_movimiento: int, actor: dict = Depends(require_usuario_o_admin)):
    conexion = _get_conn()
    try:
        cur = conexion.cursor(dictionary=True)
        cur.execute("SELECT id_demo FROM demo_movimientos WHERE id_demo_movimiento = %s", (id_demo_movimiento,))
        fila = cur.fetchone()
        if not fila:
            raise HTTPException(status_code=404, detail="Paso de DEMO no encontrado.")
        _obtener_demo_y_validar_edicion(cur, fila["id_demo"], actor)
        cur.callproc("sp_eliminar_movimiento_demo", (id_demo_movimiento,))
        conexion.commit()
        cur.close()
        return {"status": "success"}
    finally:
        conexion.close()


@router.post("/iniciar")
async def iniciar_demo(
    request: IniciarDemoRequest,
    background_tasks: BackgroundTasks,
    actor: dict = Depends(require_usuario_o_admin),
):
    """Inicia una secuencia DEMO asíncrona validando permisos del vehículo y pertenencia de la DEMO."""
    verificar_permiso_vehiculo(actor, request.id_vehiculo, modo="operar")

    conexion = _get_conn()
    try:
        cur = conexion.cursor(dictionary=True)
        cur.execute(
            "SELECT id_demo, id_vehiculo, tipo_demo, id_usuario_creador, activo FROM demos WHERE id_demo = %s",
            (request.id_demo,),
        )
        demo = cur.fetchone()
        cur.close()
    finally:
        conexion.close()

    if not demo or not demo["activo"] or demo["id_vehiculo"] != request.id_vehiculo:
        raise HTTPException(status_code=404, detail="DEMO no encontrada o no corresponde a este vehículo.")
    if actor["rol"] == "USUARIO" and demo["tipo_demo"] != "FABRICA" and demo["id_usuario_creador"] != actor["id_usuario"]:
        raise HTTPException(status_code=403, detail="No puedes ejecutar una demo privada de otro usuario.")

    background_tasks.add_task(servicio_demo.ejecutar_demo, request.id_vehiculo, request.id_demo)
    registrar_auditoria(
        accion="INICIAR_DEMO",
        recurso=f"demo:{request.id_demo}",
        id_usuario=actor["id_usuario"],
        id_vehiculo=request.id_vehiculo,
    )
    return {
        "status": "success",
        "mensaje": f"Secuencia DEMO {request.id_demo} encolada y ejecutándose para el vehículo {request.id_vehiculo}.",
    }


@router.post("/cancelar")
def cancelar_demo(request: CancelarDemoRequest, actor: dict = Depends(get_current_actor)):
    """Detiene inmediatamente una secuencia DEMO en curso para un vehículo autorizado."""
    verificar_permiso_vehiculo(actor, request.id_vehiculo, modo="operar")
    exito = servicio_demo.cancelar_demo(request.id_vehiculo)
    if exito:
        return {"status": "success", "mensaje": f"Señal de cancelación enviada al vehículo {request.id_vehiculo}."}
    return {"status": "warning", "mensaje": "No había ninguna secuencia DEMO ejecutándose para este vehículo."}
