import hashlib
import hmac
import secrets
from datetime import datetime, timedelta, timezone
from typing import Optional
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from database.connection import Database

security_scheme = HTTPBearer(auto_error=False)
TOKEN_EXPIRE_HOURS = 8


def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000).hex()
    return f"pbkdf2_sha256${salt}${dk}"


def verify_password(password: str, stored_hash: str) -> bool:
    if not stored_hash or "$" not in stored_hash:
        return False
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "pbkdf2_sha256":
        return False
    _, salt, expected_hex = parts
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000).hex()
    return hmac.compare_digest(dk, expected_hex)


def hash_token(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def crear_sesion_usuario(id_usuario: int) -> tuple[str, str]:
    raw_token = secrets.token_urlsafe(32)
    t_hash = hash_token(raw_token)
    expira_utc = datetime.now(timezone.utc) + timedelta(hours=TOKEN_EXPIRE_HOURS)
    expira_str = expira_utc.strftime("%Y-%m-%d %H:%M:%S")

    conn = Database().get_connection()
    if not conn:
        raise HTTPException(status_code=503, detail="Base de datos no disponible")
    try:
        cur = conn.cursor()
        cur.execute(
            "INSERT INTO sesiones_usuario (id_usuario, token_hash, expira_en, activa) VALUES (%s, %s, %s, 1)",
            (id_usuario, t_hash, expira_str),
        )
        conn.commit()
        cur.close()
    finally:
        conn.close()

    return raw_token, expira_utc.isoformat()


def revocar_token(raw_token: str) -> bool:
    t_hash = hash_token(raw_token)
    conn = Database().get_connection()
    if not conn:
        return False
    try:
        cur = conn.cursor()
        cur.execute("UPDATE sesiones_usuario SET activa = 0 WHERE token_hash = %s AND activa = 1", (t_hash,))
        u_rows = cur.rowcount
        cur.execute("UPDATE sesiones_invitado SET activa = 0 WHERE token_hash = %s AND activa = 1", (t_hash,))
        i_rows = cur.rowcount
        conn.commit()
        cur.close()
        return (u_rows + i_rows) > 0
    finally:
        conn.close()


def resolver_actor_por_token(raw_token: Optional[str]) -> Optional[dict]:
    if not raw_token:
        return None
    t_hash = hash_token(raw_token)
    conn = Database().get_connection()
    if not conn:
        raise HTTPException(status_code=503, detail="Base de datos no disponible")
    try:
        cur = conn.cursor(dictionary=True)
        # 1. Buscar en sesiones de usuarios registrados (ADMIN / USUARIO)
        cur.execute(
            """
            SELECT u.id_usuario, u.nombre, u.correo, r.clave AS rol, s.expira_en
            FROM sesiones_usuario s
            JOIN usuarios u ON u.id_usuario = s.id_usuario
            JOIN roles r ON r.id_rol = u.id_rol
            WHERE s.token_hash = %s
              AND s.activa = 1
              AND u.activo = 1
              AND s.expira_en > UTC_TIMESTAMP()
            LIMIT 1
            """,
            (t_hash,),
        )
        user_row = cur.fetchone()
        if user_row:
            cur.close()
            return {
                "tipo": "USUARIO",
                "id_usuario": user_row["id_usuario"],
                "id_sesion_invitado": None,
                "nombre": user_row["nombre"],
                "correo": user_row["correo"],
                "rol": user_row["rol"],
                "id_vehiculo_reservado": None,
                "comandos_permitidos": None,
                "expira_en": user_row["expira_en"].isoformat() if user_row["expira_en"] else None,
            }

        # 2. Buscar en sesiones temporales de invitado (INVITADO)
        cur.execute(
            """
            SELECT id_sesion_invitado, id_vehiculo, nombre_invitado, comandos_permitidos, expira_en
            FROM sesiones_invitado
            WHERE token_hash = %s
              AND activa = 1
              AND expira_en > UTC_TIMESTAMP()
            LIMIT 1
            """,
            (t_hash,),
        )
        inv_row = cur.fetchone()
        cur.close()
        if inv_row:
            cmds = [int(c.strip()) for c in str(inv_row["comandos_permitidos"]).split(",") if c.strip().isdigit()]
            return {
                "tipo": "INVITADO",
                "id_usuario": None,
                "id_sesion_invitado": inv_row["id_sesion_invitado"],
                "nombre": inv_row["nombre_invitado"] or "Invitado",
                "correo": None,
                "rol": "INVITADO",
                "id_vehiculo_reservado": inv_row["id_vehiculo"],
                "comandos_permitidos": cmds,
                "expira_en": inv_row["expira_en"].isoformat() if inv_row["expira_en"] else None,
            }
        return None
    finally:
        conn.close()


def get_current_actor(credentials: Optional[HTTPAuthorizationCredentials] = Depends(security_scheme)) -> dict:
    if not credentials or not credentials.credentials:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Autenticación requerida. Inicia sesión para continuar.",
        )
    actor = resolver_actor_por_token(credentials.credentials)
    if not actor:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Sesión inválida o expirada. Inicia sesión nuevamente.",
        )
    actor["raw_token"] = credentials.credentials
    return actor


