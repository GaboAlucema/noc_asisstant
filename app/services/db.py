import os
import re
import unicodedata
import psycopg2
from psycopg2.extras import RealDictCursor
from config import DATABASE_URL


def get_conn():
    return psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)


# ==============================================================================
# HELPERS DE HIGIENE DE DATOS (ANTI-NAN / NORMALIZACIÓN)
# ==============================================================================

_VALORES_BASURA = {"nan", "none", "null", "n/a", "na", "<na>", "nat", "undefined", "-"}

STOPWORDS_NOC = {
    "que", "como", "cual", "cuales", "tenemos", "info", "informacion",
    "datos", "sobre", "para", "con", "los", "las", "del", "una", "por",
    "sucursal", "sucursales", "fonasa", "centro", "atencion", "favor", "ticket", "tickets",
}

_PREFIJOS_GENERICOS_SUC = (
    "SUCURSAL FONASA ",
    "FONASA CENTRO DE ATENCION ",
    "CENTRO DE ATENCION ",
    "CENTRO DE GESTION REGIONAL ",
    "DIRECCION ZONAL ",
    "PUNTO DE ATENCION ",
    "SUCURSAL ",
    "FONASA ",
    "CGR ",
)


def _limpiar_str(valor) -> str | None:
    """Convierte cualquier valor escalar/Pandas en string limpio o None real (0 'nan')."""
    if valor is None:
        return None
    if isinstance(valor, float) and valor != valor:
        return None
    texto = str(valor).strip()
    if not texto or texto.lower() in _VALORES_BASURA:
        return None
    return texto


def _normalizar_texto_noc(valor: str | None) -> str:
    """Remueve tildes, pasa a UPPERCASE y colapsa espacios múltiples."""
    limpio = _limpiar_str(valor)
    if not limpio:
        return ""
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFD", limpio)
        if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"\s+", " ", sin_tildes.upper()).strip()


def _clave_persona_noc(nombre: str | None) -> str:
    """Limpia RUTs, paréntesis o anexos pegados al nombre para deduplicar contactos."""
    base = _normalizar_texto_noc(nombre)
    if not base:
        return ""
    base = re.sub(r"\([^)]*\)", " ", base)
    base = re.sub(r"\b\d{1,2}\.?\d{3}\.?\d{3}-[\dkK]\b", " ", base)
    base = re.sub(r"[^A-Z\s]", " ", base)
    return re.sub(r"\s+", " ", base).strip()


def _preparar_catalogo_sucursales(cur) -> list[dict]:
    """Prepara en memoria las claves normalizadas de sucursales para cruce rápido con tickets."""
    cur.execute("SELECT to_regclass('public.sucursales') AS reg;")
    if not cur.fetchone()["reg"]:
        return []

    cur.execute(
        """
        SELECT
            codigo,
            nombre,
            COALESCE(comuna, '') AS comuna,
            COALESCE(direccion, '') AS direccion,
            COALESCE(direccion_nueva, '') AS direccion_nueva
        FROM sucursales;
        """
    )
    catalogo_prep = []
    for s in cur.fetchall():
        nom_norm = _normalizar_texto_noc(s.get("nombre"))
        nom_nucleo = nom_norm
        for pref in _PREFIJOS_GENERICOS_SUC:
            if nom_nucleo.startswith(pref):
                nom_nucleo = nom_nucleo[len(pref):].strip()
        catalogo_prep.append(
            {
                "codigo": s["codigo"].upper().strip(),
                "cod_norm": _normalizar_texto_noc(s.get("codigo")),
                "nom_norm": nom_norm,
                "nom_nucleo": nom_nucleo,
                "com_norm": _normalizar_texto_noc(s.get("comuna")),
                "dir_norm": _normalizar_texto_noc(s.get("direccion")),
                "dir_nva_norm": _normalizar_texto_noc(s.get("direccion_nueva")),
            }
        )
    return catalogo_prep


def _resolver_codigo_sucursal(ubicacion_raw: str | None, catalogo_prep: list[dict]) -> str | None:
    """Cruza texto libre de ubicación de un ticket contra el catálogo de sucursales sin falsos positivos."""
    ubi = _normalizar_texto_noc(ubicacion_raw)
    if len(ubi) < 4 or not catalogo_prep:
        return None

    mejores: list[tuple[int, str]] = []

    for s in catalogo_prep:
        cod = s["codigo"]
        cod_norm = s["cod_norm"]
        com_norm = s["com_norm"]
        nom_norm = s["nom_norm"]
        nom_nucleo = s["nom_nucleo"]
        dir_norm = s["dir_norm"]
        dir_nva_norm = s["dir_nva_norm"]

        score = 0
        if cod_norm and len(cod_norm) >= 4:
            if ubi == cod_norm:
                score = max(score, 100)
            elif re.search(rf"(?<![A-Z0-9]){re.escape(cod_norm)}(?![A-Z0-9])", ubi):
                score = max(score, 95)

        if nom_norm and len(nom_norm) >= 4 and ubi == nom_norm:
            score = max(score, 92)
        if nom_nucleo and len(nom_nucleo) >= 4 and ubi == nom_nucleo:
            score = max(score, 88)
        if com_norm and len(com_norm) >= 4 and ubi == com_norm:
            score = max(score, 85)

        if dir_norm and len(dir_norm) >= 6 and (dir_norm in ubi or (len(ubi) >= 8 and ubi in dir_norm)):
            score = max(score, 82)
        if dir_nva_norm and len(dir_nva_norm) >= 6 and (dir_nva_norm in ubi or (len(ubi) >= 8 and ubi in dir_nva_norm)):
            score = max(score, 82)

        if nom_nucleo and len(nom_nucleo) >= 4:
            if re.search(rf"\b{re.escape(nom_nucleo)}\b", ubi):
                score = max(score, 76 + min(len(nom_nucleo), 10))
            elif len(ubi) >= 5 and re.search(rf"\b{re.escape(ubi)}\b", nom_nucleo):
                score = max(score, 74)

        if com_norm and len(com_norm) >= 4:
            if re.search(rf"\b{re.escape(com_norm)}\b", ubi):
                score = max(score, 72 + min(len(com_norm), 10))

        if score > 0:
            mejores.append((score, cod))

    if not mejores:
        return None

    mejores.sort(key=lambda x: x[0], reverse=True)
    top_score, top_cod = mejores[0]
    empatados = [c for sc, c in mejores if sc == top_score]
    if len(empatados) > 1 and top_score < 88:
        return None
    return top_cod


