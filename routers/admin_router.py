from datetime import datetime, timedelta, timezone
from typing import List, Optional
from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, Field
from database.connection import Database
from services.auth_service import get_current_actor, hash_password, require_admin
from services.auditoria_service import registrar_auditoria
from services.ws_manager import manager

router = APIRouter(tags=["Administración Comercial y Mis Vehículos"])

CATALOGO_COMANDOS_NOMBRES = {
    1: "AVANZAR",
    2: "RETROCEDER",
    3: "GIRAR_IZQUIERDA",
    4: "GIRAR_DERECHA",
    5: "PARAR",
    6: "GRUA_SUBIR",
    7: "GRUA_BAJAR",
    8: "DIAG_IZQ",
    9: "DIAG_DER",
    11: "SONIDO",
    12: "ENCENDER",
    13: "APAGAR",
    14: "LUZ",
}

ESTADOS_UNIDAD_VALIDOS = {"DISPONIBLE", "VENDIDO", "EXHIBICION", "INACTIVO"}


class ModeloCreate(BaseModel):
    codigo_modelo: str = Field(..., min_length=2, max_length=40, examples=["EXC-PRO-02"])
    nombre: str = Field(..., min_length=2, max_length=80, examples=["Excavadora Pro IoT"])
    descripcion: Optional[str] = Field(default=None, max_length=255)
    imagen_url: Optional[str] = Field(default=None, max_length=255)
    comandos_codigos: List[int] = Field(default=[1, 2, 3, 4, 5])


class ModeloUpdate(BaseModel):
    nombre: Optional[str] = Field(default=None, min_length=2, max_length=80)
    descripcion: Optional[str] = Field(default=None, max_length=255)
    imagen_url: Optional[str] = Field(default=None, max_length=255)
    activo: Optional[int] = Field(default=None, ge=0, le=1)
    comandos_codigos: Optional[List[int]] = None


class UnidadCreate(BaseModel):
    codigo_serie: str = Field(..., min_length=3, max_length=50, examples=["UNIT-005"])
    nombre: str = Field(..., min_length=2, max_length=100, examples=["Excavadora Unidad 05"])
    id_modelo: int = Field(..., ge=1)
    descripcion: Optional[str] = Field(default=None, max_length=255)
    microcontrolador: Optional[str] = Field(default="ESP8266", max_length=80)
    estado_operativo: str = Field(default="DISPONIBLE")


class UnidadUpdate(BaseModel):
    codigo_serie: Optional[str] = Field(default=None, min_length=3, max_length=50)
    nombre: Optional[str] = Field(default=None, min_length=2, max_length=100)
    id_modelo: Optional[int] = Field(default=None, ge=1)
    descripcion: Optional[str] = Field(default=None, max_length=255)
    microcontrolador: Optional[str] = Field(default=None, max_length=80)
    estado_operativo: Optional[str] = None
    activo: Optional[int] = Field(default=None, ge=0, le=1)


class ClienteCreate(BaseModel):
    nombre: str = Field(..., min_length=2, max_length=100, examples=["Carlos Comprador"])
    correo: str = Field(..., min_length=5, max_length=120, examples=["carlos@excavadora.iot"])
    password: str = Field(..., min_length=6, max_length=64, examples=["Cliente2026!"])
    rol: str = Field(default="USUARIO")


class EstadoActivoUpdate(BaseModel):
    activo: int = Field(..., ge=0, le=1)


class AsignacionCreate(BaseModel):
    id_vehiculo: int = Field(..., ge=1)
    id_usuario: int = Field(..., ge=1)
    tipo_relacion: str = Field(default="PROPIETARIO")


class LiberarUnidadRequest(BaseModel):
    nuevo_estado: str = Field(default="DISPONIBLE")


class SolicitudSoporte(BaseModel):
    activar: bool
    minutos: int = Field(default=30, ge=5, le=120)


def _get_conn():
    conn = Database().get_connection()
    if not conn:
        raise HTTPException(status_code=503, detail="Base de datos Amazon RDS no disponible.")
    return conn