def require_admin(actor: dict = Depends(get_current_actor)) -> dict:
    if actor["rol"] != "ADMIN":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acceso denegado. Esta operación requiere rol ADMINISTRADOR.",
        )
    return actor


def require_usuario_o_admin(actor: dict = Depends(get_current_actor)) -> dict:
    if actor["rol"] not in ("ADMIN", "USUARIO"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Acceso denegado para sesiones de invitado.",
        )
    return actor


def verificar_permiso_vehiculo(actor: dict, id_vehiculo: int, modo: str = "operar") -> None:
    """
    Valida propiedad o permiso real sobre id_vehiculo.
    modo: 'operar' (enviar comandos/demos), 'leer' (estado/historial/WSS), 'admin' (inventario).
    """
    rol = actor["rol"]

    if rol == "INVITADO":
        if actor.get("id_vehiculo_reservado") != id_vehiculo:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Tu sesión de invitado solo autoriza la unidad de exhibición reservada.",
            )
        return

    conn = Database().get_connection()
    if not conn:
        raise HTTPException(status_code=503, detail="Base de datos no disponible")
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            """
            SELECT id_vehiculo, estado_operativo, activo, soporte_activo, soporte_expira_en,
                   (soporte_activo = 1 AND (soporte_expira_en IS NULL OR soporte_expira_en > UTC_TIMESTAMP())) AS soporte_vigente
            FROM vehiculos
            WHERE id_vehiculo = %s
            """,
            (id_vehiculo,),
        )
        veh = cur.fetchone()
        if not veh:
            cur.close()
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Vehículo no encontrado.")

        if rol == "USUARIO":
            cur.execute(
                """
                SELECT id_asignacion FROM asignaciones_vehiculo
                WHERE id_vehiculo = %s AND id_usuario = %s AND activo = 1
                LIMIT 1
                """,
                (id_vehiculo, actor["id_usuario"]),
            )
            asig = cur.fetchone()
            cur.close()
            if not asig:
                raise HTTPException(
                    status_code=status.HTTP_403_FORBIDDEN,
                    detail="No tienes permiso para acceder o controlar un vehículo que no te pertenece.",
                )
            return

        if rol == "ADMIN":
            if modo == "operar":
                cur.execute(
                    "SELECT id_usuario FROM asignaciones_vehiculo WHERE id_vehiculo = %s AND activo = 1 LIMIT 1",
                    (id_vehiculo,),
                )
                dueno = cur.fetchone()
                cur.close()
                if dueno and dueno["id_usuario"] != actor["id_usuario"]:
                    if not veh.get("soporte_vigente"):
                        raise HTTPException(
                            status_code=status.HTTP_403_FORBIDDEN,
                            detail="Unidad asignada a un comprador. El administrador no puede operarla sin autorización explícita de soporte.",
                        )
                return
            cur.close()
            return
    finally:
        conn.close()