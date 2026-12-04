-- Función reutilizable para actualizar 'actualizado_en' en cualquier UPDATE
CREATE OR REPLACE FUNCTION fn_set_actualizado_en()
RETURNS TRIGGER AS $$
BEGIN
    NEW.actualizado_en = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- 1. Catálogo Maestro de Sucursales (entidad ancla territorial)
CREATE TABLE IF NOT EXISTS sucursales (
    id SERIAL PRIMARY KEY,
    codigo VARCHAR(50) UNIQUE NOT NULL
        CHECK (
            codigo = UPPER(BTRIM(codigo))
            AND codigo <> ''
            AND LOWER(codigo) NOT IN ('nan', 'none', 'null')
        ),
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

CREATE INDEX IF NOT EXISTS idx_sucursales_territorio
    ON sucursales (region, comuna);

DROP TRIGGER IF EXISTS trg_sucursales_actualizado ON sucursales;
CREATE TRIGGER trg_sucursales_actualizado
    BEFORE UPDATE ON sucursales
    FOR EACH ROW EXECUTE FUNCTION fn_set_actualizado_en();

-- 2. Seguimiento de Migración Nacional (relación estricta 1:1 con sucursales)
CREATE TABLE IF NOT EXISTS migracion_nacional (
    id SERIAL PRIMARY KEY,
    sucursal_id INTEGER NOT NULL UNIQUE
        REFERENCES sucursales(id) ON DELETE CASCADE,
    fase_actual VARCHAR(50) NOT NULL DEFAULT 'Factibilidad Técnica'
        CHECK (fase_actual IN ('Factibilidad Técnica', 'Instalación FO', 'Pruebas', 'Producción')),
    fecha_visita TIMESTAMP,
    estado_visita VARCHAR(30) NOT NULL DEFAULT 'Pendiente'
        CHECK (estado_visita IN ('Pendiente', 'Tentativa', 'Confirmada', 'Realizada', 'Reprogramada')),
    observaciones TEXT,
    actualizado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

DROP TRIGGER IF EXISTS trg_migracion_actualizado ON migracion_nacional;
CREATE TRIGGER trg_migracion_actualizado
    BEFORE UPDATE ON migracion_nacional
    FOR EACH ROW EXECUTE FUNCTION fn_set_actualizado_en();

-- 3. Bandeja Unificada de Tickets (Gestick + Mesa Entel + Econecta + Correos)
CREATE TABLE IF NOT EXISTS tickets (
    id SERIAL PRIMARY KEY,
    id_gestick VARCHAR(30)
        CHECK (id_gestick IS NULL OR (BTRIM(id_gestick) <> '' AND LOWER(BTRIM(id_gestick)) NOT IN ('nan', 'none', 'null'))),
    id_econecta VARCHAR(30)
        CHECK (id_econecta IS NULL OR (BTRIM(id_econecta) <> '' AND LOWER(BTRIM(id_econecta)) NOT IN ('nan', 'none', 'null'))),
    casos_relacionados TEXT[] NOT NULL DEFAULT '{}',
    categoria VARCHAR(50) NOT NULL DEFAULT 'Gestick',
    titulo VARCHAR(200) NOT NULL
        CHECK (BTRIM(titulo) <> ''),
    descripcion TEXT,
    usuario_afectado VARCHAR(150),
    contacto_usuario VARCHAR(150),
    ubicacion VARCHAR(250),
    codigo_sucursal VARCHAR(50)
        REFERENCES sucursales(codigo) ON UPDATE CASCADE ON DELETE SET NULL,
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

-- Impide físicamente duplicar el mismo número de Gestick por doble clic
CREATE UNIQUE INDEX IF NOT EXISTS uq_tickets_gestick
    ON tickets (BTRIM(id_gestick)) WHERE id_gestick IS NOT NULL;

CREATE INDEX IF NOT EXISTS idx_tickets_estado
    ON tickets (estado);
CREATE INDEX IF NOT EXISTS idx_tickets_sucursal
    ON tickets (codigo_sucursal) WHERE codigo_sucursal IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_tickets_econecta
    ON tickets (id_econecta) WHERE id_econecta IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_tickets_relacionados_gin
    ON tickets USING GIN (casos_relacionados);
CREATE INDEX IF NOT EXISTS idx_tickets_seguimiento
    ON tickets (proximo_seguimiento)
    WHERE estado <> 'Cerrado' AND proximo_seguimiento IS NOT NULL;

DROP TRIGGER IF EXISTS trg_tickets_actualizado ON tickets;
CREATE TRIGGER trg_tickets_actualizado
    BEFORE UPDATE ON tickets
    FOR EACH ROW EXECUTE FUNCTION fn_set_actualizado_en();

-- 4. Bitácora Cronológica de Avances por Ticket
CREATE TABLE IF NOT EXISTS ticket_avances (
    id SERIAL PRIMARY KEY,
    ticket_id INTEGER NOT NULL
        REFERENCES tickets(id) ON DELETE CASCADE,
    comentario TEXT NOT NULL
        CHECK (BTRIM(comentario) <> ''),
    creado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_ticket_avances_orden
    ON ticket_avances (ticket_id, creado_en DESC, id DESC);

-- 5. Contactos por Sucursal (1 titular opcional + N personas en sitio sin duplicados)
CREATE TABLE IF NOT EXISTS sucursal_contactos (
    id SERIAL PRIMARY KEY,
    codigo_sucursal VARCHAR(50) NOT NULL
        REFERENCES sucursales(codigo) ON UPDATE CASCADE ON DELETE CASCADE,
    nombre VARCHAR(150) NOT NULL
        CHECK (BTRIM(nombre) <> '' AND LOWER(BTRIM(nombre)) NOT IN ('nan', 'none', 'null')),
    es_principal BOOLEAN NOT NULL DEFAULT FALSE,
    telefono VARCHAR(100),
    email VARCHAR(150),
    contacto VARCHAR(200),
    activos VARCHAR(200),
    fuente VARCHAR(40) NOT NULL DEFAULT 'Manual',
    ultimo_ticket_id INTEGER
        REFERENCES tickets(id) ON DELETE SET NULL,
    actualizado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_sucursal_contactos_cod
    ON sucursal_contactos (codigo_sucursal);

CREATE UNIQUE INDEX IF NOT EXISTS uq_sucursal_contacto_principal
    ON sucursal_contactos (codigo_sucursal)
    WHERE es_principal = TRUE;

CREATE UNIQUE INDEX IF NOT EXISTS uq_sucursal_contacto_persona
    ON sucursal_contactos (codigo_sucursal, UPPER(BTRIM(nombre)));

DROP TRIGGER IF EXISTS trg_contactos_actualizado ON sucursal_contactos;
CREATE TRIGGER trg_contactos_actualizado
    BEFORE UPDATE ON sucursal_contactos
    FOR EACH ROW EXECUTE FUNCTION fn_set_actualizado_en();

-- 6. Encargos de Jefatura / Ingeniería y Proyectos Personales
CREATE TABLE IF NOT EXISTS tareas (
    id SERIAL PRIMARY KEY,
    categoria VARCHAR(40) NOT NULL DEFAULT 'Jefatura / Ingeniería',
    proyecto VARCHAR(120),
    prioridad VARCHAR(20) NOT NULL DEFAULT 'Media'
        CHECK (prioridad IN ('Baja', 'Media', 'Alta', 'Crítica')),
    titulo VARCHAR(200) NOT NULL
        CHECK (BTRIM(titulo) <> ''),
    descripcion TEXT,
    codigo_sucursal VARCHAR(50)
        REFERENCES sucursales(codigo) ON UPDATE CASCADE ON DELETE SET NULL,
    estado VARCHAR(30) NOT NULL DEFAULT 'Pendiente'
        CHECK (estado IN ('Pendiente', 'En Curso', 'En Proceso', 'Completada')),
    fecha_limite DATE,
    creado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP,
    actualizado_en TIMESTAMP NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE INDEX IF NOT EXISTS idx_tareas_estado
    ON tareas (estado, fecha_limite);

DROP TRIGGER IF EXISTS trg_tareas_actualizado ON tareas;
CREATE TRIGGER trg_tareas_actualizado
    BEFORE UPDATE ON tareas
    FOR EACH ROW EXECUTE FUNCTION fn_set_actualizado_en();