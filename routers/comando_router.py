from fastapi import APIRouter, Depends, HTTPException, status
from database.connection import Database
from models.schemas import ComandoCreate, ComandoUpdate
from services.auditoria_service import registrar_auditoria
from services.auth_service import get_current_actor, verificar_permiso_vehiculo

router = APIRouter(prefix="/comandos", tags=["Comandos"])
db = Database()


def _validar_permiso_gestion_comando(actor: dict, id_vehiculo: int):
    """Permite gestionar comandos a ADMIN (cualquier unidad) y a USUARIO (solo sus unidades)."""
    rol = actor.get("rol")
    if rol not in ("ADMIN", "USUARIO"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Solo administradores y usuarios registrados pueden gestionar movimientos.",
        )
    if rol == "USUARIO":
        verificar_permiso_vehiculo(actor, id_vehiculo, modo="operar")


@router.post("/")
def crear_comando(comando: ComandoCreate, actor: dict = Depends(get_current_actor)):
    _validar_permiso_gestion_comando(actor, comando.id_vehiculo)
    conexion = db.get_connection()
    if not conexion:
        raise HTTPException(status_code=503, detail="Base de datos no disponible.")
    try:
        cursor = conexion.cursor()
        cursor.callproc("sp_crear_comando", (comando.id_vehiculo, comando.nombre, comando.codigo, comando.descripcion))
        conexion.commit()
        cursor.close()
        registrar_auditoria(
            accion="CREAR_COMANDO",
            recurso=f"vehiculo:{comando.id_vehiculo}",
            id_usuario=actor["id_usuario"],
            id_vehiculo=comando.id_vehiculo,
            detalle={"nombre": comando.nombre, "codigo": comando.codigo},
        )
        return {"status": "success", "mensaje": "Comando creado"}
    finally:
        conexion.close()


@router.get("/vehiculo/{id_vehiculo}")
def obtener_comandos(id_vehiculo: int, actor: dict = Depends(get_current_actor)):
    verificar_permiso_vehiculo(actor, id_vehiculo, modo="leer")
    conexion = db.get_connection()
    if not conexion:
        raise HTTPException(status_code=503, detail="Base de datos no disponible.")
    try:
        cursor = conexion.cursor(dictionary=True)
        cursor.callproc("sp_obtener_comandos_vehiculo", (id_vehiculo,))
        resultados = []
        for result in cursor.stored_results():
            resultados.extend(result.fetchall())
        cursor.close()

        if actor["rol"] == "INVITADO":
            permitidos = set(actor.get("comandos_permitidos") or [1, 2, 3, 4, 5])
            resultados = [c for c in resultados if c.get("codigo") in permitidos]
        return resultados
    finally:
        conexion.close()


@router.post("/actualizar/{id_comando}")
def actualizar_comando(id_comando: int, comando: ComandoUpdate, actor: dict = Depends(get_current_actor)):
    conexion = db.get_connection()
    if not conexion:
        raise HTTPException(status_code=503, detail="Base de datos no disponible.")
    try:
        cur_check = conexion.cursor(dictionary=True)
        cur_check.execute("SELECT id_vehiculo FROM comandos WHERE id_comando = %s LIMIT 1", (id_comando,))
        fila = cur_check.fetchone()
        cur_check.close()
        if not fila:
            raise HTTPException(status_code=404, detail="Comando no encontrado.")

        _validar_permiso_gestion_comando(actor, fila["id_vehiculo"])

        cursor = conexion.cursor()
        cursor.callproc("sp_actualizar_comando", (id_comando, comando.nombre, comando.codigo, comando.descripcion, comando.activo))
        conexion.commit()
        cursor.close()
        registrar_auditoria(
            accion="ACTUALIZAR_COMANDO",
            recurso=f"comando:{id_comando}",
            id_usuario=actor["id_usuario"],
            id_vehiculo=fila["id_vehiculo"],
            detalle={"nombre": comando.nombre, "codigo": comando.codigo, "activo": comando.activo},
        )
        return {"status": "success", "mensaje": "Comando actualizado"}
    finally:
        conexion.close()


@router.post("/eliminar/{id_comando}")
def eliminar_comando(id_comando: int, actor: dict = Depends(get_current_actor)):
    """Baja lógica del comando para proteger la integridad referencial del historial."""
    conexion = db.get_connection()
    if not conexion:
        raise HTTPException(status_code=503, detail="Base de datos no disponible.")
    try:
        cur_check = conexion.cursor(dictionary=True)
        cur_check.execute("SELECT id_vehiculo FROM comandos WHERE id_comando = %s LIMIT 1", (id_comando,))
        fila = cur_check.fetchone()
        cur_check.close()
        if not fila:
            raise HTTPException(status_code=404, detail="Comando no encontrado.")

        _validar_permiso_gestion_comando(actor, fila["id_vehiculo"])

        cursor = conexion.cursor()
        cursor.execute("UPDATE comandos SET activo = 0 WHERE id_comando = %s", (id_comando,))
        conexion.commit()
        cursor.close()
        registrar_auditoria(
            accion="BAJA_LOGICA_COMANDO",
            recurso=f"comando:{id_comando}",
            id_usuario=actor["id_usuario"],
            id_vehiculo=fila["id_vehiculo"],
        )
        return {"status": "success", "mensaje": "Comando desactivado mediante baja lógica"}
    finally:
        conexion.close()