# ==========================
# DASHBOARD ADMIN
# ==========================
@router.get("/admin/dashboard")
def obtener_dashboard(actor: dict = Depends(require_admin)):
    conn = _get_conn()
    try:
        cur = conn.cursor(dictionary=True)

        cur.execute("SELECT COUNT(*) AS total FROM modelos_comerciales WHERE activo = 1")
        modelos_activos = cur.fetchone()["total"]

        cur.execute("SELECT COUNT(*) AS total FROM vehiculos WHERE activo = 1")
        unidades_totales = cur.fetchone()["total"]

        cur.execute("SELECT COUNT(*) AS total FROM vehiculos WHERE activo = 1 AND estado_operativo = 'VENDIDO'")
        unidades_vendidas = cur.fetchone()["total"]

        cur.execute("SELECT COUNT(*) AS total FROM vehiculos WHERE activo = 1 AND estado_operativo = 'DISPONIBLE'")
        unidades_disponibles = cur.fetchone()["total"]

        cur.execute("SELECT COUNT(*) AS total FROM vehiculos WHERE activo = 1 AND estado_operativo = 'EXHIBICION'")
        unidades_exhibicion = cur.fetchone()["total"]

        cur.execute(
            """
            SELECT COUNT(*) AS total
            FROM usuarios u
            JOIN roles r ON r.id_rol = u.id_rol
            WHERE u.activo = 1 AND r.clave = 'USUARIO'
            """
        )
        clientes_activos = cur.fetchone()["total"]

        demos_activas = 0
        try:
            cur.execute("SELECT COUNT(*) AS total FROM demos WHERE activo = 1")
            demos_activas = cur.fetchone()["total"]
        except Exception:
            try:
                cur.execute("SELECT COUNT(*) AS total FROM demos")
                demos_activas = cur.fetchone()["total"]
            except Exception:
                demos_activas = 0

        historial_total = 0
        try:
            cur.execute("SELECT COUNT(*) AS total FROM movimientos")
            historial_total = cur.fetchone()["total"]
        except Exception:
            historial_total = 0

        cur.execute(
            """
            SELECT a.id_auditoria, a.fecha_evento, a.accion, a.recurso, a.resultado,
                   u.nombre AS actor_nombre
            FROM auditoria_eventos a
            LEFT JOIN usuarios u ON u.id_usuario = a.id_usuario
            ORDER BY a.id_auditoria DESC
            LIMIT 10
            """
        )
        auditoria_reciente = cur.fetchall()
        cur.close()

        return jsonable_encoder(
            {
                "metricas": {
                    "modelos_activos": modelos_activos,
                    "unidades_totales": unidades_totales,
                    "unidades_vendidas": unidades_vendidas,
                    "unidades_disponibles": unidades_disponibles,
                    "unidades_exhibicion": unidades_exhibicion,
                    "clientes_activos": clientes_activos,
                    "demos_activas": demos_activas,
                    "historial_total": historial_total,
                },
                "auditoria_reciente": auditoria_reciente,
            }
        )
    finally:
        conn.close()


# ==========================
# CRUD MODELOS COMERCIALES
# ==========================
@router.get("/admin/modelos")
def listar_modelos(actor: dict = Depends(require_admin)):
    conn = _get_conn()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT * FROM modelos_comerciales ORDER BY id_modelo ASC")
        modelos = cur.fetchall()
        for m in modelos:
            cur.execute(
                """
                SELECT codigo_comando, nombre_comando, habilitado
                FROM modelo_capacidades_comando
                WHERE id_modelo = %s AND habilitado = 1
                ORDER BY codigo_comando ASC
                """,
                (m["id_modelo"],),
            )
            m["capacidades"] = cur.fetchall()
        cur.close()
        return jsonable_encoder(modelos)
    finally:
        conn.close()


@router.post("/admin/modelos", status_code=status.HTTP_201_CREATED)
def crear_modelo(datos: ModeloCreate, actor: dict = Depends(require_admin)):
    conn = _get_conn()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT id_modelo FROM modelos_comerciales WHERE codigo_modelo = %s", (datos.codigo_modelo.strip(),))
        if cur.fetchone():
            raise HTTPException(status_code=409, detail="Ya existe un modelo comercial con ese código.")

        cur.execute(
            """
            INSERT INTO modelos_comerciales (codigo_modelo, nombre, descripcion, imagen_url, activo)
            VALUES (%s, %s, %s, %s, 1)
            """,
            (datos.codigo_modelo.strip(), datos.nombre.strip(), datos.descripcion, datos.imagen_url),
        )
        id_modelo = cur.lastrowid

        codigos = sorted(set(datos.comandos_codigos + [5]))  # PARAR siempre incluido por seguridad
        for cod in codigos:
            nombre_cmd = CATALOGO_COMANDOS_NOMBRES.get(cod, f"CMD_{cod}")
            cur.execute(
                """
                INSERT IGNORE INTO modelo_capacidades_comando (id_modelo, codigo_comando, nombre_comando, habilitado)
                VALUES (%s, %s, %s, 1)
                """,
                (id_modelo, cod, nombre_cmd),
            )
        conn.commit()
        cur.close()

        registrar_auditoria(
            accion="CREAR_MODELO",
            recurso=f"modelo:{id_modelo}",
            id_usuario=actor["id_usuario"],
            detalle={"codigo_modelo": datos.codigo_modelo, "nombre": datos.nombre, "comandos": codigos},
        )
        return {"id_modelo": id_modelo, "mensaje": "Modelo comercial registrado correctamente."}
    finally:
        conn.close()