# ==============================================================================
# SUCURSALES Y ESQUEMA DIRECTORIO 360°
# ==============================================================================

def inicializar_esquema_directorio() -> None:
    """Extiende tabla sucursales respetando su id SERIAL original y crea sucursal_contactos."""
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS sucursales (
                    id SERIAL PRIMARY KEY,
                    codigo VARCHAR(50) UNIQUE NOT NULL,
                    nombre VARCHAR(200) NOT NULL,
                    direccion VARCHAR(250),
                    ip_enlace VARCHAR(100),
                    contacto_nombre VARCHAR(150),
                    contacto_fono VARCHAR(100),
                    notas_extra TEXT,
                    actualizado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            cur.execute("ALTER TABLE sucursales ADD COLUMN IF NOT EXISTS direccion_nueva VARCHAR(250);")
            cur.execute("ALTER TABLE sucursales ADD COLUMN IF NOT EXISTS comuna VARCHAR(100);")
            cur.execute("ALTER TABLE sucursales ADD COLUMN IF NOT EXISTS provincia VARCHAR(100);")
            cur.execute("ALTER TABLE sucursales ADD COLUMN IF NOT EXISTS region VARCHAR(120);")
            cur.execute("ALTER TABLE sucursales ADD COLUMN IF NOT EXISTS actualizado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP;")

            cur.execute(
                """
                CREATE TABLE IF NOT EXISTS sucursal_contactos (
                    id SERIAL PRIMARY KEY,
                    codigo_sucursal VARCHAR(50) NOT NULL,
                    nombre VARCHAR(150) NOT NULL,
                    contacto VARCHAR(150),
                    activos VARCHAR(150),
                    fuente VARCHAR(40) DEFAULT 'Ticket',
                    ultimo_ticket_id INTEGER,
                    actualizado_en TIMESTAMP DEFAULT CURRENT_TIMESTAMP
                );
                """
            )
            cur.execute(
                """
                CREATE INDEX IF NOT EXISTS idx_sucursal_contactos_cod
                ON sucursal_contactos (codigo_sucursal);
                """
            )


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
            cur.execute(
                sql,
                (
                    codigo.upper().strip(),
                    _limpiar_str(nombre) or nombre,
                    _limpiar_str(direccion),
                    _limpiar_str(ip_enlace),
                    _limpiar_str(contacto_nombre),
                    _limpiar_str(contacto_fono),
                    _limpiar_str(notas_extra),
                ),
            )
            return cur.fetchone()["id"]


def _ejecutar_upsert_sucursal(cur, datos: dict) -> str | None:
    cod_raw = _limpiar_str(datos.get("codigo"))
    nombre = _limpiar_str(datos.get("nombre"))
    if not cod_raw or not nombre:
        return None

    codigo = cod_raw.upper()
    permitir_vaciar_opcionales = bool(datos.get("_edicion_manual", False))

    direccion = _limpiar_str(datos.get("direccion"))
    direccion_nueva = _limpiar_str(datos.get("direccion_nueva"))
    comuna = _limpiar_str(datos.get("comuna"))
    provincia = _limpiar_str(datos.get("provincia"))
    region = _limpiar_str(datos.get("region"))
    ip_enlace = _limpiar_str(datos.get("ip_enlace"))
    contacto_nombre = _limpiar_str(datos.get("contacto_nombre"))
    contacto_fono = _limpiar_str(datos.get("contacto_fono"))
    notas_extra = _limpiar_str(datos.get("notas_extra"))

    if permitir_vaciar_opcionales:
        cur.execute(
            """
            INSERT INTO sucursales (
                codigo, nombre, direccion, direccion_nueva, comuna, provincia, region,
                ip_enlace, contacto_nombre, contacto_fono, notas_extra, actualizado_en
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
            ON CONFLICT (codigo) DO UPDATE SET
                nombre = EXCLUDED.nombre,
                direccion = EXCLUDED.direccion,
                direccion_nueva = EXCLUDED.direccion_nueva,
                comuna = EXCLUDED.comuna,
                provincia = EXCLUDED.provincia,
                region = EXCLUDED.region,
                ip_enlace = EXCLUDED.ip_enlace,
                contacto_nombre = EXCLUDED.contacto_nombre,
                contacto_fono = EXCLUDED.contacto_fono,
                notas_extra = EXCLUDED.notas_extra,
                actualizado_en = CURRENT_TIMESTAMP;
            """,
            (
                codigo, nombre, direccion, direccion_nueva, comuna, provincia, region,
                ip_enlace, contacto_nombre, contacto_fono, notas_extra,
            ),
        )
    else:
        cur.execute(
            """
            INSERT INTO sucursales (
                codigo, nombre, direccion, direccion_nueva, comuna, provincia, region,
                ip_enlace, contacto_nombre, contacto_fono, notas_extra, actualizado_en
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP)
            ON CONFLICT (codigo) DO UPDATE SET
                nombre = COALESCE(NULLIF(EXCLUDED.nombre, ''), sucursales.nombre),
                direccion = COALESCE(NULLIF(EXCLUDED.direccion, ''), sucursales.direccion),
                direccion_nueva = COALESCE(NULLIF(EXCLUDED.direccion_nueva, ''), sucursales.direccion_nueva),
                comuna = COALESCE(NULLIF(EXCLUDED.comuna, ''), sucursales.comuna),
                provincia = COALESCE(NULLIF(EXCLUDED.provincia, ''), sucursales.provincia),
                region = COALESCE(NULLIF(EXCLUDED.region, ''), sucursales.region),
                ip_enlace = COALESCE(NULLIF(EXCLUDED.ip_enlace, ''), sucursales.ip_enlace),
                contacto_nombre = COALESCE(NULLIF(EXCLUDED.contacto_nombre, ''), sucursales.contacto_nombre),
                contacto_fono = COALESCE(NULLIF(EXCLUDED.contacto_fono, ''), sucursales.contacto_fono),
                notas_extra = COALESCE(NULLIF(EXCLUDED.notas_extra, ''), sucursales.notas_extra),
                actualizado_en = CURRENT_TIMESTAMP;
            """,
            (
                codigo, nombre, direccion, direccion_nueva, comuna, provincia, region,
                ip_enlace, contacto_nombre, contacto_fono, notas_extra,
            ),
        )
    return codigo


def upsert_sucursal_completa(datos: dict) -> int:
    """Inserta o actualiza una sucursal con todas las columnas 360°. Retorna 1 si procesó."""
    inicializar_esquema_directorio()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cod = _ejecutar_upsert_sucursal(cur, datos)
    return 1 if cod else 0


def importar_sucursales_lote(filas: list[dict]) -> dict:
    """Importa un lote de sucursales preservando metadatos técnicos previos."""
    inicializar_esquema_directorio()
    codigos_ok: list[str] = []
    with get_conn() as conn:
        with conn.cursor() as cur:
            for fila in filas:
                cod = _ejecutar_upsert_sucursal(cur, fila)
                if cod:
                    codigos_ok.append(cod)
    return {"procesadas": len(codigos_ok), "codigos": codigos_ok}


def buscar_sucursales(termino=""):
    with get_conn() as conn:
        with conn.cursor() as cur:
            if termino:
                like = f"%{termino}%"
                cur.execute(
                    """
                    SELECT * FROM sucursales
                    WHERE nombre ILIKE %s OR codigo ILIKE %s OR contacto_nombre ILIKE %s
                    ORDER BY nombre;
                    """,
                    (like, like, like),
                )
            else:
                cur.execute("SELECT * FROM sucursales ORDER BY nombre;")
            return cur.fetchall()


def agregar_nota_sucursal(codigo_sucursal: str, nueva_nota: str) -> bool:
    """Anexa un alias o nota técnica a una sucursal existente sin borrar las anteriores."""
    nota_limpia = _limpiar_str(nueva_nota)
    if not nota_limpia:
        return False
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE sucursales
                SET notas_extra = CASE
                    WHEN notas_extra IS NULL OR notas_extra = '' THEN %s
                    ELSE notas_extra || E'\n' || %s
                END,
                actualizado_en = CURRENT_TIMESTAMP
                WHERE codigo = %s
                RETURNING id;
                """,
                (nota_limpia, nota_limpia, codigo_sucursal.upper().strip()),
            )
            return cur.fetchone() is not None


def buscar_contexto_sucursales(consulta: str) -> list:
    """Devuelve sucursales enriquecidas (comuna, región, dir. nueva y migración vía sucursal_id)."""
    inicializar_esquema_directorio()
    sql_base = """
        SELECT
            s.codigo, s.nombre, s.direccion, s.direccion_nueva,
            s.comuna, s.provincia, s.region, s.ip_enlace,
            s.contacto_nombre, s.contacto_fono, s.notas_extra,
            m.fase_actual, m.fecha_visita, m.estado_visita, m.observaciones
        FROM sucursales s
        LEFT JOIN migracion_nacional m ON s.id = m.sucursal_id
    """
    palabras = [
        p.strip("¿?.,!()\"'-").lower()
        for p in (consulta or "").split()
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
                        """(
                            s.codigo ILIKE %s OR s.nombre ILIKE %s OR
                            COALESCE(s.comuna, '') ILIKE %s OR COALESCE(s.region, '') ILIKE %s OR
                            COALESCE(s.direccion, '') ILIKE %s OR COALESCE(s.direccion_nueva, '') ILIKE %s OR
                            COALESCE(s.notas_extra, '') ILIKE %s OR COALESCE(s.contacto_nombre, '') ILIKE %s
                        )"""
                    )
                    params.extend([like] * 8)
                cur.execute(sql_base + " WHERE " + " OR ".join(condiciones) + " LIMIT 8;", params)
                filas = cur.fetchall()
                if filas:
                    return [dict(r) for r in filas]
            cur.execute(sql_base + " ORDER BY s.nombre LIMIT 12;")
            return [dict(r) for r in cur.fetchall()]


# ==============================================================================
# CONTACTOS EN SITIO Y SINCRONIZACIÓN RELACIONAL NOC
# ==============================================================================

def _upsert_contacto_cursor(
    cur,
    codigo_sucursal: str,
    nombre: str,
    contacto: str | None = None,
    activos: str | None = None,
    fuente: str = "Manual",
    ultimo_ticket_id: int | None = None,
) -> bool:
    cod_clean = (_limpiar_str(codigo_sucursal) or "").upper()
    nom_clean = _limpiar_str(nombre)
    if not cod_clean or not nom_clean or len(nom_clean) < 3:
        return False

    clave_nueva = _clave_persona_noc(nom_clean)
    if not clave_nueva or len(clave_nueva) < 3:
        return False

    con_clean = _limpiar_str(contacto)
    act_clean = _limpiar_str(activos)
    fue_clean = _limpiar_str(fuente) or "Manual"

    cur.execute(
        """
        SELECT id, nombre, contacto, activos, ultimo_ticket_id
        FROM sucursal_contactos
        WHERE codigo_sucursal = %s;
        """,
        (cod_clean,),
    )
    existentes = cur.fetchall()

    match_row = None
    for row in existentes:
        if _clave_persona_noc(row["nombre"]) == clave_nueva:
            match_row = row
            break

    if match_row:
        cur.execute(
            """
            UPDATE sucursal_contactos
            SET
                contacto = COALESCE(%s, contacto),
                activos = COALESCE(%s, activos),
                fuente = COALESCE(%s, fuente),
                ultimo_ticket_id = CASE
                    WHEN %s IS NOT NULL THEN GREATEST(COALESCE(ultimo_ticket_id, 0), %s)
                    ELSE ultimo_ticket_id
                END,
                actualizado_en = CURRENT_TIMESTAMP
            WHERE id = %s;
            """,
            (con_clean, act_clean, fue_clean, ultimo_ticket_id, ultimo_ticket_id, match_row["id"]),
        )
    else:
        cur.execute(
            """
            INSERT INTO sucursal_contactos (
                codigo_sucursal, nombre, contacto, activos, fuente, ultimo_ticket_id, actualizado_en
            )
            VALUES (%s, %s, %s, %s, %s, %s, CURRENT_TIMESTAMP);
            """,
            (cod_clean, nom_clean[:150], con_clean, act_clean, fue_clean[:40], ultimo_ticket_id),
        )
    return True


def registrar_contacto_sucursal(
    codigo_sucursal: str,
    nombre: str,
    contacto: str | None = None,
    activos: str | None = None,
    fuente: str = "Manual",
    ultimo_ticket_id: int | None = None,
) -> None:
    """Registra o enriquece una persona activa en una sucursal sin generar duplicados."""
    inicializar_esquema_directorio()
    with get_conn() as conn:
        with conn.cursor() as cur:
            _upsert_contacto_cursor(
                cur,
                codigo_sucursal=codigo_sucursal,
                nombre=nombre,
                contacto=contacto,
                activos=activos,
                fuente=fuente,
                ultimo_ticket_id=ultimo_ticket_id,
            )


def sincronizar_relaciones_noc() -> dict:
    """Vincula tickets huérfanos con sucursales y extrae usuarios reportantes a sucursal_contactos."""
    inicializar_esquema_directorio()
    tickets_vinculados = 0
    contactos_sincronizados = 0

    with get_conn() as conn:
        with conn.cursor() as cur:
            catalogo_prep = _preparar_catalogo_sucursales(cur)
            if not catalogo_prep:
                return {"tickets_vinculados": 0, "contactos_sincronizados": 0}

            codigos_validos = {s["codigo"] for s in catalogo_prep}

            cur.execute("SELECT to_regclass('public.tickets') AS reg;")
            if not cur.fetchone()["reg"]:
                return {"tickets_vinculados": 0, "contactos_sincronizados": 0}

            cur.execute(
                """
                SELECT id, ubicacion, titulo
                FROM tickets
                WHERE codigo_sucursal IS NULL OR TRIM(codigo_sucursal) = '';
                """
            )
            for tk in cur.fetchall():
                cod_match = _resolver_codigo_sucursal(tk.get("ubicacion") or "", catalogo_prep)
                if not cod_match and tk.get("titulo"):
                    cod_match = _resolver_codigo_sucursal(tk.get("titulo"), catalogo_prep)

                if cod_match:
                    cur.execute(
                        "UPDATE tickets SET codigo_sucursal = %s WHERE id = %s;",
                        (cod_match, tk["id"]),
                    )
                    tickets_vinculados += 1

            cur.execute(
                """
                SELECT id, codigo_sucursal, usuario_afectado, contacto_usuario, activos
                FROM tickets
                WHERE codigo_sucursal IS NOT NULL
                  AND TRIM(codigo_sucursal) <> ''
                  AND usuario_afectado IS NOT NULL
                  AND TRIM(usuario_afectado) <> ''
                ORDER BY id ASC;
                """
            )
            for tk in cur.fetchall():
                cod_s = (_limpiar_str(tk.get("codigo_sucursal")) or "").upper()
                if cod_s and cod_s in codigos_validos:
                    if _upsert_contacto_cursor(
                        cur,
                        codigo_sucursal=cod_s,
                        nombre=tk["usuario_afectado"],
                        contacto=tk.get("contacto_usuario"),
                        activos=tk.get("activos"),
                        fuente="Ticket",
                        ultimo_ticket_id=tk["id"],
                    ):
                        contactos_sincronizados += 1

    return {
        "tickets_vinculados": tickets_vinculados,
        "contactos_sincronizados": contactos_sincronizados,
    }


# ==============================================================================
# CONSULTAS DIRECTORIO 360° Y AUDITORÍA SQL
# ==============================================================================

def _tablas_opcionales_existen(cur) -> dict[str, bool]:
    cur.execute(
        """
        SELECT
            to_regclass('public.migracion_nacional') IS NOT NULL AS tiene_mig,
            to_regclass('public.tickets') IS NOT NULL AS tiene_tks,
            to_regclass('public.ticket_avances') IS NOT NULL AS tiene_ava,
            to_regclass('public.tareas') IS NOT NULL AS tiene_tar;
        """
    )
    row = cur.fetchone()
    return dict(row) if row else {"tiene_mig": False, "tiene_tks": False, "tiene_ava": False, "tiene_tar": False}


def listar_directorio_360(
    busqueda: str = "",
    region: str = "Todas",
    filtro_operativo: str = "Todas",
) -> list[dict]:
    """Devuelve todas las sucursales enriquecidas con migración (vía sucursal_id), tickets y contactos."""
    inicializar_esquema_directorio()
    with get_conn() as conn:
        with conn.cursor() as cur:
            flags = _tablas_opcionales_existen(cur)

            cte_mig = (
                """
                mig AS (
                    SELECT DISTINCT ON (sucursal_id)
                        sucursal_id,
                        fase_actual,
                        fecha_visita,
                        estado_visita,
                        observaciones
                    FROM migracion_nacional
                    ORDER BY sucursal_id, id DESC
                )
                """
                if flags["tiene_mig"]
                else """
                mig AS (
                    SELECT
                        NULL::int AS sucursal_id,
                        NULL::varchar AS fase_actual,
                        NULL::date AS fecha_visita,
                        NULL::varchar AS estado_visita,
                        NULL::text AS observaciones
                    WHERE FALSE
                )
                """
            )

            cte_tks = (
                """
                tks AS (
                    SELECT
                        UPPER(TRIM(codigo_sucursal)) AS codigo_sucursal,
                        COUNT(*) FILTER (WHERE estado <> 'Cerrado') AS tickets_activos,
                        COUNT(*) AS tickets_totales,
                        MAX(actualizado_en) AS ultima_incidencia_fecha,
                        (ARRAY_AGG(titulo ORDER BY actualizado_en DESC))[1] AS ultimo_ticket_titulo
                    FROM tickets
                    WHERE codigo_sucursal IS NOT NULL AND TRIM(codigo_sucursal) <> ''
                    GROUP BY UPPER(TRIM(codigo_sucursal))
                )
                """
                if flags["tiene_tks"]
                else """
                tks AS (
                    SELECT
                        NULL::varchar AS codigo_sucursal,
                        0::bigint AS tickets_activos,
                        0::bigint AS tickets_totales,
                        NULL::timestamp AS ultima_incidencia_fecha,
                        NULL::text AS ultimo_ticket_titulo
                    WHERE FALSE
                )
                """
            )

            condiciones = ["1=1"]
            params: list = []

            busq_clean = _limpiar_str(busqueda)
            if busq_clean:
                like = f"%{busq_clean}%"
                condiciones.append(
                    """(
                        s.codigo ILIKE %s OR
                        s.nombre ILIKE %s OR
                        COALESCE(s.comuna, '') ILIKE %s OR
                        COALESCE(s.provincia, '') ILIKE %s OR
                        COALESCE(s.region, '') ILIKE %s OR
                        COALESCE(s.direccion, '') ILIKE %s OR
                        COALESCE(s.direccion_nueva, '') ILIKE %s OR
                        COALESCE(s.ip_enlace, '') ILIKE %s OR
                        COALESCE(s.notas_extra, '') ILIKE %s OR
                        COALESCE(s.contacto_nombre, '') ILIKE %s
                    )"""
                )
                params.extend([like] * 10)

            if region and region != "Todas":
                condiciones.append("COALESCE(s.region, 'Sin región') = %s")
                params.append(region)

            if filtro_operativo == "Con Tickets Activos":
                condiciones.append("COALESCE(tks.tickets_activos, 0) > 0")
            elif filtro_operativo == "En Migración":
                condiciones.append(
                    "mig.sucursal_id IS NOT NULL AND COALESCE(LOWER(mig.fase_actual), '') NOT IN ('', 'produccion', 'producción', 'completada', 'finalizada')"
                )
            elif filtro_operativo in ("Con Traslado / Dir. Nueva", "Con Dir. Nueva"):
                condiciones.append("s.direccion_nueva IS NOT NULL AND TRIM(s.direccion_nueva) <> ''")

            where_sql = " AND ".join(condiciones)

            query = f"""
                WITH
                {cte_mig},
                {cte_tks},
                cnt AS (
                    SELECT UPPER(TRIM(codigo_sucursal)) AS codigo_sucursal, COUNT(*) AS contactos_sitio
                    FROM sucursal_contactos
                    GROUP BY UPPER(TRIM(codigo_sucursal))
                )
                SELECT
                    s.id,
                    s.codigo,
                    s.nombre,
                    s.direccion,
                    s.direccion_nueva,
                    s.comuna,
                    s.provincia,
                    s.region,
                    s.ip_enlace,
                    s.contacto_nombre,
                    s.contacto_fono,
                    s.notas_extra,
                    s.actualizado_en,
                    mig.fase_actual,
                    mig.fecha_visita,
                    mig.estado_visita,
                    mig.observaciones AS migracion_observaciones,
                    COALESCE(tks.tickets_activos, 0)::int AS tickets_activos,
                    COALESCE(tks.tickets_totales, 0)::int AS tickets_totales,
                    tks.ultima_incidencia_fecha,
                    tks.ultimo_ticket_titulo,
                    COALESCE(cnt.contactos_sitio, 0)::int AS contactos_sitio
                FROM sucursales s
                LEFT JOIN mig ON mig.sucursal_id = s.id
                LEFT JOIN tks ON tks.codigo_sucursal = UPPER(TRIM(s.codigo))
                LEFT JOIN cnt ON cnt.codigo_sucursal = UPPER(TRIM(s.codigo))
                WHERE {where_sql}
                ORDER BY COALESCE(tks.tickets_activos, 0) DESC, s.nombre ASC;
            """
            cur.execute(query, tuple(params))
            return [dict(r) for r in cur.fetchall()]


def obtener_detalle_360_sucursal(codigo_sucursal: str) -> dict:
    """Obtiene ficha completa, estado de migración (por sucursal_id), últimos 15 tickets y contactos."""
    inicializar_esquema_directorio()
    cod = (_limpiar_str(codigo_sucursal) or "").upper()
    if not cod:
        return {"sucursal": {}, "migracion": None, "tickets": [], "contactos": []}

    with get_conn() as conn:
        with conn.cursor() as cur:
            flags = _tablas_opcionales_existen(cur)

            cur.execute("SELECT * FROM sucursales WHERE UPPER(TRIM(codigo)) = %s;", (cod,))
            suc_row = cur.fetchone()
            sucursal = dict(suc_row) if suc_row else {}

            migracion = None
            if flags["tiene_mig"] and sucursal.get("id"):
                cur.execute(
                    """
                    SELECT *
                    FROM migracion_nacional
                    WHERE sucursal_id = %s
                    ORDER BY id DESC
                    LIMIT 1;
                    """,
                    (sucursal["id"],),
                )
                m_row = cur.fetchone()
                if m_row:
                    migracion = dict(m_row)

            tickets = []
            if flags["tiene_tks"]:
                cur.execute(
                    """
                    SELECT
                        id, id_gestick, id_econecta, categoria, titulo, descripcion,
                        usuario_afectado, contacto_usuario, activos, estado, prioridad,
                        solucion_final, creado_en, actualizado_en
                    FROM tickets
                    WHERE UPPER(TRIM(codigo_sucursal)) = %s
                    ORDER BY actualizado_en DESC NULLS LAST, id DESC
                    LIMIT 15;
                    """,
                    (cod,),
                )
                tickets = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT id, codigo_sucursal, nombre, contacto, activos, fuente, ultimo_ticket_id, actualizado_en
                FROM sucursal_contactos
                WHERE UPPER(TRIM(codigo_sucursal)) = %s
                ORDER BY actualizado_en DESC NULLS LAST, id DESC;
                """,
                (cod,),
            )
            contactos = [dict(r) for r in cur.fetchall()]

    return {
        "sucursal": sucursal,
        "migracion": migracion,
        "tickets": tickets,
        "contactos": contactos,
    }


