from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, Field
from database.connection import Database
from services.auth_service import (
    verify_password,
    crear_sesion_usuario,
    revocar_token,
    get_current_actor,
)
from services.auditoria_service import registrar_auditoria

router = APIRouter(prefix="/auth", tags=["Autenticación y Roles"])


class LoginRequest(BaseModel):
    correo: str = Field(..., examples=["admin@excavadora.iot"])
    password: str = Field(..., min_length=4, examples=["Admin2026!"])


@router.post("/login")
def login(datos: LoginRequest):
    conn = Database().get_connection()
    if not conn:
        raise HTTPException(status_code=503, detail="Base de datos no disponible")

    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            """
            SELECT u.id_usuario, u.nombre, u.correo, u.password_hash, u.activo, r.clave AS rol
            FROM usuarios u
            JOIN roles r ON r.id_rol = u.id_rol
            WHERE LOWER(u.correo) = LOWER(%s)
            LIMIT 1
            """,
            (datos.correo.strip(),),
        )
        user = cur.fetchone()
        cur.close()
    finally:
        conn.close()

    if not user or not user["activo"] or not verify_password(datos.password, user["password_hash"]):
        registrar_auditoria(
            accion="LOGIN_FALLIDO",
            recurso="auth",
            resultado="RECHAZADO",
            detalle={"correo": datos.correo.strip()},
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Credenciales inválidas o cuenta inactiva.",
        )

    token, expira_en = crear_sesion_usuario(user["id_usuario"])
    registrar_auditoria(
        accion="LOGIN",
        recurso="auth",
        resultado="EXITO",
        id_usuario=user["id_usuario"],
        detalle={"rol": user["rol"]},
    )

    return {
        "access_token": token,
        "token_type": "bearer",
        "expira_en": expira_en,
        "usuario": {
            "id_usuario": user["id_usuario"],
            "nombre": user["nombre"],
            "correo": user["correo"],
            "rol": user["rol"],
        },
    }


@router.get("/me")
def obtener_sesion_actual(actor: dict = Depends(get_current_actor)):
    return {
        "tipo": actor["tipo"],
        "id_usuario": actor["id_usuario"],
        "id_sesion_invitado": actor["id_sesion_invitado"],
        "nombre": actor["nombre"],
        "correo": actor["correo"],
        "rol": actor["rol"],
        "id_vehiculo_reservado": actor["id_vehiculo_reservado"],
        "comandos_permitidos": actor["comandos_permitidos"],
        "expira_en": actor["expira_en"],
    }


@router.post("/logout")
def logout(actor: dict = Depends(get_current_actor)):
    revocar_token(actor["raw_token"])
    registrar_auditoria(
        accion="LOGOUT",
        recurso="auth",
        resultado="EXITO",
        id_usuario=actor["id_usuario"],
        id_sesion_invitado=actor["id_sesion_invitado"],
    )
    return {"status": "ok", "mensaje": "Sesión cerrada e invalidada correctamente."}


# --- Auto-registro y Login con Google (Practica 4.3) ---
import os
import json
import secrets
import inspect
import urllib.request
import urllib.parse
from typing import Optional
from services import auth_service as _auth_svc

GOOGLE_CLIENT_ID = os.getenv(
    "GOOGLE_CLIENT_ID",
    "469048615486-8jaebc0175cfl19a18ph7crrheiuba3q.apps.googleusercontent.com",
)


class RegistroRequest(BaseModel):
    nombre: str = Field(..., min_length=2, max_length=120)
    correo: str = Field(..., min_length=5, max_length=150)
    password: str = Field(..., min_length=6, max_length=120)


class GoogleLoginRequest(BaseModel):
    credential: Optional[str] = None
    id_token: Optional[str] = None


def _crear_hash_password(password: str) -> str:
    for fn_name in ("hash_password", "get_password_hash", "generar_hash_password"):
        fn = getattr(_auth_svc, fn_name, None)
        if callable(fn):
            return fn(password)
    import hashlib
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000)
    return f"pbkdf2_sha256${salt}${dk.hex()}"


def _emitir_sesion(user: dict):
    params = list(inspect.signature(crear_sesion_usuario).parameters.keys())
    if len(params) == 1:
        res = crear_sesion_usuario(user["id_usuario"])
    else:
        res = crear_sesion_usuario(user["id_usuario"], user["rol"])
    if isinstance(res, tuple):
        return res[0], res[1]
    return res.get("access_token") or res.get("token"), res.get("expira_en")


