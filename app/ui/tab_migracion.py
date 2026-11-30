import pandas as pd
import streamlit as st
from services import db, ai_engine

def _limpiar(val):
    if pd.isna(val):
        return None
    s = str(val).strip()
    return None if not s or s.lower() in {"none", "nan", "null"} else s

def render():
    st.subheader("Seguimiento de Cambio de Proveedor")

    with st.expander("📩 Procesar correo o tabla de proveedor con IA", expanded=True):
        correo_raw = st.text_area("Pega aquí el correo o tabla del proveedor:", height=130)
        if st.button("Analizar correo con Ollama"):
            if correo_raw.strip():
                with st.spinner("Extrayendo sucursales con qwen2.5:3b..."):
                    try:
                        lista = ai_engine.extraer_datos_migracion(correo_raw)
                        st.session_state.propuesta_mig = pd.DataFrame(lista)
                    except Exception as e:
                        st.error(f"Error al procesar: {e}")
            else:
                st.warning("Pega un correo o tabla primero.")

        if "propuesta_mig" in st.session_state and not st.session_state.propuesta_mig.empty:
            st.info(f"Se detectaron **{len(st.session_state.propuesta_mig)} sucursal(es)**. Revisa o edita antes de guardar:")
            df_editado = st.data_editor(
                st.session_state.propuesta_mig,
                num_rows="dynamic",
                use_container_width=True,
                key="editor_migracion"
            )

            c_ok, c_cancel = st.columns([2, 1])
            if c_ok.button("✅ Confirmar y Guardar todas en PostgreSQL", use_container_width=True):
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
                        notas_extra=datos_tec
                    )
                    if datos_tec:
                        ai_engine.guardar_memoria(f"Sucursal {nom} ({cod}): {datos_tec}", tipo="infraestructura", etiqueta=cod)
                    guardadas += 1

                del st.session_state.propuesta_mig
                st.success(f"Se guardaron {guardadas} sucursal(es) correctamente.")
                st.rerun()

            if c_cancel.button("Descartar", use_container_width=True):
                del st.session_state.propuesta_mig
                st.rerun()

    datos_mig = db.get_migracion()
    if datos_mig:
        df_mig = pd.DataFrame(datos_mig)
        m1, m2, m3, m4 = st.columns(4)
        m1.metric("Total Sucursales", len(df_mig))
        m2.metric("Factibilidad", int((df_mig["fase_actual"] == "Factibilidad Técnica").sum()))
        m3.metric("Instalación FO", int((df_mig["fase_actual"] == "Instalación FO").sum()))
        m4.metric("En Producción", int((df_mig["fase_actual"] == "Producción").sum()))

        filtro_fase = st.multiselect("Filtrar por fase", df_mig["fase_actual"].unique().tolist())
        if filtro_fase:
            df_mig = df_mig[df_mig["fase_actual"].isin(filtro_fase)]

        df_edit = st.data_editor(
            df_mig[["codigo", "sucursal", "fase_actual", "fecha_visita", "estado_visita", "contacto_nombre", "observaciones"]],
            disabled=["codigo", "sucursal"],
            use_container_width=True,
            hide_index=True,
            key="tabla_migracion_live"
        )

        if st.button("💾 Guardar cambios manuales"):
            for _, row in df_edit.iterrows():
                db.registrar_avance_migracion(
                    codigo_sucursal=row["codigo"],
                    nombre_sucursal=row["sucursal"],
                    fase_actual=_limpiar(row["fase_actual"]) or "Factibilidad Técnica",
                    fecha_visita=_limpiar(row["fecha_visita"]),
                    estado_visita=_limpiar(row["estado_visita"]) or "Pendiente",
                    observaciones=_limpiar(row["observaciones"]),
                    contacto_nombre=_limpiar(row["contacto_nombre"]),
                )
            st.success("Cambios guardados en PostgreSQL.")
            st.rerun()
    else:
        st.info("Aún no hay sucursales en seguimiento de migración.")