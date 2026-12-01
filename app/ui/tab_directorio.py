import csv
from datetime import datetime
import html
import io
import re
import unicodedata
import pandas as pd
import streamlit as st
from services import ai_engine, db


_MAPA_REGIONES_NUM = {
    "1": ("I", "Tarapacá"),
    "I": ("I", "Tarapacá"),
    "2": ("II", "Antofagasta"),
    "II": ("II", "Antofagasta"),
    "3": ("III", "Atacama"),
    "III": ("III", "Atacama"),
    "4": ("IV", "Coquimbo"),
    "IV": ("IV", "Coquimbo"),
    "5": ("V", "Valparaíso"),
    "V": ("V", "Valparaíso"),
    "6": ("VI", "O'Higgins"),
    "VI": ("VI", "O'Higgins"),
    "7": ("VII", "Maule"),
    "VII": ("VII", "Maule"),
    "8": ("VIII", "Biobío"),
    "VIII": ("VIII", "Biobío"),
    "9": ("IX", "La Araucanía"),
    "IX": ("IX", "La Araucanía"),
    "10": ("X", "Los Lagos"),
    "X": ("X", "Los Lagos"),
    "11": ("XI", "Aysén"),
    "XI": ("XI", "Aysén"),
    "12": ("XII", "Magallanes"),
    "XII": ("XII", "Magallanes"),
    "13": ("RM", "Metropolitana"),
    "RM": ("RM", "Metropolitana"),
    "METROPOLITANA": ("RM", "Metropolitana"),
    "14": ("XIV", "Los Ríos"),
    "XIV": ("XIV", "Los Ríos"),
    "15": ("XV", "Arica y Parinacota"),
    "XV": ("XV", "Arica y Parinacota"),
    "16": ("XVI", "Ñuble"),
    "XVI": ("XVI", "Ñuble"),
}

_TOKENS_BASURA = {"nan", "none", "null", "n/a", "na", "<na>", "nat", "undefined", "-"}


@st.cache_resource
def _asegurar_esquema():
    db.inicializar_esquema_directorio()
    return True


def _clean_cell(val) -> str | None:
    if val is None:
        return None
    if isinstance(val, float) and val != val:
        return None
    s = str(val).replace("\u00a0", " ").strip()
    if not s or s.lower() in _TOKENS_BASURA:
        return None
    return s


def _norm_header(texto: str) -> str:
    s = _clean_cell(texto) or ""
    s = "".join(c for c in unicodedata.normalize("NFD", s) if unicodedata.category(c) != "Mn")
    return re.sub(r"\s+", " ", s.upper()).strip()


def _consolidar_region(reg_corta: str | None, reg_larga: str | None) -> str | None:
    c1 = _clean_cell(reg_corta)
    c2 = _clean_cell(reg_larga)
    if not c1 and not c2:
        return None

    clave_1 = re.sub(r"^0+", "", (c1 or "").upper().strip())
    info_canon = _MAPA_REGIONES_NUM.get(clave_1)

    if c2:
        c2_limpia = re.sub(r"(?i)^regi[oó]n\s+(de\s+la\s+|de\s+los\s+|del\s+|de\s+)?", "", c2).strip()
        nombre_legible = c2_limpia.title() if c2_limpia.isupper() else (c2_limpia or c2)
        if "metropolitana" in nombre_legible.lower():
            return "RM - Metropolitana"
        if info_canon:
            romano, _ = info_canon
            if nombre_legible.upper().startswith(f"{romano} "):
                return nombre_legible
            return f"{romano} - {nombre_legible}"
        if c1 and c1.upper() not in nombre_legible.upper() and len(c1) <= 4:
            return f"{c1.upper()} - {nombre_legible}"
        return nombre_legible

    if info_canon:
        romano, nom = info_canon
        return f"{romano} - {nom}"
    return c1


def _es_fila_encabezado(celdas: list[str | None]) -> bool:
    normas = [_norm_header(c or "") for c in celdas[:8]]
    joined = " | ".join(normas)
    return "COD MINSAL" in joined or ("ESTABLECIMIENTO" in joined and ("COMUNA" in joined or "DIRECCION" in joined))


