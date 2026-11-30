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

        # Contenedor con scroll fijo: mantiene el chat_input siempre abajo
        chat_box = st.container(height=480)
        with chat_box:
            for msg in st.session_state.mensajes:
                with st.chat_message(msg["role"]):
                    st.markdown(msg["content"])

        if pregunta := st.chat_input("Ej: ¿Qué sabemos de Juan Pérez o cómo va Coquimbo?"):
            st.session_state.mensajes.append({"role": "user", "content": pregunta})
            with chat_box:
                with st.chat_message("user"):
                    st.markdown(pregunta)

                with st.chat_message("assistant"):
                    with st.spinner("Consultando PostgreSQL, Qdrant y Ollama..."):
                        sucs = db.buscar_contexto_sucursales(pregunta)
                        tickets_act = db.listar_tickets(busqueda=pregunta)[:5]

                        bloques = [
                            f"<sucursal codigo=\"{s['codigo']}\" nombre=\"{s['nombre']}\">"
                            f"Dir: {s['direccion']} | Contacto: {s['contacto_nombre']} ({s['contacto_fono']}) | "
                            f"Fase: {s['fase_actual']} ({s['fecha_visita']}) | Notas: {s['notas_extra']}</sucursal>"
                            for s in sucs
                        ]
                        bloques += [
                            f"<ticket gestick=\"{t['id_gestick']}\" econecta=\"{t['id_econecta']}\" estado=\"{t['estado']}\">"
                            f"{t['titulo']} | Usuario: {t['usuario_afectado']} | Ubicacion: {t['ubicacion']} | Activos: {t['activos']}</ticket>"
                            for t in tickets_act
                        ]
                        contexto_sql = "\n".join(bloques) if bloques else "Sin registros coincidentes."

                        contexto_qdrant = ai_engine.buscar_memoria(pregunta, limite=4)
                        resultado = ai_engine.responder_asistente(pregunta, contexto_sql, contexto_qdrant)
                        respuesta = resultado.get("respuesta", "")

                        nota = ai_engine._limpiar_valor(resultado.get("nota_a_guardar"))
                        cod = ai_engine._limpiar_valor(resultado.get("codigo_sucursal"))

                        if resultado.get("guardar_datos") and nota:
                            if cod and db.agregar_nota_sucursal(cod, nota):
                                ai_engine.guardar_memoria(f"Sucursal {cod}: {nota}", tipo="sucursal_info", etiqueta=cod)
                                respuesta += f"\n\n✅ *Guardado en PostgreSQL y Qdrant para `{cod}`.*"
                            else:
                                ai_engine.guardar_memoria(nota, tipo="nota_chat", etiqueta="general")
                                respuesta += "\n\n✅ *Guardado en memoria semántica (Qdrant).*"

                        st.markdown(respuesta)

            st.session_state.mensajes.append({"role": "assistant", "content": respuesta})
            st.rerun()