def obtener_auditoria_sql() -> dict:
    """Audita el volumen, vinculación relacional y brechas de datos en PostgreSQL."""
    inicializar_esquema_directorio()
    conteos = {
        "sucursales": 0,
        "sucursal_contactos": 0,
        "migracion_nacional": 0,
        "tickets": 0,
        "ticket_avances": 0,
        "tareas": 0,
    }
    tickets_vinculados = 0
    tickets_huerfanos = 0
    ubicaciones_huerfanas: list[dict] = []
    brechas_sucursales: list[dict] = []

    with get_conn() as conn:
        with conn.cursor() as cur:
            flags = _tablas_opcionales_existen(cur)

            cur.execute("SELECT COUNT(*) AS c FROM sucursales;")
            conteos["sucursales"] = int(cur.fetchone()["c"])

            cur.execute("SELECT COUNT(*) AS c FROM sucursal_contactos;")
            conteos["sucursal_contactos"] = int(cur.fetchone()["c"])

            if flags["tiene_mig"]:
                cur.execute("SELECT COUNT(*) AS c FROM migracion_nacional;")
                conteos["migracion_nacional"] = int(cur.fetchone()["c"])

            if flags["tiene_ava"]:
                cur.execute("SELECT COUNT(*) AS c FROM ticket_avances;")
                conteos["ticket_avances"] = int(cur.fetchone()["c"])

            if flags["tiene_tar"]:
                cur.execute("SELECT COUNT(*) AS c FROM tareas;")
                conteos["tareas"] = int(cur.fetchone()["c"])

            if flags["tiene_tks"]:
                cur.execute(
                    """
                    SELECT
                        COUNT(*) AS total,
                        COUNT(*) FILTER (WHERE codigo_sucursal IS NOT NULL AND TRIM(codigo_sucursal) <> '') AS vinculados,
                        COUNT(*) FILTER (WHERE codigo_sucursal IS NULL OR TRIM(codigo_sucursal) = '') AS huerfanos
                    FROM tickets;
                    """
                )
                tk_stats = cur.fetchone()
                conteos["tickets"] = int(tk_stats["total"])
                tickets_vinculados = int(tk_stats["vinculados"])
                tickets_huerfanos = int(tk_stats["huerfanos"])

                cur.execute(
                    """
                    SELECT
                        COALESCE(NULLIF(TRIM(ubicacion), ''), '(Sin ubicación especificada)') AS ubicacion_reportada,
                        COUNT(*)::int AS cantidad_tickets,
                        MAX(id)::int AS ejemplo_ticket_id,
                        (ARRAY_AGG(titulo ORDER BY id DESC))[1] AS ultimo_titulo
                    FROM tickets
                    WHERE codigo_sucursal IS NULL OR TRIM(codigo_sucursal) = ''
                    GROUP BY 1
                    ORDER BY cantidad_tickets DESC, ejemplo_ticket_id DESC
                    LIMIT 25;
                    """
                )
                ubicaciones_huerfanas = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT
                    codigo,
                    nombre,
                    comuna,
                    region,
                    (direccion IS NULL OR TRIM(direccion) = '') AS sin_direccion,
                    (ip_enlace IS NULL OR TRIM(ip_enlace) = '') AS sin_ip
                FROM sucursales
                WHERE (direccion IS NULL OR TRIM(direccion) = '')
                   OR (ip_enlace IS NULL OR TRIM(ip_enlace) = '')
                ORDER BY sin_direccion DESC, nombre ASC
                LIMIT 50;
                """
            )
            brechas_sucursales = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE direccion IS NULL OR TRIM(direccion) = '')::int AS total_sin_direccion,
                    COUNT(*) FILTER (WHERE ip_enlace IS NULL OR TRIM(ip_enlace) = '')::int AS total_sin_ip
                FROM sucursales;
                """
            )
            resumen_brechas = cur.fetchone()

    return {
        "conteos": conteos,
        "tickets_vinculados": tickets_vinculados,
        "tickets_huerfanos": tickets_huerfanos,
        "ubicaciones_huerfanas": ubicaciones_huerfanas,
        "brechas_sucursales": brechas_sucursales,
        "total_sin_direccion": int(resumen_brechas["total_sin_direccion"]) if resumen_brechas else 0,
        "total_sin_ip": int(resumen_brechas["total_sin_ip"]) if resumen_brechas else 0,
    }


