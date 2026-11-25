import os
import hashlib
import secrets
from datetime import datetime
from dotenv import load_dotenv
import mysql.connector

load_dotenv()

def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000).hex()
    return f"pbkdf2_sha256${salt}${dk}"

def add_col(cur, table: str, col: str, definition: str):
    cur.execute(f"SHOW COLUMNS FROM `{table}` LIKE %s", (col,))
    if not cur.fetchone():
        cur.execute(f"ALTER TABLE `{table}` ADD COLUMN {definition}")
        print(f"  [+] Columna agregada: {table}.{col}")

def contar_tablas_base(cur):
    tablas = ["vehiculos", "comandos", "estado_vehiculo", "historial_comandos", "demos", "demo_movimientos"]
    res = {}
    for t in tablas:
        cur.execute(f"SELECT COUNT(*) FROM `{t}`")
        res[t] = cur.fetchone()[0]
    return res

conn = mysql.connector.connect(
    host=os.getenv("DB_HOST"),
    port=int(os.getenv("DB_PORT", "3306")),
    user=os.getenv("DB_USER"),
    password=os.getenv("DB_PASSWORD"),
    database=os.getenv("DB_NAME", "vehiculo_iot"),
)
cur = conn.cursor()

print(f"=== INICIO MIGRACIÓN RDS ({os.getenv('DB_NAME')}) · {datetime.now().strftime('%Y-%m-%d %H:%M:%S')} ===")
antes = contar_tablas_base(cur)
print("Conteos ANTES:", antes)

# 1. Roles
cur.execute("""
CREATE TABLE IF NOT EXISTS roles (
  id_rol INT NOT NULL AUTO_INCREMENT,
  clave VARCHAR(40) NOT NULL,
  nombre VARCHAR(80) NOT NULL,
  activo TINYINT(1) NOT NULL DEFAULT 1,
  PRIMARY KEY (id_rol),
  UNIQUE KEY uq_roles_clave (clave)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
""")
cur.execute("""
INSERT IGNORE INTO roles (id_rol, clave, nombre, activo) VALUES
  (1, 'ADMIN', 'Administrador del sistema', 1),
  (2, 'USUARIO', 'Usuario / Comprador', 1),
  (3, 'INVITADO', 'Acceso temporal de invitado', 1)
""")
cur.execute("UPDATE roles SET clave = 'USUARIO', nombre = 'Usuario / Comprador' WHERE id_rol = 2")

# 2. Usuarios y Sesiones
cur.execute("""
CREATE TABLE IF NOT EXISTS usuarios (
  id_usuario INT NOT NULL AUTO_INCREMENT,
  id_rol INT NOT NULL,
  nombre VARCHAR(100) NOT NULL,
  correo VARCHAR(120) NOT NULL,
  password_hash VARCHAR(255) NOT NULL DEFAULT '',
  activo TINYINT(1) NOT NULL DEFAULT 1,
  fecha_creacion TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id_usuario),
  UNIQUE KEY uq_usuarios_correo (correo),
  KEY idx_usuarios_rol (id_rol),
  CONSTRAINT fk_usuarios_rol FOREIGN KEY (id_rol)
    REFERENCES roles (id_rol) ON DELETE RESTRICT ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
""")
add_col(cur, "usuarios", "password_hash", "password_hash VARCHAR(255) NOT NULL DEFAULT '' AFTER correo")

cur.execute("""
CREATE TABLE IF NOT EXISTS sesiones_usuario (
  id_sesion BIGINT NOT NULL AUTO_INCREMENT,
  id_usuario INT NOT NULL,
  token_hash VARCHAR(128) NOT NULL,
  expira_en DATETIME NOT NULL,
  activa TINYINT(1) NOT NULL DEFAULT 1,
  creado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id_sesion),
  UNIQUE KEY uq_sesiones_usuario_token (token_hash),
  KEY idx_sesiones_usuario_activo (id_usuario, activa),
  CONSTRAINT fk_sesiones_usuario FOREIGN KEY (id_usuario)
    REFERENCES usuarios (id_usuario) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
""")

# 3. Modelos comerciales y capacidades por modelo
cur.execute("""
CREATE TABLE IF NOT EXISTS modelos_comerciales (
  id_modelo INT NOT NULL AUTO_INCREMENT,
  codigo_modelo VARCHAR(40) NOT NULL,
  nombre VARCHAR(80) NOT NULL,
  descripcion VARCHAR(255) DEFAULT NULL,
  imagen_url VARCHAR(255) DEFAULT NULL,
  activo TINYINT(1) NOT NULL DEFAULT 1,
  PRIMARY KEY (id_modelo),
  UNIQUE KEY uq_modelos_codigo (codigo_modelo)
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
""")
add_col(cur, "modelos_comerciales", "imagen_url", "imagen_url VARCHAR(255) DEFAULT NULL")

cur.execute("""
INSERT IGNORE INTO modelos_comerciales (id_modelo, codigo_modelo, nombre, descripcion, activo) VALUES
  (1, 'EXC-RC-01', 'Excavadora IoT RC Modelo X', 'Unidad con tracción, brazo mecánico, diagonales y auxiliares', 1),
  (2, 'BAT-RC-01', 'Vehículo Batman IoT', 'Vehículo deportivo IoT con dirección, luces y sonido (sin brazo)', 1)
""")

