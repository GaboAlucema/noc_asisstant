BEGIN;

-- 0. Función de auditoría automática de timestamps
CREATE OR REPLACE FUNCTION fn_set_actualizado_en()
RETURNS TRIGGER AS $$
BEGIN
    NEW.actualizado_en = CURRENT_TIMESTAMP;
    RETURN NEW;
END;
$$ LANGUAGE plpgsql;

-- 1. Saneamiento y blindaje de sucursales
DELETE FROM sucursales
WHERE codigo IS NULL OR BTRIM(codigo) = '' OR LOWER(BTRIM(codigo)) IN ('nan', 'none', 'null');

UPDATE sucursales
SET codigo = UPPER(BTRIM(codigo)),
    nombre = COALESCE(NULLIF(BTRIM(nombre), ''), codigo);

ALTER TABLE sucursales DROP CONSTRAINT IF EXISTS chk_sucursales_codigo_norm;
ALTER TABLE sucursales DROP CONSTRAINT IF EXISTS chk_sucursales_nombre_ok;
ALTER TABLE sucursales ADD CONSTRAINT chk_sucursales_codigo_norm
    CHECK (codigo = UPPER(BTRIM(codigo)) AND codigo <> '' AND LOWER(codigo) NOT IN ('nan', 'none', 'null'));
ALTER TABLE sucursales ADD CONSTRAINT chk_sucursales_nombre_ok
    CHECK (BTRIM(nombre) <> '' AND LOWER(BTRIM(nombre)) NOT IN ('nan', 'none', 'null'));

CREATE INDEX IF NOT EXISTS idx_sucursales_territorio ON sucursales (region, comuna);

-- 2. Fusión limpia de contactos y eliminación de columnas redundantes
ALTER TABLE sucursal_contactos ADD COLUMN IF NOT EXISTS es_principal BOOLEAN NOT NULL DEFAULT FALSE;
ALTER TABLE sucursal_contactos ADD COLUMN IF NOT EXISTS telefono VARCHAR(100);
ALTER TABLE sucursal_contactos ADD COLUMN IF NOT EXISTS email VARCHAR(150);
ALTER TABLE sucursal_contactos ALTER COLUMN contacto TYPE VARCHAR(200);
ALTER TABLE sucursal_contactos ALTER COLUMN activos TYPE VARCHAR(200);

DELETE FROM sucursal_contactos
WHERE nombre IS NULL OR BTRIM(nombre) = '' OR LOWER(BTRIM(nombre)) IN ('nan', 'none', 'null');

UPDATE sucursal_contactos
SET codigo_sucursal = UPPER(BTRIM(codigo_sucursal)),
    nombre = BTRIM(nombre);

DELETE FROM sucursal_contactos sc
WHERE NOT EXISTS (SELECT 1 FROM sucursales s WHERE s.codigo = sc.codigo_sucursal);

-- Deduplicar personas repetidas en la misma sucursal conservando el registro más reciente
WITH dup_personas AS (
    SELECT id,
           ROW_NUMBER() OVER (
               PARTITION BY codigo_sucursal, UPPER(BTRIM(nombre))
               ORDER BY es_principal DESC, actualizado_en DESC NULLS LAST, id DESC
           ) AS rn
    FROM sucursal_contactos
)
DELETE FROM sucursal_contactos sc
USING dup_personas dp
WHERE sc.id = dp.id AND dp.rn > 1;

-- Migrar contacto titular desde sucursales (ascendiendo si ya existía o insertando si es nuevo)
DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'sucursales' AND column_name = 'contacto_nombre'
    ) THEN
        -- Si la persona ya estaba en sucursal_contactos, la asciende a principal y suma su teléfono
        UPDATE sucursal_contactos sc
        SET es_principal = TRUE,
            telefono = COALESCE(NULLIF(BTRIM(s.contacto_fono), ''), sc.telefono),
            contacto = COALESCE(sc.contacto, NULLIF(BTRIM(s.contacto_fono), '')),
            actualizado_en = CURRENT_TIMESTAMP
        FROM sucursales s
        WHERE sc.codigo_sucursal = s.codigo
          AND s.contacto_nombre IS NOT NULL
          AND BTRIM(s.contacto_nombre) <> ''
          AND LOWER(BTRIM(s.contacto_nombre)) NOT IN ('nan', 'none', 'null')
          AND UPPER(BTRIM(sc.nombre)) = UPPER(BTRIM(s.contacto_nombre));

        -- Inserta los titulares que aún no existían en sucursal_contactos
        INSERT INTO sucursal_contactos (
            codigo_sucursal, nombre, es_principal, telefono, contacto, fuente, actualizado_en
        )
        SELECT
            s.codigo,
            COALESCE(NULLIF(BTRIM(s.contacto_nombre), ''), 'Contacto Sede'),
            TRUE,
            NULLIF(BTRIM(s.contacto_fono), ''),
            NULLIF(BTRIM(s.contacto_fono), ''),
            'Oficial',
            CURRENT_TIMESTAMP
        FROM sucursales s
        WHERE (
            (s.contacto_nombre IS NOT NULL AND BTRIM(s.contacto_nombre) <> '' AND LOWER(BTRIM(s.contacto_nombre)) NOT IN ('nan', 'none', 'null'))
            OR (s.contacto_fono IS NOT NULL AND BTRIM(s.contacto_fono) <> '' AND LOWER(BTRIM(s.contacto_fono)) NOT IN ('nan', 'none', 'null'))
        )
        AND NOT EXISTS (
            SELECT 1 FROM sucursal_contactos sc
            WHERE sc.codigo_sucursal = s.codigo
              AND UPPER(BTRIM(sc.nombre)) = UPPER(BTRIM(COALESCE(NULLIF(BTRIM(s.contacto_nombre), ''), 'Contacto Sede')))
        );

        ALTER TABLE sucursales DROP COLUMN IF EXISTS contacto_nombre;
        ALTER TABLE sucursales DROP COLUMN IF EXISTS contacto_fono;
    END IF;