# ==============================================================================
# TICKETS UNIFICADOS Y BITÁCORA
# ==============================================================================

def inicializar_tablas_tickets():
    """Crea las tablas de tickets en caliente si aún no existen en el volumen actual."""
    inicializar_esquema_directorio()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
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
                """
            )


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
    inicializar_esquema_directorio()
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
            cod_suc = _limpiar_str(datos.get("codigo_sucursal"))
            if not cod_suc:
                catalogo_prep = _preparar_catalogo_sucursales(cur)
                cod_suc = _resolver_codigo_sucursal(datos.get("ubicacion"), catalogo_prep)
                if not cod_suc and datos.get("titulo"):
                    cod_suc = _resolver_codigo_sucursal(datos.get("titulo"), catalogo_prep)
            if cod_suc:
                cod_suc = cod_suc.upper()

            cur.execute(
                sql,
                (
                    _limpiar_str(datos.get("id_gestick")),
                    _limpiar_str(datos.get("id_econecta")),
                    _limpiar_str(datos.get("casos_relacionados")),
                    datos.get("categoria") or "Gestick",
                    datos.get("titulo") or "Sin título",
                    _limpiar_str(datos.get("descripcion")),
                    _limpiar_str(datos.get("usuario_afectado")),
                    _limpiar_str(datos.get("contacto_usuario")),
                    _limpiar_str(datos.get("ubicacion")),
                    cod_suc,
                    _limpiar_str(datos.get("activos")),
                    datos.get("estado") or "En Gestión",
                    datos.get("prioridad") or "Media",
                ),
            )
            ticket_id = cur.fetchone()["id"]

            if avance_inicial and avance_inicial.strip():
                cur.execute(
                    "INSERT INTO ticket_avances (ticket_id, comentario) VALUES (%s, %s);",
                    (ticket_id, avance_inicial.strip()),
                )

            if cod_suc and _limpiar_str(datos.get("usuario_afectado")):
                _upsert_contacto_cursor(
                    cur,
                    codigo_sucursal=cod_suc,
                    nombre=datos["usuario_afectado"],
                    contacto=datos.get("contacto_usuario"),
                    activos=datos.get("activos"),
                    fuente="Ticket",
                    ultimo_ticket_id=ticket_id,
                )

            return ticket_id


def actualizar_ticket(ticket_id: int, id_gestick=None, id_econecta=None, casos_relacionados=None,
                      estado=None, prioridad=None, ubicacion=None, activos=None, solucion_final=None):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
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
                """,
                (
                    id_gestick, id_econecta, casos_relacionados, estado, prioridad,
                    ubicacion, activos, solucion_final, ticket_id,
                ),
            )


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
        condiciones.append(
            """(
            COALESCE(id_gestick,'') ILIKE %s OR COALESCE(id_econecta,'') ILIKE %s OR
            COALESCE(casos_relacionados,'') ILIKE %s OR titulo ILIKE %s OR
            COALESCE(usuario_afectado,'') ILIKE %s OR COALESCE(ubicacion,'') ILIKE %s OR
            COALESCE(activos,'') ILIKE %s
            )"""
        )
        params.extend([like] * 7)

    where = ("WHERE " + " AND ".join(condiciones)) if condiciones else ""
    sql = f"SELECT * FROM tickets {where} ORDER BY actualizado_en DESC;"
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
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
            if actual["estado"] == "Cerrado" and estado != "Cerrado":
                estado = "Cerrado"
            elif estado != actual["estado"]:
                campos_modificados.append(f"Estado → {estado}")

            solucion = cambios.get("solucion_final") or actual["solucion_final"]
            if cambios.get("solucion_final") and cambios["solucion_final"] != actual["solucion_final"]:
                campos_modificados.append("Solución resumida")

            cur.execute(
                """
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
                """,
                (id_ges, id_eco, rel_final, cod_suc, ubicacion, activos, estado, solucion, ticket_id),
            )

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
        condiciones.append("UPPER(TRIM(codigo_sucursal)) = %s")
        params.append(codigo_sucursal.strip().upper())

    if ubicacion and len(ubicacion.strip()) >= 3:
        condiciones.append("COALESCE(ubicacion, '') ILIKE %s")
        params.append(f"%{ubicacion.strip()}%")

    if activos and len(activos.strip()) >= 4:
        primer_bloque = activos.strip().split("|")[0]
        token_activo = re.sub(r"(?i)^(anexos?|ip|mac)\s*:?\s*", "", primer_bloque).split(",")[0].strip()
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


