from contextlib import contextmanager
from datetime import datetime
import re
import unicodedata
import uuid
import psycopg2
from psycopg2.extras import RealDictCursor
from config import DATABASE_URL

_ESQUEMA_VERIFICADO = False


@contextmanager
def get_conn():
    """Gestiona transacción ACID (commit/rollback) y cierra siempre el socket TCP al salir."""
    conn = psycopg2.connect(DATABASE_URL, cursor_factory=RealDictCursor)
    try:
        with conn:
            yield conn
    finally:
        conn.close()


# ==============================================================================
# DOMINIOS VÁLIDOS Y NORMALIZACIÓN DE DATOS
# ==============================================================================

_VALORES_BASURA = {"nan", "none", "null", "n/a", "na", "<na>", "nat", "undefined", "-", "[]", "{}"}

FASES_MIGRACION_VALIDAS = {"Factibilidad Técnica", "Instalación FO", "Pruebas", "Producción"}
ESTADOS_VISITA_VALIDOS = {"Pendiente", "Tentativa", "Confirmada", "Realizada", "Reprogramada"}
ESTADOS_TICKET_VALIDOS = {"Pendiente", "En Gestión", "Esperando Tercero", "Resuelto - Falta Cerrar", "Cerrado"}
PRIORIDADES_VALIDAS = {"Baja", "Media", "Alta", "Crítica"}
ESTADOS_TAREA_VALIDOS = {"Pendiente", "En Curso", "En Proceso", "Completada"}

STOPWORDS_NOC = {
    "que", "como", "cual", "cuales", "tenemos", "info", "informacion", "datos",
    "sobre", "para", "con", "los", "las", "del", "una", "uno", "unos", "unas",
    "por", "sucursal", "sucursales", "fonasa", "centro", "atencion", "favor",
    "ticket", "tickets", "caso", "casos", "estado", "avance", "avances", "hay",
    "tiene", "tienen", "sabemos", "falta", "quedo", "esta", "estan", "uso",
    "hacer", "habilitar", "arreglar", "solicitaron", "pidieron", "encargados",
}

SIGLAS_CORTAS_NOC = {"vpn", "poe", "lan", "wan", "dns", "mac", "cgr", "inc", "ott", "rfo", "voz"}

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
    if valor is None:
        return None
    if isinstance(valor, float) and valor != valor:
        return None
    texto = str(valor).strip()
    if not texto or texto.lower() in _VALORES_BASURA:
        return None
    return texto


def _normalizar_fase_mig(val) -> str | None:
    limpio = _limpiar_str(val)
    return limpio if limpio in FASES_MIGRACION_VALIDAS else None


def _normalizar_estado_visita(val) -> str | None:
    limpio = _limpiar_str(val)
    return limpio if limpio in ESTADOS_VISITA_VALIDOS else None


def _normalizar_estado_ticket(val, default: str = "En Gestión") -> str:
    limpio = _limpiar_str(val)
    return limpio if limpio in ESTADOS_TICKET_VALIDOS else default


def _normalizar_prioridad(val, default: str = "Media") -> str:
    limpio = _limpiar_str(val)
    return limpio if limpio in PRIORIDADES_VALIDAS else default


def _normalizar_estado_tarea(val, default: str = "Pendiente") -> str:
    limpio = _limpiar_str(val)
    return limpio if limpio in ESTADOS_TAREA_VALIDOS else default


def _parsear_rel_array(valor, excluir: tuple | list = ()) -> list[str]:
    """Convierte str con comas o list en un arreglo limpio y deduplicado para TEXT[] en PostgreSQL."""
    if not valor:
        return []
    excl_set = {str(x).strip() for x in excluir if _limpiar_str(x)}
    items_raw = valor if isinstance(valor, (list, tuple)) else str(valor).split(",")
    salida = []
    for raw in items_raw:
        limpio = _limpiar_str(raw)
        if limpio and limpio not in excl_set and limpio not in salida:
            salida.append(limpio)
    return salida


def _serializar_ticket(row) -> dict | None:
    """Adapta la fila SQL (TEXT[] / UUID) al contrato esperado por la UI de Streamlit."""
    if not row:
        return None
    d = dict(row)
    rel = d.get("casos_relacionados")
    if isinstance(rel, list):
        limpios = [str(x).strip() for x in rel if _limpiar_str(x)]
        d["casos_relacionados_lista"] = limpios
        d["casos_relacionados"] = ", ".join(limpios) if limpios else None
    else:
        limpio_str = _limpiar_str(rel)
        d["casos_relacionados_lista"] = _parsear_rel_array(limpio_str)
        d["casos_relacionados"] = limpio_str
    if d.get("qdrant_point_id") is not None:
        d["qdrant_point_id"] = str(d["qdrant_point_id"])
    return d


def _normalizar_timestamp_sql(valor) -> datetime | None:
    if valor is None:
        return None
    if isinstance(valor, datetime):
        return valor
    limpio = _limpiar_str(valor)
    if not limpio:
        return None

    try:
        return datetime.fromisoformat(limpio.replace("Z", ""))
    except ValueError:
        pass

    for fmt in (
        "%Y-%m-%d %H:%M:%S",
        "%Y-%m-%d %H:%M",
        "%Y-%m-%d",
        "%d-%m-%Y %H:%M",
        "%d-%m-%Y",
        "%d/%m/%Y %H:%M",
        "%d/%m/%Y",
    ):
        try:
            return datetime.strptime(limpio, fmt)
        except ValueError:
            continue
    return None


def _normalizar_texto_noc(valor: str | None) -> str:
    limpio = _limpiar_str(valor)
    if not limpio:
        return ""
    sin_tildes = "".join(
        c for c in unicodedata.normalize("NFD", limpio)
        if unicodedata.category(c) != "Mn"
    )
    return re.sub(r"\s+", " ", sin_tildes.upper()).strip()


def _clave_persona_noc(nombre: str | None) -> str:
    base = _normalizar_texto_noc(nombre)
    if not base:
        return ""
    base = re.sub(r"\([^)]*\)", " ", base)
    base = re.sub(r"\b\d{1,2}\.?\d{3}\.?\d{3}-[\dkK]\b", " ", base)
    base = re.sub(r"[^A-Z\s]", " ", base)
    return re.sub(r"\s+", " ", base).strip()


def _extraer_email_y_fono(contacto_raw: str | None) -> tuple[str | None, str | None]:
    texto = _limpiar_str(contacto_raw)
    if not texto:
        return None, None
    m_mail = re.search(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}", texto)
    email = m_mail.group(0).lower()[:150] if m_mail else None
    resto = re.sub(r"(?i)tel\s*:\s*", "", texto.replace(email or "", "")).strip(" |,;/")
    m_fono = re.search(r"[\+\d][\d\s\-\/]{4,}", resto)
    fono = m_fono.group(0).strip()[:100] if m_fono else None
    return email, fono


def _extraer_tokens_busqueda(consulta: str, max_tokens: int = 6) -> list[str]:
    tokens = []
    for raw in (consulta or "").split():
        p = raw.strip("¿?.,!()\"'#:;[]").lower()
        if not p or p in STOPWORDS_NOC:
            continue
        if len(p) >= 4 or p in SIGLAS_CORTAS_NOC or any(ch.isdigit() for ch in p):
            if p not in tokens:
                tokens.append(p)
    return tokens[:max_tokens]


# ==============================================================================
# INICIALIZACIÓN DEL ESQUEMA BLINDADO v2.1
# ==============================================================================