cur.execute("""
CREATE TABLE IF NOT EXISTS modelo_capacidades_comando (
  id_capacidad INT NOT NULL AUTO_INCREMENT,
  id_modelo INT NOT NULL,
  codigo_comando INT NOT NULL,
  nombre_comando VARCHAR(60) NOT NULL,
  habilitado TINYINT(1) NOT NULL DEFAULT 1,
  PRIMARY KEY (id_capacidad),
  UNIQUE KEY uq_modelo_codigo_cmd (id_modelo, codigo_comando),
  CONSTRAINT fk_capacidad_modelo FOREIGN KEY (id_modelo)
    REFERENCES modelos_comerciales (id_modelo) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
""")
cur.execute("""
INSERT IGNORE INTO modelo_capacidades_comando (id_modelo, codigo_comando, nombre_comando, habilitado)
SELECT 1, codigo, nombre, activo FROM comandos WHERE id_vehiculo = 1
""")
for cod, nom in [(1,'AVANZAR'),(2,'RETROCEDER'),(3,'GIRAR_IZQUIERDA'),(4,'GIRAR_DERECHA'),(5,'PARAR'),(11,'SONIDO'),(14,'LUZ')]:
    cur.execute("""
    INSERT IGNORE INTO modelo_capacidades_comando (id_modelo, codigo_comando, nombre_comando, habilitado)
    VALUES (2, %s, %s, 1)
    """, (cod, nom))

# 4. Ampliación no destructiva de vehiculos y demos
cur.execute("SHOW COLUMNS FROM vehiculos LIKE 'id_modelo'")
if not cur.fetchone():
    cur.execute("""
        ALTER TABLE vehiculos
          ADD COLUMN id_modelo INT NULL DEFAULT 1 AFTER modelo,
          ADD KEY idx_vehiculos_modelo (id_modelo),
          ADD CONSTRAINT fk_vehiculos_modelo FOREIGN KEY (id_modelo)
            REFERENCES modelos_comerciales (id_modelo) ON DELETE SET NULL ON UPDATE CASCADE
    """)
    print("  [+] Columna y FK agregadas: vehiculos.id_modelo")

add_col(cur, "vehiculos", "estado_operativo", "estado_operativo VARCHAR(30) NOT NULL DEFAULT 'DISPONIBLE' AFTER activo")
add_col(cur, "vehiculos", "codigo_serie", "codigo_serie VARCHAR(50) DEFAULT NULL")

cur.execute("""
SELECT COUNT(*) FROM information_schema.STATISTICS
WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'vehiculos' AND INDEX_NAME = 'uq_vehiculos_codigo_serie'
""")
if cur.fetchone()[0] == 0:
    cur.execute("UPDATE vehiculos SET codigo_serie = CONCAT('UNIT-', LPAD(id_vehiculo, 3, '0')) WHERE codigo_serie IS NULL")
    cur.execute("ALTER TABLE vehiculos ADD UNIQUE KEY uq_vehiculos_codigo_serie (codigo_serie)")

add_col(cur, "demos", "tipo_demo", "tipo_demo VARCHAR(20) NOT NULL DEFAULT 'FABRICA'")
add_col(cur, "demos", "id_usuario_creador", "id_usuario_creador INT DEFAULT NULL")
add_col(cur, "demos", "id_modelo", "id_modelo INT DEFAULT 1")

# 5. Asignaciones, Sesiones de Invitado y Auditoría
cur.execute("""
CREATE TABLE IF NOT EXISTS asignaciones_vehiculo (
  id_asignacion INT NOT NULL AUTO_INCREMENT,
  id_vehiculo INT NOT NULL,
  id_usuario INT NOT NULL,
  tipo_relacion VARCHAR(30) NOT NULL DEFAULT 'PROPIETARIO',
  activo TINYINT(1) NOT NULL DEFAULT 1,
  fecha_inicio TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  fecha_fin TIMESTAMP NULL DEFAULT NULL,
  PRIMARY KEY (id_asignacion),
  KEY idx_asignacion_vehiculo_activo (id_vehiculo, activo),
  KEY idx_asignacion_usuario (id_usuario),
  CONSTRAINT fk_asignacion_vehiculo FOREIGN KEY (id_vehiculo)
    REFERENCES vehiculos (id_vehiculo) ON DELETE CASCADE ON UPDATE CASCADE,
  CONSTRAINT fk_asignacion_usuario FOREIGN KEY (id_usuario)
    REFERENCES usuarios (id_usuario) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
""")

