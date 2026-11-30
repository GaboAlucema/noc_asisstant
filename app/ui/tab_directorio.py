import pandas as pd
import streamlit as st
from services import db


def render():
    col_dir, col_tar = st.columns(2)

    with col_dir:
        st.subheader("Directorio de Sucursales")
        with st.expander("➕ Agregar / Actualizar Sucursal"):
            with st.form("form_sucursal", clear_on_submit=True):
                s_cod = st.text_input("Código MINSAL (ej: 0403601-001)")
                s_nom = st.text_input("Nombre Sucursal")
                s_dir = st.text_input("Dirección")
                s_ip = st.text_input("IP Enlace")
                s_con = st.text_input("Contacto Local")
                s_fon = st.text_input("Teléfono / Anexo")
                s_not = st.text_area("Notas extra / Códigos de servicio")
                if st.form_submit_button("Guardar Sucursal"):
                    if s_cod.strip() and s_nom.strip():
                        db.upsert_sucursal(
                            s_cod, s_nom, direccion=s_dir or None, ip_enlace=s_ip or None,
                            contacto_nombre=s_con or None, contacto_fono=s_fon or None,
                            notas_extra=s_not or None
                        )
                        st.success("Sucursal guardada.")
                        st.rerun()

        busqueda = st.text_input("Buscar sucursal, código o contacto")
        sucursales = db.buscar_sucursales(busqueda)
        if sucursales:
            st.dataframe(
                pd.DataFrame(sucursales)[["codigo", "nombre", "direccion", "ip_enlace", "contacto_nombre", "contacto_fono"]],
                use_container_width=True,
                hide_index=True
            )

    with col_tar:
        st.subheader("Tareas (NOC y Personales)")
        with st.expander("➕ Nueva Tarea"):
            with st.form("form_tarea", clear_on_submit=True):
                t_cat = st.selectbox("Categoría", ["NOC", "Personal"])
                t_tit = st.text_input("Título")
                t_desc = st.text_area("Descripción")
                t_fec = st.date_input("Fecha límite", value=None)
                if st.form_submit_button("Agregar Tarea"):
                    if t_tit.strip():
                        db.agregar_tarea(t_tit.strip(), t_cat, t_desc.strip(), t_fec)
                        st.success("Tarea agregada.")
                        st.rerun()

        cat_filtro = st.radio("Ver:", ["Todas", "NOC", "Personal"], horizontal=True)
        tareas = db.get_tareas(None if cat_filtro == "Todas" else cat_filtro)
        for t in tareas:
            c_txt, c_btn = st.columns([4, 1])
            estado_icon = "✅" if t["estado"] == "Completada" else "⏳"
            c_txt.markdown(f"{estado_icon} **[{t['categoria']}]** {t['titulo']} *(Límite: {t['fecha_limite'] or 'Sin fecha'})*")
            if t["estado"] != "Completada":
                if c_btn.button("Listo", key=f"done_{t['id']}"):
                    with db.get_conn() as conn:
                        with conn.cursor() as cur:
                            cur.execute("UPDATE tareas SET estado = 'Completada' WHERE id = %s;", (t["id"],))
                    st.rerun()