END $$;

WITH principales AS (
    SELECT id, ROW_NUMBER() OVER (PARTITION BY codigo_sucursal ORDER BY actualizado_en DESC NULLS LAST, id DESC) AS rn
    FROM sucursal_contactos
    WHERE es_principal = TRUE
)
UPDATE sucursal_contactos sc
SET es_principal = FALSE
FROM principales p
WHERE sc.id = p.id AND p.rn > 1;

ALTER TABLE sucursal_contactos DROP CONSTRAINT IF EXISTS chk_contactos_nombre_ok;
ALTER TABLE sucursal_contactos ADD CONSTRAINT chk_contactos_nombre_ok
    CHECK (BTRIM(nombre) <> '' AND LOWER(BTRIM(nombre)) NOT IN ('nan', 'none', 'null'));

CREATE UNIQUE INDEX IF NOT EXISTS uq_sucursal_contacto_principal
    ON sucursal_contactos (codigo_sucursal) WHERE es_principal = TRUE;
CREATE UNIQUE INDEX IF NOT EXISTS uq_sucursal_contacto_persona
    ON sucursal_contactos (codigo_sucursal, UPPER(BTRIM(nombre)));

-- 3. Saneamiento de migracion_nacional (limpia 'NaN' previos) y candado 1:1
DELETE FROM migracion_nacional WHERE sucursal_id IS NULL;
DELETE FROM migracion_nacional m USING migracion_nacional m2
WHERE m.sucursal_id = m2.sucursal_id AND m.id < m2.id;

UPDATE migracion_nacional
SET fase_actual = 'Factibilidad Técnica'
WHERE fase_actual IS NULL OR fase_actual NOT IN ('Factibilidad Técnica', 'Instalación FO', 'Pruebas', 'Producción');

UPDATE migracion_nacional
SET estado_visita = 'Pendiente'
WHERE estado_visita IS NULL OR estado_visita NOT IN ('Pendiente', 'Tentativa', 'Confirmada', 'Realizada', 'Reprogramada');

ALTER TABLE migracion_nacional DROP CONSTRAINT IF EXISTS chk_mig_fase;
ALTER TABLE migracion_nacional DROP CONSTRAINT IF EXISTS chk_mig_estado_visita;
ALTER TABLE migracion_nacional ADD CONSTRAINT chk_mig_fase
    CHECK (fase_actual IN ('Factibilidad Técnica', 'Instalación FO', 'Pruebas', 'Producción'));
ALTER TABLE migracion_nacional ADD CONSTRAINT chk_mig_estado_visita
    CHECK (estado_visita IN ('Pendiente', 'Tentativa', 'Confirmada', 'Realizada', 'Reprogramada'));

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'migracion_nacional_sucursal_id_key') THEN
        ALTER TABLE migracion_nacional ADD CONSTRAINT migracion_nacional_sucursal_id_key UNIQUE (sucursal_id);
    END IF;
END $$;

-- 4. Saneamiento de tickets, conversión a TEXT[] y llaves foráneas
UPDATE tickets
SET id_gestick = CASE
        WHEN id_gestick IS NULL OR BTRIM(id_gestick) = '' OR LOWER(BTRIM(id_gestick)) IN ('nan', 'none', 'null') THEN NULL
        ELSE BTRIM(id_gestick)
    END,
    id_econecta = CASE
        WHEN id_econecta IS NULL OR BTRIM(id_econecta) = '' OR LOWER(BTRIM(id_econecta)) IN ('nan', 'none', 'null') THEN NULL
        ELSE BTRIM(id_econecta)
    END,
    codigo_sucursal = NULLIF(UPPER(BTRIM(codigo_sucursal)), ''),
    titulo = COALESCE(NULLIF(BTRIM(titulo), ''), 'Ticket sin título'),
    estado = CASE
        WHEN estado IN ('Pendiente', 'En Gestión', 'Esperando Tercero', 'Resuelto - Falta Cerrar', 'Cerrado') THEN estado
        ELSE 'En Gestión'
    END,
    prioridad = CASE
        WHEN prioridad IN ('Baja', 'Media', 'Alta', 'Crítica') THEN prioridad
        ELSE 'Media'
    END;