# ==============================================================================
# MIGRACIÓN NACIONAL
# ==============================================================================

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
        notas_extra=notas_extra,
    )

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM migracion_nacional WHERE sucursal_id = %s;", (sucursal_id,))
            existente = cur.fetchone()

            if existente:
                cur.execute(
                    """
                    UPDATE migracion_nacional SET
                        fase_actual = COALESCE(%s, fase_actual),
                        fecha_visita = COALESCE(%s, fecha_visita),
                        estado_visita = COALESCE(%s, estado_visita),
                        observaciones = COALESCE(%s, observaciones),
                        actualizado_en = CURRENT_TIMESTAMP
                    WHERE sucursal_id = %s;
                    """,
                    (fase_actual, fecha_visita, estado_visita, observaciones, sucursal_id),
                )
            else:
                cur.execute(
                    """
                    INSERT INTO migracion_nacional (sucursal_id, fase_actual, fecha_visita, estado_visita, observaciones)
                    VALUES (%s, %s, %s, %s, %s);
                    """,
                    (sucursal_id, fase_actual or "Factibilidad Técnica", fecha_visita, estado_visita, observaciones),
                )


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


# ==============================================================================
# TAREAS (NOC Y PERSONALES)
# ==============================================================================

def agregar_tarea(titulo, categoria="NOC", descripcion="", fecha_limite=None):
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO tareas (categoria, titulo, descripcion, fecha_limite)
                VALUES (%s, %s, %s, %s) RETURNING id;
                """,
                (categoria, titulo, descripcion, fecha_limite),
            )
            return cur.fetchone()["id"]


def get_tareas(categoria=None):
    with get_conn() as conn:
        with conn.cursor() as cur:
            if categoria:
                cur.execute(
                    "SELECT * FROM tareas WHERE categoria = %s ORDER BY estado DESC, fecha_limite ASC NULLS LAST;",
                    (categoria,),
                )
            else:
                cur.execute("SELECT * FROM tareas ORDER BY estado DESC, fecha_limite ASC NULLS LAST;")
            return cur.fetchall()

# ==============================================================================
# EXTENSIONES PASO 1 Y 2: BORRADO DE SUCURSAL, SEGUIMIENTO SLA Y FUSIÓN NOC
# ==============================================================================

def eliminar_sucursal(codigo_sucursal: str) -> bool:
    """Elimina una sucursal (ej. registros de prueba), limpiando migración, contactos y desenlazando tickets."""
    cod = (_limpiar_str(codigo_sucursal) or "").upper()
    if not cod:
        return False

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT id FROM sucursales WHERE UPPER(TRIM(codigo)) = %s;", (cod,))
            fila = cur.fetchone()
            if not fila:
                return False

            suc_id = fila["id"]
            cur.execute("SELECT to_regclass('public.migracion_nacional') AS reg;")
            if cur.fetchone()["reg"]:
                cur.execute("DELETE FROM migracion_nacional WHERE sucursal_id = %s;", (suc_id,))

            cur.execute("SELECT to_regclass('public.sucursal_contactos') AS reg;")
            if cur.fetchone()["reg"]:
                cur.execute("DELETE FROM sucursal_contactos WHERE UPPER(TRIM(codigo_sucursal)) = %s;", (cod,))

            cur.execute("SELECT to_regclass('public.tickets') AS reg;")
            if cur.fetchone()["reg"]:
                cur.execute(
                    "UPDATE tickets SET codigo_sucursal = NULL WHERE UPPER(TRIM(codigo_sucursal)) = %s;",
                    (cod,),
                )

            cur.execute("DELETE FROM sucursales WHERE id = %s;", (suc_id,))
            return True


def asegurar_columnas_seguimiento() -> None:
    """Agrega soporte de recordatorios/seguimiento y amplía campos de texto en tickets sin romper datos."""
    inicializar_tablas_tickets()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("ALTER TABLE tickets ADD COLUMN IF NOT EXISTS proximo_seguimiento TIMESTAMP;")
            cur.execute("ALTER TABLE tickets ALTER COLUMN casos_relacionados TYPE TEXT;")
            cur.execute("ALTER TABLE tickets ALTER COLUMN activos TYPE VARCHAR(300);")


def programar_seguimiento_ticket(
    ticket_id: int,
    fecha_seguimiento,
    nota_bitacora: str | None = None,
) -> None:
    """Agenda o limpia una fecha/hora de próximo seguimiento (ej. +24h, +36h o fecha futura)."""
    asegurar_columnas_seguimiento()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                UPDATE tickets
                SET proximo_seguimiento = %s,
                    actualizado_en = CURRENT_TIMESTAMP
                WHERE id = %s;
                """,
                (fecha_seguimiento, ticket_id),
            )
            if nota_bitacora and nota_bitacora.strip():
                cur.execute(
                    "INSERT INTO ticket_avances (ticket_id, comentario) VALUES (%s, %s);",
                    (ticket_id, nota_bitacora.strip()),
                )