def asegurar_esquema_bd(forzar: bool = False) -> None:
    """Verifica una vez por proceso que la estructura v2.1, índices y triggers estén activos."""
    global _ESQUEMA_VERIFICADO
    if _ESQUEMA_VERIFICADO and not forzar:
        return

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                CREATE OR REPLACE FUNCTION fn_set_actualizado_en()
                RETURNS TRIGGER AS $$
                BEGIN
                    NEW.actualizado_en = CURRENT_TIMESTAMP;
                    RETURN NEW;
                END;
                $$ LANGUAGE plpgsql;

                CREATE TABLE IF NOT EXISTS sucursales (
                    id SERIAL PRIMARY KEY,
                    codigo VARCHAR(50) UNIQUE NOT NULL
                        CHECK (codigo = UPPER(BTRIM(codigo)) AND codigo <> '' AND LOWER(codigo) NOT IN ('nan', 'none', 'null')),
                    nombre VARCHAR(250) NOT NULL
                        CHECK (BTRIM(nombre) <> '' AND LOWER(BTRIM(nombre)) NOT IN ('nan', 'none', 'null')),
                    direccion TEXT,
                    direccion_nueva TEXT,
                    comuna VARCHAR(100),
                    provincia VARCHAR(100),
                    region VARCHAR(120),
                    ip_enlace VARCHAR(150),
                    notas_extra TEXT,
                    actualizado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_sucursales_territorio ON sucursales (region, comuna);

                CREATE TABLE IF NOT EXISTS migracion_nacional (
                    id SERIAL PRIMARY KEY,
                    sucursal_id INTEGER NOT NULL UNIQUE REFERENCES sucursales(id) ON DELETE CASCADE,
                    fase_actual VARCHAR(50) NOT NULL DEFAULT 'Factibilidad Técnica'
                        CHECK (fase_actual IN ('Factibilidad Técnica', 'Instalación FO', 'Pruebas', 'Producción')),
                    fecha_visita TIMESTAMP,
                    estado_visita VARCHAR(30) NOT NULL DEFAULT 'Pendiente'
                        CHECK (estado_visita IN ('Pendiente', 'Tentativa', 'Confirmada', 'Realizada', 'Reprogramada')),
                    observaciones TEXT,
                    actualizado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );

                CREATE TABLE IF NOT EXISTS tickets (
                    id SERIAL PRIMARY KEY,
                    id_gestick VARCHAR(30)
                        CHECK (id_gestick IS NULL OR (BTRIM(id_gestick) <> '' AND LOWER(BTRIM(id_gestick)) NOT IN ('nan', 'none', 'null'))),
                    id_econecta VARCHAR(30)
                        CHECK (id_econecta IS NULL OR (BTRIM(id_econecta) <> '' AND LOWER(BTRIM(id_econecta)) NOT IN ('nan', 'none', 'null'))),
                    casos_relacionados TEXT[] NOT NULL DEFAULT '{}',
                    categoria VARCHAR(50) NOT NULL DEFAULT 'Gestick',
                    titulo VARCHAR(200) NOT NULL CHECK (BTRIM(titulo) <> ''),
                    descripcion TEXT,
                    usuario_afectado VARCHAR(150),
                    contacto_usuario VARCHAR(150),
                    ubicacion VARCHAR(250),
                    codigo_sucursal VARCHAR(50) REFERENCES sucursales(codigo) ON UPDATE CASCADE ON DELETE SET NULL,
                    activos VARCHAR(300),
                    estado VARCHAR(40) NOT NULL DEFAULT 'En Gestión'
                        CHECK (estado IN ('Pendiente', 'En Gestión', 'Esperando Tercero', 'Resuelto - Falta Cerrar', 'Cerrado')),
                    prioridad VARCHAR(20) NOT NULL DEFAULT 'Media'
                        CHECK (prioridad IN ('Baja', 'Media', 'Alta', 'Crítica')),
                    solucion_final TEXT,
                    qdrant_point_id UUID,
                    proximo_seguimiento TIMESTAMP,
                    creado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    actualizado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE UNIQUE INDEX IF NOT EXISTS uq_tickets_gestick ON tickets (BTRIM(id_gestick)) WHERE id_gestick IS NOT NULL;
                CREATE INDEX IF NOT EXISTS idx_tickets_estado ON tickets (estado);
                CREATE INDEX IF NOT EXISTS idx_tickets_sucursal ON tickets (codigo_sucursal) WHERE codigo_sucursal IS NOT NULL;
                CREATE INDEX IF NOT EXISTS idx_tickets_econecta ON tickets (id_econecta) WHERE id_econecta IS NOT NULL;
                CREATE INDEX IF NOT EXISTS idx_tickets_relacionados_gin ON tickets USING GIN (casos_relacionados);
                CREATE INDEX IF NOT EXISTS idx_tickets_seguimiento ON tickets (proximo_seguimiento)
                    WHERE estado <> 'Cerrado' AND proximo_seguimiento IS NOT NULL;

                CREATE TABLE IF NOT EXISTS ticket_avances (
                    id SERIAL PRIMARY KEY,
                    ticket_id INTEGER NOT NULL REFERENCES tickets(id) ON DELETE CASCADE,
                    comentario TEXT NOT NULL CHECK (BTRIM(comentario) <> ''),
                    creado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_ticket_avances_orden ON ticket_avances (ticket_id, creado_en DESC, id DESC);

                CREATE TABLE IF NOT EXISTS sucursal_contactos (
                    id SERIAL PRIMARY KEY,
                    codigo_sucursal VARCHAR(50) NOT NULL REFERENCES sucursales(codigo) ON UPDATE CASCADE ON DELETE CASCADE,
                    nombre VARCHAR(150) NOT NULL CHECK (BTRIM(nombre) <> '' AND LOWER(BTRIM(nombre)) NOT IN ('nan', 'none', 'null')),
                    es_principal BOOLEAN NOT NULL DEFAULT FALSE,
                    telefono VARCHAR(100),
                    email VARCHAR(150),
                    contacto VARCHAR(200),
                    activos VARCHAR(200),
                    fuente VARCHAR(40) NOT NULL DEFAULT 'Manual',
                    ultimo_ticket_id INTEGER REFERENCES tickets(id) ON DELETE SET NULL,
                    actualizado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_sucursal_contactos_cod ON sucursal_contactos (codigo_sucursal);
                CREATE UNIQUE INDEX IF NOT EXISTS uq_sucursal_contacto_principal
                    ON sucursal_contactos (codigo_sucursal) WHERE es_principal = TRUE;
                CREATE UNIQUE INDEX IF NOT EXISTS uq_sucursal_contacto_persona
                    ON sucursal_contactos (codigo_sucursal, UPPER(BTRIM(nombre)));

                CREATE TABLE IF NOT EXISTS tareas (
                    id SERIAL PRIMARY KEY,
                    categoria VARCHAR(40) NOT NULL DEFAULT 'Jefatura / Ingeniería',
                    proyecto VARCHAR(120),
                    prioridad VARCHAR(20) NOT NULL DEFAULT 'Media'
                        CHECK (prioridad IN ('Baja', 'Media', 'Alta', 'Crítica')),
                    titulo VARCHAR(200) NOT NULL CHECK (BTRIM(titulo) <> ''),
                    descripcion TEXT,
                    codigo_sucursal VARCHAR(50) REFERENCES sucursales(codigo) ON UPDATE CASCADE ON DELETE SET NULL,
                    estado VARCHAR(30) NOT NULL DEFAULT 'Pendiente'
                        CHECK (estado IN ('Pendiente', 'En Curso', 'En Proceso', 'Completada')),
                    fecha_limite DATE,
                    creado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
                    actualizado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
                );
                CREATE INDEX IF NOT EXISTS idx_tareas_estado ON tareas (estado, fecha_limite);
                """
            )

    _ESQUEMA_VERIFICADO = True


def inicializar_esquema_directorio() -> None:
    asegurar_esquema_bd()


def inicializar_tablas_tickets() -> None:
    asegurar_esquema_bd()


def asegurar_columnas_seguimiento() -> None:
    asegurar_esquema_bd()


# ==============================================================================
# HELPERS RELACIONALES INTERNOS (SUCURSALES Y CONTACTOS UNIFICADOS)
# ==============================================================================

def _preparar_catalogo_sucursales(cur) -> list[dict]:
    cur.execute(
        """
        SELECT
            codigo, nombre,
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


def _validar_o_resolver_sucursal_cursor(
    cur,
    cod_candidato: str | None,
    ubicacion: str | None = None,
    titulo: str | None = None,
    catalogo_prep: list[dict] | None = None,
) -> str | None:
    """Garantiza que codigo_sucursal exista en sucursales antes de asignarlo como FK."""
    cod_limpio = (_limpiar_str(cod_candidato) or "").upper()
    if cod_limpio:
        cur.execute("SELECT codigo FROM sucursales WHERE codigo = %s;", (cod_limpio,))
        fila = cur.fetchone()
        if fila:
            return fila["codigo"]

    cat = catalogo_prep if catalogo_prep is not None else _preparar_catalogo_sucursales(cur)
    if ubicacion:
        match_u = _resolver_codigo_sucursal(ubicacion, cat)
        if match_u:
            return match_u
    if titulo:
        match_t = _resolver_codigo_sucursal(titulo, cat)
        if match_t:
            return match_t
    return None


def _anexar_nota_cursor(cur, codigo_sucursal: str, nueva_nota: str | None) -> bool:
    nota_limpia = _limpiar_str(nueva_nota)
    cod_limpio = (_limpiar_str(codigo_sucursal) or "").upper()
    if not nota_limpia or not cod_limpio:
        return False

    cur.execute("SELECT id, notas_extra FROM sucursales WHERE codigo = %s;", (cod_limpio,))
    fila = cur.fetchone()
    if not fila:
        return False

    actual = _limpiar_str(fila.get("notas_extra")) or ""
    if nota_limpia.lower() in actual.lower():
        return True

    combinada = f"{actual}\n{nota_limpia}".strip() if actual else nota_limpia
    cur.execute("UPDATE sucursales SET notas_extra = %s WHERE id = %s;", (combinada, fila["id"]))
    return True


def _guardar_contacto_principal_cursor(
    cur,
    codigo_sucursal: str,
    nombre: str | None,
    fono: str | None,
    permitir_vaciar: bool = False,
) -> None:
    """Sincroniza el contacto titular (es_principal=TRUE) en sucursal_contactos respetando índices únicos."""
    cod = (_limpiar_str(codigo_sucursal) or "").upper()
    if not cod:
        return

    nom = _limpiar_str(nombre)
    tel = _limpiar_str(fono)

    if not nom and not tel:
        if permitir_vaciar:
            cur.execute(
                "DELETE FROM sucursal_contactos WHERE codigo_sucursal = %s AND es_principal = TRUE AND fuente = 'Oficial';",
                (cod,),
            )
            cur.execute(
                "UPDATE sucursal_contactos SET es_principal = FALSE WHERE codigo_sucursal = %s AND es_principal = TRUE;",
                (cod,),
            )
        return

    nom_final = (nom or "Contacto Sede")[:150]
    email_ext, fono_ext = _extraer_email_y_fono(tel)
    tel_final = (fono_ext or tel)[:100] if (fono_ext or tel) else None
    contacto_str = tel[:200] if tel else None

    cur.execute("SELECT * FROM sucursal_contactos WHERE codigo_sucursal = %s;", (cod,))
    existentes = cur.fetchall()

    # Busca primero coincidencia exacta de UPPER(BTRIM(nombre)), luego por clave normalizada
    match_row = next(
        (r for r in existentes if r["nombre"].strip().upper() == nom_final.strip().upper()),
        None,
    )
    if not match_row and nom:
        clave_nva = _clave_persona_noc(nom_final)
        if len(clave_nva) >= 3:
            match_row = next((r for r in existentes if _clave_persona_noc(r["nombre"]) == clave_nva), None)
            if match_row:
                nom_final = match_row["nombre"]

    # Desmarca cualquier otro titular previo en la misma sucursal antes de promover/insertar
    cur.execute(
        """
        UPDATE sucursal_contactos
        SET es_principal = FALSE
        WHERE codigo_sucursal = %s
          AND es_principal = TRUE
          AND (%s IS NULL OR id <> %s);
        """,
        (cod, match_row["id"] if match_row else None, match_row["id"] if match_row else None),
    )

    if match_row:
        if permitir_vaciar:
            cur.execute(
                """
                UPDATE sucursal_contactos
                SET nombre = %s,
                    es_principal = TRUE,
                    telefono = %s,
                    email = COALESCE(%s, email),
                    contacto = %s
                WHERE id = %s;
                """,
                (nom_final, tel_final, email_ext, contacto_str, match_row["id"]),
            )
        else:
            cur.execute(
                """
                UPDATE sucursal_contactos
                SET es_principal = TRUE,
                    telefono = COALESCE(%s, telefono),
                    email = COALESCE(%s, email),
                    contacto = COALESCE(%s, contacto)
                WHERE id = %s;
                """,
                (tel_final, email_ext, contacto_str, match_row["id"]),
            )
    else:
        cur.execute(
            """
            INSERT INTO sucursal_contactos (
                codigo_sucursal, nombre, es_principal, telefono, email, contacto, fuente
            )
            VALUES (%s, %s, TRUE, %s, %s, %s, 'Oficial');
            """,
            (cod, nom_final, tel_final, email_ext, contacto_str),
        )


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
    email_ext, fono_ext = _extraer_email_y_fono(con_clean)
    act_clean = _limpiar_str(activos)
    fue_clean = _limpiar_str(fuente) or "Manual"

    cur.execute(
        "SELECT id, nombre, es_principal FROM sucursal_contactos WHERE codigo_sucursal = %s;",
        (cod_clean,),
    )
    existentes = cur.fetchall()

    match_row = next(
        (r for r in existentes if r["nombre"].strip().upper() == nom_clean[:150].strip().upper()),
        None,
    )
    if not match_row:
        match_row = next((r for r in existentes if _clave_persona_noc(r["nombre"]) == clave_nueva), None)

    if match_row:
        cur.execute(
            """
            UPDATE sucursal_contactos
            SET
                telefono = COALESCE(%s, telefono),
                email = COALESCE(%s, email),
                contacto = COALESCE(%s, contacto),
                activos = COALESCE(%s, activos),
                fuente = CASE WHEN es_principal THEN fuente ELSE COALESCE(%s, fuente) END,
                ultimo_ticket_id = CASE
                    WHEN %s IS NOT NULL THEN GREATEST(COALESCE(ultimo_ticket_id, 0), %s)
                    ELSE ultimo_ticket_id
                END
            WHERE id = %s;
            """,
            (
                fono_ext,
                email_ext,
                con_clean[:200] if con_clean else None,
                act_clean[:198] if act_clean else None,
                fue_clean[:40],
                ultimo_ticket_id,
                ultimo_ticket_id,
                match_row["id"],
            ),
        )
    else:
        cur.execute(
            """
            INSERT INTO sucursal_contactos (
                codigo_sucursal, nombre, es_principal, telefono, email, contacto, activos, fuente, ultimo_ticket_id
            )
            VALUES (%s, %s, FALSE, %s, %s, %s, %s, %s, %s);
            """,
            (
                cod_clean,
                nom_clean[:150],
                fono_ext,
                email_ext,
                con_clean[:200] if con_clean else None,
                act_clean[:198] if act_clean else None,
                fue_clean[:40],
                ultimo_ticket_id,
            ),
        )
    return True


# ==============================================================================
# SUCURSALES Y DIRECTORIO 360°
# ==============================================================================

def upsert_sucursal(
    codigo,
    nombre,
    direccion=None,
    ip_enlace=None,
    contacto_nombre=None,
    contacto_fono=None,
    notas_extra=None,
):
    asegurar_esquema_bd()
    cod_clean = (_limpiar_str(codigo) or "").upper()
    nom_clean = _limpiar_str(nombre) or cod_clean
    if not cod_clean:
        return None

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO sucursales (codigo, nombre, direccion, ip_enlace)
                VALUES (%s, %s, %s, %s)
                ON CONFLICT (codigo) DO UPDATE SET
                    nombre = COALESCE(EXCLUDED.nombre, sucursales.nombre),
                    direccion = COALESCE(EXCLUDED.direccion, sucursales.direccion),
                    ip_enlace = COALESCE(EXCLUDED.ip_enlace, sucursales.ip_enlace)
                RETURNING id;
                """,
                (cod_clean, nom_clean[:250], _limpiar_str(direccion), _limpiar_str(ip_enlace)),
            )
            suc_id = cur.fetchone()["id"]
            if _limpiar_str(contacto_nombre) or _limpiar_str(contacto_fono):
                _guardar_contacto_principal_cursor(cur, cod_clean, contacto_nombre, contacto_fono, permitir_vaciar=False)
            if _limpiar_str(notas_extra):
                _anexar_nota_cursor(cur, cod_clean, notas_extra)
            return suc_id


def _ejecutar_upsert_sucursal(cur, datos: dict) -> str | None:
    cod_raw = _limpiar_str(datos.get("codigo"))
    nombre = _limpiar_str(datos.get("nombre"))
    if not cod_raw or not nombre:
        return None

    codigo = cod_raw.upper()
    edicion_manual = bool(datos.get("_edicion_manual", False))

    direccion = _limpiar_str(datos.get("direccion"))
    direccion_nueva = _limpiar_str(datos.get("direccion_nueva"))
    comuna = _limpiar_str(datos.get("comuna"))
    provincia = _limpiar_str(datos.get("provincia"))
    region = _limpiar_str(datos.get("region"))
    ip_enlace = _limpiar_str(datos.get("ip_enlace"))
    contacto_nombre = _limpiar_str(datos.get("contacto_nombre"))
    contacto_fono = _limpiar_str(datos.get("contacto_fono"))
    notas_extra = _limpiar_str(datos.get("notas_extra"))

    if edicion_manual:
        cur.execute(
            """
            INSERT INTO sucursales (
                codigo, nombre, direccion, direccion_nueva, comuna, provincia, region, ip_enlace, notas_extra
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (codigo) DO UPDATE SET
                nombre = EXCLUDED.nombre,
                direccion = EXCLUDED.direccion,
                direccion_nueva = EXCLUDED.direccion_nueva,
                comuna = EXCLUDED.comuna,
                provincia = EXCLUDED.provincia,
                region = EXCLUDED.region,
                ip_enlace = EXCLUDED.ip_enlace,
                notas_extra = EXCLUDED.notas_extra;
            """,
            (codigo, nombre[:250], direccion, direccion_nueva, comuna, provincia, region, ip_enlace, notas_extra),
        )
        _guardar_contacto_principal_cursor(cur, codigo, contacto_nombre, contacto_fono, permitir_vaciar=True)
    else:
        cur.execute(
            """
            INSERT INTO sucursales (
                codigo, nombre, direccion, direccion_nueva, comuna, provincia, region, ip_enlace
            )
            VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
            ON CONFLICT (codigo) DO UPDATE SET
                nombre = COALESCE(NULLIF(EXCLUDED.nombre, ''), sucursales.nombre),
                direccion = COALESCE(NULLIF(EXCLUDED.direccion, ''), sucursales.direccion),
                direccion_nueva = COALESCE(NULLIF(EXCLUDED.direccion_nueva, ''), sucursales.direccion_nueva),
                comuna = COALESCE(NULLIF(EXCLUDED.comuna, ''), sucursales.comuna),
                provincia = COALESCE(NULLIF(EXCLUDED.provincia, ''), sucursales.provincia),
                region = COALESCE(NULLIF(EXCLUDED.region, ''), sucursales.region),
                ip_enlace = COALESCE(NULLIF(EXCLUDED.ip_enlace, ''), sucursales.ip_enlace);
            """,
            (codigo, nombre[:250], direccion, direccion_nueva, comuna, provincia, region, ip_enlace),
        )
        if contacto_nombre or contacto_fono:
            _guardar_contacto_principal_cursor(cur, codigo, contacto_nombre, contacto_fono, permitir_vaciar=False)
        if notas_extra:
            _anexar_nota_cursor(cur, codigo, notas_extra)
    return codigo


def upsert_sucursal_completa(datos: dict) -> int:
    asegurar_esquema_bd()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cod = _ejecutar_upsert_sucursal(cur, datos)
    return 1 if cod else 0


def importar_sucursales_lote(filas: list[dict]) -> dict:
    asegurar_esquema_bd()
    codigos_ok: list[str] = []
    with get_conn() as conn:
        with conn.cursor() as cur:
            for fila in filas:
                cod = _ejecutar_upsert_sucursal(cur, fila)
                if cod:
                    codigos_ok.append(cod)
    return {"procesadas": len(codigos_ok), "codigos": codigos_ok}


def buscar_sucursales(termino=""):
    asegurar_esquema_bd()
    sql_base = """
        SELECT
            s.*,
            cp.nombre AS contacto_nombre,
            COALESCE(cp.telefono, cp.contacto) AS contacto_fono
        FROM sucursales s
        LEFT JOIN sucursal_contactos cp
               ON cp.codigo_sucursal = s.codigo AND cp.es_principal = TRUE
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            t_clean = _limpiar_str(termino)
            if t_clean:
                like = f"%{t_clean}%"
                cur.execute(
                    sql_base
                    + """
                    WHERE s.nombre ILIKE %s OR s.codigo ILIKE %s OR COALESCE(s.comuna, '') ILIKE %s
                       OR COALESCE(cp.nombre, '') ILIKE %s OR COALESCE(s.notas_extra, '') ILIKE %s
                    ORDER BY s.nombre;
                    """,
                    (like, like, like, like, like),
                )
            else:
                cur.execute(sql_base + " ORDER BY s.nombre;")
            return [dict(r) for r in cur.fetchall()]


def agregar_nota_sucursal(codigo_sucursal: str, nueva_nota: str) -> bool:
    asegurar_esquema_bd()
    with get_conn() as conn:
        with conn.cursor() as cur:
            return _anexar_nota_cursor(cur, codigo_sucursal, nueva_nota)


def obtener_ficha_sucursal_rapida(codigo_sucursal: str | None) -> dict | None:
    asegurar_esquema_bd()
    cod = (_limpiar_str(codigo_sucursal) or "").upper()
    if not cod:
        return None
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    s.codigo, s.nombre, s.direccion, s.direccion_nueva,
                    s.comuna, s.region, s.ip_enlace,
                    cp.nombre AS contacto_nombre,
                    COALESCE(cp.telefono, cp.contacto) AS contacto_fono
                FROM sucursales s
                LEFT JOIN sucursal_contactos cp
                       ON cp.codigo_sucursal = s.codigo AND cp.es_principal = TRUE
                WHERE s.codigo = %s
                LIMIT 1;
                """,
                (cod,),
            )
            row = cur.fetchone()
            return dict(row) if row else None


def eliminar_sucursal(codigo_sucursal: str) -> bool:
    """Elimina la sucursal delegando cascadas y SET NULL a las llaves foráneas de PostgreSQL."""
    asegurar_esquema_bd()
    cod = (_limpiar_str(codigo_sucursal) or "").upper()
    if not cod:
        return False
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM sucursales WHERE codigo = %s RETURNING id;", (cod,))
            return cur.fetchone() is not None


def registrar_contacto_sucursal(
    codigo_sucursal: str,
    nombre: str,
    contacto: str | None = None,
    activos: str | None = None,
    fuente: str = "Manual",
    ultimo_ticket_id: int | None = None,
) -> None:
    asegurar_esquema_bd()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cod_valido = _validar_o_resolver_sucursal_cursor(cur, codigo_sucursal)
            if cod_valido:
                _upsert_contacto_cursor(
                    cur,
                    codigo_sucursal=cod_valido,
                    nombre=nombre,
                    contacto=contacto,
                    activos=activos,
                    fuente=fuente,
                    ultimo_ticket_id=ultimo_ticket_id,
                )


def sincronizar_relaciones_noc() -> dict:
    asegurar_esquema_bd()
    tickets_vinculados = 0
    contactos_sincronizados = 0

    with get_conn() as conn:
        with conn.cursor() as cur:
            catalogo_prep = _preparar_catalogo_sucursales(cur)
            if not catalogo_prep:
                return {"tickets_vinculados": 0, "contactos_sincronizados": 0}

            codigos_validos = {s["codigo"] for s in catalogo_prep}

            cur.execute("SELECT id, ubicacion, titulo FROM tickets WHERE codigo_sucursal IS NULL;")
            for tk in cur.fetchall():
                cod_match = _resolver_codigo_sucursal(tk.get("ubicacion") or "", catalogo_prep)
                if not cod_match and tk.get("titulo"):
                    cod_match = _resolver_codigo_sucursal(tk.get("titulo"), catalogo_prep)
                if cod_match:
                    cur.execute("UPDATE tickets SET codigo_sucursal = %s WHERE id = %s;", (cod_match, tk["id"]))
                    tickets_vinculados += 1

            cur.execute(
                """
                SELECT id, codigo_sucursal, usuario_afectado, contacto_usuario, activos
                FROM tickets
                WHERE codigo_sucursal IS NOT NULL
                  AND usuario_afectado IS NOT NULL
                  AND BTRIM(usuario_afectado) <> ''
                ORDER BY id ASC;
                """
            )
            for tk in cur.fetchall():
                cod_s = tk["codigo_sucursal"]
                if cod_s in codigos_validos:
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


def listar_directorio_360(
    busqueda: str = "",
    region: str = "Todas",
    filtro_operativo: str = "Todas",
) -> list[dict]:
    asegurar_esquema_bd()
    with get_conn() as conn:
        with conn.cursor() as cur:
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
                        EXISTS (
                            SELECT 1 FROM sucursal_contactos sc
                            WHERE sc.codigo_sucursal = s.codigo
                              AND (sc.nombre ILIKE %s OR COALESCE(sc.contacto, '') ILIKE %s)
                        )
                    )"""
                )
                params.extend([like] * 11)

            if region and region != "Todas":
                condiciones.append("COALESCE(s.region, 'Sin región') = %s")
                params.append(region)

            if filtro_operativo == "Con Tickets Activos":
                condiciones.append("COALESCE(tks.tickets_activos, 0) > 0")
            elif filtro_operativo == "En Migración":
                condiciones.append("mig.sucursal_id IS NOT NULL AND mig.fase_actual <> 'Producción'")
            elif filtro_operativo in ("Con Traslado / Dir. Nueva", "Con Dir. Nueva"):
                condiciones.append("s.direccion_nueva IS NOT NULL AND BTRIM(s.direccion_nueva) <> ''")

            query = f"""
                WITH
                tks AS (
                    SELECT
                        codigo_sucursal,
                        COUNT(*) FILTER (WHERE estado <> 'Cerrado') AS tickets_activos,
                        COUNT(*) AS tickets_totales,
                        MAX(actualizado_en) AS ultima_incidencia_fecha,
                        (ARRAY_AGG(titulo ORDER BY actualizado_en DESC))[1] AS ultimo_ticket_titulo
                    FROM tickets
                    WHERE codigo_sucursal IS NOT NULL
                    GROUP BY codigo_sucursal
                ),
                cnt AS (
                    SELECT codigo_sucursal, COUNT(*) AS contactos_sitio
                    FROM sucursal_contactos
                    GROUP BY codigo_sucursal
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
                    cp.nombre AS contacto_nombre,
                    COALESCE(cp.telefono, cp.contacto) AS contacto_fono,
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
                LEFT JOIN migracion_nacional mig ON mig.sucursal_id = s.id
                LEFT JOIN sucursal_contactos cp ON cp.codigo_sucursal = s.codigo AND cp.es_principal = TRUE
                LEFT JOIN tks ON tks.codigo_sucursal = s.codigo
                LEFT JOIN cnt ON cnt.codigo_sucursal = s.codigo
                WHERE {" AND ".join(condiciones)}
                ORDER BY COALESCE(tks.tickets_activos, 0) DESC, s.nombre ASC;
            """
            cur.execute(query, tuple(params))
            return [dict(r) for r in cur.fetchall()]


def obtener_detalle_360_sucursal(codigo_sucursal: str) -> dict:
    asegurar_esquema_bd()
    cod = (_limpiar_str(codigo_sucursal) or "").upper()
    if not cod:
        return {"sucursal": {}, "migracion": None, "tickets": [], "contactos": []}

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT
                    s.*,
                    cp.nombre AS contacto_nombre,
                    COALESCE(cp.telefono, cp.contacto) AS contacto_fono
                FROM sucursales s
                LEFT JOIN sucursal_contactos cp
                       ON cp.codigo_sucursal = s.codigo AND cp.es_principal = TRUE
                WHERE s.codigo = %s;
                """,
                (cod,),
            )
            suc_row = cur.fetchone()
            sucursal = dict(suc_row) if suc_row else {}

            migracion = None
            if sucursal.get("id"):
                cur.execute("SELECT * FROM migracion_nacional WHERE sucursal_id = %s;", (sucursal["id"],))
                m_row = cur.fetchone()
                if m_row:
                    migracion = dict(m_row)

            cur.execute(
                """
                SELECT *
                FROM tickets
                WHERE codigo_sucursal = %s
                ORDER BY actualizado_en DESC, id DESC
                LIMIT 15;
                """,
                (cod,),
            )
            tickets = [_serializar_ticket(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT
                    id, codigo_sucursal, nombre, es_principal,
                    COALESCE(contacto, telefono, email) AS contacto,
                    activos, fuente, ultimo_ticket_id, actualizado_en
                FROM sucursal_contactos
                WHERE codigo_sucursal = %s
                ORDER BY es_principal DESC, actualizado_en DESC, id DESC;
                """,
                (cod,),
            )
            contactos = [dict(r) for r in cur.fetchall()]

    return {"sucursal": sucursal, "migracion": migracion, "tickets": tickets, "contactos": contactos}


def obtener_auditoria_sql() -> dict:
    asegurar_esquema_bd(forzar=True)
    conteos = {}
    with get_conn() as conn:
        with conn.cursor() as cur:
            for tbl in ("sucursales", "sucursal_contactos", "migracion_nacional", "ticket_avances", "tareas"):
                cur.execute(f"SELECT COUNT(*) AS c FROM {tbl};")
                conteos[tbl] = int(cur.fetchone()["c"])

            cur.execute(
                """
                SELECT
                    COUNT(*) AS total,
                    COUNT(*) FILTER (WHERE codigo_sucursal IS NOT NULL) AS vinculados,
                    COUNT(*) FILTER (WHERE codigo_sucursal IS NULL) AS huerfanos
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
                    COALESCE(NULLIF(BTRIM(ubicacion), ''), '(Sin ubicación especificada)') AS ubicacion_reportada,
                    COUNT(*)::int AS cantidad_tickets,
                    MAX(id)::int AS ejemplo_ticket_id,
                    (ARRAY_AGG(titulo ORDER BY id DESC))[1] AS ultimo_titulo
                FROM tickets
                WHERE codigo_sucursal IS NULL
                GROUP BY 1
                ORDER BY cantidad_tickets DESC, ejemplo_ticket_id DESC
                LIMIT 25;
                """
            )
            ubicaciones_huerfanas = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT
                    codigo, nombre, comuna, region,
                    (direccion IS NULL OR BTRIM(direccion) = '') AS sin_direccion,
                    (ip_enlace IS NULL OR BTRIM(ip_enlace) = '') AS sin_ip
                FROM sucursales
                WHERE (direccion IS NULL OR BTRIM(direccion) = '')
                   OR (ip_enlace IS NULL OR BTRIM(ip_enlace) = '')
                ORDER BY sin_direccion DESC, nombre ASC
                LIMIT 50;
                """
            )
            brechas_sucursales = [dict(r) for r in cur.fetchall()]

            cur.execute(
                """
                SELECT
                    COUNT(*) FILTER (WHERE direccion IS NULL OR BTRIM(direccion) = '')::int AS total_sin_direccion,
                    COUNT(*) FILTER (WHERE ip_enlace IS NULL OR BTRIM(ip_enlace) = '')::int AS total_sin_ip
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
# TICKETS UNIFICADOS Y BITÁCORA (SOPORTE NATIVO TEXT[] + QDRANT UUID)
# ==============================================================================

def buscar_ticket_duplicado(id_gestick=None, id_econecta=None):
    """Búsqueda instantánea de duplicados usando índices B-Tree y GIN sobre casos_relacionados."""
    asegurar_esquema_bd()
    ges = _limpiar_str(id_gestick)
    eco = _limpiar_str(id_econecta)
    if not ges and not eco:
        return None

    cods = [x for x in (ges, eco) if x]
    condiciones, params = [], []
    if ges:
        condiciones.append("id_gestick = %s")
        params.append(ges)
    if eco:
        condiciones.append("id_econecta = %s")
        params.append(eco)
    condiciones.append("casos_relacionados && %s::text[]")
    params.append(cods)

    sql = f"SELECT * FROM tickets WHERE {' OR '.join(condiciones)} ORDER BY actualizado_en DESC LIMIT 1;"
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return _serializar_ticket(cur.fetchone())


def crear_ticket(datos: dict, avance_inicial: str = None) -> int:
    asegurar_esquema_bd()
    id_ges = _limpiar_str(datos.get("id_gestick"))
    id_eco = _limpiar_str(datos.get("id_econecta"))
    rel_arr = _parsear_rel_array(datos.get("casos_relacionados"), excluir=(id_ges, id_eco))

    with get_conn() as conn:
        with conn.cursor() as cur:
            # Protección idempotente frente a doble clic sobre el mismo id_gestick
            if id_ges:
                cur.execute("SELECT id FROM tickets WHERE BTRIM(id_gestick) = %s LIMIT 1;", (id_ges,))
                existente = cur.fetchone()
                if existente:
                    if avance_inicial and avance_inicial.strip():
                        cur.execute(
                            "INSERT INTO ticket_avances (ticket_id, comentario) VALUES (%s, %s);",
                            (existente["id"], avance_inicial.strip()),
                        )
                    return existente["id"]

            cod_suc = _validar_o_resolver_sucursal_cursor(
                cur,
                datos.get("codigo_sucursal"),
                ubicacion=datos.get("ubicacion"),
                titulo=datos.get("titulo"),
            )
            activos_clean = _limpiar_str(datos.get("activos"))

            cur.execute(
                """
                INSERT INTO tickets (
                    id_gestick, id_econecta, casos_relacionados, categoria, titulo,
                    descripcion, usuario_afectado, contacto_usuario, ubicacion,
                    codigo_sucursal, activos, estado, prioridad
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id;
                """,
                (
                    id_ges,
                    id_eco,
                    rel_arr,
                    _limpiar_str(datos.get("categoria")) or "Gestick",
                    (_limpiar_str(datos.get("titulo")) or "Sin título")[:200],
                    _limpiar_str(datos.get("descripcion")),
                    _limpiar_str(datos.get("usuario_afectado")),
                    _limpiar_str(datos.get("contacto_usuario")),
                    _limpiar_str(datos.get("ubicacion")),
                    cod_suc,
                    activos_clean[:298] if activos_clean else None,
                    _normalizar_estado_ticket(datos.get("estado")),
                    _normalizar_prioridad(datos.get("prioridad")),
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
                    activos=activos_clean,
                    fuente="Ticket",
                    ultimo_ticket_id=ticket_id,
                )

            return ticket_id


def crear_ticket_absorbiendo_anterior(
    datos: dict,
    ticket_anterior_id: int,
    avance_inicial: str | None = None,
) -> int:
    asegurar_esquema_bd()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM tickets WHERE id = %s;", (ticket_anterior_id,))
            ant = cur.fetchone()
            if not ant:
                return crear_ticket(datos, avance_inicial=avance_inicial)

            id_ges = _limpiar_str(datos.get("id_gestick")) or _limpiar_str(ant.get("id_gestick"))
            id_eco = _limpiar_str(datos.get("id_econecta"))

            rel_combinados = []
            for fuente in (
                datos.get("casos_relacionados"),
                ant.get("id_gestick"),
                ant.get("id_econecta"),
                ant.get("casos_relacionados"),
            ):
                for item in _parsear_rel_array(fuente, excluir=(id_ges, id_eco)):
                    if item not in rel_combinados:
                        rel_combinados.append(item)

            ubicacion = _limpiar_str(datos.get("ubicacion")) or _limpiar_str(ant.get("ubicacion"))
            cod_suc = _validar_o_resolver_sucursal_cursor(
                cur,
                datos.get("codigo_sucursal") or ant.get("codigo_sucursal"),
                ubicacion=ubicacion,
                titulo=datos.get("titulo"),
            )
            usuario = _limpiar_str(datos.get("usuario_afectado")) or _limpiar_str(ant.get("usuario_afectado"))
            contacto = _limpiar_str(datos.get("contacto_usuario")) or _limpiar_str(ant.get("contacto_usuario"))
            activos_clean = _limpiar_str(datos.get("activos")) or _limpiar_str(ant.get("activos"))

            # Libera primero id_gestick del registro antiguo para evitar choque con uq_tickets_gestick
            cur.execute("UPDATE tickets SET id_gestick = NULL WHERE id = %s;", (ticket_anterior_id,))

            cur.execute(
                """
                INSERT INTO tickets (
                    id_gestick, id_econecta, casos_relacionados, categoria, titulo,
                    descripcion, usuario_afectado, contacto_usuario, ubicacion,
                    codigo_sucursal, activos, estado, prioridad
                ) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)
                RETURNING id;
                """,
                (
                    id_ges,
                    id_eco,
                    rel_combinados,
                    _limpiar_str(datos.get("categoria")) or ant.get("categoria") or "Gestick",
                    (_limpiar_str(datos.get("titulo")) or ant.get("titulo") or "Sin título")[:200],
                    _limpiar_str(datos.get("descripcion")) or _limpiar_str(ant.get("descripcion")),
                    usuario,
                    contacto,
                    ubicacion,
                    cod_suc,
                    activos_clean[:298] if activos_clean else None,
                    _normalizar_estado_ticket(datos.get("estado")),
                    _normalizar_prioridad(datos.get("prioridad") or ant.get("prioridad")),
                ),
            )
            nuevo_id = cur.fetchone()["id"]

            cur.execute(
                "UPDATE ticket_avances SET ticket_id = %s WHERE ticket_id = %s;",
                (nuevo_id, ticket_anterior_id),
            )

            refs_prev = " · ".join(
                x for x in (
                    f"G:{ant['id_gestick']}" if ant.get("id_gestick") else None,
                    f"Ext:{ant['id_econecta']}" if ant.get("id_econecta") else None,
                )
                if x
            ) or f"interno #{ant['id']}"
            nota_hito = (
                f"🔄 [Caso retomado — Absorbe Ticket #{ant['id']} ({refs_prev} | Estado previo: {ant.get('estado')})] "
                f"Asunto previo: {ant.get('titulo')}."
            )
            if _limpiar_str(ant.get("solucion_final")):
                nota_hito += f" Cierre/solución previa registrada: {ant['solucion_final']}"

            cur.execute(
                "INSERT INTO ticket_avances (ticket_id, comentario) VALUES (%s, %s);",
                (nuevo_id, nota_hito),
            )

            if avance_inicial and avance_inicial.strip():
                cur.execute(
                    "INSERT INTO ticket_avances (ticket_id, comentario) VALUES (%s, %s);",
                    (nuevo_id, avance_inicial.strip()),
                )

            cur.execute(
                "UPDATE sucursal_contactos SET ultimo_ticket_id = %s WHERE ultimo_ticket_id = %s;",
                (nuevo_id, ticket_anterior_id),
            )
            if cod_suc and usuario:
                _upsert_contacto_cursor(
                    cur,
                    codigo_sucursal=cod_suc,
                    nombre=usuario,
                    contacto=contacto,
                    activos=activos_clean,
                    fuente="Ticket",
                    ultimo_ticket_id=nuevo_id,
                )

            cur.execute("DELETE FROM tickets WHERE id = %s;", (ticket_anterior_id,))
            return nuevo_id


def actualizar_ticket(
    ticket_id: int,
    id_gestick=None,
    id_econecta=None,
    casos_relacionados=None,
    estado=None,
    prioridad=None,
    ubicacion=None,
    activos=None,
    solucion_final=None,
):
    asegurar_esquema_bd()
    id_ges = _limpiar_str(id_gestick)
    id_eco = _limpiar_str(id_econecta)
    rel_arr = _parsear_rel_array(casos_relacionados, excluir=(id_ges, id_eco))
    activos_clean = _limpiar_str(activos)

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
                    solucion_final = %s
                WHERE id = %s;
                """,
                (
                    id_ges,
                    id_eco,
                    rel_arr,
                    _normalizar_estado_ticket(estado),
                    _normalizar_prioridad(prioridad),
                    _limpiar_str(ubicacion),
                    activos_clean[:298] if activos_clean else None,
                    _limpiar_str(solucion_final),
                    ticket_id,
                ),
            )


def programar_seguimiento_ticket(ticket_id: int, fecha_seguimiento, nota_bitacora: str | None = None) -> None:
    asegurar_esquema_bd()
    dt_val = _normalizar_timestamp_sql(fecha_seguimiento)
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE tickets SET proximo_seguimiento = %s WHERE id = %s;", (dt_val, ticket_id))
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
    asegurar_esquema_bd()
    id_ges = _limpiar_str(id_gestick)
    id_eco = _limpiar_str(id_econecta)
    rel_arr = _parsear_rel_array(casos_relacionados, excluir=(id_ges, id_eco))
    activos_clean = _limpiar_str(activos)

    with get_conn() as conn:
        with conn.cursor() as cur:
            cod_auto = _validar_o_resolver_sucursal_cursor(cur, None, ubicacion=ubicacion) if ubicacion else None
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
                    {sql_seg}
                WHERE id = %s;
                """,
                (
                    _limpiar_str(categoria) or "Gestick",
                    id_ges,
                    id_eco,
                    rel_arr,
                    _normalizar_estado_ticket(estado),
                    _normalizar_prioridad(prioridad),
                    _limpiar_str(ubicacion),
                    cod_auto,
                    activos_clean[:298] if activos_clean else None,
                    _limpiar_str(solucion_final),
                    ticket_id,
                ),
            )


def vincular_qdrant_ticket(ticket_id: int, point_id: str | None) -> None:
    """Guarda o limpia el UUID exacto del vector de solución en Qdrant asociado al ticket."""
    asegurar_esquema_bd()
    val_uuid = None
    if point_id:
        try:
            val_uuid = str(uuid.UUID(str(point_id).strip()))
        except ValueError:
            val_uuid = None
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE tickets SET qdrant_point_id = %s WHERE id = %s;", (val_uuid, ticket_id))


def obtener_qdrant_point_ticket(ticket_id: int) -> str | None:
    asegurar_esquema_bd()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT qdrant_point_id FROM tickets WHERE id = %s;", (ticket_id,))
            fila = cur.fetchone()
            return str(fila["qdrant_point_id"]) if fila and fila.get("qdrant_point_id") else None


def agregar_avance_ticket(ticket_id: int, comentario: str):
    asegurar_esquema_bd()
    if not comentario or not comentario.strip():
        return
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "INSERT INTO ticket_avances (ticket_id, comentario) VALUES (%s, %s);",
                (ticket_id, comentario.strip()),
            )
            cur.execute("UPDATE tickets SET actualizado_en = CURRENT_TIMESTAMP WHERE id = %s;", (ticket_id,))


def get_avances_ticket(ticket_id: int) -> list:
    asegurar_esquema_bd()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT * FROM ticket_avances WHERE ticket_id = %s ORDER BY creado_en DESC, id DESC;",
                (ticket_id,),
            )
            return [dict(r) for r in cur.fetchall()]


def editar_avance_ticket(avance_id: int, nuevo_comentario: str) -> None:
    asegurar_esquema_bd()
    if not nuevo_comentario or not nuevo_comentario.strip():
        return
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("UPDATE ticket_avances SET comentario = %s WHERE id = %s;", (nuevo_comentario.strip(), avance_id))


def eliminar_avance_ticket(avance_id: int) -> None:
    asegurar_esquema_bd()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM ticket_avances WHERE id = %s;", (avance_id,))


def listar_tickets(estados=None, categoria=None, busqueda="") -> list:
    asegurar_esquema_bd()
    condiciones, params = [], []
    if estados:
        condiciones.append("estado = ANY(%s)")
        params.append(list(estados))
    if categoria and categoria != "Todas":
        condiciones.append("categoria = %s")
        params.append(categoria)
    if busqueda and busqueda.strip():
        q = busqueda.strip()
        like = f"%{q}%"
        condiciones.append(
            """(
                COALESCE(id_gestick, '') ILIKE %s OR
                COALESCE(id_econecta, '') ILIKE %s OR
                %s = ANY(casos_relacionados) OR
                array_to_string(casos_relacionados, ',') ILIKE %s OR
                titulo ILIKE %s OR
                COALESCE(usuario_afectado, '') ILIKE %s OR
                COALESCE(ubicacion, '') ILIKE %s OR
                COALESCE(activos, '') ILIKE %s OR
                COALESCE(codigo_sucursal, '') ILIKE %s
            )"""
        )
        params.extend([like, like, q, like, like, like, like, like, like])

    where = ("WHERE " + " AND ".join(condiciones)) if condiciones else ""
    sql = f"SELECT * FROM tickets {where} ORDER BY actualizado_en DESC, id DESC;"
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return [_serializar_ticket(r) for r in cur.fetchall()]


def aplicar_avance_inteligente(ticket_id: int, cambios: dict, comentario_limpio: str) -> list:
    asegurar_esquema_bd()
    campos_modificados = []
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM tickets WHERE id = %s;", (ticket_id,))
            actual = cur.fetchone()
            if not actual:
                return []

            id_ges = actual["id_gestick"]
            id_eco = actual["id_econecta"]
            rel_lista = list(actual.get("casos_relacionados") or [])

            nuevo_eco = _limpiar_str(cambios.get("id_econecta"))
            if nuevo_eco and nuevo_eco != id_eco:
                if not id_eco:
                    id_eco = nuevo_eco
                    campos_modificados.append(f"Econecta → {nuevo_eco}")
                elif nuevo_eco not in rel_lista:
                    rel_lista.append(nuevo_eco)
                    campos_modificados.append(f"Relacionado → {nuevo_eco}")

            nuevo_ges = _limpiar_str(cambios.get("id_gestick"))
            if nuevo_ges and nuevo_ges != id_ges:
                cur.execute(
                    "SELECT 1 FROM tickets WHERE BTRIM(id_gestick) = %s AND id <> %s LIMIT 1;",
                    (nuevo_ges, ticket_id),
                )
                existe_otro = cur.fetchone() is not None
                if not id_ges and not existe_otro:
                    id_ges = nuevo_ges
                    campos_modificados.append(f"Gestick → {nuevo_ges}")
                elif nuevo_ges not in rel_lista:
                    rel_lista.append(nuevo_ges)
                    campos_modificados.append(f"Relacionado → {nuevo_ges}")

            for extra in _parsear_rel_array(cambios.get("casos_relacionados"), excluir=(id_ges, id_eco)):
                if extra not in rel_lista:
                    rel_lista.append(extra)

            ubicacion_nueva = _limpiar_str(cambios.get("ubicacion"))
            ubicacion = ubicacion_nueva or actual["ubicacion"]
            if ubicacion_nueva and ubicacion_nueva != actual["ubicacion"]:
                campos_modificados.append("Ubicación")

            cod_resuelto = _validar_o_resolver_sucursal_cursor(
                cur,
                cambios.get("codigo_sucursal"),
                ubicacion=ubicacion if not actual.get("codigo_sucursal") else None,
            )
            cod_suc = cod_resuelto or actual["codigo_sucursal"]
            if cod_suc and cod_suc != actual["codigo_sucursal"]:
                campos_modificados.append(f"MINSAL → {cod_suc}")

            activos_nuevos = _limpiar_str(cambios.get("activos"))
            activos = (activos_nuevos[:298] if activos_nuevos else None) or actual["activos"]
            if activos_nuevos and activos != actual["activos"]:
                campos_modificados.append("Activos")

            estado = _normalizar_estado_ticket(cambios.get("estado"), default=actual["estado"])
            if actual["estado"] == "Cerrado" and estado != "Cerrado":
                estado = "Cerrado"
            elif estado != actual["estado"]:
                campos_modificados.append(f"Estado → {estado}")

            sol_nueva = _limpiar_str(cambios.get("solucion_final"))
            solucion = sol_nueva or actual["solucion_final"]
            if sol_nueva and sol_nueva != actual["solucion_final"]:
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
                    solucion_final = %s
                WHERE id = %s;
                """,
                (id_ges, id_eco, rel_lista, cod_suc, ubicacion, activos, estado, solucion, ticket_id),
            )

            if comentario_limpio and comentario_limpio.strip():
                cur.execute(
                    "INSERT INTO ticket_avances (ticket_id, comentario) VALUES (%s, %s);",
                    (ticket_id, comentario_limpio.strip()),
                )

            if cod_suc and _limpiar_str(actual.get("usuario_afectado")):
                _upsert_contacto_cursor(
                    cur,
                    codigo_sucursal=cod_suc,
                    nombre=actual["usuario_afectado"],
                    contacto=actual.get("contacto_usuario"),
                    activos=activos,
                    fuente="Ticket",
                    ultimo_ticket_id=ticket_id,
                )

    return campos_modificados


def vincular_caso_en_ticket_padre(
    ticket_padre_id: int,
    nuevo_gestick: str | None = None,
    nuevo_econecta: str | None = None,
    nota_adicional: str = "",
) -> None:
    asegurar_esquema_bd()
    ges_clean = _limpiar_str(nuevo_gestick)
    eco_clean = _limpiar_str(nuevo_econecta)

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM tickets WHERE id = %s;", (ticket_padre_id,))
            padre = cur.fetchone()
            if not padre:
                return

            id_ges = padre["id_gestick"]
            id_eco = padre["id_econecta"]
            rel_lista = list(padre.get("casos_relacionados") or [])

            if ges_clean and ges_clean != id_ges and ges_clean not in rel_lista:
                cur.execute(
                    "SELECT 1 FROM tickets WHERE BTRIM(id_gestick) = %s AND id <> %s LIMIT 1;",
                    (ges_clean, ticket_padre_id),
                )
                if not id_ges and cur.fetchone() is None:
                    id_ges = ges_clean
                else:
                    rel_lista.append(ges_clean)

            if eco_clean and eco_clean != id_eco and eco_clean not in rel_lista:
                if not id_eco:
                    id_eco = eco_clean
                else:
                    rel_lista.append(eco_clean)

            cur.execute(
                """
                UPDATE tickets
                SET id_gestick = %s,
                    id_econecta = %s,
                    casos_relacionados = %s
                WHERE id = %s;
                """,
                (id_ges, id_eco, rel_lista, ticket_padre_id),
            )
            if nota_adicional and nota_adicional.strip():
                cur.execute(
                    "INSERT INTO ticket_avances (ticket_id, comentario) VALUES (%s, %s);",
                    (ticket_padre_id, nota_adicional.strip()),
                )


def fusionar_tickets_existentes(ticket_padre_id: int, ticket_duplicado_id: int) -> bool:
    if ticket_padre_id == ticket_duplicado_id:
        return False

    asegurar_esquema_bd()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("SELECT * FROM tickets WHERE id = %s;", (ticket_padre_id,))
            padre = cur.fetchone()
            cur.execute("SELECT * FROM tickets WHERE id = %s;", (ticket_duplicado_id,))
            dup = cur.fetchone()
            if not padre or not dup:
                return False

            # Libera primero id_gestick del duplicado para respetar uq_tickets_gestick
            cur.execute("UPDATE tickets SET id_gestick = NULL WHERE id = %s;", (ticket_duplicado_id,))

            id_ges = padre["id_gestick"] or dup.get("id_gestick")
            id_eco = padre["id_econecta"] or dup.get("id_econecta")
            rel_lista = list(padre.get("casos_relacionados") or [])

            for cand in [dup.get("id_gestick"), dup.get("id_econecta")] + list(dup.get("casos_relacionados") or []):
                c_val = _limpiar_str(cand)
                if c_val and c_val not in (id_ges, id_eco) and c_val not in rel_lista:
                    rel_lista.append(c_val)

            cod_suc = padre.get("codigo_sucursal") or dup.get("codigo_sucursal")
            ubicacion = padre.get("ubicacion") or dup.get("ubicacion")
            usuario = padre.get("usuario_afectado") or dup.get("usuario_afectado")
            contacto = padre.get("contacto_usuario") or dup.get("contacto_usuario")

            activos_comb = padre.get("activos") or ""
            if dup.get("activos") and dup["activos"].lower() not in activos_comb.lower():
                activos_comb = f"{activos_comb} | {dup['activos']}".strip(" |")

            cur.execute(
                """
                UPDATE tickets SET
                    id_gestick = %s,
                    id_econecta = %s,
                    casos_relacionados = %s,
                    codigo_sucursal = %s,
                    ubicacion = %s,
                    usuario_afectado = %s,
                    contacto_usuario = %s,
                    activos = %s
                WHERE id = %s;
                """,
                (
                    id_ges,
                    id_eco,
                    rel_lista,
                    cod_suc,
                    ubicacion,
                    usuario,
                    contacto,
                    activos_comb[:295] if activos_comb else None,
                    ticket_padre_id,
                ),
            )

            cur.execute(
                "UPDATE ticket_avances SET ticket_id = %s WHERE ticket_id = %s;",
                (ticket_padre_id, ticket_duplicado_id),
            )

            ref_dup = dup.get("id_gestick") or dup.get("id_econecta") or f"interno #{dup['id']}"
            sol_prev = f" | Cierre previo: {dup['solucion_final']}" if _limpiar_str(dup.get("solucion_final")) else ""
            nota_fusion = (
                f"🔄 [Ticket #{dup['id']} ({ref_dup} · {dup.get('estado')}) absorbido] "
                f"Reportado por: {dup.get('usuario_afectado') or '-'} ({dup.get('contacto_usuario') or '-'}). "
                f"Detalle: {dup.get('descripcion') or dup.get('titulo')}{sol_prev}"
            )
            cur.execute(
                "INSERT INTO ticket_avances (ticket_id, comentario) VALUES (%s, %s);",
                (ticket_padre_id, nota_fusion),
            )

            cur.execute(
                "UPDATE sucursal_contactos SET ultimo_ticket_id = %s WHERE ultimo_ticket_id = %s;",
                (ticket_padre_id, ticket_duplicado_id),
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


def buscar_tickets_similares(
    ubicacion: str | None = None,
    codigo_sucursal: str | None = None,
    activos: str | None = None,
    usuario_afectado: str | None = None,
    referencias: str | None = None,
    limite: int = 4,
) -> dict:
    asegurar_esquema_bd()
    conds_especificas, params_esp = [], []
    conds_ubicacion, params_ubi = [], []

    refs_lista = [r for r in _parsear_rel_array(referencias) if len(r) >= 5][:4]
    if refs_lista:
        conds_especificas.append(
            "(id_gestick = ANY(%s) OR id_econecta = ANY(%s) OR casos_relacionados && %s::text[])"
        )
        params_esp.extend([refs_lista, refs_lista, refs_lista])

    if activos and len(activos.strip()) >= 4:
        primer_bloque = activos.strip().split("|")[0]
        token_activo = re.sub(r"(?i)^(anexos?|ip|mac|modelo)\s*:?\s*", "", primer_bloque).split(",")[0].strip()
        if len(token_activo) >= 4:
            conds_especificas.append("COALESCE(activos, '') ILIKE %s")
            params_esp.append(f"%{token_activo}%")

    if usuario_afectado:
        nom_base = re.sub(r"\(.*?\)", "", usuario_afectado).strip()
        if len(nom_base) >= 5:
            conds_especificas.append("COALESCE(usuario_afectado, '') ILIKE %s")
            params_esp.append(f"%{nom_base}%")

    if codigo_sucursal and codigo_sucursal.strip():
        conds_ubicacion.append("codigo_sucursal = %s")
        params_ubi.append(codigo_sucursal.strip().upper())

    if ubicacion and len(ubicacion.strip()) >= 4:
        ubi_clean = ubicacion.strip()
        if ubi_clean.upper() not in {"SANTIAGO", "CHILE", "FONASA", "NIVEL CENTRAL"}:
            calle_num = re.match(r"^([A-Za-zÁÉÍÓÚÑáéíóúñ\s\.]+\d+)", ubi_clean)
            token_ubi = calle_num.group(1).strip() if calle_num else ubi_clean
            conds_ubicacion.append("COALESCE(ubicacion, '') ILIKE %s")
            params_ubi.append(f"%{token_ubi}%")

    antecedentes = []
    vistos_ids = set()

    with get_conn() as conn:
        with conn.cursor() as cur:
            if conds_especificas:
                cur.execute(
                    f"""
                    SELECT * FROM tickets
                    WHERE {' OR '.join(conds_especificas)}
                    ORDER BY actualizado_en DESC
                    LIMIT %s;
                    """,
                    params_esp + [limite],
                )
                for r in cur.fetchall():
                    d = _serializar_ticket(r)
                    antecedentes.append(d)
                    vistos_ids.add(d["id"])

            if conds_ubicacion and len(antecedentes) < limite:
                cur.execute(
                    f"""
                    SELECT * FROM tickets
                    WHERE ({' OR '.join(conds_ubicacion)}) AND estado <> 'Cerrado'
                    ORDER BY actualizado_en DESC
                    LIMIT %s;
                    """,
                    params_ubi + [limite],
                )
                for r in cur.fetchall():
                    if r["id"] not in vistos_ids and len(antecedentes) < limite:
                        d = _serializar_ticket(r)
                        antecedentes.append(d)
                        vistos_ids.add(d["id"])

            todas_conds = conds_especificas + conds_ubicacion
            todos_params = params_esp + params_ubi
            cerrados_res = []
            if todas_conds:
                cur.execute(
                    f"""
                    SELECT * FROM tickets
                    WHERE ({' OR '.join(todas_conds)})
                      AND estado = 'Cerrado'
                      AND COALESCE(solucion_final, '') <> ''
                    ORDER BY actualizado_en DESC
                    LIMIT %s;
                    """,
                    todos_params + [limite],
                )
                cerrados_res = [_serializar_ticket(r) for r in cur.fetchall() if r["id"] not in vistos_ids]

    activos_res = [t for t in antecedentes if t.get("estado") != "Cerrado"]
    return {"antecedentes": antecedentes, "activos": activos_res, "cerrados": cerrados_res}


# ==============================================================================
# MIGRACIÓN NACIONAL (RELACIÓN ESTRICTA 1:1 CON UPSERT ATÓMICO)
# ==============================================================================

def registrar_avance_migracion(
    codigo_sucursal,
    nombre_sucursal,
    fase_actual=None,
    fecha_visita=None,
    estado_visita="Tentativa",
    observaciones=None,
    direccion=None,
    contacto_nombre=None,
    contacto_fono=None,
    notas_extra=None,
):
    asegurar_esquema_bd()
    dt_visita = _normalizar_timestamp_sql(fecha_visita)
    obs_limpia = _limpiar_str(observaciones)
    fecha_str_raw = _limpiar_str(fecha_visita)

    if fecha_str_raw and dt_visita is None:
        nota_fecha = f"Fecha informada: {fecha_str_raw}"
        obs_limpia = f"{nota_fecha} | {obs_limpia}" if obs_limpia else nota_fecha

    sucursal_id = upsert_sucursal(
        codigo=codigo_sucursal,
        nombre=nombre_sucursal,
        direccion=direccion,
        contacto_nombre=contacto_nombre,
        contacto_fono=contacto_fono,
        notas_extra=notas_extra,
    )
    if not sucursal_id:
        return

    fase_clean = _normalizar_fase_mig(fase_actual)
    est_clean = _normalizar_estado_visita(estado_visita)

    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(
                """
                INSERT INTO migracion_nacional (
                    sucursal_id, fase_actual, fecha_visita, estado_visita, observaciones
                )
                VALUES (%s, %s, %s, %s, %s)
                ON CONFLICT (sucursal_id) DO UPDATE SET
                    fase_actual = CASE WHEN %s IS NOT NULL THEN %s ELSE migracion_nacional.fase_actual END,
                    fecha_visita = COALESCE(EXCLUDED.fecha_visita, migracion_nacional.fecha_visita),
                    estado_visita = CASE WHEN %s IS NOT NULL THEN %s ELSE migracion_nacional.estado_visita END,
                    observaciones = COALESCE(EXCLUDED.observaciones, migracion_nacional.observaciones);
                """,
                (
                    sucursal_id,
                    fase_clean or "Factibilidad Técnica",
                    dt_visita,
                    est_clean or "Tentativa",
                    obs_limpia,
                    fase_clean,
                    fase_clean,
                    est_clean,
                    est_clean,
                ),
            )


def get_migracion():
    asegurar_esquema_bd()
    sql = """
        SELECT
            m.id, s.codigo, s.nombre AS sucursal, s.comuna, s.region,
            s.direccion, s.direccion_nueva,
            m.fase_actual, m.fecha_visita, m.estado_visita, m.observaciones,
            cp.nombre AS contacto_nombre,
            COALESCE(cp.telefono, cp.contacto) AS contacto_fono,
            m.actualizado_en
        FROM migracion_nacional m
        JOIN sucursales s ON m.sucursal_id = s.id
        LEFT JOIN sucursal_contactos cp ON cp.codigo_sucursal = s.codigo AND cp.es_principal = TRUE
        ORDER BY m.fecha_visita ASC NULLS LAST, s.nombre ASC;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql)
            return [dict(r) for r in cur.fetchall()]