cur.execute("""
CREATE TABLE IF NOT EXISTS sesiones_invitado (
  id_sesion_invitado BIGINT NOT NULL AUTO_INCREMENT,
  id_vehiculo INT NOT NULL,
  nombre_invitado VARCHAR(80) DEFAULT 'Invitado',
  token_hash VARCHAR(128) NOT NULL,
  comandos_permitidos VARCHAR(100) NOT NULL DEFAULT '1,2,3,4,5',
  expira_en DATETIME NOT NULL,
  activa TINYINT(1) NOT NULL DEFAULT 1,
  creado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id_sesion_invitado),
  UNIQUE KEY uq_sesion_invitado_token (token_hash),
  KEY idx_sesion_invitado_vehiculo (id_vehiculo, activa),
  CONSTRAINT fk_sesion_invitado_vehiculo FOREIGN KEY (id_vehiculo)
    REFERENCES vehiculos (id_vehiculo) ON DELETE CASCADE ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
""")

cur.execute("""
CREATE TABLE IF NOT EXISTS auditoria_eventos (
  id_auditoria BIGINT NOT NULL AUTO_INCREMENT,
  id_vehiculo INT DEFAULT NULL,
  id_usuario INT DEFAULT NULL,
  id_sesion_invitado BIGINT DEFAULT NULL,
  accion VARCHAR(80) NOT NULL,
  recurso VARCHAR(80) DEFAULT NULL,
  resultado VARCHAR(30) NOT NULL DEFAULT 'EXITO',
  detalle_json JSON DEFAULT NULL,
  origen VARCHAR(40) NOT NULL DEFAULT 'API',
  fecha_evento TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
  PRIMARY KEY (id_auditoria),
  KEY idx_auditoria_vehiculo_fecha (id_vehiculo, fecha_evento),
  CONSTRAINT fk_auditoria_vehiculo FOREIGN KEY (id_vehiculo)
    REFERENCES vehiculos (id_vehiculo) ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT fk_auditoria_usuario FOREIGN KEY (id_usuario)
    REFERENCES usuarios (id_usuario) ON DELETE SET NULL ON UPDATE CASCADE,
  CONSTRAINT fk_auditoria_sesion_invitado FOREIGN KEY (id_sesion_invitado)
    REFERENCES sesiones_invitado (id_sesion_invitado) ON DELETE SET NULL ON UPDATE CASCADE
) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_0900_ai_ci
""")

# 6. Sembrar cuentas de demostración (Admin, Comprador A, Comprador B)
cuentas = [
    (1, "Erick Admin", "admin@excavadora.iot", "Admin2026!"),
    (2, "Comprador A", "usuario1@excavadora.iot", "Usuario2026!"),
    (2, "Comprador B", "usuario2@excavadora.iot", "Usuario2026!"),
]
ids_usuarios = {}
for id_rol, nombre, correo, pwd in cuentas:
    cur.execute("SELECT id_usuario FROM usuarios WHERE correo = %s", (correo,))
    row = cur.fetchone()
    if not row:
        cur.execute(
            "INSERT INTO usuarios (id_rol, nombre, correo, password_hash, activo) VALUES (%s, %s, %s, %s, 1)",
            (id_rol, nombre, correo, hash_password(pwd)),
        )
        ids_usuarios[correo] = cur.lastrowid
    else:
        ids_usuarios[correo] = row[0]

# 7. Configurar estados comerciales y asignaciones iniciales de las 4 unidades
cur.execute("UPDATE vehiculos SET id_modelo = 1, estado_operativo = 'VENDIDO' WHERE id_vehiculo = 1")
cur.execute("UPDATE vehiculos SET id_modelo = 2, estado_operativo = 'EXHIBICION' WHERE id_vehiculo = 2")
cur.execute("UPDATE vehiculos SET id_modelo = 1, estado_operativo = 'VENDIDO' WHERE id_vehiculo = 3")
cur.execute("UPDATE vehiculos SET id_modelo = 2, estado_operativo = 'DISPONIBLE' WHERE id_vehiculo = 4")

# Asignar UNIT-001 a Comprador A y UNIT-003 a Comprador B si no tienen asignación activa
for v_id, correo in [(1, "usuario1@excavadora.iot"), (3, "usuario2@excavadora.iot")]:
    cur.execute("SELECT id_asignacion FROM asignaciones_vehiculo WHERE id_vehiculo = %s AND activo = 1", (v_id,))
    if not cur.fetchone():
        cur.execute(
            "INSERT INTO asignaciones_vehiculo (id_vehiculo, id_usuario, tipo_relacion, activo) VALUES (%s, %s, 'PROPIETARIO', 1)",
            (v_id, ids_usuarios[correo]),
        )

cur.execute(
    "INSERT INTO auditoria_eventos (id_usuario, accion, recurso, resultado, origen) VALUES (%s, 'MIGRACION_RDS_V002', 'vehiculo_iot', 'EXITO', 'SCRIPT_SQL')",
    (ids_usuarios["admin@excavadora.iot"],),
)

conn.commit()

despues = contar_tablas_base(cur)
print("Conteos DESPUES:", despues)
print("¿Integridad de tablas base intacta?:", antes == despues)

cur.execute("SELECT id_vehiculo, codigo_serie, nombre, id_modelo, estado_operativo FROM vehiculos ORDER BY id_vehiculo")
print("\nUnidades configuradas:")
for r in cur.fetchall():
    print(" ", r)

cur.close()
conn.close()