@router.put("/admin/modelos/{id_modelo}")
def actualizar_modelo(id_modelo: int, datos: ModeloUpdate, actor: dict = Depends(require_admin)):
    conn = _get_conn()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT * FROM modelos_comerciales WHERE id_modelo = %s", (id_modelo,))
        actual = cur.fetchone()
        if not actual:
            raise HTTPException(status_code=404, detail="Modelo comercial no encontrado.")

        cur.execute(
            """
            UPDATE modelos_comerciales
            SET nombre = %s, descripcion = %s, imagen_url = %s, activo = %s
            WHERE id_modelo = %s
            """,
            (
                datos.nombre.strip() if datos.nombre is not None else actual["nombre"],
                datos.descripcion if datos.descripcion is not None else actual["descripcion"],
                datos.imagen_url if datos.imagen_url is not None else actual["imagen_url"],
                datos.activo if datos.activo is not None else actual["activo"],
                id_modelo,
            ),
        )

        if datos.comandos_codigos is not None:
            codigos = sorted(set(datos.comandos_codigos + [5]))
            cur.execute("DELETE FROM modelo_capacidades_comando WHERE id_modelo = %s", (id_modelo,))
            for cod in codigos:
                nombre_cmd = CATALOGO_COMANDOS_NOMBRES.get(cod, f"CMD_{cod}")
                cur.execute(
                    """
                    INSERT INTO modelo_capacidades_comando (id_modelo, codigo_comando, nombre_comando, habilitado)
                    VALUES (%s, %s, %s, 1)
                    """,
                    (id_modelo, cod, nombre_cmd),
                )
        conn.commit()
        cur.close()

        registrar_auditoria(
            accion="ACTUALIZAR_MODELO",
            recurso=f"modelo:{id_modelo}",
            id_usuario=actor["id_usuario"],
            detalle=datos.model_dump(exclude_none=True),
        )
        return {"id_modelo": id_modelo, "mensaje": "Modelo comercial actualizado."}
    finally:
        conn.close()


# ==========================
# CRUD UNIDADES FÍSICAS
# ==========================
@router.get("/admin/unidades")
def listar_unidades(
    estado: Optional[str] = Query(default=None),
    buscar: Optional[str] = Query(default=None),
    actor: dict = Depends(require_admin),
):
    conn = _get_conn()
    try:
        cur = conn.cursor(dictionary=True)
        sql = """
            SELECT v.id_vehiculo, v.codigo_serie, v.nombre, v.id_modelo,
                   m.codigo_modelo, m.nombre AS modelo_nombre,
                   v.descripcion, v.microcontrolador, v.activo, v.estado_operativo, v.fecha_registro,
                   v.soporte_activo, v.soporte_expira_en,
                   a.id_usuario AS propietario_id, u.nombre AS propietario_nombre, u.correo AS propietario_correo,
                   e.fecha_actualizacion AS ultimo_reporte_rds
            FROM vehiculos v
            LEFT JOIN modelos_comerciales m ON m.id_modelo = v.id_modelo
            LEFT JOIN asignaciones_vehiculo a ON a.id_vehiculo = v.id_vehiculo AND a.activo = 1
            LEFT JOIN usuarios u ON u.id_usuario = a.id_usuario
            LEFT JOIN estado_vehiculo e ON e.id_vehiculo = v.id_vehiculo
            WHERE 1=1
        """
        params = []
        if estado:
            sql += " AND v.estado_operativo = %s"
            params.append(estado.upper())
        if buscar:
            like = f"%{buscar.strip()}%"
            sql += " AND (v.nombre LIKE %s OR v.codigo_serie LIKE %s OR COALESCE(u.nombre,'') LIKE %s)"
            params.extend([like, like, like])
        sql += " ORDER BY v.id_vehiculo ASC"

        cur.execute(sql, tuple(params))
        unidades = cur.fetchall()
        cur.close()
        return jsonable_encoder(unidades)
    finally:
        conn.close()


@router.post("/admin/unidades", status_code=status.HTTP_201_CREATED)
def crear_unidad(datos: UnidadCreate, actor: dict = Depends(require_admin)):
    estado_op = datos.estado_operativo.upper().strip()
    if estado_op not in ESTADOS_UNIDAD_VALIDOS:
        raise HTTPException(status_code=400, detail=f"Estado inválido. Usa uno de: {sorted(ESTADOS_UNIDAD_VALIDOS)}")

    conn = _get_conn()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT id_modelo, nombre FROM modelos_comerciales WHERE id_modelo = %s AND activo = 1", (datos.id_modelo,))
        modelo = cur.fetchone()
        if not modelo:
            raise HTTPException(status_code=404, detail="El modelo comercial indicado no existe o está inactivo.")

        cur.execute("SELECT id_vehiculo FROM vehiculos WHERE codigo_serie = %s", (datos.codigo_serie.strip(),))
        if cur.fetchone():
            raise HTTPException(status_code=409, detail="Ya existe una unidad física con ese código de serie.")

        cur.execute(
            """
            INSERT INTO vehiculos (nombre, modelo, id_modelo, descripcion, microcontrolador, activo, estado_operativo, codigo_serie)
            VALUES (%s, %s, %s, %s, %s, 1, %s, %s)
            """,
            (
                datos.nombre.strip(),
                modelo["nombre"],
                datos.id_modelo,
                datos.descripcion,
                datos.microcontrolador or "ESP8266",
                estado_op,
                datos.codigo_serie.strip(),
            ),
        )
        id_vehiculo = cur.lastrowid

        # Poblar comandos de la unidad según las capacidades del modelo comercial
        cur.execute(
            """
            INSERT IGNORE INTO comandos (id_vehiculo, nombre, codigo, descripcion, activo)
            SELECT %s, nombre_comando, codigo_comando, CONCAT('Capacidad modelo ', %s), 1
            FROM modelo_capacidades_comando
            WHERE id_modelo = %s AND habilitado = 1
            """,
            (id_vehiculo, modelo["nombre"], datos.id_modelo),
        )
        conn.commit()
        cur.close()

        registrar_auditoria(
            accion="CREAR_UNIDAD",
            recurso=f"vehiculo:{id_vehiculo}",
            id_usuario=actor["id_usuario"],
            id_vehiculo=id_vehiculo,
            detalle={"codigo_serie": datos.codigo_serie, "id_modelo": datos.id_modelo, "estado": estado_op},
        )
        return {"id_vehiculo": id_vehiculo, "codigo_serie": datos.codigo_serie.strip(), "mensaje": "Unidad registrada correctamente."}
    finally:
        conn.close()


