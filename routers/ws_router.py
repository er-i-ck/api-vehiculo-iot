import os
from typing import Optional
from fastapi import APIRouter, HTTPException, Query, WebSocket, WebSocketDisconnect
from fastapi.encoders import jsonable_encoder
from database.connection import Database
from services.auth_service import resolver_actor_por_token, verificar_permiso_vehiculo
from services.demo_service import DemoService
from services.ws_manager import manager

router = APIRouter(tags=["Tiempo Real y DEMOS"])
demo_service = DemoService()
db = Database()


@router.websocket("/ws/{id_vehiculo}")
async def websocket_endpoint(
    websocket: WebSocket,
    id_vehiculo: int,
    token: Optional[str] = Query(default=None),
    device_key: Optional[str] = Query(default=None),
):
    # Opción opcional para hardware ESP8266 si se configura ESP8266_WS_KEY en .env
    expected_device_key = os.getenv("ESP8266_WS_KEY")
    es_dispositivo = bool(expected_device_key and device_key and device_key == expected_device_key)

    actor = None
    if not es_dispositivo:
        actor = resolver_actor_por_token(token)
        if not actor:
            await websocket.accept()
            await websocket.send_json({"evento": "ERROR_AUTH", "codigo": 401, "mensaje": "Token WSS requerido o expirado."})
            await websocket.close(code=4401)
            return

        try:
            verificar_permiso_vehiculo(actor, id_vehiculo, modo="leer")
        except HTTPException as exc:
            await websocket.accept()
            await websocket.send_json({"evento": "ERROR_AUTH", "codigo": exc.status_code, "mensaje": exc.detail})
            await websocket.close(code=4403)
            return

    await manager.connect(websocket, id_vehiculo)

    conexion = db.get_connection()
    if conexion:
        try:
            cursor = conexion.cursor(dictionary=True)
            cursor.callproc("sp_obtener_estado", (id_vehiculo,))
            estado_actual = []
            for result in cursor.stored_results():
                estado_actual = result.fetchall()

            await websocket.send_json({
                "evento": "ESTADO_ACTUAL",
                "id_vehiculo": id_vehiculo,
                "estado": jsonable_encoder(estado_actual),
            })
            cursor.close()
        except Exception as e:
            await websocket.send_json({"evento": "ERROR_ESTADO", "mensaje": str(e)})
        finally:
            conexion.close()

    try:
        while True:
            data = await websocket.receive_text()
            if data.strip().lower() == "ping":
                await websocket.send_json({"evento": "PONG", "id_vehiculo": id_vehiculo})
    except WebSocketDisconnect:
        manager.disconnect(websocket, id_vehiculo)
        if actor and actor.get("rol") == "INVITADO":
            demo_service.cancelar_demo(id_vehiculo)
