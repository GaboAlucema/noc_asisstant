import os
import psycopg2
from psycopg2.extras import RealDictCursor
from config import DATABASE_URL


def get_conn():
    return psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)


# --- SUCURSALES ---
def upsert_sucursal(codigo, nombre, direccion=None, ip_enlace=None,
                    contacto_nombre=None, contacto_fono=None, notas_extra=None):
    """Inserta una sucursal o actualiza solo los campos nuevos si el código ya existe."""
    sql = """
        INSERT INTO sucursales (codigo, nombre, direccion, ip_enlace, contacto_nombre, contacto_fono, notas_extra)
        VALUES (%s, %s, %s, %s, %s, %s, %s)
        ON CONFLICT (codigo) DO UPDATE SET
            nombre = COALESCE(EXCLUDED.nombre, sucursales.nombre),
            direccion = COALESCE(EXCLUDED.direccion, sucursales.direccion),
            ip_enlace = COALESCE(EXCLUDED.ip_enlace, sucursales.ip_enlace),
            contacto_nombre = COALESCE(EXCLUDED.contacto_nombre, sucursales.contacto_nombre),
            contacto_fono = COALESCE(EXCLUDED.contacto_fono, sucursales.contacto_fono),
            notas_extra = COALESCE(EXCLUDED.notas_extra, sucursales.notas_extra),
            actualizado_en = CURRENT_TIMESTAMP
        RETURNING id;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (codigo.upper().strip(), nombre, direccion, ip_enlace,
                              contacto_nombre, contacto_fono, notas_extra))
            return cur.fetchone()["id"]


def buscar_sucursales(termino=""):
    with get_conn() as conn:
        with conn.cursor() as cur:
            if termino:
                like = f"%{termino}%"
                cur.execute("""
                    SELECT * FROM sucursales
                    WHERE nombre ILIKE %s OR codigo ILIKE %s OR contacto_nombre ILIKE %s
                    ORDER BY nombre;
                """, (like, like, like))
            else:
                cur.execute("SELECT * FROM sucursales ORDER BY nombre;")
            return cur.fetchall()

def agregar_nota_sucursal(codigo_sucursal: str, nueva_nota: str) -> bool:
    """Anexa un alias o nota técnica a una sucursal existente sin borrar las anteriores."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE sucursales
                SET notas_extra = CASE
                    WHEN notas_extra IS NULL OR notas_extra = '' THEN %s
                    ELSE notas_extra || E'\n' || %s
                END,
                actualizado_en = CURRENT_TIMESTAMP
                WHERE codigo = %s
                RETURNING id;
            """, (nueva_nota, nueva_nota, codigo_sucursal.upper().strip()))
            return cur.fetchone() is not None

STOPWORDS_NOC = {
    "que", "como", "cual", "cuales", "tenemos", "info", "informacion",
    "datos", "sobre", "para", "con", "los", "las", "del", "una", "por",
    "sucursal", "sucursales", "fonasa", "centro", "atencion", "favor", "ticket", "tickets"
}


def buscar_contexto_sucursales(consulta: str) -> list:
    """Devuelve sucursales con su migración unida en un solo registro, filtrando por relevancia."""
    sql_base = """
        SELECT s.codigo, s.nombre, s.direccion, s.ip_enlace,
               s.contacto_nombre, s.contacto_fono, s.notas_extra,
               m.fase_actual, m.fecha_visita, m.estado_visita, m.observaciones
        FROM sucursales s
        LEFT JOIN migracion_nacional m ON s.id = m.sucursal_id
    """
    palabras = [
        p.strip("¿?.,!()\"'-").lower()
        for p in consulta.split()
        if len(p.strip("¿?.,!()\"'-")) >= 3
        and p.strip("¿?.,!()\"'-").lower() not in STOPWORDS_NOC
    ]
    with get_conn() as conn:
        with conn.cursor() as cur:
            if palabras:
                condiciones, params = [], []
                for p in palabras[:6]:
                    like = f"%{p}%"
                    condiciones.append(
                        "(s.codigo ILIKE %s OR s.nombre ILIKE %s OR s.notas_extra ILIKE %s OR s.contacto_nombre ILIKE %s)"
                    )
                    params.extend([like, like, like, like])
                cur.execute(sql_base + " WHERE " + " OR ".join(condiciones) + " LIMIT 5;", params)
                filas = cur.fetchall()
                if filas:
                    return filas
            cur.execute(sql_base + " ORDER BY s.nombre LIMIT 12;")
            return cur.fetchall()

# --- TICKETS UNIFICADOS Y BITÁCORA ---
def inicializar_tablas_tickets():
    """Crea las tablas de tickets en caliente si aún no existen en el volumen actual."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                CREATE TABLE IF NOT EXISTS tickets (
                    id SERIAL PRIMARY KEY,
                    id_gestick VARCHAR(30),
                    id_econecta VARCHAR(30),
                    casos_relacionados VARCHAR(150),
                    categoria VARCHAR(50) DEFAULT 'Gestick',
                    titulo VARCHAR(200) NOT NULL,
                    descripcion TEXT,
                    usuario_afectado VARCHAR(150),
                    contacto_usuario VARCHAR(150),
                    ubicacion VARCHAR(150),
                    codigo_sucursal VARCHAR(50),
                    activos VARCHAR(150),
                    estado VARCHAR(40) DEFAULT 'En Gestión',
                    prioridad VARCHAR(20) DEFAULT 'Media',
                    solucion_final TEXT,
                    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
                    actualizado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                CREATE TABLE IF NOT EXISTS ticket_avances (
                    id SERIAL PRIMARY KEY,
                    ticket_id INTEGER REFERENCES tickets(id) ON DELETE CASCADE,
                    comentario TEXT NOT NULL,
                    creado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
            """)


def buscar_ticket_duplicado(id_gestick=None, id_econecta=None):
    """Verifica si un Gestick o Econecta ya está registrado."""
    if not id_gestick and not id_econecta:
        return None
    with get_conn() as conn:
        with conn.cursor() as cur:
            if id_gestick and id_econecta:
                cur.execute(
                    "SELECT * FROM tickets WHERE id_gestick = %s OR id_econecta = %s OR casos_relacionados ILIKE %s LIMIT 1;",
                    (id_gestick, id_econecta, f"%{id_gestick}%"),
                )
            elif id_gestick:
                cur.execute(
                    "SELECT * FROM tickets WHERE id_gestick = %s OR casos_relacionados ILIKE %s LIMIT 1;",
                    (id_gestick, f"%{id_gestick}%"),
                )
            else:
                cur.execute("SELECT * FROM tickets WHERE id_econecta = %s LIMIT 1;", (id_econecta,))
            return cur.fetchone()


def crear_ticket(datos: dict, avance_inicial: str = None) -> int:
    sql = """
        INSERT INTO tickets (
            id_gestick, id_econecta, casos_relacionados, categoria, titulo,
            descripcion, usuario_afectado, contacto_usuario, ubicacion,
            codigo_sucursal, activos, estado, prioridad
        ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, (
                datos.get("id_gestick"),
                datos.get("id_econecta"),
                datos.get("casos_relacionados"),
                datos.get("categoria") or "Gestick",
                datos.get("titulo") or "Sin título",
                datos.get("descripcion"),
                datos.get("usuario_afectado"),
                datos.get("contacto_usuario"),
                datos.get("ubicacion"),
                datos.get("codigo_sucursal"),
                datos.get("activos"),
                datos.get("estado") or "En Gestión",
                datos.get("prioridad") or "Media",
            ))
            ticket_id = cur.fetchone()["id"]
            if avance_inicial and avance_inicial.strip():
                cur.execute(
                    "INSERT INTO ticket_avances (ticket_id, comentario) VALUES (%s, %s);",
                    (ticket_id, avance_inicial.strip()),
                )
            return ticket_id


def actualizar_ticket(ticket_id: int, id_gestick=None, id_econecta=None, casos_relacionados=None,
                      estado=None, prioridad=None, ubicacion=None, activos=None, solucion_final=None):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                UPDATE tickets SET
                    id_gestick = %s,
                    id_econecta = %s,
                    casos_relacionados = %s,
                    estado = %s,
                    prioridad = %s,
                    ubicacion = %s,
                    activos = %s,
                    solucion_final = %s,
                    actualizado_en = CURRENT_TIMESTAMP
                WHERE id = %s;
            """, (id_gestick, id_econecta, casos_relacionados, estado, prioridad,
                  ubicacion, activos, solucion_final, ticket_id))


def agregar_avance_ticket(ticket_id: int, comentario: str):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO ticket_avances (ticket_id, comentario) VALUES (%s, %s);",
                (ticket_id, comentario.strip()),
            )
            cur.execute("UPDATE tickets SET actualizado_en = CURRENT_TIMESTAMP WHERE id = %s;", (ticket_id,))


def get_avances_ticket(ticket_id: int) -> list:
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM ticket_avances WHERE ticket_id = %s ORDER BY creado_en DESC;",
                (ticket_id,),
            )
            return cur.fetchall()


def listar_tickets(estados=None, categoria=None, busqueda="") -> list:
    condiciones, params = [], []
    if estados:
        condiciones.append("estado = ANY(%s)")
        params.append(estados)
    if categoria and categoria != "Todas":
        condiciones.append("categoria = %s")
        params.append(categoria)
    if busqueda and busqueda.strip():
        like = f"%{busqueda.strip()}%"
        condiciones.append("""(
            COALESCE(id_gestick,'') ILIKE %s OR COALESCE(id_econecta,'') ILIKE %s OR
            COALESCE(casos_relacionados,'') ILIKE %s OR titulo ILIKE %s OR
            COALESCE(usuario_afectado,'') ILIKE %s OR COALESCE(ubicacion,'') ILIKE %s OR
            COALESCE(activos,'') ILIKE %s
        )""")
        params.extend([like] * 7)

    where = ("WHERE " + " AND ".join(condiciones)) if condiciones else ""
    sql = f"SELECT * FROM tickets {where} ORDER BY actualizado_en DESC;"
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return cur.fetchall()

# --- MIGRACIÓN NACIONAL ---
def registrar_avance_migracion(codigo_sucursal, nombre_sucursal, fase_actual=None,
                               fecha_visita=None, estado_visita="Tentativa", observaciones=None,
                               direccion=None, contacto_nombre=None, contacto_fono=None,
                               notas_extra=None):
    """Asegura que la sucursal exista (actualizando contacto/dirección/técnicos) y registra su avance."""
    sucursal_id = upsert_sucursal(
        codigo=codigo_sucursal,
        nombre=nombre_sucursal,
        direccion=direccion,
        contacto_nombre=contacto_nombre,
        contacto_fono=contacto_fono,
        notas_extra=notas_extra
    )

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM migracion_nacional WHERE sucursal_id = %s;", (sucursal_id,))
            existente = cur.fetchone()

            if existente:
                cur.execute("""
                    UPDATE migracion_nacional SET
                        fase_actual = COALESCE(%s, fase_actual),
                        fecha_visita = COALESCE(%s, fecha_visita),
                        estado_visita = COALESCE(%s, estado_visita),
                        observaciones = COALESCE(%s, observaciones),
                        actualizado_en = CURRENT_TIMESTAMP
                    WHERE sucursal_id = %s;
                """, (fase_actual, fecha_visita, estado_visita, observaciones, sucursal_id))
            else:
                cur.execute("""
                    INSERT INTO migracion_nacional (sucursal_id, fase_actual, fecha_visita, estado_visita, observaciones)
                    VALUES (%s, %s, %s, %s, %s);
                """, (sucursal_id, fase_actual or "Factibilidad Técnica",
                      fecha_visita, estado_visita, observaciones))


def get_migracion():
    sql = """
        SELECT m.id, s.codigo, s.nombre AS sucursal, m.fase_actual,
               m.fecha_visita, m.estado_visita, m.observaciones,
               s.contacto_nombre, s.contacto_fono, m.actualizado_en
        FROM migracion_nacional m
        JOIN sucursales s ON m.sucursal_id = s.id
        ORDER BY m.fecha_visita ASC NULLS LAST, s.nombre ASC;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return cur.fetchall()


# --- TAREAS (NOC Y PERSONALES) ---
def agregar_tarea(titulo, categoria="NOC", descripcion="", fecha_limite=None):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("""
                INSERT INTO tareas (categoria, titulo, descripcion, fecha_limite)
                VALUES (%s, %s, %s, %s) RETURNING id;
            """, (categoria, titulo, descripcion, fecha_limite))
            return cur.fetchone()["id"]


def get_tareas(categoria=None):
    with get_conn() as conn:
        with conn.cursor() as cur:
            if categoria:
                cur.execute("SELECT * FROM tareas WHERE categoria = %s ORDER BY estado DESC, fecha_limite ASC NULLS LAST;", (categoria,))
            else:
                cur.execute("SELECT * FROM tareas ORDER BY estado DESC, fecha_limite ASC NULLS LAST;")
            return cur.fetchall()

def aplicar_avance_inteligente(ticket_id: int, cambios: dict, comentario_limpio: str) -> list:
    """Actualiza automáticamente los campos enriquecidos del ticket y registra el avance limpio."""
    campos_modificados = []
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM tickets WHERE id = %s;", (ticket_id,))
            actual = cur.fetchone()
            if not actual:
                return []

            # 1. Cruce seguro de IDs (si ya tenía uno distinto, lo mueve a relacionados sin perderlo)
            id_ges = actual["id_gestick"]
            id_eco = actual["id_econecta"]
            rel_lista = [r.strip() for r in (actual["casos_relacionados"] or "").split(",") if r.strip()]

            nuevo_eco = cambios.get("id_econecta")
            if nuevo_eco and nuevo_eco != id_eco:
                if not id_eco:
                    id_eco = nuevo_eco
                    campos_modificados.append(f"Econecta → {nuevo_eco}")
                elif nuevo_eco not in rel_lista:
                    rel_lista.append(nuevo_eco)
                    campos_modificados.append(f"Relacionado → {nuevo_eco}")

            nuevo_ges = cambios.get("id_gestick")
            if nuevo_ges and nuevo_ges != id_ges:
                if not id_ges:
                    id_ges = nuevo_ges
                    campos_modificados.append(f"Gestick → {nuevo_ges}")
                elif nuevo_ges not in rel_lista:
                    rel_lista.append(nuevo_ges)
                    campos_modificados.append(f"Relacionado → {nuevo_ges}")

            for extra in (cambios.get("casos_relacionados") or []):
                if extra not in (id_ges, id_eco) and extra not in rel_lista:
                    rel_lista.append(extra)

            rel_final = ", ".join(rel_lista) if rel_lista else None

            # 2. Enriquecimiento de ubicación, sucursal, activos, estado y solución
            cod_suc = cambios.get("codigo_sucursal") or actual["codigo_sucursal"]
            if cambios.get("codigo_sucursal") and cambios["codigo_sucursal"] != actual["codigo_sucursal"]:
                campos_modificados.append(f"MINSAL → {cod_suc}")

            ubicacion = cambios.get("ubicacion") or actual["ubicacion"]
            if cambios.get("ubicacion") and cambios["ubicacion"] != actual["ubicacion"]:
                campos_modificados.append("Ubicación")

            activos = cambios.get("activos") or actual["activos"]
            if cambios.get("activos") and cambios["activos"] != actual["activos"]:
                campos_modificados.append("Activos")

            estado = cambios.get("estado") or actual["estado"]
            # Si ya estaba Cerrado manualmente, no lo reabre por accidente
            if actual["estado"] == "Cerrado" and estado != "Cerrado":
                estado = "Cerrado"
            elif estado != actual["estado"]:
                campos_modificados.append(f"Estado → {estado}")

            solucion = cambios.get("solucion_final") or actual["solucion_final"]
            if cambios.get("solucion_final") and cambios["solucion_final"] != actual["solucion_final"]:
                campos_modificados.append("Solución resumida")

            cur.execute("""
                UPDATE tickets SET
                    id_gestick = %s,
                    id_econecta = %s,
                    casos_relacionados = %s,
                    codigo_sucursal = %s,
                    ubicacion = %s,
                    activos = %s,
                    estado = %s,
                    solucion_final = %s,
                    actualizado_en = CURRENT_TIMESTAMP
                WHERE id = %s;
            """, (id_ges, id_eco, rel_final, cod_suc, ubicacion, activos, estado, solucion, ticket_id))

            if comentario_limpio and comentario_limpio.strip():
                cur.execute(
                    "INSERT INTO ticket_avances (ticket_id, comentario) VALUES (%s, %s);",
                    (ticket_id, comentario_limpio.strip()),
                )

    return campos_modificados

def editar_avance_ticket(avance_id: int, nuevo_comentario: str) -> None:
    """Permite corregir el texto de un registro puntual en la bitácora."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "UPDATE ticket_avances SET comentario = %s WHERE id = %s;",
                (nuevo_comentario.strip(), avance_id),
            )


def eliminar_avance_ticket(avance_id: int) -> None:
    """Elimina un registro erróneo o basura de la bitácora."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM ticket_avances WHERE id = %s;", (avance_id,))