@router.put("/admin/unidades/{id_vehiculo}")
def actualizar_unidad(id_vehiculo: int, datos: UnidadUpdate, actor: dict = Depends(require_admin)):
    conn = _get_conn()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT * FROM vehiculos WHERE id_vehiculo = %s", (id_vehiculo,))
        actual = cur.fetchone()
        if not actual:
            raise HTTPException(status_code=404, detail="Unidad física no encontrada.")

        nuevo_estado = datos.estado_operativo.upper().strip() if datos.estado_operativo else actual["estado_operativo"]
        if nuevo_estado not in ESTADOS_UNIDAD_VALIDOS:
            raise HTTPException(status_code=400, detail=f"Estado inválido. Usa uno de: {sorted(ESTADOS_UNIDAD_VALIDOS)}")

        nueva_serie = datos.codigo_serie.strip() if datos.codigo_serie else actual["codigo_serie"]
        if nueva_serie != actual["codigo_serie"]:
            cur.execute("SELECT id_vehiculo FROM vehiculos WHERE codigo_serie = %s AND id_vehiculo <> %s", (nueva_serie, id_vehiculo))
            if cur.fetchone():
                raise HTTPException(status_code=409, detail="Ese código de serie ya pertenece a otra unidad.")

        nuevo_id_modelo = datos.id_modelo if datos.id_modelo is not None else actual["id_modelo"]
        modelo_texto = actual["modelo"]
        if nuevo_id_modelo != actual["id_modelo"]:
            cur.execute("SELECT nombre FROM modelos_comerciales WHERE id_modelo = %s", (nuevo_id_modelo,))
            mod = cur.fetchone()
            if not mod:
                raise HTTPException(status_code=404, detail="Modelo comercial no encontrado.")
            modelo_texto = mod["nombre"]

        cur.execute(
            """
            UPDATE vehiculos
            SET codigo_serie = %s, nombre = %s, modelo = %s, id_modelo = %s,
                descripcion = %s, microcontrolador = %s, estado_operativo = %s, activo = %s
            WHERE id_vehiculo = %s
            """,
            (
                nueva_serie,
                datos.nombre.strip() if datos.nombre is not None else actual["nombre"],
                modelo_texto,
                nuevo_id_modelo,
                datos.descripcion if datos.descripcion is not None else actual["descripcion"],
                datos.microcontrolador if datos.microcontrolador is not None else actual["microcontrolador"],
                nuevo_estado,
                datos.activo if datos.activo is not None else actual["activo"],
                id_vehiculo,
            ),
        )
        conn.commit()
        cur.close()

        registrar_auditoria(
            accion="ACTUALIZAR_UNIDAD",
            recurso=f"vehiculo:{id_vehiculo}",
            id_usuario=actor["id_usuario"],
            id_vehiculo=id_vehiculo,
            detalle=datos.model_dump(exclude_none=True),
        )
        return {"id_vehiculo": id_vehiculo, "mensaje": "Unidad actualizada correctamente."}
    finally:
        conn.close()


