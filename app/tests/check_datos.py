from services import db, ai_engine

print("=== 1. AUDITORÍA POSTGRESQL ===")
with db.get_conn() as conn:
    with conn.cursor() as cur:
        for tabla in ("sucursales", "migracion_nacional", "tickets", "ticket_avances", "tareas"):
            try:
                cur.execute(f"SELECT COUNT(*) AS total FROM {tabla};")
                print(f"  - {tabla}: {cur.fetchone()['total']} registros")
            except Exception as e:
                conn.rollback()
                print(f"  - {tabla}: (no existe o error: {e})")

        print("\n--- Tickets por estado ---")
        cur.execute("SELECT estado, COUNT(*) AS n FROM tickets GROUP BY estado ORDER BY n DESC;")
        for r in cur.fetchall():
            print(f"  * {r['estado']}: {r['n']}")

        print("\n--- Tickets sin codigo_sucursal vs con codigo_sucursal ---")
        cur.execute("""
            SELECT
                COUNT(*) FILTER (WHERE codigo_sucursal IS NOT NULL AND codigo_sucursal <> '') AS vinculados,
                COUNT(*) FILTER (WHERE codigo_sucursal IS NULL OR codigo_sucursal = '') AS huerfanos
            FROM tickets;
        """)
        r = cur.fetchone()
        print(f"  * Vinculados a sucursal: {r['vinculados']} | Sin código sucursal: {r['huerfanos']}")

        print("\n--- Top ubicaciones en tickets (para detectar duplicados / normalización) ---")
        cur.execute("""
            SELECT UPPER(TRIM(COALESCE(ubicacion, 'SIN UBICACION'))) AS ubi, COUNT(*) AS n
            FROM tickets
            GROUP BY 1 ORDER BY n DESC LIMIT 15;
        """)
        for r in cur.fetchall():
            print(f"  * {r['ubi']}: {r['n']} ticket(s)")

        print("\n--- Muestra de sucursales (primeras 10) ---")
        cur.execute("SELECT codigo, nombre, direccion, ip_enlace FROM sucursales ORDER BY nombre LIMIT 10;")
        for r in cur.fetchall():
            print(f"  * [{r['codigo']}] {r['nombre']} | Dir: {r['direccion'] or '-'} | IP: {r['ip_enlace'] or '-'}")

print("\n=== 2. AUDITORÍA QDRANT (VECTORES) ===")
try:
    info = ai_engine.qdrant.get_collection(ai_engine.COLLECTION_NAME)
    print(f"  - Colección: {ai_engine.COLLECTION_NAME} | Puntos totales: {info.points_count}")
    puntos, _ = ai_engine.qdrant.scroll(
        collection_name=ai_engine.COLLECTION_NAME,
        limit=50,
        with_payload=True,
        with_vectors=False,
    )
    conteo_tipos = {}
    for p in puntos:
        t = (p.payload or {}).get("tipo", "sin_tipo")
        conteo_tipos[t] = conteo_tipos.get(t, 0) + 1
    print(f"  - Distribución por tipo (muestra hasta 50): {conteo_tipos}")
    for p in puntos[:10]:
        pl = p.payload or {}
        txt = (pl.get("texto") or "").replace("\n", " ")[:110]
        print(f"  * [{pl.get('tipo')}] ({pl.get('etiqueta')}) {pl.get('fecha')} -> {txt}...")
except Exception as e:
    print(f"  - Error consultando Qdrant: {e}")