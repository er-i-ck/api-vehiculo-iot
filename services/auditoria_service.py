import json
from typing import Any, Optional
from database.connection import Database


def registrar_auditoria(
    accion: str,
    recurso: str,
    resultado: str = "EXITO",
    id_usuario: Optional[int] = None,
    id_vehiculo: Optional[int] = None,
    id_sesion_invitado: Optional[int] = None,
    detalle: Optional[dict[str, Any]] = None,
    origen: str = "API",
) -> None:
    """Registra eventos administrativos y de seguridad sin almacenar contraseñas ni tokens."""
    db = Database()
    conn = db.get_connection()
    if not conn:
        return
    try:
        cur = conn.cursor()
        detalle_str = json.dumps(detalle, ensure_ascii=False) if detalle else None
        cur.execute(
            """
            INSERT INTO auditoria_eventos
              (id_vehiculo, id_usuario, id_sesion_invitado, accion, recurso, resultado, detalle_json, origen)
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            """,
            (id_vehiculo, id_usuario, id_sesion_invitado, accion, recurso, resultado, detalle_str, origen),
        )
        conn.commit()
        cur.close()
    except Exception as e:
        print(f"[AUDITORIA] Error registrando evento {accion}: {e}")
    finally:
        conn.close()