def guardar_edicion_ticket(
    ticket_id: int,
    categoria: str,
    id_gestick=None,
    id_econecta=None,
    casos_relacionados=None,
    estado=None,
    prioridad=None,
    ubicacion=None,
    activos=None,
    solucion_final=None,
    limpiar_seguimiento: bool = False,
) -> None:
    """Actualiza todos los metadatos editables del ticket (incluyendo categoría y limpieza de alarma al cerrar)."""
    asegurar_columnas_seguimiento()
    with get_conn() as conn:
        with conn.cursor() as cur:
            catalogo_prep = _preparar_catalogo_sucursales(cur)
            cod_auto = _resolver_codigo_sucursal(ubicacion, catalogo_prep) if ubicacion else None

            sql_seg = ", proximo_seguimiento = NULL" if limpiar_seguimiento else ""
            cur.execute(
                f"""
                UPDATE tickets SET
                    categoria = %s,
                    id_gestick = %s,
                    id_econecta = %s,
                    casos_relacionados = %s,
                    estado = %s,
                    prioridad = %s,
                    ubicacion = %s,
                    codigo_sucursal = COALESCE(codigo_sucursal, %s),
                    activos = %s,
                    solucion_final = %s
                    {sql_seg},
                    actualizado_en = CURRENT_TIMESTAMP
                WHERE id = %s;
                """,
                (
                    categoria,
                    _limpiar_str(id_gestick),
                    _limpiar_str(id_econecta),
                    _limpiar_str(casos_relacionados),
                    estado,
                    prioridad,
                    _limpiar_str(ubicacion),
                    cod_auto,
                    _limpiar_str(activos),
                    _limpiar_str(solucion_final),
                    ticket_id,
                ),
            )