# ==============================================================================
# TAREAS Y ENCARGOS DE JEFATURA / INGENIERÍA
# ==============================================================================

def agregar_tarea(
    titulo,
    categoria="Jefatura / Ingeniería",
    descripcion="",
    fecha_limite=None,
    proyecto=None,
    prioridad="Media",
    codigo_sucursal=None,
):
    asegurar_esquema_bd()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cod_valido = _validar_o_resolver_sucursal_cursor(cur, codigo_sucursal) if codigo_sucursal else None
            cur.execute(
                """
                INSERT INTO tareas (
                    categoria, proyecto, prioridad, titulo, descripcion, codigo_sucursal, fecha_limite
                )
                VALUES (%s, %s, %s, %s, %s, %s, %s) RETURNING id;
                """,
                (
                    _limpiar_str(categoria) or "Jefatura / Ingeniería",
                    _limpiar_str(proyecto),
                    _normalizar_prioridad(prioridad),
                    titulo.strip()[:200],
                    _limpiar_str(descripcion),
                    cod_valido,
                    fecha_limite,
                ),
            )
            return cur.fetchone()["id"]


def get_tareas(categoria=None, incluir_completadas=True):
    asegurar_esquema_bd()
    condiciones, params = [], []
    if categoria and categoria != "Todas":
        condiciones.append("categoria = %s")
        params.append(categoria)
    if not incluir_completadas:
        condiciones.append("estado <> 'Completada'")

    where = ("WHERE " + " AND ".join(condiciones)) if condiciones else ""
    sql = f"""
        SELECT * FROM tareas
        {where}
        ORDER BY (estado = 'Completada') ASC, fecha_limite ASC NULLS LAST, id DESC;
    """
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return [dict(r) for r in cur.fetchall()]