def _parsear_matriz_cruda(filas_crudas: list[list]) -> list[dict]:
    if not filas_crudas:
        return []

    filas_limpias = []
    for raw in filas_crudas:
        celdas = [_clean_cell(c) for c in raw]
        if any(celdas):
            filas_limpias.append(celdas)

    if not filas_limpias:
        return []

    idx_map = {
        "codigo": 0,
        "reg_1": 1,
        "nombre": 2,
        "direccion": 3,
        "direccion_nueva": 4,
        "comuna": 5,
        "provincia": 6,
        "reg_2": 7,
    }

    inicio = 0
    primera = filas_limpias[0]
    if _es_fila_encabezado(primera):
        inicio = 1
        headers_norm = [_norm_header(c or "") for c in primera]
        reg_indices = []
        nuevo_map: dict[str, int] = {}

        for i, h in enumerate(headers_norm):
            if h in ("COD MINSAL", "CODIGO MINSAL", "CODIGO", "COD_MINSAL", "ID"):
                nuevo_map["codigo"] = i
            elif h in ("ESTABLECIMIENTO", "NOMBRE", "SUCURSAL", "NOMBRE SUCURSAL"):
                nuevo_map["nombre"] = i
            elif h in ("DIRECCION NUEVA", "NUEVA DIRECCION", "TRASLADO", "DIR NUEVA"):
                nuevo_map["direccion_nueva"] = i
            elif h in ("DIRECCION", "DIRECCION ACTUAL", "DOMICILIO"):
                nuevo_map["direccion"] = i
            elif h == "COMUNA":
                nuevo_map["comuna"] = i
            elif h == "PROVINCIA":
                nuevo_map["provincia"] = i
            elif "REGION" in h:
                reg_indices.append(i)
            elif h in ("IP", "IP ENLACE", "IP_ENLACE"):
                nuevo_map["ip_enlace"] = i

        if "codigo" in nuevo_map and "nombre" in nuevo_map:
            idx_map.update(nuevo_map)
            if len(reg_indices) >= 2:
                idx_map["reg_1"] = reg_indices[0]
                idx_map["reg_2"] = reg_indices[1]
            elif len(reg_indices) == 1:
                idx_map["reg_1"] = reg_indices[0]
                idx_map["reg_2"] = -1

    def _get_col(row: list[str | None], pos: int) -> str | None:
        if pos is None or pos < 0 or pos >= len(row):
            return None
        return row[pos]

    por_codigo: dict[str, dict] = {}
    for fila in filas_limpias[inicio:]:
        cod = _get_col(fila, idx_map["codigo"])
        nom = _get_col(fila, idx_map["nombre"])
        if not cod or not nom:
            continue

        cod_up = cod.upper()
        region_final = _consolidar_region(
            _get_col(fila, idx_map.get("reg_1", -1)),
            _get_col(fila, idx_map.get("reg_2", -1)),
        )
        registro = {
            "codigo": cod_up,
            "nombre": nom,
            "direccion": _get_col(fila, idx_map.get("direccion", -1)),
            "direccion_nueva": _get_col(fila, idx_map.get("direccion_nueva", -1)),
            "comuna": _get_col(fila, idx_map.get("comuna", -1)),
            "provincia": _get_col(fila, idx_map.get("provincia", -1)),
            "region": region_final,
        }
        if "ip_enlace" in idx_map:
            registro["ip_enlace"] = _get_col(fila, idx_map["ip_enlace"])
        por_codigo[cod_up] = registro

    return list(por_codigo.values())


def _parsear_texto_pegado(texto: str) -> list[dict]:
    bloques = [ln for ln in texto.splitlines() if ln.strip()]
    if not bloques:
        return []
    muestra = "\n".join(bloques[:5])
    delim = "\t" if "\t" in muestra else (";" if muestra.count(";") > muestra.count(",") else ",")
    lector = csv.reader(io.StringIO("\n".join(bloques)), delimiter=delim)
    return _parsear_matriz_cruda([list(row) for row in lector])


def _parsear_archivo_subido(archivo) -> tuple[list[dict], str | None]:
    nombre_arch = (archivo.name or "").lower()
    raw_bytes = archivo.getvalue()

    if nombre_arch.endswith(".xlsx") or nombre_arch.endswith(".xls"):
        try:
            df_raw = pd.read_excel(io.BytesIO(raw_bytes), header=None, dtype=str)
            df_raw = df_raw.where(pd.notna(df_raw), None)
            return _parsear_matriz_cruda(df_raw.values.tolist()), None
        except ImportError:
            return [], "Copia y pega las celdas directamente en el cuadro de texto inferior (falta `openpyxl`)."
        except Exception as e:
            return [], f"No se pudo leer el archivo Excel: {e}"

    for enc in ("utf-8-sig", "utf-8", "cp1252", "latin-1"):
        try:
            return _parsear_texto_pegado(raw_bytes.decode(enc)), None
        except UnicodeDecodeError:
            continue
    return [], "No se pudo decodificar el archivo."


