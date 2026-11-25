import os
import hashlib
import secrets
import mysql.connector

def hash_password(password: str) -> str:
    salt = secrets.token_hex(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt.encode("utf-8"), 100000).hex()
    return f"pbkdf2_sha256${salt}${dk}"

def add_column_if_missing(cur, table: str, col: str, definition: str):
    cur.execute(f"SHOW COLUMNS FROM `{table}` LIKE %s", (col,))
    if not cur.fetchone():
        cur.execute(f"ALTER TABLE `{table}` ADD COLUMN {definition}")
        print(f"  [+] Columna agregada: {table}.{col}")

conn = mysql.connector.connect(
    host=os.getenv("DB_HOST", "instancia-rds-iot.ccehuwxeh6wl.us-east-1.rds.amazonaws.com"),
    port=int(os.getenv("DB_PORT", "3306")),
    user=os.getenv("DB_USER", "admin"),
    password=os.getenv("DB_PASSWORD", "Admin1234#"),
    database="vehiculo_iot_test",
)
cur = conn.cursor()

# 1. Estandarizar clave de rol 2 a USUARIO (ADMIN, USUARIO, INVITADO)
cur.execute("UPDATE roles SET clave = 'USUARIO', nombre = 'Usuario / Comprador' WHERE id_rol = 2")

# 2. Agregar password_hash a usuarios
add_column_if_missing(cur, "usuarios", "password_hash", "password_hash VARCHAR(255) NOT NULL DEFAULT '' AFTER correo")

# 3. Tabla de sesiones de usuario (para tokens revocables, logout y expiración)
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

# 4. Ampliación de modelos_comerciales, vehiculos, demos, sesiones_invitado y auditoria_eventos
add_column_if_missing(cur, "modelos_comerciales", "imagen_url", "imagen_url VARCHAR(255) DEFAULT NULL")
add_column_if_missing(cur, "vehiculos", "codigo_serie", "codigo_serie VARCHAR(50) DEFAULT NULL")

cur.execute("""
SELECT COUNT(*) FROM information_schema.STATISTICS
WHERE TABLE_SCHEMA = DATABASE() AND TABLE_NAME = 'vehiculos' AND INDEX_NAME = 'uq_vehiculos_codigo_serie'
""")
if cur.fetchone()[0] == 0:
    cur.execute("UPDATE vehiculos SET codigo_serie = CONCAT('UNIT-', LPAD(id_vehiculo, 3, '0')) WHERE codigo_serie IS NULL")
    cur.execute("ALTER TABLE vehiculos ADD UNIQUE KEY uq_vehiculos_codigo_serie (codigo_serie)")

add_column_if_missing(cur, "demos", "tipo_demo", "tipo_demo VARCHAR(20) NOT NULL DEFAULT 'FABRICA'")
add_column_if_missing(cur, "demos", "id_usuario_creador", "id_usuario_creador INT DEFAULT NULL")
add_column_if_missing(cur, "demos", "id_modelo", "id_modelo INT DEFAULT 1")

add_column_if_missing(cur, "sesiones_invitado", "nombre_invitado", "nombre_invitado VARCHAR(80) DEFAULT 'Invitado'")
add_column_if_missing(cur, "sesiones_invitado", "comandos_permitidos", "comandos_permitidos VARCHAR(100) NOT NULL DEFAULT '1,2,3,4,5'")

add_column_if_missing(cur, "auditoria_eventos", "recurso", "recurso VARCHAR(80) DEFAULT NULL")
add_column_if_missing(cur, "auditoria_eventos", "resultado", "resultado VARCHAR(30) NOT NULL DEFAULT 'EXITO'")

# 5. Sembrar capacidades del modelo 1 a partir de los comandos reales existentes del vehiculo 1
cur.execute("""
INSERT IGNORE INTO modelo_capacidades_comando (id_modelo, codigo_comando, nombre_comando, habilitado)
SELECT 1, codigo, nombre, activo FROM comandos WHERE id_vehiculo = 1
""")

# 6. Sembrar un segundo modelo comercial de ejemplo para pruebas de catálogo y capacidades
cur.execute("""
INSERT IGNORE INTO modelos_comerciales (id_modelo, codigo_modelo, nombre, descripcion, activo)
VALUES (2, 'BAT-RC-01', 'Vehículo Batman IoT', 'Vehículo deportivo IoT con dirección, luces y sonido (sin brazo)', 1)
""")
for cod, nom in [(1,'AVANZAR'),(2,'RETROCEDER'),(3,'GIRAR_IZQUIERDA'),(4,'GIRAR_DERECHA'),(5,'PARAR'),(11,'SONIDO'),(14,'LUZ')]:
    cur.execute("""
    INSERT IGNORE INTO modelo_capacidades_comando (id_modelo, codigo_comando, nombre_comando, habilitado)
    VALUES (2, %s, %s, 1)
    """, (cod, nom))

# 7. Crear 3 usuarios base de demostración (Admin, Usuario A y Usuario B)
usuarios_base = [
    (1, "Erick Admin", "admin@excavadora.iot", "Admin2026!"),
    (2, "Comprador A", "usuario1@excavadora.iot", "Usuario2026!"),
    (2, "Comprador B", "usuario2@excavadora.iot", "Usuario2026!"),
]
for id_rol, nombre, correo, pwd in usuarios_base:
    cur.execute("SELECT id_usuario FROM usuarios WHERE correo = %s", (correo,))
    if not cur.fetchone():
        cur.execute(
            "INSERT INTO usuarios (id_rol, nombre, correo, password_hash, activo) VALUES (%s, %s, %s, %s, 1)",
            (id_rol, nombre, correo, hash_password(pwd)),
        )

conn.commit()

print("\n=== VERIFICACIÓN EN vehiculo_iot_test ===")
for t in ["vehiculos", "comandos", "estado_vehiculo", "historial_comandos", "demos", "demo_movimientos", "usuarios", "modelo_capacidades_comando"]:
    cur.execute(f"SELECT COUNT(*) FROM `{t}`")
    print(f"  - {t}: {cur.fetchone()[0]}")

cur.execute("SELECT id_vehiculo, codigo_serie, nombre, activo, estado_operativo FROM vehiculos ORDER BY id_vehiculo")
print("\nVehículos actuales:")
for row in cur.fetchall():
    print(" ", row)

cur.close()
conn.close()
