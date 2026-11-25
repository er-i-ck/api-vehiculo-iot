from fastapi import APIRouter, Depends, HTTPException
from database.connection import Database
from services.auth_service import get_current_actor, verificar_permiso_vehiculo

router = APIRouter(prefix="/estado", tags=["Estado del Vehículo"])
db = Database()


@router.get("/{id_vehiculo}")
def obtener_estado(id_vehiculo: int, actor: dict = Depends(get_current_actor)):
    verificar_permiso_vehiculo(actor, id_vehiculo, modo="leer")
    conexion = db.get_connection()
    if not conexion:
        raise HTTPException(status_code=503, detail="Base de datos no disponible.")
    try:
        cursor = conexion.cursor(dictionary=True)
        cursor.callproc("sp_obtener_estado", (id_vehiculo,))
        for result in cursor.stored_results():
            return result.fetchall()
        return []
    finally:
        conexion.close()