def _inyectar_estilos_sucursales() -> None:
    st.markdown(
        """
        <style>
        .suc-badges {
            display: flex;
            flex-wrap: wrap;
            gap: 0.4rem;
            align-items: center;
            margin-bottom: 0.4rem;
        }
        .suc-pill {
            display: inline-flex;
            align-items: center;
            gap: 0.25rem;
            padding: 0.15rem 0.55rem;
            border-radius: 999px;
            font-size: 0.73rem;
            font-weight: 600;
            border: 1px solid transparent;
        }
        .suc-mono {
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            font-size: 0.73rem;
        }
        .sp-slate  { background: rgba(148, 163, 184, 0.12); color: #CBD5E1; border-color: rgba(148, 163, 184, 0.24); }
        .sp-green  { background: rgba(16, 185, 129, 0.14); color: #6EE7B7; border-color: rgba(16, 185, 129, 0.30); }
        .sp-amber  { background: rgba(245, 158, 11, 0.15); color: #FCD34D; border-color: rgba(245, 158, 11, 0.34); }
        .sp-blue   { background: rgba(59, 130, 246, 0.14); color: #93C5FD; border-color: rgba(59, 130, 246, 0.30); }
        .sp-purple { background: rgba(139, 92, 246, 0.14); color: #C4B5FD; border-color: rgba(139, 92, 246, 0.30); }

        .suc-name {
            font-size: 1.15rem;
            font-weight: 650;
            color: #F8FAFC;
            margin: 0.1rem 0 0.75rem 0;
        }
        .suc-grid {
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 0.55rem;
            margin-bottom: 0.65rem;
        }
        .suc-box {
            background: rgba(255, 255, 255, 0.022);
            border: 1px solid rgba(255, 255, 255, 0.07);
            border-radius: 8px;
            padding: 0.55rem 0.75rem;
        }
        .suc-box-new {
            background: rgba(139, 92, 246, 0.08);
            border-color: rgba(139, 92, 246, 0.28);
        }
        .suc-lbl {
            font-size: 0.68rem;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: rgba(255, 255, 255, 0.46);
            margin-bottom: 0.14rem;
        }
        .suc-val {
            font-size: 0.85rem;
            color: #F1F5F9;
            line-height: 1.4;
            word-break: break-word;
        }
        .suc-person {
            display: flex;
            justify-content: space-between;
            align-items: center;
            background: rgba(255, 255, 255, 0.02);
            border: 1px solid rgba(255, 255, 255, 0.06);
            border-radius: 7px;
            padding: 0.42rem 0.68rem;
            margin-bottom: 0.38rem;
            font-size: 0.82rem;
        }
        .suc-tk-card {
            background: rgba(255, 255, 255, 0.022);
            border: 1px solid rgba(255, 255, 255, 0.07);
            border-left: 3px solid #F59E0B;
            border-radius: 8px;
            padding: 0.55rem 0.75rem;
            margin-bottom: 0.55rem;
        }
        .suc-tk-closed { border-left-color: #64748B; }
        .suc-sol {
            margin-top: 0.38rem;
            background: rgba(16, 185, 129, 0.10);
            border: 1px solid rgba(16, 185, 129, 0.26);
            border-radius: 6px;
            padding: 0.38rem 0.58rem;
            font-size: 0.79rem;
            color: #D1FAE5;
            white-space: pre-wrap;
        }
        @media (max-width: 900px) {
            .suc-grid { grid-template-columns: 1fr; }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


@st.dialog("📥 Agregar o Importar Sucursales", width="large")
def _modal_importar_sucursales() -> None:
    tab_lote, tab_indiv = st.tabs(["📋 Pegar desde Excel / Archivo", "➕ Agregar una Sucursal"])

    with tab_lote:
        st.caption(
            "Copia y pega celdas desde Excel (`Cod Minsal | Región | ESTABLECIMIENTO | DIRECCIÓN | DIRECCIÓN NUEVA | COMUNA | PROVINCIA | REGIÓN`) o sube un CSV/Excel."
        )
        archivo_up = st.file_uploader("Archivo opcional", type=["csv", "tsv", "txt", "xlsx", "xls"], label_visibility="collapsed")
        texto_raw = st.text_area(
            "Pegar filas de Excel",
            height=130,
            placeholder="0210101-001\t2\tSUCURSAL ANTOFAGASTA\tBAQUEDANO 498\tNICOLAS TIRADO S/N\tANTOFAGASTA\tANTOFAGASTA\tANTOFAGASTA",
            label_visibility="collapsed",
        )

        filas_detectadas, error_lectura = ([], None)
        if archivo_up is not None:
            filas_detectadas, error_lectura = _parsear_archivo_subido(archivo_up)
        elif texto_raw.strip():
            filas_detectadas = _parsear_texto_pegado(texto_raw)

        if error_lectura:
            st.error(error_lectura)

        if filas_detectadas:
            st.caption(f"✅ **{len(filas_detectadas)} sucursal(es)** lista(s) para guardar:")
            st.dataframe(pd.DataFrame(filas_detectadas).fillna("—"), use_container_width=True, hide_index=True, height=180)

            if st.button(f"✅ Guardar {len(filas_detectadas)} sucursales", type="primary", use_container_width=True):
                with st.spinner("Guardando sucursales y vinculando tickets automáticamente..."):
                    res_imp = db.importar_sucursales_lote(filas_detectadas)
                    res_sync = db.sincronizar_relaciones_noc()
                    for f_suc in filas_detectadas:
                        try:
                            det = db.obtener_detalle_360_sucursal(f_suc["codigo"])
                            ai_engine.indexar_sucursal_qdrant(det.get("sucursal") or f_suc)
                        except Exception:
                            pass

                    st.session_state.dir_table_ver = st.session_state.get("dir_table_ver", 0) + 1
                    st.session_state.selected_sucursal_cod = filas_detectadas[0]["codigo"]
                    st.session_state.flash_directorio = (
                        f"✅ {res_imp['procesadas']} sucursales guardadas · "
                        f"🔗 {res_sync['tickets_vinculados']} tickets enlazados."
                    )
                    st.rerun()

    with tab_indiv:
        with st.form("form_alta_sucursal_indiv", clear_on_submit=True):
            c1, c2, c3 = st.columns([1.1, 2.2, 1.2])
            s_cod = c1.text_input("Código MINSAL *", placeholder="Ej: 0403601-001")
            s_nom = c2.text_input("Establecimiento *", placeholder="Ej: Sucursal Antofagasta")
            s_reg = c3.text_input("Región", placeholder="Ej: II - Antofagasta")

            d1, d2 = st.columns(2)
            s_dir = d1.text_input("Dirección Actual")
            s_dir_nva = d2.text_input("Dirección Nueva (Traslado)")

            u1, u2, u3 = st.columns(3)
            s_com = u1.text_input("Comuna")
            s_prv = u2.text_input("Provincia")
            s_ip = u3.text_input("IP Enlace")

            k1, k2 = st.columns(2)
            s_con = k1.text_input("Contacto Oficial")
            s_fon = k2.text_input("Teléfono / Anexo")
            s_not = st.text_area("Notas técnicas / Alias", height=65)

            if st.form_submit_button("✅ Guardar Sucursal", type="primary", use_container_width=True):
                cod_ok, nom_ok = _clean_cell(s_cod), _clean_cell(s_nom)
                if not cod_ok or not nom_ok:
                    st.error("Código MINSAL y Establecimiento son obligatorios.")
                else:
                    cod_up = cod_ok.upper()
                    payload = {
                        "codigo": cod_up,
                        "nombre": nom_ok,
                        "direccion": _clean_cell(s_dir),
                        "direccion_nueva": _clean_cell(s_dir_nva),
                        "comuna": _clean_cell(s_com),
                        "provincia": _clean_cell(s_prv),
                        "region": _clean_cell(s_reg),
                        "ip_enlace": _clean_cell(s_ip),
                        "contacto_nombre": _clean_cell(s_con),
                        "contacto_fono": _clean_cell(s_fon),
                        "notas_extra": _clean_cell(s_not),
                    }
                    db.upsert_sucursal_completa(payload)
                    res_sync = db.sincronizar_relaciones_noc()
                    try:
                        det = db.obtener_detalle_360_sucursal(cod_up)
                        ai_engine.indexar_sucursal_qdrant(det.get("sucursal") or payload)
                    except Exception:
                        pass
                    st.session_state.selected_sucursal_cod = cod_up
                    st.session_state.dir_table_ver = st.session_state.get("dir_table_ver", 0) + 1
                    st.session_state.flash_directorio = f"✅ Sucursal {cod_up} guardada ({res_sync['tickets_vinculados']} tickets enlazados)."
                    st.rerun()


@st.dialog("⚙️ Salud de Base de Datos y Memoria Qdrant", width="large")
def _modal_salud_bd() -> None:
    aud = db.obtener_auditoria_sql()
    conteos = aud["conteos"]

    t_sql, t_qdrant = st.tabs(["🗄️ PostgreSQL y Tickets sin Sucursal", "🧠 Vectores en Qdrant"])

    with t_sql:
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Sucursales", conteos["sucursales"])
        m2.metric("Tickets Enlazados", f"{aud['tickets_vinculados']}/{conteos['tickets']}")
        m3.metric("Contactos en Sitio", conteos["sucursal_contactos"])
        m4.metric("Sin Dirección", aud["total_sin_direccion"])

        if st.button("🔄 Re-evaluar enlace de tickets contra sucursales", use_container_width=True):
            res = db.sincronizar_relaciones_noc()
            st.success(f"Listo: {res['tickets_vinculados']} tickets nuevos vinculados.")

        if aud["ubicaciones_huerfanas"]:
            st.caption("Tickets cuya ciudad/sucursal aún no existe en tu catálogo de sucursales:")
            st.dataframe(
                pd.DataFrame(aud["ubicaciones_huerfanas"]),
                use_container_width=True,
                hide_index=True,
                height=210,
            )
        else:
            st.success("✅ Todos los tickets están asociados a una sucursal.")

    with t_qdrant:
        estado_q = ai_engine.listar_puntos_qdrant(limite=200)
        puntos = estado_q["puntos"]
        corruptos = [p for p in puntos if p["es_basura"]]

        c1, c2 = st.columns([1, 2], vertical_alignment="center")
        c1.metric("Vectores totales", estado_q["total_coleccion"])
        if corruptos:
            if c2.button(f"🧹 Borrar {len(corruptos)} vectores corruptos ('nan')", type="primary", use_container_width=True):
                ai_engine.eliminar_puntos_qdrant([p["id"] for p in corruptos])
                st.rerun(scope="fragment")
        else:
            if c2.button("🔄 Re-sincronizar fichas de sucursales en Qdrant", use_container_width=True):
                for s_item in db.listar_directorio_360():
                    ai_engine.indexar_sucursal_qdrant(s_item)
                st.success("Fichas sincronizadas en Qdrant.")

        if puntos:
            df_q = pd.DataFrame(
                [{"tipo": p["tipo"], "etiqueta": p["etiqueta"], "fecha": p["fecha"], "texto": p["texto"], "id": p["id"]} for p in puntos]
            )
            sel_q = st.dataframe(df_q, use_container_width=True, hide_index=True, height=230, on_select="rerun", selection_mode="multi-row")
            filas_b = sel_q.selection.rows if sel_q and sel_q.selection else []
            if filas_b and st.button(f"🗑️ Eliminar {len(filas_b)} vector(es) seleccionado(s)", type="primary"):
                ai_engine.eliminar_puntos_qdrant([puntos[i]["id"] for i in filas_b if 0 <= i < len(puntos)])
                st.rerun(scope="fragment")


def render() -> None:
    _asegurar_esquema()
    _inyectar_estilos_sucursales()

    # Sincronización silenciosa automática al iniciar sesión
    if not st.session_state.get("noc_auto_sync_init"):
        db.sincronizar_relaciones_noc()
        st.session_state.noc_auto_sync_init = True

    if aviso := st.session_state.pop("flash_directorio", None):
        st.toast(aviso, icon="✅")

    catalogo_total = db.listar_directorio_360()
    total_sucs = len(catalogo_total)
    con_incidencias = sum(1 for s in catalogo_total if int(s.get("tickets_activos") or 0) > 0)

    # --- 1. CABECERA LIMPIA EN UNA LÍNEA ---
    c_hdr, c_btn_add, c_btn_health = st.columns([3.6, 1.15, 0.75], vertical_alignment="center")
    with c_hdr:
        resumen_txt = f"{total_sucs} registradas"
        if con_incidencias > 0:
            resumen_txt += f" · 🟠 {con_incidencias} con tickets activos"
        st.markdown(
            f"### 🏢 Sucursales FONASA "
            f"<span style='font-size:0.82rem; font-weight:400; color:rgba(255,255,255,0.5); margin-left:0.45rem;'>{resumen_txt}</span>",
            unsafe_allow_html=True,
        )
    with c_btn_add:
        if st.button("📥 Importar / Nueva", type="primary", use_container_width=True):
            _modal_importar_sucursales()
    with c_btn_health:
        if st.button("⚙️ Salud BD", use_container_width=True, help="Ver estado de PostgreSQL, tickets sin sucursal y vectores Qdrant"):
            _modal_salud_bd()

    if not catalogo_total:
        st.info("📭 Aún no hay sucursales registradas. Usa **📥 Importar / Nueva** arriba a la derecha para pegar tu planilla Excel.")
        return

    # --- 2. BUSCADOR Y FILTROS SIMPLES ---
    regiones_disp = sorted({(s.get("region") or "Sin región") for s in catalogo_total})
    f1, f2, f3 = st.columns([2.0, 1.1, 2.1], vertical_alignment="center")
    f_busq = f1.text_input(
        "Buscar",
        placeholder="🔎 Buscar por comuna, nombre, código MINSAL, dirección o IP...",
        label_visibility="collapsed",
    )
    f_reg = f2.selectbox("Región", ["Todas"] + regiones_disp, label_visibility="collapsed")
    f_op = f3.pills(
        "Filtro",
        options=["Todas", "Con Tickets Activos", "Con Dir. Nueva", "En Migración"],
        default="Todas",
        selection_mode="single",
        label_visibility="collapsed",
    )

    sucursales = db.listar_directorio_360(
        busqueda=f_busq,
        region=f_reg,
        filtro_operativo=f_op or "Todas",
    )

    if not sucursales:
        st.info("🔎 Ninguna sucursal coincide con tu búsqueda.")
        return

    # --- 3. TABLA DE SELECCIÓN DIRECTA ---
    filas_tabla = []
    for s in sucursales:
        dir_act = _clean_cell(s.get("direccion"))
        dir_nva = _clean_cell(s.get("direccion_nueva"))
        dir_mostrar = f"🆕 {dir_nva} (Antes: {dir_act})" if (dir_nva and dir_act) else (f"🆕 {dir_nva}" if dir_nva else (dir_act or "—"))
        t_act = int(s.get("tickets_activos") or 0)

        filas_tabla.append(
            {
                "codigo": s["codigo"],
                "nombre": s.get("nombre") or "—",
                "comuna": s.get("comuna") or "—",
                "region": s.get("region") or "—",
                "direccion": dir_mostrar,
                "estado": f"🟠 {t_act} ticket(s)" if t_act > 0 else "🟢 Operativa",
            }
        )

    table_ver = st.session_state.get("dir_table_ver", 0)
    st.caption("👇 Haz clic en una fila de la tabla para abrir su ficha completa abajo:")
    ev_sel = st.dataframe(
        pd.DataFrame(filas_tabla),
        key=f"tabla_suc_limpia_{table_ver}",
        use_container_width=True,
        hide_index=True,
        height=235,
        on_select="rerun",
        selection_mode="single-row",
        column_config={
            "codigo": st.column_config.TextColumn("Código MINSAL", width="small"),
            "nombre": st.column_config.TextColumn("Establecimiento", width="medium"),
            "comuna": st.column_config.TextColumn("Comuna", width="small"),
            "region": st.column_config.TextColumn("Región", width="small"),
            "direccion": st.column_config.TextColumn("Dirección", width="large"),
            "estado": st.column_config.TextColumn("Estado", width="small"),
        },
    )

    codigos_visibles = [s["codigo"] for s in sucursales]
    rows_sel = ev_sel.selection.rows if ev_sel and ev_sel.selection else []

    if rows_sel and 0 <= rows_sel[0] < len(sucursales):
        cod_sel = sucursales[rows_sel[0]]["codigo"]
        st.session_state.selected_sucursal_cod = cod_sel
    elif st.session_state.get("selected_sucursal_cod") in codigos_visibles:
        cod_sel = st.session_state.selected_sucursal_cod
    else:
        cod_sel = sucursales[0]["codigo"]
        st.session_state.selected_sucursal_cod = cod_sel

    resumen_sel = next(s for s in sucursales if s["codigo"] == cod_sel)
    detalle = db.obtener_detalle_360_sucursal(cod_sel)
    suc = detalle["sucursal"] or resumen_sel
    mig = detalle["migracion"]
    tickets_suc = detalle["tickets"]
    contactos_suc = detalle["contactos"]

    # --- 4. FICHA CLARA DE LA SUCURSAL SELECCIONADA ---
    col_ficha, col_hist = st.columns([1.2, 1.0], gap="medium")

    with col_ficha:
        with st.container(border=True):
            cod_safe = html.escape(str(suc.get("codigo") or ""))
            nom_safe = html.escape(str(suc.get("nombre") or "Establecimiento"))
            ub_terr = " · ".join(x for x in (suc.get("comuna"), suc.get("region")) if _clean_cell(x))
            n_act = int(resumen_sel.get("tickets_activos") or 0)

            pills = [f'<span class="suc-pill sp-slate suc-mono">{cod_safe}</span>']
            if ub_terr:
                pills.append(f'<span class="suc-pill sp-blue">📍 {html.escape(ub_terr)}</span>')
            pills.append(
                f'<span class="suc-pill sp-amber">🟠 {n_act} ticket(s) activo(s)</span>'
                if n_act > 0
                else '<span class="suc-pill sp-green">🟢 Sin incidentes activos</span>'
            )
            if _clean_cell(suc.get("ip_enlace")):
                pills.append(f'<span class="suc-pill sp-slate suc-mono">🌐 IP: {html.escape(str(suc["ip_enlace"]))}</span>')
            if mig and _clean_cell(mig.get("fase_actual")):
                pills.append(f'<span class="suc-pill sp-purple">🚀 {html.escape(str(mig["fase_actual"]))}</span>')

            st.markdown(
                f'<div class="suc-badges">{"".join(pills)}</div>'
                f'<div class="suc-name">{nom_safe}</div>',
                unsafe_allow_html=True,
            )

            dir_act_safe = html.escape(_clean_cell(suc.get("direccion")) or "No registrada")
            dir_nva_val = _clean_cell(suc.get("direccion_nueva"))
            dir_nva_safe = html.escape(dir_nva_val) if dir_nva_val else "<span style='color:rgba(255,255,255,0.38);'>Sin cambio de dirección</span>"
            cls_nva = "suc-box suc-box-new" if dir_nva_val else "suc-box"

            con_of = " · ".join(x for x in (_clean_cell(suc.get("contacto_nombre")), _clean_cell(suc.get("contacto_fono"))) if x)
            con_safe = html.escape(con_of or "No registrado")
            not_safe = html.escape(_clean_cell(suc.get("notas_extra")) or "Sin notas adicionales")

            mig_html = ""
            if mig:
                f_vis = html.escape(str(mig.get("fecha_visita") or "Sin fecha"))
                est_v = html.escape(str(mig.get("estado_visita") or "-"))
                obs_m = html.escape(_clean_cell(mig.get("observaciones")) or "-")
                mig_html = (
                    f'<div class="suc-box" style="margin-bottom:0.65rem;">'
                    f'<div class="suc-lbl">🚀 Migración Nacional</div>'
                    f'<div class="suc-val">Visita: <b>{f_vis}</b> ({est_v}) · {obs_m}</div>'
                    f"</div>"
                )

            st.markdown(
                f"""
                <div class="suc-grid">
                    <div class="suc-box">
                        <div class="suc-lbl">📍 Dirección Actual</div>
                        <div class="suc-val">{dir_act_safe}</div>
                    </div>
                    <div class="{cls_nva}">
                        <div class="suc-lbl">🚚 Dirección Nueva</div>
                        <div class="suc-val">{dir_nva_safe}</div>
                    </div>
                    <div class="suc-box">
                        <div class="suc-lbl">☎️ Contacto Oficial</div>
                        <div class="suc-val">{con_safe}</div>
                    </div>
                    <div class="suc-box">
                        <div class="suc-lbl">🛠️ Notas Técnicas / Alias</div>
                        <div class="suc-val">{not_safe}</div>
                    </div>
                </div>
                {mig_html}
                """,
                unsafe_allow_html=True,
            )

            # Usuarios activos en sitio
            u_left, u_right = st.columns([3.2, 1.2], vertical_alignment="center")
            u_left.markdown(f"**👥 Personas registradas en sitio** (`{len(contactos_suc)}`)")
            with u_right.popover("➕ Agregar", use_container_width=True):
                with st.form(f"add_usr_{cod_sel}", clear_on_submit=True):
                    p_nom = st.text_input("Nombre *")
                    p_con = st.text_input("Correo / Teléfono")
                    p_act = st.text_input("Anexo / IP")
                    if st.form_submit_button("Guardar", type="primary", use_container_width=True) and _clean_cell(p_nom):
                        db.registrar_contacto_sucursal(cod_sel, p_nom, p_con, p_act, fuente="Manual")
                        st.session_state.flash_directorio = "👤 Persona agregada a la sucursal."
                        st.rerun()

            if contactos_suc:
                filas_p = []
                for c in contactos_suc[:8]:
                    c_nom = html.escape(str(c.get("nombre") or "-"))
                    c_dat = html.escape(str(_clean_cell(c.get("contacto")) or "Sin contacto"))
                    c_act = _clean_cell(c.get("activos"))
                    badge_act = f'<span class="suc-pill sp-slate suc-mono">{html.escape(c_act)}</span>' if c_act else ""
                    filas_p.append(
                        f'<div class="suc-person">'
                        f'<div><b>{c_nom}</b> <span style="color:rgba(255,255,255,0.55); margin-left:0.35rem;">{c_dat}</span></div>'
                        f'{badge_act}</div>'
                    )
                st.markdown("".join(filas_p), unsafe_allow_html=True)
            else:
                st.caption("Se irán agregando automáticamente cuando subas tickets de esta sucursal.")

            # Desplegable limpio para editar o eliminar
            with st.expander("✏️ Editar datos o eliminar esta sucursal", expanded=False):
                with st.form(f"edit_suc_{cod_sel}", border=False):
                    ed_nom = st.text_input("Establecimiento *", value=suc.get("nombre") or "")
                    e1, e2 = st.columns(2)
                    ed_dir = e1.text_input("Dirección Actual", value=suc.get("direccion") or "")
                    ed_nva = e2.text_input("Dirección Nueva", value=suc.get("direccion_nueva") or "")

                    e3, e4, e5 = st.columns(3)
                    ed_com = e3.text_input("Comuna", value=suc.get("comuna") or "")
                    ed_prv = e4.text_input("Provincia", value=suc.get("provincia") or "")
                    ed_reg = e5.text_input("Región", value=suc.get("region") or "")

                    e6, e7, e8 = st.columns(3)
                    ed_ip = e6.text_input("IP Enlace", value=suc.get("ip_enlace") or "")
                    ed_con = e7.text_input("Contacto Oficial", value=suc.get("contacto_nombre") or "")
                    ed_fon = e8.text_input("Teléfono / Anexo", value=suc.get("contacto_fono") or "")

                    ed_not = st.text_area("Notas Técnicas / Alias", value=suc.get("notas_extra") or "", height=70)

                    if st.form_submit_button("💾 Guardar cambios", type="primary", use_container_width=True):
                        if _clean_cell(ed_nom):
                            upd = {
                                "codigo": cod_sel,
                                "nombre": _clean_cell(ed_nom),
                                "direccion": _clean_cell(ed_dir),
                                "direccion_nueva": _clean_cell(ed_nva),
                                "comuna": _clean_cell(ed_com),
                                "provincia": _clean_cell(ed_prv),
                                "region": _clean_cell(ed_reg),
                                "ip_enlace": _clean_cell(ed_ip),
                                "contacto_nombre": _clean_cell(ed_con),
                                "contacto_fono": _clean_cell(ed_fon),
                                "notas_extra": _clean_cell(ed_not),
                                "_edicion_manual": True,
                            }
                            db.upsert_sucursal_completa(upd)
                            try:
                                ai_engine.indexar_sucursal_qdrant(upd)
                            except Exception:
                                pass
                            st.session_state.dir_table_ver = table_ver + 1
                            st.session_state.flash_directorio = f"💾 Sucursal {cod_sel} actualizada."
                            st.rerun()

                st.divider()
                c_chk, c_del = st.columns([2, 1.2], vertical_alignment="center")
                confirmar_del = c_chk.checkbox(f"Confirmar borrado de {cod_sel}", key=f"chk_del_suc_{cod_sel}")
                if c_del.button("🗑️ Eliminar sucursal", disabled=not confirmar_del, use_container_width=True):
                    try:
                        pts = ai_engine.listar_puntos_qdrant(etiqueta=cod_sel, limite=50).get("puntos", [])
                        if pts:
                            ai_engine.eliminar_puntos_qdrant([p["id"] for p in pts])
                    except Exception:
                        pass
                    db.eliminar_sucursal(cod_sel)
                    st.session_state.pop("selected_sucursal_cod", None)
                    st.session_state.dir_table_ver = table_ver + 1
                    st.session_state.flash_directorio = f"🗑️ Sucursal {cod_sel} eliminada."
                    st.rerun()

    # --- COLUMNA DERECHA: HISTORIAL DE TICKETS DE LA SUCURSAL ---
    with col_hist:
        with st.container(border=True):
            st.markdown(f"**🎫 Historial de Incidencias en esta Sucursal** (`{len(tickets_suc)}`)")
            if not tickets_suc:
                st.markdown(
                    "<div style='padding:2.4rem 1rem; text-align:center; color:rgba(255,255,255,0.42); font-size:0.85rem;'>"
                    "🟢 Sin tickets registrados para esta sucursal."
                    "</div>",
                    unsafe_allow_html=True,
                )
            else:
                with st.container(height=390, border=False):
                    tarjetas = []
                    for tk in tickets_suc:
                        cerrado = tk.get("estado") == "Cerrado"
                        cls_card = "suc-tk-card suc-tk-closed" if cerrado else "suc-tk-card"
                        cls_est = "sp-slate" if cerrado else "sp-amber"

                        refs = [f"G:{html.escape(str(tk['id_gestick']))}" for _ in [1] if tk.get("id_gestick")] + [
                            f"E:{html.escape(str(tk['id_econecta']))}" for _ in [1] if tk.get("id_econecta")
                        ]
                        ref_str = f" · {' / '.join(refs)}" if refs else ""

                        fec = tk.get("actualizado_en") or tk.get("creado_en")
                        fec_s = fec.strftime("%d/%m/%Y %H:%M") if isinstance(fec, datetime) else html.escape(str(fec or "-"))

                        usu = _clean_cell(tk.get("usuario_afectado"))
                        usu_html = f"<div style='font-size:0.76rem; color:rgba(255,255,255,0.55); margin-top:0.2rem;'>👤 {html.escape(usu)}</div>" if usu else ""

                        sol = _clean_cell(tk.get("solucion_final"))
                        sol_html = f'<div class="suc-sol"><b>✅ Solución:</b> {html.escape(sol)}</div>' if sol else ""

                        tarjetas.append(
                            f'<div class="{cls_card}">'
                            f'<div style="display:flex; justify-content:space-between; align-items:center; margin-bottom:0.25rem;">'
                            f'<span class="suc-mono" style="color:#93C5FD; font-weight:600;">#{tk["id"]}{ref_str}</span>'
                            f'<div style="display:flex; gap:0.35rem; align-items:center;">'
                            f'<span class="suc-pill {cls_est}">{html.escape(str(tk.get("estado") or "-"))}</span>'
                            f'<span class="suc-mono" style="color:rgba(255,255,255,0.45);">{fec_s}</span>'
                            f"</div></div>"
                            f'<div style="font-size:0.86rem; font-weight:600; color:#F1F5F9;">{html.escape(str(tk.get("titulo") or ""))}</div>'
                            f"{usu_html}{sol_html}</div>"
                        )
                    st.markdown("".join(tarjetas), unsafe_allow_html=True)