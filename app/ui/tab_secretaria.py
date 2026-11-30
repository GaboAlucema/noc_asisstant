import streamlit as st
from services import db, ai_engine


def render():
    col_chat, col_nota = st.columns([2, 1])

    with col_nota:
        st.subheader("Guardar en Memoria (Qdrant)")
        st.caption("Resoluciones de tickets, ubicaciones de usuarios o informes técnicos.")
        with st.form("form_memoria", clear_on_submit=True):
            tipo_nota = st.selectbox("Tipo", ["ticket", "usuario", "procedimiento", "proveedor"])
            etiqueta = st.text_input("Etiqueta / Sucursal", placeholder="Ej: Contabilidad, 0403601-001")
            texto_nota = st.text_area("Detalle o resolución", height=140)
            if st.form_submit_button("Guardar nota", use_container_width=True):
                if texto_nota.strip():
                    with st.spinner("Guardando en memoria semántica..."):
                        ai_engine.guardar_memoria(texto_nota.strip(), tipo=tipo_nota, etiqueta=etiqueta or "general")
                    st.success("Guardado en Qdrant.")
                else:
                    st.warning("Escribe una nota antes de guardar.")

    with col_chat:
        st.subheader("Consulta a tu Secretaria")
        if "mensajes" not in st.session_state:
            st.session_state.mensajes = []

        for msg in st.session_state.mensajes:
            with st.chat_message(msg["role"]):
                st.markdown(msg["content"])

        if pregunta := st.chat_input("Ej: ¿Qué sabemos de Juan Pérez o cómo va Coquimbo?"):
            st.session_state.mensajes.append({"role": "user", "content": pregunta})
            with st.chat_message("user"):
                st.markdown(pregunta)

            with st.chat_message("assistant"):
                with st.spinner("Consultando PostgreSQL, Qdrant y Ollama..."):
                    sucs = db.buscar_sucursales()
                    migs = db.get_migracion()
                    contexto_sql = "SUCURSALES:\n" + "\n".join(
                        [f"- {s['codigo']} ({s['nombre']}): Dir={s['direccion']}, IP={s['ip_enlace']}, Contacto={s['contacto_nombre']} ({s['contacto_fono']})" for s in sucs]
                    )
                    contexto_sql += "\n\nMIGRACIÓN NACIONAL:\n" + "\n".join(
                        [f"- {m['codigo']} ({m['sucursal']}): Fase={m['fase_actual']}, Visita={m['fecha_visita']} ({m['estado_visita']}), Obs={m['observaciones']}" for m in migs]
                    )

                    contexto_qdrant = ai_engine.buscar_memoria(pregunta, limite=4)
                    respuesta = ai_engine.responder_asistente(pregunta, contexto_sql, contexto_qdrant)
                    st.markdown(respuesta)

                    if contexto_qdrant:
                        with st.expander("Antecedentes encontrados en Qdrant"):
                            for item in contexto_qdrant:
                                st.markdown(f"- **[{item.get('tipo')}]** ({item.get('fecha')}): {item.get('texto')}")

            st.session_state.mensajes.append({"role": "assistant", "content": respuesta})