@router.patch("/admin/unidades/{id_vehiculo}/desactivar")
def desactivar_unidad_baja_logica(id_vehiculo: int, actor: dict = Depends(require_admin)):
    """Baja lógica obligatoria: conserva el historial en RDS sin borrado destructivo."""
    conn = _get_conn()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT id_vehiculo, codigo_serie FROM vehiculos WHERE id_vehiculo = %s", (id_vehiculo,))
        veh = cur.fetchone()
        if not veh:
            raise HTTPException(status_code=404, detail="Unidad física no encontrada.")

        cur.execute(
            "UPDATE vehiculos SET activo = 0, estado_operativo = 'INACTIVO', soporte_activo = 0, soporte_expira_en = NULL WHERE id_vehiculo = %s",
            (id_vehiculo,),
        )
        cur.execute("UPDATE asignaciones_vehiculo SET activo = 0, fecha_fin = UTC_TIMESTAMP() WHERE id_vehiculo = %s AND activo = 1", (id_vehiculo,))
        cur.execute("UPDATE sesiones_invitado SET activa = 0 WHERE id_vehiculo = %s AND activa = 1", (id_vehiculo,))
        conn.commit()
        cur.close()

        registrar_auditoria(
            accion="BAJA_LOGICA_UNIDAD",
            recurso=f"vehiculo:{id_vehiculo}",
            id_usuario=actor["id_usuario"],
            id_vehiculo=id_vehiculo,
            detalle={"codigo_serie": veh["codigo_serie"]},
        )
        return {"id_vehiculo": id_vehiculo, "mensaje": "Unidad desactivada mediante baja lógica; el historial se conservó intacto."}
    finally:
        conn.close()


# ==========================
# CRUD CLIENTES Y ASIGNACIONES
# ==========================
@router.get("/admin/clientes")
def listar_clientes(actor: dict = Depends(require_admin)):
    conn = _get_conn()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute(
            """
            SELECT u.id_usuario, u.nombre, u.correo, u.activo, u.fecha_creacion,
                   r.clave AS rol,
                   (SELECT COUNT(*) FROM asignaciones_vehiculo a WHERE a.id_usuario = u.id_usuario AND a.activo = 1) AS total_unidades
            FROM usuarios u
            JOIN roles r ON r.id_rol = u.id_rol
            ORDER BY u.id_usuario ASC
            """
        )
        clientes = cur.fetchall()
        cur.close()
        return jsonable_encoder(clientes)
    finally:
        conn.close()


@router.post("/admin/clientes", status_code=status.HTTP_201_CREATED)
def crear_cliente(datos: ClienteCreate, actor: dict = Depends(require_admin)):
    rol_clave = datos.rol.upper().strip()
    if rol_clave not in ("ADMIN", "USUARIO"):
        raise HTTPException(status_code=400, detail="Rol inválido. Debe ser ADMIN o USUARIO.")

    conn = _get_conn()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT id_usuario FROM usuarios WHERE LOWER(correo) = LOWER(%s)", (datos.correo.strip(),))
        if cur.fetchone():
            raise HTTPException(status_code=409, detail="Ya existe una cuenta registrada con ese correo.")

        cur.execute("SELECT id_rol FROM roles WHERE clave = %s", (rol_clave,))
        rol_row = cur.fetchone()
        if not rol_row:
            raise HTTPException(status_code=400, detail="Rol no configurado en la base de datos.")

        cur.execute(
            """
            INSERT INTO usuarios (id_rol, nombre, correo, password_hash, activo)
            VALUES (%s, %s, %s, %s, 1)
            """,
            (rol_row["id_rol"], datos.nombre.strip(), datos.correo.strip().lower(), hash_password(datos.password)),
        )
        id_usuario = cur.lastrowid
        conn.commit()
        cur.close()

        registrar_auditoria(
            accion="CREAR_USUARIO",
            recurso=f"usuario:{id_usuario}",
            id_usuario=actor["id_usuario"],
            detalle={"correo": datos.correo.strip().lower(), "rol": rol_clave},
        )
        return {"id_usuario": id_usuario, "mensaje": "Cliente/Usuario registrado correctamente."}
    finally:
        conn.close()


@router.patch("/admin/clientes/{id_usuario}/estado")
def cambiar_estado_cliente(id_usuario: int, datos: EstadoActivoUpdate, actor: dict = Depends(require_admin)):
    if id_usuario == actor["id_usuario"] and datos.activo == 0:
        raise HTTPException(status_code=400, detail="No puedes desactivar tu propia cuenta de administrador.")

    conn = _get_conn()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT id_usuario, correo FROM usuarios WHERE id_usuario = %s", (id_usuario,))
        u = cur.fetchone()
        if not u:
            raise HTTPException(status_code=404, detail="Usuario no encontrado.")

        cur.execute("UPDATE usuarios SET activo = %s WHERE id_usuario = %s", (datos.activo, id_usuario))
        if datos.activo == 0:
            cur.execute("UPDATE sesiones_usuario SET activa = 0 WHERE id_usuario = %s AND activa = 1", (id_usuario,))
        conn.commit()
        cur.close()

        registrar_auditoria(
            accion="CAMBIAR_ESTADO_USUARIO",
            recurso=f"usuario:{id_usuario}",
            id_usuario=actor["id_usuario"],
            detalle={"activo": datos.activo, "correo": u["correo"]},
        )
        return {"id_usuario": id_usuario, "activo": datos.activo, "mensaje": "Estado de usuario actualizado."}
    finally:
        conn.close()