-- Si hubiera dos tickets de prueba con el mismo id_gestick, deja el ID en el más reciente
WITH dup_ges AS (
    SELECT id, ROW_NUMBER() OVER (PARTITION BY BTRIM(id_gestick) ORDER BY actualizado_en DESC NULLS LAST, id DESC) AS rn
    FROM tickets
    WHERE id_gestick IS NOT NULL
)
UPDATE tickets t
SET id_gestick = NULL
FROM dup_ges dg
WHERE t.id = dg.id AND dg.rn > 1;

UPDATE tickets t
SET codigo_sucursal = NULL
WHERE codigo_sucursal IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM sucursales s WHERE s.codigo = t.codigo_sucursal);

DO $$
BEGIN
    IF EXISTS (
        SELECT 1 FROM information_schema.columns
        WHERE table_name = 'tickets' AND column_name = 'casos_relacionados' AND data_type <> 'ARRAY'
    ) THEN
        ALTER TABLE tickets
            ALTER COLUMN casos_relacionados DROP DEFAULT,
            ALTER COLUMN casos_relacionados TYPE TEXT[]
            USING (
                CASE
                    WHEN casos_relacionados IS NULL OR BTRIM(casos_relacionados) = '' THEN '{}'::TEXT[]
                    ELSE ARRAY(
                        SELECT DISTINCT BTRIM(elem)
                        FROM unnest(string_to_array(casos_relacionados, ',')) AS elem
                        WHERE BTRIM(elem) <> '' AND LOWER(BTRIM(elem)) NOT IN ('nan', 'none', 'null')
                    )
                END
            ),
            ALTER COLUMN casos_relacionados SET DEFAULT '{}'::TEXT[],
            ALTER COLUMN casos_relacionados SET NOT NULL;
    END IF;
END $$;

ALTER TABLE tickets ADD COLUMN IF NOT EXISTS qdrant_point_id UUID;

ALTER TABLE tickets DROP CONSTRAINT IF EXISTS chk_tickets_gestick_ok;
ALTER TABLE tickets DROP CONSTRAINT IF EXISTS chk_tickets_econecta_ok;
ALTER TABLE tickets DROP CONSTRAINT IF EXISTS chk_tickets_estado_ok;
ALTER TABLE tickets DROP CONSTRAINT IF EXISTS chk_tickets_prioridad_ok;
ALTER TABLE tickets ADD CONSTRAINT chk_tickets_gestick_ok
    CHECK (id_gestick IS NULL OR (BTRIM(id_gestick) <> '' AND LOWER(BTRIM(id_gestick)) NOT IN ('nan', 'none', 'null')));
ALTER TABLE tickets ADD CONSTRAINT chk_tickets_econecta_ok
    CHECK (id_econecta IS NULL OR (BTRIM(id_econecta) <> '' AND LOWER(BTRIM(id_econecta)) NOT IN ('nan', 'none', 'null')));
ALTER TABLE tickets ADD CONSTRAINT chk_tickets_estado_ok
    CHECK (estado IN ('Pendiente', 'En Gestión', 'Esperando Tercero', 'Resuelto - Falta Cerrar', 'Cerrado'));
ALTER TABLE tickets ADD CONSTRAINT chk_tickets_prioridad_ok
    CHECK (prioridad IN ('Baja', 'Media', 'Alta', 'Crítica'));

CREATE UNIQUE INDEX IF NOT EXISTS uq_tickets_gestick
    ON tickets (BTRIM(id_gestick)) WHERE id_gestick IS NOT NULL;

DROP INDEX IF EXISTS idx_tickets_sucursal;
CREATE INDEX IF NOT EXISTS idx_tickets_sucursal ON tickets (codigo_sucursal) WHERE codigo_sucursal IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_tickets_econecta ON tickets (id_econecta) WHERE id_econecta IS NOT NULL;
CREATE INDEX IF NOT EXISTS idx_tickets_relacionados_gin ON tickets USING GIN (casos_relacionados);
CREATE INDEX IF NOT EXISTS idx_tickets_seguimiento ON tickets (proximo_seguimiento)
    WHERE estado <> 'Cerrado' AND proximo_seguimiento IS NOT NULL;

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'tickets_codigo_sucursal_fkey') THEN
        ALTER TABLE tickets ADD CONSTRAINT tickets_codigo_sucursal_fkey
            FOREIGN KEY (codigo_sucursal) REFERENCES sucursales(codigo)
            ON UPDATE CASCADE ON DELETE SET NULL;
    END IF;
