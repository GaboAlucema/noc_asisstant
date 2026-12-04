from datetime import date, datetime
import hashlib
import html
import streamlit as st
from services import ai_engine, db

CATEGORIAS_TAREA = ["Jefatura / Ingeniería", "NOC", "Personal"]
PRIORIDADES_TAREA = ["Alta", "Media", "Baja"]
ESTADOS_TAREA = ["Pendiente", "En Curso", "Completada"]


def _asegurar_esquema():
    db.asegurar_esquema_bd()


def _hash_clave(prefijo: str, texto: str) -> str:
    digest = hashlib.md5(texto.strip().lower().encode("utf-8")).hexdigest()[:16]
    return f"{prefijo}_{digest}"


def _inyectar_estilos_secretaria() -> None:
    st.markdown(
        """
        <style>
        .sec-task-card {
            background: rgba(255, 255, 255, 0.025);
            border: 1px solid rgba(255, 255, 255, 0.08);
            border-left: 3px solid #3B82F6;
            border-radius: 8px;
            padding: 0.55rem 0.72rem;
            margin-bottom: 0.45rem;
        }
        .sec-task-high { border-left-color: #F59E0B; }
        .sec-task-done { border-left-color: #64748B; opacity: 0.72; }
        .sec-pill-row {
            display: flex;
            flex-wrap: wrap;
            gap: 0.32rem;
            margin-bottom: 0.28rem;
        }
        .sec-pill {
            font-size: 0.68rem;
            font-weight: 600;
            padding: 0.08rem 0.48rem;
            border-radius: 999px;
            border: 1px solid transparent;
        }
        .sp-proj { background: rgba(139, 92, 246, 0.16); color: #DDD6FE; border-color: rgba(139, 92, 246, 0.34); }
        .sp-cat  { background: rgba(59, 130, 246, 0.14); color: #93C5FD; border-color: rgba(59, 130, 246, 0.30); }
        .sp-high { background: rgba(245, 158, 11, 0.16); color: #FDE68A; border-color: rgba(245, 158, 11, 0.34); }
        .sp-gray { background: rgba(148, 163, 184, 0.12); color: #CBD5E1; border-color: rgba(148, 163, 184, 0.24); }
        .sec-task-title {
            font-size: 0.86rem;
            font-weight: 600;
            color: #F8FAFC;
            line-height: 1.32;
        }
        .sec-task-desc {
            font-size: 0.78rem;
            color: rgba(248, 250, 252, 0.70);
            margin-top: 0.22rem;
            line-height: 1.38;
            white-space: pre-wrap;
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _render_panel_encargos(tareas_activas: list[dict], todas_tareas: list[dict]) -> None:
    top_l, top_r = st.columns([2.2, 1.3], vertical_alignment="center")
    ver_modo = top_l.pills(
        "Filtro",
        options=["Activos", "Completados"],
        default="Activos",
        selection_mode="single",
        label_visibility="collapsed",
        key="pills_filtro_encargos",
    )
    with top_r.popover("➕ Nuevo", use_container_width=True):
        with st.form("form_encargo_rapido", clear_on_submit=True, border=False):
            t_tit = st.text_input("Encargo / Iniciativa *", placeholder="Ej: Dashboards sucursales LibreNMS")
            c1, c2 = st.columns(2)
            t_proy = c1.text_input("Proyecto / Sistema", placeholder="Ej: LibreNMS")
            t_pri = c2.selectbox("Prioridad", PRIORIDADES_TAREA, index=0)
            c3, c4 = st.columns(2)
            t_cat = c3.selectbox("Ámbito", CATEGORIAS_TAREA, index=0)
            t_fec = c4.date_input("Fecha objetivo", value=None)
            t_des = st.text_area("Alcance o notas", height=70, placeholder="Ej: Habilitar vistas por sucursal y cuentas para encargados zonales.")
            if st.form_submit_button("✅ Guardar", type="primary", use_container_width=True):
                if t_tit.strip():
                    db.agregar_tarea(
                        titulo=t_tit.strip(),
                        categoria=t_cat,
                        descripcion=t_des.strip(),
                        fecha_limite=t_fec,
                        proyecto=t_proy.strip() or None,
                        prioridad=t_pri,
                    )
                    st.toast("Encargo registrado.", icon="📌")
                    st.rerun()

    lista_mostrar = (
        tareas_activas
        if (ver_modo or "Activos") == "Activos"
        else [t for t in todas_tareas if t.get("estado") == "Completada"]
    )

    with st.container(height=395, border=False):
        if not lista_mostrar:
            st.markdown(
                "<div style='text-align:center; padding:3rem 0.8rem; color:rgba(255,255,255,0.42); font-size:0.83rem;'>"
                "📭 Sin encargos en esta vista.<br>"
                "<span style='font-size:0.75rem;'>Díctale un proyecto a la Secretaria en el chat o usa <b>➕ Nuevo</b> arriba.</span>"
                "</div>",
                unsafe_allow_html=True,
            )
            return

        for tar in lista_mostrar:
            tid = tar["id"]
            est = tar.get("estado") or "Pendiente"
            pri = tar.get("prioridad") or "Media"
            es_done = est == "Completada"
            cls_card = "sec-task-card sec-task-done" if es_done else (
                "sec-task-card sec-task-high" if pri == "Alta" else "sec-task-card"
            )

            pills = []
            if tar.get("proyecto"):
                pills.append(f'<span class="sec-pill sp-proj">🚀 {html.escape(str(tar["proyecto"]))}</span>')
            pills.append(f'<span class="sec-pill sp-cat">{html.escape(str(tar.get("categoria") or "NOC"))}</span>')
            pills.append(
                f'<span class="sec-pill {"sp-high" if pri == "Alta" else "sp-gray"}">{html.escape(est)} · {html.escape(pri)}</span>'
            )
            if tar.get("fecha_limite"):
                pills.append(f'<span class="sec-pill sp-gray">📅 {html.escape(str(tar["fecha_limite"]))}</span>')

            desc_html = (
                f'<div class="sec-task-desc">{html.escape(str(tar["descripcion"]))}</div>'
                if tar.get("descripcion")
                else ""
            )

            st.markdown(
                f'<div class="{cls_card}">'
                f'<div class="sec-pill-row">{"".join(pills)}</div>'
                f'<div class="sec-task-title">{html.escape(str(tar["titulo"]))}</div>'
                f"{desc_html}</div>",
                unsafe_allow_html=True,
            )

            b1, b2, b3 = st.columns([1.2, 1.2, 0.8])
            if not es_done:
                sig_est = "En Curso" if est == "Pendiente" else "Pendiente"
                lbl_est = "▶️ En Curso" if est == "Pendiente" else "⏸️ Pausar"
                if b1.button(lbl_est, key=f"t_step_{tid}", use_container_width=True):
                    db.actualizar_tarea(tid, estado=sig_est)
                    st.rerun()
                if b2.button("✅ Listo", key=f"t_done_{tid}", use_container_width=True):
                    db.actualizar_tarea(tid, estado="Completada")
                    st.toast(f"Completado: {tar['titulo'][:35]}", icon="✅")
                    st.rerun()
            else:
                if b1.button("🔄 Reabrir", key=f"t_reopen_{tid}", use_container_width=True):
                    db.actualizar_tarea(tid, estado="En Curso")
                    st.rerun()

            with b3.popover("✏️", use_container_width=True):
                with st.form(f"edit_tar_{tid}", border=False):
                    e_tit = st.text_input("Título", value=tar.get("titulo") or "")
                    e_pro = st.text_input("Proyecto", value=tar.get("proyecto") or "")
                    ec1, ec2 = st.columns(2)
                    idx_p = PRIORIDADES_TAREA.index(pri) if pri in PRIORIDADES_TAREA else 1
                    idx_e = ESTADOS_TAREA.index(est) if est in ESTADOS_TAREA else 0
                    e_pri = ec1.selectbox("Prioridad", PRIORIDADES_TAREA, index=idx_p)
                    e_est = ec2.selectbox("Estado", ESTADOS_TAREA, index=idx_e)
                    fec_val = tar.get("fecha_limite") if isinstance(tar.get("fecha_limite"), date) else None
                    e_fec = st.date_input("Fecha objetivo", value=fec_val)
                    e_des = st.text_area("Detalle / Avances", value=tar.get("descripcion") or "", height=75)
                    if st.form_submit_button("💾 Guardar", type="primary", use_container_width=True) and e_tit.strip():
                        db.actualizar_tarea(
                            tid,
                            estado=e_est,
                            titulo=e_tit.strip(),
                            descripcion=e_des.strip(),
                            proyecto=e_pro.strip() or None,
                            prioridad=e_pri,
                            fecha_limite=e_fec,
                        )
                        st.rerun()
                if st.button("🗑️ Eliminar encargo", key=f"del_tar_{tid}", use_container_width=True):
                    db.eliminar_tarea(tid)
                    st.rerun()


def render() -> None:
    _asegurar_esquema()
    _inyectar_estilos_secretaria()

    if aviso_sec := st.session_state.pop("flash_secretaria", None):
        st.toast(aviso_sec, icon="✨")

    hdr_l, hdr_r = st.columns([3.8, 1.2], vertical_alignment="center")
    with hdr_l:
        st.markdown(
            "### 💬 Secretaria Técnica y Proyectos "
            "<span style='font-size:0.82rem; font-weight:400; color:rgba(255,255,255,0.5); margin-left:0.4rem;'>"
            "Consultas 360° · Encargos de Jefatura / Ingeniería · Memoria Qdrant</span>",
            unsafe_allow_html=True,
        )
    with hdr_r:
        if st.button("🧹 Limpiar chat", use_container_width=True):
            st.session_state.mensajes = []
            st.rerun()

    todas_tareas = db.get_tareas(incluir_completadas=True)
    tareas_activas = [t for t in todas_tareas if t.get("estado") != "Completada"]

    col_chat, col_panel = st.columns([1.85, 1.15], gap="medium")

    # ==================== COLUMNA DERECHA: ENCARGOS VIVOS + MEMORIA QDRANT ====================
    with col_panel:
        with st.container(border=True):
            tab_encargos, tab_qdrant = st.tabs(
                [f"📌 Encargos y Proyectos ({len(tareas_activas)})", "🧠 Memoria Qdrant"]
            )

            with tab_encargos:
                _render_panel_encargos(tareas_activas, todas_tareas)

            with tab_qdrant:
                st.caption("Documenta procedimientos técnicos, comandos de switch, escalamientos o notas fijas.")
                with st.form("form_memoria_qdrant", clear_on_submit=True, border=False):
                    tipo_nota = st.selectbox(
                        "Categoría",
                        ["procedimiento", "infraestructura", "ticket_resuelto", "usuario", "proveedor"],
                    )
                    etiqueta = st.text_input(
                        "Etiqueta / Código MINSAL",
                        placeholder="Ej: LibreNMS, Switch-PoE, 0403601-001",
                    )
                    texto_nota = st.text_area(
                        "Conocimiento o procedimiento",
                        height=120,
                        placeholder="Ej: Para habilitar boca PoE en Monjitas 665 se solicita a R_PLATAFOR indicando anexo y MAC...",
                    )
                    if st.form_submit_button("💾 Indexar en Qdrant", type="primary", use_container_width=True):
                        if texto_nota.strip():
                            etq_clean = etiqueta.strip() or "general"
                            clave = _hash_clave(f"manual_{tipo_nota}_{etq_clean}", texto_nota)
                            with st.spinner("Generando embedding en Qdrant..."):
                                ai_engine.guardar_memoria(
                                    texto_nota.strip(),
                                    tipo=tipo_nota,
                                    etiqueta=etq_clean,
                                    clave_unica=clave,
                                )
                            st.toast("Procedimiento indexado en Qdrant.", icon="🧠")
                        else:
                            st.warning("Escribe el detalle antes de guardar.")

                st.divider()
                st.caption("💡 **Consultas rápidas en 1 clic:**")
                atajos = [
                    "¿Qué encargos de jefatura o proyectos tengo pendientes?",
                    "¿Qué tickets abiertos tenemos esperando a Entel o terceros?",
                    "¿Qué sucursales están en proceso de Migración Nacional?",
                ]
                for idx, texto_at in enumerate(atajos):
                    if st.button(texto_at, key=f"quick_ask_{idx}", use_container_width=True):
                        st.session_state.pregunta_rapida = texto_at
                        st.rerun()

    # ==================== COLUMNA IZQUIERDA: CHAT INTELIGENTE ====================
    with col_chat:
        if "mensajes" not in st.session_state:
            st.session_state.mensajes = []

        chat_box = st.container(height=490, border=True)
        with chat_box:
            if not st.session_state.mensajes:
                st.markdown(
                    "<div style='text-align:center; padding:4.5rem 1.2rem; color:rgba(255,255,255,0.42); font-size:0.86rem;'>"
                    "🤖 <b>Tu Secretaria Técnica está lista.</b><br><br>"
                    "<span style='font-size:0.78rem;'>"
                    "• Pregunta por cualquier sucursal, ticket Gestick/INC/Econecta o procedimiento.<br>"
                    "• Díctale encargos nuevos (ej: <i>\"Me solicitaron arreglar LibreNMS con dashboards para sucursales...\"</i>).<br>"
                    "• Enséñale IPs, alias o procedimientos para que los guarde en PostgreSQL y Qdrant."
                    "</span></div>",
                    unsafe_allow_html=True,
                )
            for msg in st.session_state.mensajes:
                with st.chat_message(msg["role"]):
                    st.markdown(msg["content"])
                    fuentes = msg.get("fuentes")
                    if fuentes and any(fuentes.get(k) for k in ("qdrant", "sucursales", "tickets", "tareas")):
                        with st.expander("🔎 Ver fuentes consultadas (PostgreSQL + Qdrant)", expanded=False):
                            if fuentes.get("sucursales"):
                                st.caption("**Sucursales SQL:** " + ", ".join(fuentes["sucursales"]))
                            if fuentes.get("tickets"):
                                st.caption("**Tickets SQL:** " + ", ".join(fuentes["tickets"]))
                            if fuentes.get("tareas"):
                                st.caption("**Encargos SQL:** " + ", ".join(fuentes["tareas"]))
                            for q in fuentes.get("qdrant", []):
                                st.markdown(
                                    f"- **`[{q.get('tipo')}]`** *(Ref: `{q.get('etiqueta', '-')}` · {q.get('fecha', '-')})*: {q.get('texto')}"
                                )

        pregunta_input = st.chat_input("Pregunta algo, dicta un nuevo encargo de jefatura o guarda un dato técnico...")
        pregunta = st.session_state.pop("pregunta_rapida", None) or pregunta_input

        if pregunta:
            st.session_state.mensajes.append({"role": "user", "content": pregunta})
            resumen_sql = {"sucursales": [], "tickets": [], "tareas": []}
            contexto_qdrant = []

            with chat_box:
                with st.chat_message("user"):
                    st.markdown(pregunta)

                with st.chat_message("assistant"):
                    with st.spinner("Consultando grafo relacional y qwen2.5:3b..."):
                        try:
                            plan = db.construir_contexto_relacional_secretaria(pregunta)
                            contexto_sql = plan["contexto_sql"]
                            resumen_sql = plan["fuentes"]
                            contexto_qdrant = (
                                ai_engine.buscar_memoria(pregunta, limite=3, score_minimo=0.60)
                                if plan["usar_qdrant"]
                                else []
                            )

                            resultado = ai_engine.responder_asistente(pregunta, contexto_sql, contexto_qdrant)
                            respuesta = resultado.get("respuesta") or "Listo."
                            accion = resultado.get("accion")
                            nota = ai_engine._limpiar_valor(resultado.get("nota_a_guardar"))
                            cod = ai_engine._limpiar_valor(resultado.get("codigo_sucursal"))

                            if accion == "crear_tarea":
                                tit_t = ai_engine._limpiar_valor(resultado.get("titulo_tarea")) or (nota[:120] if nota else pregunta[:120])
                                proy_t = ai_engine._limpiar_valor(resultado.get("proyecto_tarea"))
                                cat_raw = ai_engine._limpiar_valor(resultado.get("categoria_tarea")) or "Jefatura / Ingeniería"
                                cat_t = cat_raw if cat_raw in CATEGORIAS_TAREA else "Jefatura / Ingeniería"
                                pri_raw = ai_engine._limpiar_valor(resultado.get("prioridad_tarea")) or "Alta"
                                pri_t = pri_raw if pri_raw in PRIORIDADES_TAREA else "Media"
                                desc_t = nota or pregunta

                                nuevo_tid = db.agregar_tarea(
                                    titulo=tit_t,
                                    categoria=cat_t,
                                    descripcion=desc_t,
                                    proyecto=proy_t,
                                    prioridad=pri_t,
                                    codigo_sucursal=cod,
                                )
                                etq_proy = f" · Proyecto: `{proy_t}`" if proy_t else ""
                                respuesta += f"\n\n📌 *Encargo **#{nuevo_tid}** registrado en tu panel derecho ({cat_t}{etq_proy}).*"
                                st.session_state.flash_secretaria = f"📌 Nuevo encargo registrado: {tit_t[:45]}"

                            elif accion == "guardar_memoria" and nota:
                                if cod and db.agregar_nota_sucursal(cod, nota):
                                    respuesta += f"\n\n✅ *Datos técnicos anexados en PostgreSQL para `{cod.upper()}`.*"
                                else:
                                    ai_engine.guardar_memoria(
                                        nota,
                                        tipo="procedimiento",
                                        etiqueta=cod.upper() if cod else "general",
                                        clave_unica=_hash_clave("chat_proc", nota),
                                    )
                                    respuesta += "\n\n🧠 *Procedimiento indexado en memoria semántica (Qdrant).*"

                        except Exception as e:
                            respuesta = f"⚠️ **Error al procesar con Ollama:** `{e}`"

                        st.markdown(respuesta)

            st.session_state.mensajes.append(
                {
                    "role": "assistant",
                    "content": respuesta,
                    "fuentes": {
                        "sucursales": resumen_sql["sucursales"],
                        "tickets": resumen_sql["tickets"],
                        "tareas": resumen_sql["tareas"],
                        "qdrant": contexto_qdrant,
                    },
                }
            )
            st.rerun()