def actualizar_tarea(
    tarea_id: int,
    estado: str | None = None,
    titulo: str | None = None,
    descripcion: str | None = None,
    proyecto: str | None = None,
    prioridad: str | None = None,
    fecha_limite=None,
) -> None:
    asegurar_esquema_bd()
    with get_conn() as conn:
        with conn.cursor() as cur:
            if titulo is None:
                est_ok = _normalizar_estado_tarea(estado) if estado else None
                cur.execute("UPDATE tareas SET estado = COALESCE(%s, estado) WHERE id = %s;", (est_ok, tarea_id))
            else:
                cur.execute(
                    """
                    UPDATE tareas SET
                        titulo = %s,
                        descripcion = %s,
                        proyecto = %s,
                        prioridad = %s,
                        estado = %s,
                        fecha_limite = %s
                    WHERE id = %s;
                    """,
                    (
                        titulo.strip()[:200],
                        _limpiar_str(descripcion),
                        _limpiar_str(proyecto),
                        _normalizar_prioridad(prioridad),
                        _normalizar_estado_tarea(estado),
                        fecha_limite,
                        tarea_id,
                    ),
                )


def eliminar_tarea(tarea_id: int) -> None:
    asegurar_esquema_bd()
    with get_conn() as conn:
        with conn.cursor() as cur:
            cur.execute("DELETE FROM tareas WHERE id = %s;", (tarea_id,))