@router.post("/admin/asignaciones", status_code=status.HTTP_201_CREATED)
def asignar_unidad_a_cliente(datos: AsignacionCreate, actor: dict = Depends(require_admin)):
    """Asigna o reasigna una unidad, revocando inmediatamente al titular anterior y conservando historial."""
    conn = _get_conn()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT id_vehiculo, codigo_serie, activo FROM vehiculos WHERE id_vehiculo = %s", (datos.id_vehiculo,))
        veh = cur.fetchone()
        if not veh:
            raise HTTPException(status_code=404, detail="Unidad física no encontrada.")
        if not veh["activo"]:
            raise HTTPException(status_code=400, detail="No se puede asignar una unidad inactiva.")

        cur.execute("SELECT id_usuario, nombre, activo FROM usuarios WHERE id_usuario = %s", (datos.id_usuario,))
        usr = cur.fetchone()
        if not usr or not usr["activo"]:
            raise HTTPException(status_code=404, detail="Cliente no encontrado o inactivo.")

        cur.execute("SELECT id_usuario FROM asignaciones_vehiculo WHERE id_vehiculo = %s AND activo = 1", (datos.id_vehiculo,))
        anterior = cur.fetchone()
        id_anterior = anterior["id_usuario"] if anterior else None

        # Revocar titular anterior y cualquier sesión de invitado en esta unidad
        cur.execute(
            "UPDATE asignaciones_vehiculo SET activo = 0, fecha_fin = UTC_TIMESTAMP() WHERE id_vehiculo = %s AND activo = 1",
            (datos.id_vehiculo,),
        )
        cur.execute("UPDATE sesiones_invitado SET activa = 0 WHERE id_vehiculo = %s AND activa = 1", (datos.id_vehiculo,))

        cur.execute(
            """
            INSERT INTO asignaciones_vehiculo (id_vehiculo, id_usuario, tipo_relacion, activo)
            VALUES (%s, %s, %s, 1)
            """,
            (datos.id_vehiculo, datos.id_usuario, datos.tipo_relacion.upper().strip()),
        )
        id_asignacion = cur.lastrowid

        cur.execute(
            "UPDATE vehiculos SET estado_operativo = 'VENDIDO', soporte_activo = 0, soporte_expira_en = NULL WHERE id_vehiculo = %s",
            (datos.id_vehiculo,),
        )
        conn.commit()
        cur.close()

        registrar_auditoria(
            accion="ASIGNAR_UNIDAD",
            recurso=f"vehiculo:{datos.id_vehiculo}",
            id_usuario=actor["id_usuario"],
            id_vehiculo=datos.id_vehiculo,
            detalle={
                "propietario_anterior": id_anterior,
                "nuevo_propietario": datos.id_usuario,
                "codigo_serie": veh["codigo_serie"],
            },
        )
        return {
            "id_asignacion": id_asignacion,
            "id_vehiculo": datos.id_vehiculo,
            "id_usuario": datos.id_usuario,
            "propietario_anterior_revocado": id_anterior,
            "mensaje": f"Unidad {veh['codigo_serie']} asignada a {usr['nombre']}.",
        }
    finally:
        conn.close()


@router.post("/admin/asignaciones/liberar/{id_vehiculo}")
def liberar_unidad(id_vehiculo: int, datos: LiberarUnidadRequest, actor: dict = Depends(require_admin)):
    nuevo_est = datos.nuevo_estado.upper().strip()
    if nuevo_est not in ("DISPONIBLE", "EXHIBICION"):
        raise HTTPException(status_code=400, detail="El estado al liberar debe ser DISPONIBLE o EXHIBICION.")

    conn = _get_conn()
    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT id_vehiculo, codigo_serie FROM vehiculos WHERE id_vehiculo = %s", (id_vehiculo,))
        veh = cur.fetchone()
        if not veh:
            raise HTTPException(status_code=404, detail="Unidad no encontrada.")

        cur.execute(
            "UPDATE asignaciones_vehiculo SET activo = 0, fecha_fin = UTC_TIMESTAMP() WHERE id_vehiculo = %s AND activo = 1",
            (id_vehiculo,),
        )
        cur.execute(
            "UPDATE vehiculos SET estado_operativo = %s, soporte_activo = 0, soporte_expira_en = NULL WHERE id_vehiculo = %s",
            (nuevo_est, id_vehiculo),
        )
        conn.commit()
        cur.close()

        registrar_auditoria(
            accion="LIBERAR_UNIDAD",
            recurso=f"vehiculo:{id_vehiculo}",
            id_usuario=actor["id_usuario"],
            id_vehiculo=id_vehiculo,
            detalle={"nuevo_estado": nuevo_est},
        )
        return {"id_vehiculo": id_vehiculo, "estado_operativo": nuevo_est, "mensaje": "Asignación revocada y unidad liberada."}
    finally:
        conn.close()