def _obtener_rol_usuario(cur):
    cur.execute(
        "SELECT id_rol, clave FROM roles WHERE UPPER(clave) IN ('USUARIO', 'COMPRADOR', 'CLIENTE') ORDER BY id_rol ASC LIMIT 1"
    )
    row = cur.fetchone()
    if row:
        return row["id_rol"], row["clave"]
    return 2, "USUARIO"


@router.post("/registro", status_code=status.HTTP_201_CREATED)
def registrar_usuario(datos: RegistroRequest):
    conn = Database().get_connection()
    if not conn:
        raise HTTPException(status_code=503, detail="Base de datos no disponible")

    correo = datos.correo.strip().lower()
    nombre = datos.nombre.strip()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT id_usuario FROM usuarios WHERE LOWER(correo) = %s LIMIT 1", (correo,))
        if cur.fetchone():
            cur.close()
            raise HTTPException(status_code=409, detail="Este correo ya está registrado.")

        id_rol, rol_clave = _obtener_rol_usuario(cur)
        pwd_hash = _crear_hash_password(datos.password)
        cur.execute(
            "INSERT INTO usuarios (nombre, correo, password_hash, id_rol, activo) VALUES (%s, %s, %s, %s, 1)",
            (nombre, correo, pwd_hash, id_rol),
        )
        conn.commit()
        id_usuario = cur.lastrowid
        cur.close()
    finally:
        conn.close()

    user = {"id_usuario": id_usuario, "nombre": nombre, "correo": correo, "rol": rol_clave}
    token, expira_en = _emitir_sesion(user)
    registrar_auditoria(
        accion="REGISTRO_USUARIO",
        recurso="auth",
        resultado="EXITO",
        id_usuario=id_usuario,
        detalle={"rol": rol_clave, "correo": correo},
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "expira_en": expira_en,
        "usuario": user,
    }


@router.post("/google")
def login_google(datos: GoogleLoginRequest):
    id_token = (datos.credential or datos.id_token or "").strip()
    if not id_token:
        raise HTTPException(status_code=400, detail="Falta la credencial de Google.")

    url = "https://oauth2.googleapis.com/tokeninfo?id_token=" + urllib.parse.quote(id_token)
    try:
        with urllib.request.urlopen(url, timeout=8, context=__import__("ssl")._create_unverified_context()) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
    except Exception:
        raise HTTPException(status_code=401, detail="Token de Google inválido o expirado.")

    if GOOGLE_CLIENT_ID and payload.get("aud") != GOOGLE_CLIENT_ID:
        raise HTTPException(status_code=401, detail="El token de Google no corresponde a esta aplicación.")

    correo = (payload.get("email") or "").strip().lower()
    nombre = (payload.get("name") or correo.split("@")[0]).strip()
    if not correo:
        raise HTTPException(status_code=400, detail="Google no devolvió un correo válido.")

    conn = Database().get_connection()
    if not conn:
        raise HTTPException(status_code=503, detail="Base de datos no disponible")

    accion_audit = "LOGIN_GOOGLE"
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            """
            SELECT u.id_usuario, u.nombre, u.correo, u.activo, r.clave AS rol
            FROM usuarios u
            JOIN roles r ON r.id_rol = u.id_rol
            WHERE LOWER(u.correo) = %s
            LIMIT 1
            """,
            (correo,),
        )
        user = cur.fetchone()
        if user:
            if not user["activo"]:
                cur.close()
                raise HTTPException(status_code=403, detail="Tu cuenta está desactivada.")
        else:
            accion_audit = "REGISTRO_GOOGLE"
            id_rol, rol_clave = _obtener_rol_usuario(cur)
            pwd_hash = _crear_hash_password(secrets.token_urlsafe(24))
            cur.execute(
                "INSERT INTO usuarios (nombre, correo, password_hash, id_rol, activo) VALUES (%s, %s, %s, %s, 1)",
                (nombre, correo, pwd_hash, id_rol),
            )
            conn.commit()
            user = {
                "id_usuario": cur.lastrowid,
                "nombre": nombre,
                "correo": correo,
                "rol": rol_clave,
            }
        cur.close()
    finally:
        conn.close()

    token, expira_en = _emitir_sesion(user)
    registrar_auditoria(
        accion=accion_audit,
        recurso="auth",
        resultado="EXITO",
        id_usuario=user["id_usuario"],
        detalle={"rol": user["rol"], "correo": correo},
    )
    return {
        "access_token": token,
        "token_type": "bearer",
        "expira_en": expira_en,
        "usuario": {
            "id_usuario": user["id_usuario"],
            "nombre": user["nombre"],
            "correo": user["correo"],
            "rol": user["rol"],
        },
    }