def obtener_ficha_sucursal_rapida(codigo_sucursal: str | None) -> dict | None:
    """Devuelve dirección, comuna e IP de la sucursal vinculada para mostrarla directo dentro del ticket."""
    cod = (_limpiar_str(codigo_sucursal) or "").upper()
    if not cod:
        return None
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT codigo, nombre, direccion, direccion_nueva, comuna, region, ip_enlace, contacto_nombre, contacto_fono
                FROM sucursales
                WHERE UPPER(TRIM(codigo)) = %s
                LIMIT 1;
                """,
                (cod,),
            )
            row = cur.fetchone()
            return dict(row) if row else None


def fusionar_tickets_existentes(ticket_padre_id: int, ticket_duplicado_id: int) -> bool:
    """
    Absorbe un ticket duplicado ya creado dentro del ticket padre:
    conserva su ID Gestick/Econecta en casos_relacionados, migra su bitácora y reportante, y elimina el duplicado.
    """
    if ticket_padre_id == ticket_duplicado_id:
        return False

    asegurar_columnas_seguimiento()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM tickets WHERE id = %s;", (ticket_padre_id,))
            padre = cur.fetchone()
            cur.execute("SELECT * FROM tickets WHERE id = %s;", (ticket_duplicado_id,))
            dup = cur.fetchone()
            if not padre or not dup:
                return False

            id_ges = padre["id_gestick"]
            id_eco = padre["id_econecta"]
            rel_lista = [r.strip() for r in (padre["casos_relacionados"] or "").split(",") if r.strip()]

            for cand in [dup.get("id_gestick"), dup.get("id_econecta")]:
                c_val = _limpiar_str(cand)
                if c_val and c_val not in (id_ges, id_eco) and c_val not in rel_lista:
                    rel_lista.append(c_val)

            for extra in (dup.get("casos_relacionados") or "").split(","):
                e_val = extra.strip()
                if e_val and e_val not in (id_ges, id_eco) and e_val not in rel_lista:
                    rel_lista.append(e_val)

            cod_suc = padre.get("codigo_sucursal") or dup.get("codigo_sucursal")
            activos_comb = padre.get("activos") or ""
            if dup.get("activos") and dup["activos"] not in activos_comb:
                activos_comb = f"{activos_comb} | {dup['activos']}".strip(" |")

            cur.execute(
                """
                UPDATE tickets SET
                    casos_relacionados = %s,
                    codigo_sucursal = %s,
                    activos = %s,
                    actualizado_en = CURRENT_TIMESTAMP
                WHERE id = %s;
                """,
                (
                    ", ".join(rel_lista) if rel_lista else None,
                    cod_suc,
                    (activos_comb[:295] if activos_comb else None),
                    ticket_padre_id,
                ),
            )

            # Migra los avances previos del duplicado al padre
            cur.execute(
                "UPDATE ticket_avances SET ticket_id = %s WHERE ticket_id = %s;",
                (ticket_padre_id, ticket_duplicado_id),
            )

            # Registra trazabilidad de la fusión y del usuario reportante
            ref_dup = dup.get("id_gestick") or dup.get("id_econecta") or f"interno #{dup['id']}"
            nota_fusion = (
                f"[Fusión de Ticket #{dup['id']} ({ref_dup})] "
                f"Reportado por: {dup.get('usuario_afectado') or '-'} ({dup.get('contacto_usuario') or '-'}). "
                f"Detalle: {dup.get('descripcion') or dup.get('titulo')}"
            )
            cur.execute(
                "INSERT INTO ticket_avances (ticket_id, comentario) VALUES (%s, %s);",
                (ticket_padre_id, nota_fusion),
            )

            if cod_suc and _limpiar_str(dup.get("usuario_afectado")):
                _upsert_contacto_cursor(
                    cur,
                    codigo_sucursal=cod_suc,
                    nombre=dup["usuario_afectado"],
                    contacto=dup.get("contacto_usuario"),
                    activos=dup.get("activos"),
                    fuente="Ticket",
                    ultimo_ticket_id=ticket_padre_id,
                )

            cur.execute("DELETE FROM tickets WHERE id = %s;", (ticket_duplicado_id,))
            return True