# ==========================
# AUDITORÍA (CON FILTROS)
# ==========================
@router.get("/admin/auditoria")
def consultar_auditoria(
    limit: int = Query(default=50, ge=1, le=200),
    fecha_inicio: Optional[str] = Query(default=None),
    fecha_fin: Optional[str] = Query(default=None),
    accion: Optional[str] = Query(default=None),
    actor: dict = Depends(require_admin),
):
    conn = _get_conn()
    try:
        cur = conn.cursor(dictionary=True)
        condiciones = []
        params = []

        if fecha_inicio:
            condiciones.append("a.fecha_evento >= %s")
            params.append(f"{fecha_inicio.strip()} 00:00:00")
        if fecha_fin:
            condiciones.append("a.fecha_evento <= %s")
            params.append(f"{fecha_fin.strip()} 23:59:59")
        if accion:
            condiciones.append("a.accion = %s")
            params.append(accion.strip())

        where_sql = f"WHERE {' AND '.join(condiciones)}" if condiciones else ""
        params.append(limit)

        cur.execute(
            f"""
            SELECT a.id_auditoria, a.fecha_evento, a.accion, a.recurso, a.resultado, a.origen,
                   a.detalle_json, a.id_vehiculo, v.codigo_serie, v.nombre AS vehiculo_nombre,
                   a.id_usuario, u.nombre AS actor_nombre, u.correo AS actor_correo,
                   a.id_sesion_invitado
            FROM auditoria_eventos a
            LEFT JOIN usuarios u ON u.id_usuario = a.id_usuario
            LEFT JOIN vehiculos v ON v.id_vehiculo = a.id_vehiculo
            {where_sql}
            ORDER BY a.id_auditoria DESC
            LIMIT %s
            """,
            tuple(params),
        )
        filas = cur.fetchall()
        cur.close()
        return jsonable_encoder(filas)
    finally:
        conn.close()


# ==========================
# MIS VEHÍCULOS (FILTRADO POR ROL, PROPIEDAD Y MODO SOPORTE)
# ==========================
@router.get("/mis-vehiculos")
def obtener_mis_vehiculos(actor: dict = Depends(get_current_actor)):
    conn = _get_conn()
    try:
        cur = conn.cursor(dictionary=True)
        # Limpiar soportes expirados automáticamente
        cur.execute(
            """
            UPDATE vehiculos
            SET soporte_activo = 0, soporte_expira_en = NULL
            WHERE soporte_activo = 1
              AND soporte_expira_en IS NOT NULL
              AND soporte_expira_en <= UTC_TIMESTAMP()
            """
        )
        conn.commit()

        rol = actor["rol"]

        if rol == "USUARIO":
            cur.execute(
                """
                SELECT v.id_vehiculo, v.codigo_serie, v.nombre, v.id_modelo,
                       m.codigo_modelo, m.nombre AS modelo_nombre, v.estado_operativo, v.microcontrolador,
                       v.soporte_activo, v.soporte_expira_en,
                       (v.soporte_activo = 1 AND (v.soporte_expira_en IS NULL OR v.soporte_expira_en > UTC_TIMESTAMP())) AS soporte_vigente
                FROM asignaciones_vehiculo a
                JOIN vehiculos v ON v.id_vehiculo = a.id_vehiculo
                LEFT JOIN modelos_comerciales m ON m.id_modelo = v.id_modelo
                WHERE a.id_usuario = %s AND a.activo = 1 AND v.activo = 1
                ORDER BY v.id_vehiculo ASC
                """,
                (actor["id_usuario"],),
            )
            unidades = cur.fetchall()
        elif rol == "INVITADO":
            cur.execute(
                """
                SELECT v.id_vehiculo, v.codigo_serie, v.nombre, v.id_modelo,
                       m.codigo_modelo, m.nombre AS modelo_nombre, v.estado_operativo, v.microcontrolador,
                       0 AS soporte_activo, NULL AS soporte_expira_en, 0 AS soporte_vigente
                FROM vehiculos v
                LEFT JOIN modelos_comerciales m ON m.id_modelo = v.id_modelo
                WHERE v.id_vehiculo = %s AND v.activo = 1
                """,
                (actor["id_vehiculo_reservado"],),
            )
            unidades = cur.fetchall()
        else:  # ADMIN: unidades sin propietario, propias o con soporte activo autorizado
            cur.execute(
                """
                SELECT v.id_vehiculo, v.codigo_serie, v.nombre, v.id_modelo,
                       m.codigo_modelo, m.nombre AS modelo_nombre, v.estado_operativo, v.microcontrolador,
                       v.soporte_activo, v.soporte_expira_en,
                       (v.soporte_activo = 1 AND (v.soporte_expira_en IS NULL OR v.soporte_expira_en > UTC_TIMESTAMP())) AS soporte_vigente,
                       a.id_usuario AS propietario_id,
                       u_prop.nombre AS propietario_nombre
                FROM vehiculos v
                LEFT JOIN modelos_comerciales m ON m.id_modelo = v.id_modelo
                LEFT JOIN asignaciones_vehiculo a ON a.id_vehiculo = v.id_vehiculo AND a.activo = 1
                LEFT JOIN usuarios u_prop ON u_prop.id_usuario = a.id_usuario
                WHERE v.activo = 1
                  AND (
                    a.id_usuario IS NULL
                    OR a.id_usuario = %s
                    OR (v.soporte_activo = 1 AND (v.soporte_expira_en IS NULL OR v.soporte_expira_en > UTC_TIMESTAMP()))
                  )
                ORDER BY soporte_vigente DESC, v.id_vehiculo ASC
                """,
                (actor["id_usuario"],),
            )
            unidades = cur.fetchall()

        for u in unidades:
            if u.get("soporte_expira_en") and isinstance(u["soporte_expira_en"], datetime):
                u["soporte_expira_en"] = u["soporte_expira_en"].replace(tzinfo=timezone.utc).isoformat()
            if rol == "INVITADO":
                u["comandos_permitidos"] = actor["comandos_permitidos"] or [1, 2, 3, 4, 5]
            else:
                cur.execute(
                    """
                    SELECT codigo_comando FROM modelo_capacidades_comando
                    WHERE id_modelo = %s AND habilitado = 1
                    ORDER BY codigo_comando ASC
                    """,
                    (u["id_modelo"] or 1,),
                )
                u["comandos_permitidos"] = [r["codigo_comando"] for r in cur.fetchall()]

        cur.close()
        return jsonable_encoder(unidades)
    finally:
        conn.close()