def vincular_caso_en_ticket_padre(
    ticket_padre_id: int,
    nuevo_gestick: str | None = None,
    nuevo_econecta: str | None = None,
    nota_adicional: str = "",
) -> None:
    """Agrupa un ticket repetido dentro de un ticket activo existente sin perder su ID."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM tickets WHERE id = %s;", (ticket_padre_id,))
            padre = cur.fetchone()
            if not padre:
                return

            id_ges = padre["id_gestick"]
            id_eco = padre["id_econecta"]
            rel_lista = [r.strip() for r in (padre["casos_relacionados"] or "").split(",") if r.strip()]

            if nuevo_gestick and nuevo_gestick != id_ges and nuevo_gestick not in rel_lista:
                if not id_ges:
                    id_ges = nuevo_gestick
                else:
                    rel_lista.append(nuevo_gestick)

            if nuevo_econecta and nuevo_econecta != id_eco and nuevo_econecta not in rel_lista:
                if not id_eco:
                    id_eco = nuevo_econecta
                else:
                    rel_lista.append(nuevo_econecta)

            rel_final = ", ".join(rel_lista) if rel_lista else None
            cur.execute(
                """
                UPDATE tickets
                SET id_gestick = %s,
                    id_econecta = %s,
                    casos_relacionados = %s,
                    actualizado_en = CURRENT_TIMESTAMP
                WHERE id = %s;
                """,
                (id_ges, id_eco, rel_final, ticket_padre_id),
            )
            if nota_adicional.strip():
                cur.execute(
                    "INSERT INTO ticket_avances (ticket_id, comentario) VALUES (%s, %s);",
                    (ticket_padre_id, nota_adicional.strip()),
                )


def buscar_tickets_similares(
    ubicacion: str | None = None,
    codigo_sucursal: str | None = None,
    activos: str | None = None,
    limite: int = 4,
) -> dict:
    """
    Busca tickets activos en la misma sucursal/activo (posibles repetidos de distinto usuario)
    y tickets cerrados con solución documentada para reutilizar el procedimiento.
    """
    condiciones, params = [], []

    if codigo_sucursal and codigo_sucursal.strip():
        condiciones.append("codigo_sucursal = %s")
        params.append(codigo_sucursal.strip())

    if ubicacion and len(ubicacion.strip()) >= 3:
        condiciones.append("COALESCE(ubicacion, '') ILIKE %s")
        params.append(f"%{ubicacion.strip()}%")

    if activos and len(activos.strip()) >= 4:
        # Toma el primer identificador útil (anexo, IP o MAC)
        token_activo = activos.strip().split("|")[0].replace("Anexo", "").strip()
        if len(token_activo) >= 4:
            condiciones.append("COALESCE(activos, '') ILIKE %s")
            params.append(f"%{token_activo}%")

    if not condiciones:
        return {"activos": [], "cerrados": []}

    filtro_sql = "(" + " OR ".join(condiciones) + ")"

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                f"""
                SELECT * FROM tickets
                WHERE {filtro_sql} AND estado <> 'Cerrado'
                ORDER BY actualizado_en DESC
                LIMIT %s;
                """,
                params + [limite],
            )
            activos_res = cur.fetchall()

            cur.execute(
                f"""
                SELECT * FROM tickets
                WHERE {filtro_sql} AND estado = 'Cerrado' AND COALESCE(solucion_final, '') <> ''
                ORDER BY actualizado_en DESC
                LIMIT %s;
                """,
                params + [limite],
            )
            cerrados_res = cur.fetchall()

    return {"activos": activos_res, "cerrados": cerrados_res}