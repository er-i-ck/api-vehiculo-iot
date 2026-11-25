from fastapi import APIRouter, Depends
from services.auth_service import get_current_actor, verificar_permiso_vehiculo
from services.historial_service import HistorialService

router = APIRouter(prefix="/historial", tags=["Historial"])
servicio = HistorialService()


@router.get("/{id_vehiculo}")
def obtener_historial(id_vehiculo: int, actor: dict = Depends(get_current_actor)):
    """Consulta el historial del vehículo devolviendo máximo sus 10 movimientos más recientes."""
    verificar_permiso_vehiculo(actor, id_vehiculo, modo="leer")
    return servicio.obtener_ultimos_movimientos(id_vehiculo)
