from fastapi import APIRouter, Depends, HTTPException
from database.connection import Database
from models.schemas import VehiculoCreate, VehiculoUpdate
from services.auditoria_service import registrar_auditoria
from services.auth_service import get_current_actor, require_admin, verificar_permiso_vehiculo
from services.vehiculo_service import VehiculoService

router = APIRouter(prefix="/vehiculos", tags=["Vehículos"])
servicio = VehiculoService()
db = Database()


@router.get("/")
def obtener_todos_los_vehiculos(actor: dict = Depends(require_admin)):
    """Ejecuta sp_obtener_vehiculos (solo ADMINISTRADOR)."""
    return servicio.obtener_vehiculos()


@router.post("/")
def crear_vehiculo(vehiculo: VehiculoCreate, actor: dict = Depends(require_admin)):
    conexion = db.get_connection()
    if not conexion:
        raise HTTPException(status_code=503, detail="Base de datos no disponible.")
    try:
        cursor = conexion.cursor()
        cursor.callproc("sp_crear_vehiculo", (vehiculo.nombre, vehiculo.modelo, vehiculo.descripcion, vehiculo.microcontrolador))
        conexion.commit()
        cursor.close()
        registrar_auditoria(
            accion="CREAR_VEHICULO_SP",
            recurso="vehiculos",
            id_usuario=actor["id_usuario"],
            detalle={"nombre": vehiculo.nombre, "modelo": vehiculo.modelo},
        )
        return {"status": "success", "mensaje": "Vehículo creado"}
    finally:
        conexion.close()


@router.get("/{id_vehiculo}")
def obtener_vehiculo(id_vehiculo: int, actor: dict = Depends(get_current_actor)):
    verificar_permiso_vehiculo(actor, id_vehiculo, modo="leer")
    conexion = db.get_connection()
    if not conexion:
        raise HTTPException(status_code=503, detail="Base de datos no disponible.")
    try:
        cursor = conexion.cursor(dictionary=True)
        cursor.callproc("sp_obtener_vehiculo", (id_vehiculo,))
        for result in cursor.stored_results():
            fila = result.fetchone()
            if not fila:
                raise HTTPException(status_code=404, detail="Vehículo no encontrado.")
            return fila
        raise HTTPException(status_code=404, detail="Vehículo no encontrado.")
    finally:
        conexion.close()


@router.post("/actualizar/{id_vehiculo}")
def actualizar_vehiculo(id_vehiculo: int, vehiculo: VehiculoUpdate, actor: dict = Depends(require_admin)):
    conexion = db.get_connection()
    if not conexion:
        raise HTTPException(status_code=503, detail="Base de datos no disponible.")
    try:
        cursor = conexion.cursor()
        cursor.callproc(
            "sp_actualizar_vehiculo",
            (id_vehiculo, vehiculo.nombre, vehiculo.modelo, vehiculo.descripcion, vehiculo.microcontrolador, vehiculo.activo),
        )
        conexion.commit()
        cursor.close()
        registrar_auditoria(
            accion="ACTUALIZAR_VEHICULO_SP",
            recurso=f"vehiculo:{id_vehiculo}",
            id_usuario=actor["id_usuario"],
            id_vehiculo=id_vehiculo,
        )
        return {"status": "success"}
    finally:
        conexion.close()


@router.post("/eliminar/{id_vehiculo}")
def eliminar_vehiculo(id_vehiculo: int, actor: dict = Depends(require_admin)):
    """Aplica baja lógica para conservar el historial de movimientos en Amazon RDS."""
    conexion = db.get_connection()
    if not conexion:
        raise HTTPException(status_code=503, detail="Base de datos no disponible.")
    try:
        cursor = conexion.cursor()
        cursor.execute("SELECT id_vehiculo FROM vehiculos WHERE id_vehiculo = %s", (id_vehiculo,))
        if not cursor.fetchone():
            raise HTTPException(status_code=404, detail="Vehículo no encontrado.")

        cursor.execute("UPDATE vehiculos SET activo = 0, estado_operativo = 'INACTIVO' WHERE id_vehiculo = %s", (id_vehiculo,))
        cursor.execute("UPDATE asignaciones_vehiculo SET activo = 0, fecha_fin = UTC_TIMESTAMP() WHERE id_vehiculo = %s AND activo = 1", (id_vehiculo,))
        cursor.execute("UPDATE sesiones_invitado SET activa = 0 WHERE id_vehiculo = %s AND activa = 1", (id_vehiculo,))
        conexion.commit()
        cursor.close()

        registrar_auditoria(
            accion="BAJA_LOGICA_UNIDAD",
            recurso=f"vehiculo:{id_vehiculo}",
            id_usuario=actor["id_usuario"],
            id_vehiculo=id_vehiculo,
        )
        return {"status": "success", "mensaje": "Baja lógica aplicada; el historial se conservó intacto."}
    finally:
        conexion.close()
