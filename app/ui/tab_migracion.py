from datetime import datetime
import pandas as pd
import streamlit as st
from services import ai_engine, db

FASES_MIGRACION = ["Factibilidad Técnica", "Instalación FO", "Pruebas", "Producción"]
ESTADOS_VISITA = ["Pendiente", "Tentativa", "Confirmada", "Realizada", "Reprogramada"]


def _asegurar_esquema():
    db.asegurar_esquema_bd()


def _limpiar(val) -> str | None:
    if val is None or pd.isna(val):
        return None
    s = str(val).strip()
    return None if not s or s.lower() in {"none", "nan", "null", "nat", "<na>"} else s


def _limpiar_fecha(val):
    if val is None or pd.isna(val):
        return None
    if isinstance(val, pd.Timestamp):
        return val.to_pydatetime()
    if isinstance(val, datetime):
        return val
    return _limpiar(val)


def _inyectar_estilos_migracion() -> None:
    st.markdown(
        """
        <style>
        .mig-kpi-grid {
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            gap: 0.75rem;
            margin: 0.35rem 0 0.9rem 0;
        }
        .mig-kpi-card {
            background: rgba(255, 255, 255, 0.025);
            border: 1px solid rgba(255, 255, 255, 0.08);
            border-radius: 10px;
            padding: 0.7rem 0.95rem;
        }
        .mig-kpi-lbl {
            font-size: 0.74rem;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: rgba(255, 255, 255, 0.60);
            display: flex;
            justify-content: space-between;
        }
        .mig-kpi-val {
            font-size: 1.6rem;
            font-weight: 700;
            margin-top: 0.25rem;
            color: #F8FAFC;
            font-variant-numeric: tabular-nums;
        }
        .mk-blue   { border-left: 3px solid #3B82F6; }
        .mk-amber  { border-left: 3px solid #F59E0B; }
        .mk-purple { border-left: 3px solid #8B5CF6; }
        .mk-green  { border-left: 3px solid #10B981; }
        @media (max-width: 900px) {
            .mig-kpi-grid { grid-template-columns: repeat(2, 1fr); }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _sincronizar_vector_sucursal(codigo_sucursal: str) -> None:
    try:
        det = db.obtener_detalle_360_sucursal(codigo_sucursal)
        if det.get("sucursal"):
            ai_engine.indexar_sucursal_qdrant(det["sucursal"])
    except Exception:
        pass


@st.dialog("🌐 Registrar Avances de Migración Nacional", width="large")
def _modal_ingesta_migracion() -> None:
    tab_ia, tab_manual = st.tabs(
        ["📩 Procesar Correo / Tabla con IA", "➕ Vincular Sucursal Manualmente"]
    )

    with tab_ia:
        st.caption("Pega tablas o correos del proveedor (visitas técnicas, instalaciones FO, contactos o switches/enlaces).")
        correo_raw = st.text_area(
            "Texto o tabla del proveedor",
            height=125,
            placeholder="Fecha VISITA | Estado | Código MINSAL | Sitio | Dirección | Contacto...",
            label_visibility="collapsed",
        )
        if st.button("⚡ Analizar con qwen2.5:3b", type="primary", use_container_width=True):
            if correo_raw.strip():
                with st.spinner("Extrayendo sucursales y normalizando fechas..."):
                    try:
                        lista = ai_engine.extraer_datos_migracion(correo_raw)
                        if lista:
                            st.session_state.propuesta_mig = pd.DataFrame(lista)
                        else:
                            st.warning("No se detectaron sucursales válidas en el texto.")
                    except Exception as e:
                        st.error(f"Error al procesar con IA: {e}")
            else:
                st.warning("Pega primero el texto o tabla del proveedor.")

        if "propuesta_mig" in st.session_state and not st.session_state.propuesta_mig.empty:
            df_prop = st.session_state.propuesta_mig.copy()
            if "fase_actual" in df_prop.columns:
                df_prop["fase_actual"] = df_prop["fase_actual"].fillna("Factibilidad Técnica")
            if "estado_visita" in df_prop.columns:
                df_prop["estado_visita"] = df_prop["estado_visita"].fillna("Tentativa")

            st.caption(f"✅ **{len(df_prop)} sucursal(es)** detectada(s). Revisa o ajusta cualquier celda antes de guardar:")
            df_editado = st.data_editor(
                df_prop,
                num_rows="dynamic",
                use_container_width=True,
                hide_index=True,
                key="editor_propuesta_mig",
                column_config={
                    "codigo_sucursal": st.column_config.TextColumn("Código MINSAL *", width="small"),
                    "nombre_sucursal": st.column_config.TextColumn("Establecimiento *", width="medium"),
                    "fase_actual": st.column_config.SelectboxColumn("Fase", options=FASES_MIGRACION, width="medium"),
                    "estado_visita": st.column_config.SelectboxColumn("Estado Visita", options=ESTADOS_VISITA, width="small"),
                    "fecha_visita": st.column_config.TextColumn("Fecha Visita", width="small"),
                },
            )

            c_ok, c_cancel = st.columns([2, 1])
            if c_ok.button("✅ Confirmar y Guardar en PostgreSQL + Qdrant", type="primary", use_container_width=True):
                guardadas = 0
                for _, row in df_editado.iterrows():
                    cod = _limpiar(row.get("codigo_sucursal"))
                    nom = _limpiar(row.get("nombre_sucursal"))
                    if not cod or not nom:
                        continue

                    datos_tec = _limpiar(row.get("datos_tecnicos"))
                    db.registrar_avance_migracion(
                        codigo_sucursal=cod,
                        nombre_sucursal=nom,
                        fase_actual=_limpiar(row.get("fase_actual")) or "Factibilidad Técnica",
                        fecha_visita=_limpiar(row.get("fecha_visita")),
                        estado_visita=_limpiar(row.get("estado_visita")) or "Tentativa",
                        observaciones=_limpiar(row.get("observaciones")),
                        direccion=_limpiar(row.get("direccion")),
                        contacto_nombre=_limpiar(row.get("contacto_nombre")),
                        contacto_fono=_limpiar(row.get("contacto_fono")),
                        notas_extra=datos_tec,
                    )
                    _sincronizar_vector_sucursal(cod)
                    guardadas += 1

                db.sincronizar_relaciones_noc()
                st.session_state.pop("propuesta_mig", None)
                st.session_state.mig_table_ver = st.session_state.get("mig_table_ver", 0) + 1
                st.session_state.flash_migracion = f"✅ {guardadas} sucursal(es) actualizadas en Migración Nacional."
                st.rerun()

            if c_cancel.button("🗑️ Descartar borrador", use_container_width=True):
                st.session_state.pop("propuesta_mig", None)
                st.rerun(scope="fragment")

    with tab_manual:
        catalogo = db.buscar_sucursales()
        with st.form("form_mig_manual", clear_on_submit=True, border=False):
            if catalogo:
                mapa_suc = {
                    s["codigo"]: f"{s['codigo']} — {s['nombre']} ({s.get('comuna') or 'S/C'})"
                    for s in catalogo
                }
                cod_sel = st.selectbox(
                    "Seleccionar sucursal del Directorio 360°",
                    options=[""] + list(mapa_suc.keys()),
                    format_func=lambda x: "— O ingresa una nueva abajo —" if x == "" else mapa_suc[x],
                )
            else:
                cod_sel = ""

            m1, m2 = st.columns([1, 2])
            cod_man = m1.text_input("Código MINSAL (si no está arriba)", placeholder="Ej: 0403601-001")
            nom_man = m2.text_input("Nombre Establecimiento (si es nueva)")

            f1, f2, f3 = st.columns(3)
            fase_m = f1.selectbox("Fase Actual", FASES_MIGRACION)
            est_m = f2.selectbox("Estado Visita", ESTADOS_VISITA, index=1)
            fec_m = f3.date_input("Fecha de Visita", value=None)

            obs_m = st.text_area("Observaciones / Bloqueos / Requerimientos de acceso", height=75)

            if st.form_submit_button("✅ Registrar en Seguimiento", type="primary", use_container_width=True):
                if cod_sel:
                    s_obj = next(s for s in catalogo if s["codigo"] == cod_sel)
                    cod_final, nom_final = s_obj["codigo"], s_obj["nombre"]
                else:
                    cod_final, nom_final = _limpiar(cod_man), _limpiar(nom_man)

                if not cod_final or not nom_final:
                    st.error("Selecciona una sucursal existente o indica Código MINSAL y Nombre.")
                else:
                    db.registrar_avance_migracion(
                        codigo_sucursal=cod_final,
                        nombre_sucursal=nom_final,
                        fase_actual=fase_m,
                        fecha_visita=datetime.combine(fec_m, datetime.min.time()) if fec_m else None,
                        estado_visita=est_m,
                        observaciones=_limpiar(obs_m),
                    )
                    _sincronizar_vector_sucursal(cod_final)
                    st.session_state.mig_table_ver = st.session_state.get("mig_table_ver", 0) + 1
                    st.session_state.flash_migracion = f"✅ {cod_final} incorporada al seguimiento de migración."
                    st.rerun()


def render() -> None:
    _asegurar_esquema()
    _inyectar_estilos_migracion()

    if aviso := st.session_state.pop("flash_migracion", None):
        st.toast(aviso, icon="🌐")

    hdr_l, hdr_r = st.columns([3.6, 1.4], vertical_alignment="center")
    with hdr_l:
        st.markdown(
            "### 🌐 Migración Nacional de Enlaces "
            "<span style='font-size:0.82rem; font-weight:400; color:rgba(255,255,255,0.5); margin-left:0.4rem;'>"
            "Factibilidad · Instalación FO · Pruebas · Paso a Producción</span>",
            unsafe_allow_html=True,
        )
    with hdr_r:
        if st.button("📩 Procesar Correo / Agregar Sede", type="primary", use_container_width=True):
            _modal_ingesta_migracion()

    datos_mig = db.get_migracion()
    if not datos_mig:
        st.info("📭 Aún no hay sucursales en seguimiento de migración. Usa **📩 Procesar Correo / Agregar Sede** arriba a la derecha.")
        return

    # --- 1. KPIs DE AVANCE NACIONAL ---
    total = len(datos_mig)
    n_fact = sum(1 for r in datos_mig if r.get("fase_actual") == "Factibilidad Técnica")
    n_inst = sum(1 for r in datos_mig if r.get("fase_actual") in ("Instalación FO", "Pruebas"))
    n_prod = sum(1 for r in datos_mig if r.get("fase_actual") == "Producción")
    pct_prod = int(round((n_prod / total) * 100)) if total else 0

    st.markdown(
        f"""
        <div class="mig-kpi-grid">
            <div class="mig-kpi-card mk-blue">
                <div class="mig-kpi-lbl"><span>Sedes en Seguimiento</span><span>🏢</span></div>
                <div class="mig-kpi-val">{total}</div>
            </div>
            <div class="mig-kpi-card mk-amber">
                <div class="mig-kpi-lbl"><span>Factibilidad Técnica</span><span>📋</span></div>
                <div class="mig-kpi-val">{n_fact}</div>
            </div>
            <div class="mig-kpi-card mk-purple">
                <div class="mig-kpi-lbl"><span>Instalación FO / Pruebas</span><span>🔧</span></div>
                <div class="mig-kpi-val">{n_inst}</div>
            </div>
            <div class="mig-kpi-card mk-green">
                <div class="mig-kpi-lbl"><span>En Producción ({pct_prod}%)</span><span>🟢</span></div>
                <div class="mig-kpi-val">{n_prod}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )

    # --- 2. BARRA DE FILTROS EN 1 SOLA FILA ---
    regiones_disp = sorted({(r.get("region") or "Sin región") for r in datos_mig})
    with st.container(border=True):
        fc1, fc2, fc3 = st.columns([1.8, 1.0, 2.2], vertical_alignment="center")
        f_busq = fc1.text_input(
            "Buscar",
            placeholder="🔎 Código MINSAL, sucursal, comuna, contacto u observación...",
            label_visibility="collapsed",
        )
        f_reg = fc2.selectbox("Región", ["Todas"] + regiones_disp, label_visibility="collapsed")
        f_fases = fc3.pills(
            "Fases",
            options=FASES_MIGRACION,
            default=FASES_MIGRACION,
            selection_mode="multi",
            label_visibility="collapsed",
        )

    fases_activas = set(f_fases) if f_fases else set(FASES_MIGRACION)
    q = f_busq.strip().lower()

    filtradas = []
    for r in datos_mig:
        fase_r = r.get("fase_actual") or "Factibilidad Técnica"
        if fase_r not in fases_activas and r.get("fase_actual") in FASES_MIGRACION:
            continue
        if f_reg != "Todas" and (r.get("region") or "Sin región") != f_reg:
            continue
        if q:
            blob = " ".join(
                str(r.get(k) or "")
                for k in ("codigo", "sucursal", "comuna", "region", "contacto_nombre", "observaciones")
            ).lower()
            if q not in blob:
                continue
        filtradas.append(r)

    if not filtradas:
        st.info("🔎 Ninguna sede coincide con los filtros actuales.")
        return

    # --- 3. TABLA EDITABLE VALIDADA ---
    df_orig = pd.DataFrame(filtradas)
    df_orig["comuna_fmt"] = df_orig["comuna"].fillna("—")
    df_orig["fecha_visita"] = pd.to_datetime(df_orig["fecha_visita"], errors="coerce")

    cols_vista = [
        "codigo",
        "sucursal",
        "comuna_fmt",
        "fase_actual",
        "fecha_visita",
        "estado_visita",
        "contacto_nombre",
        "contacto_fono",
        "observaciones",
    ]
    df_base = df_orig[cols_vista].copy()

    mig_ver = st.session_state.get("mig_table_ver", 0)
    st.caption("✏️ Edita cualquier fase, fecha, estado u observación directamente en la tabla y pulsa **Guardar cambios**:")
    df_edit = st.data_editor(
        df_base,
        disabled=["codigo", "sucursal", "comuna_fmt"],
        use_container_width=True,
        hide_index=True,
        height=340,
        key=f"tabla_migracion_live_{mig_ver}",
        column_config={
            "codigo": st.column_config.TextColumn("Código MINSAL", width="small"),
            "sucursal": st.column_config.TextColumn("Establecimiento", width="medium"),
            "comuna_fmt": st.column_config.TextColumn("Comuna", width="small"),
            "fase_actual": st.column_config.SelectboxColumn("Fase Actual", options=FASES_MIGRACION, required=True, width="medium"),
            "fecha_visita": st.column_config.DatetimeColumn("Fecha Visita", format="DD/MM/YYYY HH:mm", width="medium"),
            "estado_visita": st.column_config.SelectboxColumn("Estado Visita", options=ESTADOS_VISITA, required=True, width="small"),
            "contacto_nombre": st.column_config.TextColumn("Contacto en Sitio", width="medium"),
            "contacto_fono": st.column_config.TextColumn("Teléfono", width="small"),
            "observaciones": st.column_config.TextColumn("Observaciones / Estado Operativo", width="large"),
        },
    )

    if st.button("💾 Guardar cambios manuales", type="primary"):
        actualizadas = 0
        for idx, row in df_edit.iterrows():
            orig = df_base.loc[idx]
            hubo_cambio = (
                _limpiar(row["fase_actual"]) != _limpiar(orig["fase_actual"])
                or _limpiar_fecha(row["fecha_visita"]) != _limpiar_fecha(orig["fecha_visita"])
                or _limpiar(row["estado_visita"]) != _limpiar(orig["estado_visita"])
                or _limpiar(row["contacto_nombre"]) != _limpiar(orig["contacto_nombre"])
                or _limpiar(row["contacto_fono"]) != _limpiar(orig["contacto_fono"])
                or _limpiar(row["observaciones"]) != _limpiar(orig["observaciones"])
            )
            if not hubo_cambio:
                continue

            db.registrar_avance_migracion(
                codigo_sucursal=row["codigo"],
                nombre_sucursal=row["sucursal"],
                fase_actual=_limpiar(row["fase_actual"]) or "Factibilidad Técnica",
                fecha_visita=_limpiar_fecha(row["fecha_visita"]),
                estado_visita=_limpiar(row["estado_visita"]) or "Pendiente",
                observaciones=_limpiar(row["observaciones"]),
                contacto_nombre=_limpiar(row["contacto_nombre"]),
                contacto_fono=_limpiar(row["contacto_fono"]),
            )
            _sincronizar_vector_sucursal(row["codigo"])
            actualizadas += 1

        if actualizadas > 0:
            st.session_state.mig_table_ver = mig_ver + 1
            st.session_state.flash_migracion = f"💾 {actualizadas} sede(s) actualizadas en PostgreSQL y Qdrant."
            st.rerun()
        else:
            st.toast("No hay celdas modificadas por guardar.", icon="ℹ️")