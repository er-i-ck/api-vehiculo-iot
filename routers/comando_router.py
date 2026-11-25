from fastapi import APIRouter, Depends, HTTPException
from database.connection import Database
from models.schemas import ComandoCreate, ComandoUpdate
from services.auditoria_service import registrar_auditoria
from services.auth_service import get_current_actor, require_admin, verificar_permiso_vehiculo

router = APIRouter(prefix="/comandos", tags=["Comandos"])
db = Database()


@router.post("/")
def crear_comando(comando: ComandoCreate, actor: dict = Depends(require_admin)):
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
def actualizar_comando(id_comando: int, comando: ComandoUpdate, actor: dict = Depends(require_admin)):
    conexion = db.get_connection()
    if not conexion:
        raise HTTPException(status_code=503, detail="Base de datos no disponible.")
    try:
        cursor = conexion.cursor()
        cursor.callproc("sp_actualizar_comando", (id_comando, comando.nombre, comando.codigo, comando.descripcion, comando.activo))
        conexion.commit()
        cursor.close()
        registrar_auditoria(
            accion="ACTUALIZAR_COMANDO",
            recurso=f"comando:{id_comando}",
            id_usuario=actor["id_usuario"],
            detalle={"nombre": comando.nombre, "codigo": comando.codigo, "activo": comando.activo},
        )
        return {"status": "success", "mensaje": "Comando actualizado"}
    finally:
        conexion.close()


@router.post("/eliminar/{id_comando}")
def eliminar_comando(id_comando: int, actor: dict = Depends(require_admin)):
    """Baja lógica del comando para proteger la integridad referencial del historial."""
    conexion = db.get_connection()
    if not conexion:
        raise HTTPException(status_code=503, detail="Base de datos no disponible.")
    try:
        cursor = conexion.cursor()
        cursor.execute("UPDATE comandos SET activo = 0 WHERE id_comando = %s", (id_comando,))
        if cursor.rowcount == 0:
            raise HTTPException(status_code=404, detail="Comando no encontrado.")
        conexion.commit()
        cursor.close()
        registrar_auditoria(
            accion="BAJA_LOGICA_COMANDO",
            recurso=f"comando:{id_comando}",
            id_usuario=actor["id_usuario"],
        )
        return {"status": "success", "mensaje": "Comando desactivado mediante baja lógica"}
    finally:
        conexion.close()