# ==============================================================================
# MOTOR DE CONTEXTO POR GRAFO RELACIONAL (SECRETARIA SIN TIMEOUTS EN CPU)
# ==============================================================================

def construir_contexto_relacional_secretaria(pregunta: str) -> dict:
    """
    Resuelve intención y navega por llaves foráneas desde los nodos ancla (0 consultas N+1,
    0 volcados por defecto de tablas enteras).
    """
    asegurar_esquema_bd()
    texto = (pregunta or "").strip()
    p_low = texto.lower()
    es_pregunta = "?" in texto or bool(
        re.match(r"(?i)^(qu[eé]|c[oó]mo|cu[aá]l|cu[aá]les|cu[aá]ndo|d[oó]nde|qui[eé]n|hay|dime|mu[eé]strame|resumen)\b", texto)
    )

    cods_minsal = [c.upper() for c in dict.fromkeys(re.findall(r"\b\d{7,8}-\d{3}\b", texto))]
    gesticks = list(dict.fromkeys(re.findall(r"\b6\d{5}\b", texto)))
    cods_prov = list(dict.fromkeys(re.findall(r"\b2[3-9](?:0[1-9]|1[0-2])-\d{4}\b|\bINC-?\d{6,9}\b", texto, flags=re.IGNORECASE)))
    ids_internos = [int(m) for m in re.findall(r"(?:^|\s)#(\d{1,5})\b", texto)]

    es_encargo_nuevo = bool(
        not es_pregunta
        and not cods_minsal
        and not gesticks
        and not cods_prov
        and re.search(
            r"(?i)\b(me\s+(?:solicitaron|pidieron|encargaron)|anota(?:r)?\s+(?:tarea|encargo|proyecto|pendiente)|nuevo\s+(?:encargo|proyecto)|recu[eé]rdame)\b",
            texto,
        )
    )

    bloques = []
    fuentes = {"sucursales": [], "tickets": [], "tareas": []}

    with get_conn() as conn:
        with conn.cursor() as cur:
            # VÍA RÁPIDA 1: Dictado de nuevo encargo/proyecto -> 0 carga innecesaria
            if es_encargo_nuevo:
                cur.execute(
                    "SELECT id, titulo, proyecto, estado FROM tareas WHERE estado <> 'Completada' ORDER BY id DESC LIMIT 6;"
                )
                tareas_act = cur.fetchall()
                for ta in tareas_act:
                    proy = f" [{ta['proyecto']}]" if ta.get("proyecto") else ""
                    bloques.append(f'<tarea_existente id="#{ta["id"]}" estado="{ta["estado"]}">{ta["titulo"]}{proy}</tarea_existente>')
                    fuentes["tareas"].append(f"#{ta['id']} {ta['titulo'][:30]}")
                return {
                    "modo": "encargo_nuevo",
                    "usar_qdrant": False,
                    "contexto_sql": "\n".join(bloques) if bloques else "Sin encargos previos.",
                    "fuentes": fuentes,
                }

            tokens = _extraer_tokens_busqueda(texto, max_tokens=6)

            # VÍA 2: NODO ANCLA TICKETS (1 sola query con LATERAL avances + JOIN sucursal dueña)
            conds_tk, params_tk = [], []
            cods_exactos_tk = gesticks + [
                (f"INC-{re.sub(r'(?i)^inc-?0*', '', c)}" if c.upper().startswith("INC") else c)
                for c in cods_prov
            ]
            if ids_internos:
                conds_tk.append("t.id = ANY(%s)")
                params_tk.append(ids_internos)
            if cods_exactos_tk:
                conds_tk.append(
                    "(t.id_gestick = ANY(%s) OR t.id_econecta = ANY(%s) OR t.casos_relacionados && %s::text[])"
                )
                params_tk.extend([cods_exactos_tk, cods_exactos_tk, cods_exactos_tk])

            score_exprs_tk, score_params_tk = [], []
            for tok in tokens:
                lk = f"%{tok}%"
                score_exprs_tk.append(
                    """(CASE WHEN
                        COALESCE(t.id_gestick, '') ILIKE %s OR
                        COALESCE(t.id_econecta, '') ILIKE %s OR
                        array_to_string(t.casos_relacionados, ',') ILIKE %s OR
                        t.titulo ILIKE %s OR
                        COALESCE(t.usuario_afectado, '') ILIKE %s OR
                        COALESCE(t.ubicacion, '') ILIKE %s OR
                        COALESCE(t.activos, '') ILIKE %s OR
                        COALESCE(t.codigo_sucursal, '') ILIKE %s
                    THEN 1 ELSE 0 END)"""
                )
                score_params_tk.extend([lk] * 8)

            tickets_hallados = []
            if conds_tk or score_exprs_tk:
                suma_score_tk = " + ".join(score_exprs_tk) if score_exprs_tk else "0"
                where_partes_tk = list(conds_tk)
                if score_exprs_tk:
                    where_partes_tk.append(f"({suma_score_tk}) > 0")

                cur.execute(
                    f"""
                    SELECT
                        t.*,
                        ({suma_score_tk}) AS relevancia,
                        s.nombre AS suc_nombre,
                        s.direccion AS suc_direccion,
                        s.ip_enlace AS suc_ip,
                        av.ultimos_avances
                    FROM tickets t
                    LEFT JOIN sucursales s ON s.codigo = t.codigo_sucursal
                    LEFT JOIN LATERAL (
                        SELECT string_agg(
                            '[' || to_char(ta.creado_en, 'DD/MM HH24:MI') || '] ' || ta.comentario,
                            ' // ' ORDER BY ta.creado_en DESC, ta.id DESC
                        ) AS ultimos_avances
                        FROM (
                            SELECT creado_en, id, comentario
                            FROM ticket_avances
                            WHERE ticket_id = t.id
                            ORDER BY creado_en DESC, id DESC
                            LIMIT 2
                        ) ta
                    ) av ON TRUE
                    WHERE {' OR '.join(where_partes_tk)}
                    ORDER BY relevancia DESC, (t.estado = 'Cerrado') ASC, t.actualizado_en DESC
                    LIMIT 4;
                    """,
                    score_params_tk + params_tk + (score_params_tk if score_exprs_tk else []),
                )
                tickets_hallados = cur.fetchall()

            cods_suc_desde_tickets = [
                r["codigo_sucursal"] for r in tickets_hallados if r.get("codigo_sucursal")
            ]

            # VÍA 3: NODO ANCLA SUCURSALES (1 sola query con JOIN migración + LATERAL contactos + LATERAL tickets)
            conds_suc, params_suc = [], []
            cods_ancla_suc = list(dict.fromkeys(cods_minsal + cods_suc_desde_tickets))
            if cods_ancla_suc:
                conds_suc.append("s.codigo = ANY(%s)")
                params_suc.append(cods_ancla_suc)

            score_exprs_suc, score_params_suc = [], []
            for tok in tokens:
                lk = f"%{tok}%"
                score_exprs_suc.append(
                    """(CASE WHEN
                        s.codigo ILIKE %s OR
                        s.nombre ILIKE %s OR
                        COALESCE(s.comuna, '') ILIKE %s OR
                        COALESCE(s.direccion, '') ILIKE %s OR
                        COALESCE(s.direccion_nueva, '') ILIKE %s OR
                        COALESCE(s.notas_extra, '') ILIKE %s OR
                        EXISTS (
                            SELECT 1 FROM sucursal_contactos sc
                            WHERE sc.codigo_sucursal = s.codigo AND sc.nombre ILIKE %s
                        )
                    THEN 1 ELSE 0 END)"""
                )
                score_params_suc.extend([lk] * 7)

            sucs_halladas = []
            if conds_suc or score_exprs_suc:
                suma_score_suc = " + ".join(score_exprs_suc) if score_exprs_suc else "0"
                where_partes_suc = list(conds_suc)
                if score_exprs_suc:
                    where_partes_suc.append(f"({suma_score_suc}) > 0")

                cur.execute(
                    f"""
                    SELECT
                        s.*,
                        ({suma_score_suc}) AS relevancia,
                        m.fase_actual, m.fecha_visita, m.estado_visita, m.observaciones AS mig_obs,
                        cnt.contactos_resumen,
                        tks.tickets_resumen
                    FROM sucursales s
                    LEFT JOIN migracion_nacional m ON m.sucursal_id = s.id
                    LEFT JOIN LATERAL (
                        SELECT string_agg(
                            (CASE WHEN sc.es_principal THEN '★ ' ELSE '' END) || sc.nombre ||
                            COALESCE(' (' || COALESCE(sc.contacto, sc.telefono, sc.email) || ')', ''),
                            '; ' ORDER BY sc.es_principal DESC, sc.id DESC
                        ) AS contactos_resumen
                        FROM (
                            SELECT nombre, es_principal, contacto, telefono, email, id
                            FROM sucursal_contactos
                            WHERE codigo_sucursal = s.codigo
                            ORDER BY es_principal DESC, actualizado_en DESC
                            LIMIT 4
                        ) sc
                    ) cnt ON TRUE
                    LEFT JOIN LATERAL (
                        SELECT string_agg(
                            '#' || tk.id || ' [' || tk.estado || '] ' || COALESCE(tk.id_gestick, tk.id_econecta, 's/n') || ': ' || tk.titulo,
                            ' // ' ORDER BY tk.actualizado_en DESC
                        ) AS tickets_resumen
                        FROM (
                            SELECT id, estado, id_gestick, id_econecta, titulo, actualizado_en
                            FROM tickets
                            WHERE codigo_sucursal = s.codigo
                            ORDER BY (estado = 'Cerrado') ASC, actualizado_en DESC
                            LIMIT 3
                        ) tk
                    ) tks ON TRUE
                    WHERE {' OR '.join(where_partes_suc)}
                    ORDER BY relevancia DESC, s.actualizado_en DESC
                    LIMIT 3;
                    """,
                    score_params_suc + params_suc + (score_exprs_suc if score_exprs_suc else []),
                )
                filas_s = cur.fetchall()
                if filas_s:
                    max_rel = max(int(r.get("relevancia") or 0) for r in filas_s)
                    sucs_halladas = [
                        r for r in filas_s
                        if r["codigo"] in cods_ancla_suc or int(r.get("relevancia") or 0) >= max(1, max_rel)
                    ]

            # Formatear sucursales ancla encontradas
            for s in sucs_halladas:
                vis = (
                    s["fecha_visita"].strftime("%Y-%m-%d %H:%M")
                    if isinstance(s.get("fecha_visita"), datetime)
                    else (s.get("fecha_visita") or "Sin fecha")
                )
                dir_txt = s.get("direccion") or "Sin dirección"
                if s.get("direccion_nueva"):
                    dir_txt += f" | Traslado: {s['direccion_nueva']}"
                mig_txt = (
                    f"{s['fase_actual']} (Visita: {vis} · {s.get('estado_visita') or '-'} · Obs: {s.get('mig_obs') or '-'})"
                    if s.get("fase_actual")
                    else "Sin migración activa"
                )
                bloques.append(
                    f'<sucursal codigo="{s["codigo"]}" nombre="{s["nombre"]}">\n'
                    f'  Territorio: {" / ".join(x for x in (s.get("comuna"), s.get("region")) if x) or "-"} | Direccion: {dir_txt}\n'
                    f'  IP_Enlace: {s.get("ip_enlace") or "Sin registro"} | Contactos: {s.get("contactos_resumen") or "Sin contactos"}\n'
                    f'  Migracion: {mig_txt}\n'
                    f'  Tickets_Sede: {s.get("tickets_resumen") or "Sin tickets"}\n'
                    f'  Notas_y_Alias: {str(s.get("notas_extra") or "Ninguna")[:450]}\n'
                    f"</sucursal>"
                )
                fuentes["sucursales"].append(f"{s['codigo']} ({s['nombre']})")

            # Formatear tickets ancla encontrados
            for t in tickets_hallados:
                t_ser = _serializar_ticket(t)
                seg_txt = (
                    t["proximo_seguimiento"].strftime("%d/%m %H:%M")
                    if isinstance(t.get("proximo_seguimiento"), datetime)
                    else "-"
                )
                suc_info = (
                    f"{t['codigo_sucursal']} ({t['suc_nombre']} · IP {t.get('suc_ip') or '-'})"
                    if t.get("codigo_sucursal")
                    else (t.get("ubicacion") or "-")
                )
                bloques.append(
                    f'<ticket id="#{t["id"]}" gestick="{t.get("id_gestick") or "-"}" '
                    f'externo="{t.get("id_econecta") or "-"}" relacionados="{t_ser.get("casos_relacionados") or "-"}" '
                    f'estado="{t.get("estado")}">\n'
                    f'  Titulo: {t.get("titulo")} | Ubicacion_Sucursal: {suc_info}\n'
                    f'  Usuario: {t.get("usuario_afectado") or "-"} ({t.get("contacto_usuario") or "-"})\n'
                    f'  Activos: {t.get("activos") or "-"} | Seguimiento: {seg_txt}\n'
                    f'  Ultimos_Avances: {str(t.get("ultimos_avances") or "Sin avances")[:360]}\n'
                    f'  Solucion: {str(t.get("solucion_final") or "Pendiente")[:240]}\n'
                    f"</ticket>"
                )
                fuentes["tickets"].append(f"#{t['id']} ({t.get('id_gestick') or t.get('id_econecta') or t['categoria']})")

            # VÍA 4: PANORAMAS GENERALES (solo si la pregunta pide listados globales y no hubo ancla puntual)
            pide_pan_tickets = bool(re.search(r"\b(tickets?|casos?|bandeja|esperando|entel|terceros?|abiertos?|vencidos?)\b", p_low))
            pide_pan_mig = bool(re.search(r"\b(migraci[oó]n|factibilidad|instalaci[oó]n\s+fo|visitas?)\b", p_low))
            pide_pan_tareas = bool(re.search(r"\b(tareas?|encargos?|proyectos?|jefatura|pendientes?|librenms)\b", p_low))

            if pide_pan_tickets and not tickets_hallados:
                filtro_tercero = "AND estado = 'Esperando Tercero'" if ("tercero" in p_low or "entel" in p_low) else "AND estado <> 'Cerrado'"
                cur.execute(
                    f"""
                    SELECT id, estado, categoria, id_gestick, id_econecta, titulo, ubicacion
                    FROM tickets
                    WHERE 1=1 {filtro_tercero}
                    ORDER BY actualizado_en DESC
                    LIMIT 8;
                    """
                )
                for pt in cur.fetchall():
                    ref = pt.get("id_gestick") or pt.get("id_econecta") or pt.get("categoria")
                    bloques.append(
                        f'<ticket_abierto id="#{pt["id"]}" ref="{ref}" estado="{pt["estado"]}">'
                        f'{pt["titulo"]} ({pt.get("ubicacion") or "-"})</ticket_abierto>'
                    )
                    fuentes["tickets"].append(f"#{pt['id']} ({ref})")

            if pide_pan_mig and not sucs_halladas:
                cur.execute(
                    """
                    SELECT s.codigo, s.nombre, m.fase_actual, m.fecha_visita, m.estado_visita, m.observaciones
                    FROM migracion_nacional m
                    JOIN sucursales s ON s.id = m.sucursal_id
                    ORDER BY (m.fase_actual = 'Producción') ASC, m.fecha_visita ASC NULLS LAST
                    LIMIT 8;
                    """
                )
                for pm in cur.fetchall():
                    f_v = pm["fecha_visita"].strftime("%Y-%m-%d") if isinstance(pm.get("fecha_visita"), datetime) else "s/f"
                    bloques.append(
                        f'<migracion_sede codigo="{pm["codigo"]}" nombre="{pm["nombre"]}">'
                        f'Fase: {pm["fase_actual"]} | Visita: {f_v} ({pm["estado_visita"]}) | Obs: {str(pm.get("observaciones") or "-")[:120]}'
                        f"</migracion_sede>"
                    )
                    fuentes["sucursales"].append(f"{pm['codigo']} ({pm['nombre']})")

            if pide_pan_tareas or (es_pregunta and not bloques):
                cur.execute(
                    """
                    SELECT id, categoria, proyecto, prioridad, estado, titulo, descripcion, fecha_limite
                    FROM tareas
                    WHERE estado <> 'Completada'
                    ORDER BY id DESC
                    LIMIT 8;
                    """
                )
                for ta in cur.fetchall():
                    proy = f' proyecto="{ta["proyecto"]}"' if ta.get("proyecto") else ""
                    bloques.append(
                        f'<tarea id="#{ta["id"]}" categoria="{ta["categoria"]}"{proy} prioridad="{ta["prioridad"]}" estado="{ta["estado"]}">'
                        f'{ta["titulo"]} — {str(ta.get("descripcion") or "")[:140]}</tarea>'
                    )
                    fuentes["tareas"].append(f"#{ta['id']} {ta['titulo'][:30]}")

    # Solo consulta Qdrant cuando el usuario hace una pregunta real (procedimientos o soluciones previas)
    usar_qdrant = es_pregunta
    return {
        "modo": "consulta" if es_pregunta else "aporte_dato",
        "usar_qdrant": usar_qdrant,
        "contexto_sql": "\n".join(bloques) if bloques else "Sin registros previos relacionados en PostgreSQL.",
        "fuentes": fuentes,
    }


def buscar_contexto_sucursales(consulta: str) -> list:
    """Mantenida por compatibilidad externa sin volcado masivo por defecto."""
    asegurar_esquema_bd()
    tokens = _extraer_tokens_busqueda(consulta)
    if not tokens:
        return []
    return buscar_sucursales(tokens[0])[:5]


def buscar_contexto_tickets(consulta: str, limite: int = 5) -> list[dict]:
    """Mantenida por compatibilidad externa sin volcado masivo por defecto."""
    asegurar_esquema_bd()
    tokens = _extraer_tokens_busqueda(consulta)
    if not tokens:
        return []
    return listar_tickets(busqueda=tokens[0])[:limite]