END $$;

-- 5. Llaves foráneas de contactos e índices de bitácora y tareas
UPDATE sucursal_contactos sc
SET ultimo_ticket_id = NULL
WHERE ultimo_ticket_id IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM tickets t WHERE t.id = sc.ultimo_ticket_id);

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sucursal_contactos_codigo_fkey') THEN
        ALTER TABLE sucursal_contactos ADD CONSTRAINT sucursal_contactos_codigo_fkey
            FOREIGN KEY (codigo_sucursal) REFERENCES sucursales(codigo)
            ON UPDATE CASCADE ON DELETE CASCADE;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'sucursal_contactos_ticket_fkey') THEN
        ALTER TABLE sucursal_contactos ADD CONSTRAINT sucursal_contactos_ticket_fkey
            FOREIGN KEY (ultimo_ticket_id) REFERENCES tickets(id) ON DELETE SET NULL;
    END IF;
END $$;

DROP INDEX IF EXISTS idx_ticket_avances_tid;
CREATE INDEX IF NOT EXISTS idx_ticket_avances_orden ON ticket_avances (ticket_id, creado_en DESC, id DESC);

ALTER TABLE tareas ALTER COLUMN categoria TYPE VARCHAR(40);
ALTER TABLE tareas ADD COLUMN IF NOT EXISTS codigo_sucursal VARCHAR(50);

UPDATE tareas
SET codigo_sucursal = NULLIF(UPPER(BTRIM(codigo_sucursal)), ''),
    estado = CASE WHEN estado IN ('Pendiente', 'En Curso', 'En Proceso', 'Completada') THEN estado ELSE 'Pendiente' END,
    prioridad = CASE WHEN prioridad IN ('Baja', 'Media', 'Alta', 'Crítica') THEN prioridad ELSE 'Media' END;

UPDATE tareas ta
SET codigo_sucursal = NULL
WHERE codigo_sucursal IS NOT NULL
  AND NOT EXISTS (SELECT 1 FROM sucursales s WHERE s.codigo = ta.codigo_sucursal);

ALTER TABLE tareas DROP CONSTRAINT IF EXISTS chk_tareas_estado_ok;
ALTER TABLE tareas DROP CONSTRAINT IF EXISTS chk_tareas_prioridad_ok;
ALTER TABLE tareas ADD CONSTRAINT chk_tareas_estado_ok
    CHECK (estado IN ('Pendiente', 'En Curso', 'En Proceso', 'Completada'));
ALTER TABLE tareas ADD CONSTRAINT chk_tareas_prioridad_ok
    CHECK (prioridad IN ('Baja', 'Media', 'Alta', 'Crítica'));

DO $$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'tareas_codigo_sucursal_fkey') THEN
        ALTER TABLE tareas ADD CONSTRAINT tareas_codigo_sucursal_fkey
            FOREIGN KEY (codigo_sucursal) REFERENCES sucursales(codigo)
            ON UPDATE CASCADE ON DELETE SET NULL;
    END IF;
END $$;

CREATE INDEX IF NOT EXISTS idx_tareas_estado ON tareas (estado, fecha_limite);

-- 6. Activar triggers automáticos de 'actualizado_en' en todas las tablas vivas
DROP TRIGGER IF EXISTS trg_sucursales_actualizado ON sucursales;
CREATE TRIGGER trg_sucursales_actualizado BEFORE UPDATE ON sucursales
    FOR EACH ROW EXECUTE FUNCTION fn_set_actualizado_en();

DROP TRIGGER IF EXISTS trg_migracion_actualizado ON migracion_nacional;
CREATE TRIGGER trg_migracion_actualizado BEFORE UPDATE ON migracion_nacional
    FOR EACH ROW EXECUTE FUNCTION fn_set_actualizado_en();

DROP TRIGGER IF EXISTS trg_tickets_actualizado ON tickets;
CREATE TRIGGER trg_tickets_actualizado BEFORE UPDATE ON tickets
    FOR EACH ROW EXECUTE FUNCTION fn_set_actualizado_en();

DROP TRIGGER IF EXISTS trg_contactos_actualizado ON sucursal_contactos;
CREATE TRIGGER trg_contactos_actualizado BEFORE UPDATE ON sucursal_contactos
    FOR EACH ROW EXECUTE FUNCTION fn_set_actualizado_en();

DROP TRIGGER IF EXISTS trg_tareas_actualizado ON tareas;
CREATE TRIGGER trg_tareas_actualizado BEFORE UPDATE ON tareas
    FOR EACH ROW EXECUTE FUNCTION fn_set_actualizado_en();

COMMIT;