@router.post("/vehiculos/{id_vehiculo}/soporte")
async def configurar_soporte_vehiculo(
    id_vehiculo: int,
    datos: SolicitudSoporte,
    actor: dict = Depends(get_current_actor),
):
    """El usuario propietario activa/revoca acceso temporal de soporte para el Admin; el Admin puede finalizarlo."""
    rol = actor["rol"]
    if rol not in ("USUARIO", "ADMIN"):
        raise HTTPException(status_code=403, detail="Solo propietarios o administradores pueden gestionar el modo soporte.")

    conn = _get_conn()
    resultado = None
    notificar_revocacion = False

    try:
        cur = conn.cursor(dictionary=True)
        cur.execute("SELECT id_vehiculo, nombre, activo FROM vehiculos WHERE id_vehiculo = %s", (id_vehiculo,))
        veh = cur.fetchone()
        if not veh or not veh["activo"]:
            cur.close()
            raise HTTPException(status_code=404, detail="Vehículo no encontrado o inactivo.")

        if rol == "USUARIO":
            cur.execute(
                """
                SELECT id_asignacion FROM asignaciones_vehiculo
                WHERE id_vehiculo = %s AND id_usuario = %s AND activo = 1
                LIMIT 1
                """,
                (id_vehiculo, actor["id_usuario"]),
            )
            if not cur.fetchone():
                cur.close()
                raise HTTPException(status_code=403, detail="Solo puedes solicitar soporte sobre tus propios vehículos.")
        elif rol == "ADMIN" and datos.activar:
            cur.close()
            raise HTTPException(status_code=403, detail="Solo el propietario del vehículo puede autorizar el modo soporte.")

        if datos.activar:
            expira_utc = datetime.now(timezone.utc) + timedelta(minutes=datos.minutos)
            expira_str = expira_utc.strftime("%Y-%m-%d %H:%M:%S")
            cur.execute(
                "UPDATE vehiculos SET soporte_activo = 1, soporte_expira_en = %s WHERE id_vehiculo = %s",
                (expira_str, id_vehiculo),
            )
            conn.commit()
            cur.close()
            registrar_auditoria(
                accion="ACTIVAR_SOPORTE",
                recurso=f"vehiculo:{id_vehiculo}",
                id_usuario=actor["id_usuario"],
                id_vehiculo=id_vehiculo,
                detalle={"minutos": datos.minutos, "expira_en": expira_utc.isoformat()},
            )
            resultado = {
                "status": "ok",
                "soporte_activo": True,
                "soporte_expira_en": expira_utc.isoformat(),
                "mensaje": f"Modo soporte activado por {datos.minutos} min para {veh['nombre']}. El administrador ya puede asistirte.",
            }
        else:
            cur.execute(
                "UPDATE vehiculos SET soporte_activo = 0, soporte_expira_en = NULL WHERE id_vehiculo = %s",
                (id_vehiculo,),
            )
            conn.commit()
            cur.close()
            registrar_auditoria(
                accion="DESACTIVAR_SOPORTE",
                recurso=f"vehiculo:{id_vehiculo}",
                id_usuario=actor["id_usuario"],
                id_vehiculo=id_vehiculo,
                detalle={"cerrado_por_rol": rol},
            )
            notificar_revocacion = True
            resultado = {
                "status": "ok",
                "soporte_activo": False,
                "soporte_expira_en": None,
                "mensaje": f"Modo soporte finalizado para {veh['nombre']}. Acceso del administrador revocado.",
            }
    finally:
        conn.close()

    if notificar_revocacion:
        await manager.send_message(
            {
                "evento": "SOPORTE_REVOCADO",
                "id_vehiculo": id_vehiculo,
                "cerrado_por_rol": rol,
                "mensaje": resultado["mensaje"],
            },
            id_vehiculo,
        )

    return resultado