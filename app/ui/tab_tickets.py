from datetime import datetime, time, timedelta
import html
import pandas as pd
import streamlit as st
from services import db, ai_engine

CATEGORIAS = ["Gestick", "Mesa Entel", "Econecta", "Correo", "Pendiente / Tarea", "Sucursales", "Seguimiento"]
ESTADOS = ["Pendiente", "En Gestión", "Esperando Tercero", "Resuelto - Falta Cerrar", "Cerrado"]
PRIORIDADES = ["Baja", "Media", "Alta", "Crítica"]


@st.cache_resource
def _asegurar_tablas():
    db.asegurar_columnas_seguimiento()
    return True


def _limpiar_texto(valor) -> str:
    if valor is None:
        return ""
    if isinstance(valor, list):
        return ", ".join(str(x).strip() for x in valor if str(x).strip())
    return str(valor).strip()


def _fijar_ticket_activo(ticket_id: int) -> None:
    st.session_state.selected_ticket_id = ticket_id
    st.session_state.noc_tabla_ver = st.session_state.get("noc_tabla_ver", 0) + 1


def _calcular_fecha_atajo(opcion: str, fecha_manual=None):
    ahora = datetime.now()
    if opcion == "⏱️ En 24 horas":
        return ahora + timedelta(hours=24)
    if opcion == "⏱️ En 36 horas":
        return ahora + timedelta(hours=36)
    if opcion == "🌅 Mañana 09:30":
        manana = (ahora + timedelta(days=1)).date()
        return datetime.combine(manana, time(9, 30))
    if opcion == "📅 Elegir fecha" and fecha_manual:
        return datetime.combine(fecha_manual, time(9, 30))
    return None


def _formatear_ref_tabla(t: dict) -> str:
    ges = _limpiar_texto(t.get("id_gestick"))
    ext = _limpiar_texto(t.get("id_econecta"))
    ext_fmt = ext if ext.upper().startswith("INC") else (f"E:{ext}" if ext else "")

    if ges and ext_fmt:
        return f"G:{ges} · {ext_fmt}"
    if ges:
        return f"G:{ges}"
    if ext_fmt:
        return ext_fmt
    if t.get("categoria") == "Pendiente / Tarea":
        return "📌 Pendiente"
    if t.get("categoria") == "Correo":
        return "📩 Correo s/n"
    return "—"


def _formatear_seguimiento_tabla(dt_seg, estado: str) -> str:
    if estado == "Cerrado" or not isinstance(dt_seg, datetime):
        return "—"
    ahora = datetime.now()
    if dt_seg <= ahora:
        return f"🔔 Cobrar ({dt_seg.strftime('%d/%m %H:%M')})"
    if dt_seg.date() == ahora.date():
        return f"⏳ Hoy {dt_seg.strftime('%H:%M')}"
    return f"🗓️ {dt_seg.strftime('%d/%m %H:%M')}"


def _seguimiento_vencido(t: dict) -> bool:
    seg = t.get("proximo_seguimiento")
    return t.get("estado") != "Cerrado" and isinstance(seg, datetime) and seg <= datetime.now()


def _preparar_borrador_con_absorcion(borrador_nuevo: dict, ticket_ant: dict) -> dict:
    """Combina el ticket nuevo (mandante) con los datos heredados del ticket anterior a absorber."""
    b = dict(borrador_nuevo or {})
    id_ges_nuevo = _limpiar_texto(b.get("id_gestick")) or _limpiar_texto(ticket_ant.get("id_gestick"))
    id_eco_heredado = _limpiar_texto(b.get("id_econecta")) or _limpiar_texto(ticket_ant.get("id_econecta"))

    rel_tokens = []
    for fuente in (
        b.get("casos_relacionados"),
        ticket_ant.get("id_gestick"),
        ticket_ant.get("id_econecta"),
        ticket_ant.get("casos_relacionados"),
    ):
        if not fuente:
            continue
        for tok in str(fuente).split(","):
            t_clean = tok.strip()
            if t_clean and t_clean not in (id_ges_nuevo, id_eco_heredado) and t_clean not in rel_tokens:
                rel_tokens.append(t_clean)

    estado_cand = _limpiar_texto(b.get("estado"))
    if not estado_cand or estado_cand in ("Resuelto - Falta Cerrar", "Cerrado"):
        estado_cand = "En Gestión"

    activos_comb = ai_engine.fusionar_activos_texto(
        _limpiar_texto(b.get("activos")),
        _limpiar_texto(ticket_ant.get("activos")),
    )

    return {
        "id_gestick": id_ges_nuevo or None,
        "id_econecta": id_eco_heredado or None,
        "casos_relacionados": ", ".join(rel_tokens) if rel_tokens else None,
        "categoria": _limpiar_texto(b.get("categoria")) or _limpiar_texto(ticket_ant.get("categoria")) or "Gestick",
        "titulo": _limpiar_texto(b.get("titulo")) or _limpiar_texto(ticket_ant.get("titulo")),
        "descripcion": _limpiar_texto(b.get("descripcion")) or _limpiar_texto(ticket_ant.get("descripcion")),
        "usuario_afectado": _limpiar_texto(b.get("usuario_afectado")) or _limpiar_texto(ticket_ant.get("usuario_afectado")),
        "contacto_usuario": _limpiar_texto(b.get("contacto_usuario")) or _limpiar_texto(ticket_ant.get("contacto_usuario")),
        "ubicacion": _limpiar_texto(b.get("ubicacion")) or _limpiar_texto(ticket_ant.get("ubicacion")),
        "codigo_sucursal": _limpiar_texto(b.get("codigo_sucursal")) or _limpiar_texto(ticket_ant.get("codigo_sucursal")) or None,
        "activos": activos_comb,
        "estado": estado_cand,
        "ultimo_avance": _limpiar_texto(b.get("ultimo_avance")) or None,
    }


def _inyectar_estilos_noc() -> None:
    st.markdown(
        """
        <style>
        .noc-kpi-grid {
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            gap: 0.75rem;
            margin: 0.35rem 0 0.9rem 0;
        }
        .noc-kpi-card {
            background: rgba(255, 255, 255, 0.025);
            border: 1px solid rgba(255, 255, 255, 0.08);
            border-radius: 10px;
            padding: 0.7rem 0.95rem;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
        }
        .noc-kpi-top {
            display: flex;
            align-items: center;
            justify-content: space-between;
            font-size: 0.74rem;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: rgba(255, 255, 255, 0.60);
        }
        .noc-kpi-val {
            font-size: 1.6rem;
            font-weight: 700;
            line-height: 1.2;
            margin-top: 0.25rem;
            color: #F8FAFC;
            font-variant-numeric: tabular-nums;
        }
        .kpi-blue { border-left: 3px solid #3B82F6; }
        .kpi-amber { border-left: 3px solid #F59E0B; }
        .kpi-red { border-left: 3px solid #EF4444; }
        .kpi-emerald { border-left: 3px solid #10B981; }

        .noc-badge-row {
            display: flex;
            flex-wrap: wrap;
            gap: 0.38rem;
            align-items: center;
            margin-bottom: 0.55rem;
        }
        .noc-badge {
            display: inline-flex;
            align-items: center;
            gap: 0.28rem;
            padding: 0.16rem 0.56rem;
            border-radius: 999px;
            font-size: 0.72rem;
            font-weight: 600;
            border: 1px solid transparent;
            white-space: nowrap;
        }
        .noc-mono {
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            font-size: 0.72rem;
        }
        .b-blue { background: rgba(59, 130, 246, 0.15); color: #93C5FD; border-color: rgba(59, 130, 246, 0.32); }
        .b-amber { background: rgba(245, 158, 11, 0.15); color: #FCD34D; border-color: rgba(245, 158, 11, 0.32); }
        .b-orange { background: rgba(249, 115, 22, 0.15); color: #FDBA74; border-color: rgba(249, 115, 22, 0.32); }
        .b-red { background: rgba(239, 68, 68, 0.18); color: #FCA5A5; border-color: rgba(239, 68, 68, 0.40); }
        .b-green { background: rgba(16, 185, 129, 0.15); color: #6EE7B7; border-color: rgba(16, 185, 129, 0.32); }
        .b-slate { background: rgba(148, 163, 184, 0.12); color: #CBD5E1; border-color: rgba(148, 163, 184, 0.24); }
        .b-purple { background: rgba(168, 85, 247, 0.14); color: #D8B4FE; border-color: rgba(168, 85, 247, 0.30); }

        .noc-ticket-title {
            font-size: 1.08rem;
            font-weight: 650;
            color: #F8FAFC;
            line-height: 1.35;
            margin: 0.1rem 0 0.6rem 0;
        }
        .noc-suc-banner {
            background: rgba(59, 130, 246, 0.08);
            border: 1px solid rgba(59, 130, 246, 0.25);
            border-radius: 8px;
            padding: 0.48rem 0.72rem;
            font-size: 0.80rem;
            color: #DBEAFE;
            margin-bottom: 0.6rem;
        }
        .noc-desc-box {
            background: rgba(255, 255, 255, 0.025);
            border: 1px solid rgba(255, 255, 255, 0.07);
            border-radius: 8px;
            padding: 0.6rem 0.78rem;
            font-size: 0.85rem;
            line-height: 1.46;
            color: rgba(248, 250, 252, 0.88);
            margin-bottom: 0.65rem;
            white-space: pre-wrap;
            word-break: break-word;
        }
        .noc-meta-grid {
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 0.5rem;
            margin-bottom: 0.6rem;
        }
        .noc-meta-item {
            background: rgba(255, 255, 255, 0.02);
            border: 1px solid rgba(255, 255, 255, 0.06);
            border-radius: 8px;
            padding: 0.45rem 0.65rem;
        }
        .noc-meta-label {
            font-size: 0.67rem;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: rgba(255, 255, 255, 0.46);
            margin-bottom: 0.1rem;
        }
        .noc-meta-value {
            font-size: 0.82rem;
            font-weight: 500;
            color: #E2E8F0;
            word-break: break-word;
        }
        .noc-sol-banner {
            background: rgba(16, 185, 129, 0.09);
            border: 1px solid rgba(16, 185, 129, 0.28);
            border-radius: 8px;
            padding: 0.52rem 0.72rem;
            font-size: 0.82rem;
            color: #D1FAE5;
            margin-bottom: 0.55rem;
            white-space: pre-wrap;
        }

        .noc-timeline {
            position: relative;
            margin: 0.35rem 0 0.25rem 0.45rem;
            padding-left: 1.15rem;
            border-left: 2px solid rgba(255, 255, 255, 0.10);
        }
        .noc-tl-item {
            position: relative;
            margin-bottom: 0.7rem;
            background: rgba(255, 255, 255, 0.025);
            border: 1px solid rgba(255, 255, 255, 0.07);
            border-radius: 8px;
            padding: 0.52rem 0.72rem;
        }
        .noc-tl-dot {
            position: absolute;
            left: -1.53rem;
            top: 0.7rem;
            width: 10px;
            height: 10px;
            border-radius: 50%;
            background: #3B82F6;
            border: 2px solid #0F172A;
            box-shadow: 0 0 0 2px rgba(59, 130, 246, 0.25);
        }
        .noc-tl-item:first-child .noc-tl-dot {
            background: #10B981;
            box-shadow: 0 0 0 3px rgba(16, 185, 129, 0.25);
        }
        .noc-tl-time {
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            font-size: 0.70rem;
            color: #93C5FD;
            background: rgba(59, 130, 246, 0.12);
            border: 1px solid rgba(59, 130, 246, 0.24);
            padding: 0.06rem 0.4rem;
            border-radius: 5px;
            display: inline-block;
            margin-bottom: 0.26rem;
        }
        .noc-tl-body {
            font-size: 0.83rem;
            line-height: 1.44;
            color: rgba(248, 250, 252, 0.90);
            white-space: pre-wrap;
            word-break: break-word;
        }
        @media (max-width: 900px) {
            .noc-kpi-grid { grid-template-columns: repeat(2, 1fr); }
            .noc-meta-grid { grid-template-columns: 1fr; }
        }
        </style>
        """,
        unsafe_allow_html=True,
    )


def _clase_estado(estado: str) -> str:
    return {
        "Pendiente": "b-amber",
        "En Gestión": "b-blue",
        "Esperando Tercero": "b-orange",
        "Resuelto - Falta Cerrar": "b-green",
        "Cerrado": "b-slate",
    }.get(estado, "b-slate")


def _clase_prioridad(prioridad: str) -> str:
    return {
        "Crítica": "b-red",
        "Alta": "b-orange",
        "Media": "b-blue",
        "Baja": "b-slate",
    }.get(prioridad, "b-slate")


def _fmt_fecha(valor) -> str:
    if isinstance(valor, datetime):
        return valor.strftime("%d/%m/%Y %H:%M")
    if valor:
        return str(valor)
    return "-"


def _indexar_solucion_qdrant(
    ticket_id: int,
    titulo: str,
    solucion_final: str,
    id_gestick=None,
    id_econecta=None,
    ubicacion=None,
    activos=None,
) -> None:
    ref_id = _limpiar_texto(id_gestick) or _limpiar_texto(id_econecta) or str(ticket_id)
    ubi_clean = _limpiar_texto(ubicacion) or "General"
    act_clean = _limpiar_texto(activos) or "N/A"
    sol_clean = _limpiar_texto(solucion_final)
    texto_resumen = (
        f"Ticket {ref_id} ({ubi_clean}) - Problema: {titulo}. "
        f"Activos: {act_clean}. Procedimiento de solución: {sol_clean}"
    )
    ai_engine.guardar_memoria(
        texto_resumen,
        tipo="ticket_resuelto",
        etiqueta=str(ref_id),
        clave_unica=f"ticket_sol_{ticket_id}",
    )


def _generar_plantilla_entel(t_sel: dict) -> str:
    ref_ext = _limpiar_texto(t_sel.get("id_econecta")) or "S/N"
    ubi = _limpiar_texto(t_sel.get("ubicacion")) or "sucursal FONASA"
    act = _limpiar_texto(t_sel.get("activos"))
    act_txt = f" ({act})" if act else ""

    if t_sel.get("estado") == "Resuelto - Falta Cerrar":
        return (
            f"Estimados Mesa de Soporte Entel,\n\n"
            f"Junto con saludar, respecto al ticket {ref_ext} asociado a {ubi}{act_txt}, "
            f"observamos que el servicio/enlace ya se encuentra operativo. "
            f"Favor confirmar causa raíz de la incidencia (RFO) y validar si quedan acciones pendientes antes de proceder al cierre.\n\n"
            f"Quedo atento a sus comentarios.\nSaludos,"
        )
    return (
        f"Estimados Mesa de Soporte Entel,\n\n"
        f"Junto con saludar, solicito favor actualización de estado y avances para el ticket {ref_ext} "
        f"asociado a {ubi}{act_txt} ({t_sel.get('titulo')}).\n\n"
        f"Quedo atento a sus comentarios.\nSaludos,"
    )


@st.dialog("📥 Nuevo Registro NOC (Ticket, Hilo Entel o Pendiente)", width="large")
def _modal_nuevo_ticket() -> None:
    tab_ia, tab_rapido = st.tabs(
        ["⚡ Pegar Ticket / Hilo de Correo (con IA)", "📌 Correo s/n o Pendiente Rápido"]
    )

    with tab_ia:
        form_ver = st.session_state.get("modal_form_ver", 0)
        col_raw, col_btn = st.columns([4, 1], vertical_alignment="bottom")
        raw_ticket = col_raw.text_area(
            "Texto fuente",
            height=100,
            placeholder="Pega fila de Gestick, hilo con Mesa Entel (INC...), correo Econecta o tarjeta de Planner...",
            label_visibility="collapsed",
            key=f"modal_raw_input_{form_ver}",
        )
        if col_btn.button("⚡ Extraer con IA\n(Regex + Ollama)", type="primary", use_container_width=True):
            if raw_ticket.strip():
                with st.spinner("Analizando texto, códigos y contexto..."):
                    try:
                        extraido = ai_engine.extraer_ticket_ia(raw_ticket)
                        st.session_state.borrador_ticket_base = dict(extraido)
                        st.session_state.borrador_ticket = dict(extraido)
                        st.session_state.pop("absorber_ticket_obj", None)
                        st.session_state.modal_form_ver = form_ver + 1
                        st.rerun(scope="fragment")
                    except Exception as e:
                        st.error(f"Error al extraer con IA: {e}")
            else:
                st.warning("Pega primero el texto del caso.")

        b = st.session_state.get("borrador_ticket", {})
        abs_obj = st.session_state.get("absorber_ticket_obj")

        # Si el usuario ya eligió absorber un ticket anterior, muestra el banner de confirmación activa
        if abs_obj:
            n_avances_prev = len(db.get_avances_ticket(abs_obj["id"]))
            with st.container(border=True):
                ab_info, ab_cancel = st.columns([4, 1], vertical_alignment="center")
                ab_info.success(
                    f"🔄 **Absorbiendo Ticket #{abs_obj['id']}** (`{_formatear_ref_tabla(abs_obj)}` · Estado previo: `{abs_obj.get('estado')}`)\n\n"
                    f"Se pre-cargaron sus códigos y datos en el formulario inferior. Al guardar, este **nuevo ticket quedará activo** "
                    f"arrastrando los **{n_avances_prev} registro(s)** previos de bitácora y reemplazando a `#{abs_obj['id']}`."
                )
                if ab_cancel.button("✖ Cancelar", key=f"cancel_abs_{form_ver}", use_container_width=True):
                    st.session_state.borrador_ticket = dict(st.session_state.get("borrador_ticket_base", b))
                    st.session_state.pop("absorber_ticket_obj", None)
                    st.session_state.modal_form_ver = form_ver + 1
                    st.rerun(scope="fragment")

        elif b:
            id_ges_cand = _limpiar_texto(b.get("id_gestick")) or None
            id_eco_cand = _limpiar_texto(b.get("id_econecta")) or None
            dup = db.buscar_ticket_duplicado(id_ges_cand, id_eco_cand) if (id_ges_cand or id_eco_cand) else None

            if dup:
                es_nuevo_gestick = bool(id_ges_cand and id_ges_cand != _limpiar_texto(dup.get("id_gestick")))
                with st.container(border=True):
                    st.warning(
                        f"⚠️ **Código compartido con Ticket #{dup['id']}** `[{dup.get('estado')}]` — **{dup['titulo']}** "
                        f"(`{_formatear_ref_tabla(dup)}`)"
                    )
                    dc1, dc2 = st.columns(2)
                    if dc1.button(
                        f"📥 Absorber #{dup['id']} en este nuevo ticket",
                        key=f"abs_dup_{dup['id']}_{form_ver}",
                        type="primary" if es_nuevo_gestick else "secondary",
                        use_container_width=True,
                    ):
                        st.session_state.borrador_ticket = _preparar_borrador_con_absorcion(b, dup)
                        st.session_state.absorber_ticket_obj = dict(dup)
                        st.session_state.modal_form_ver = form_ver + 1
                        st.rerun(scope="fragment")

                    if dc2.button(
                        f"🔗 Sumar como avance al #{dup['id']} actual",
                        key=f"sum_dup_{dup['id']}_{form_ver}",
                        type="secondary" if es_nuevo_gestick else "primary",
                        use_container_width=True,
                    ):
                        partes_fusion = [
                            f"[Actualización cruzada] Ref: {id_eco_cand or id_ges_cand or '-'}",
                            _limpiar_texto(b.get("ultimo_avance")) or _limpiar_texto(b.get("descripcion")),
                        ]
                        db.agregar_avance_ticket(dup["id"], " | ".join(p for p in partes_fusion if p))
                        db.vincular_caso_en_ticket_padre(dup["id"], nuevo_gestick=id_ges_cand, nuevo_econecta=id_eco_cand)
                        if dup.get("estado") == "Cerrado":
                            db.actualizar_ticket(
                                dup["id"],
                                id_gestick=dup.get("id_gestick") or id_ges_cand,
                                id_econecta=dup.get("id_econecta") or id_eco_cand,
                                casos_relacionados=dup.get("casos_relacionados"),
                                estado="En Gestión",
                                prioridad=dup.get("prioridad"),
                                ubicacion=dup.get("ubicacion"),
                                activos=dup.get("activos"),
                                solucion_final=dup.get("solucion_final"),
                            )
                        st.session_state.pop("borrador_ticket", None)
                        st.session_state.pop("borrador_ticket_base", None)
                        _fijar_ticket_activo(dup["id"])
                        st.session_state.flash_top = f"🔗 Información sumada al Ticket #{dup['id']}."
                        st.rerun()

            ubi_cand = _limpiar_texto(b.get("ubicacion")) or None
            cod_cand = _limpiar_texto(b.get("codigo_sucursal")) or None
            act_cand = _limpiar_texto(b.get("activos")) or None
            usu_cand = _limpiar_texto(b.get("usuario_afectado")) or None
            ref_cand = _limpiar_texto(b.get("casos_relacionados")) or None

            similares = db.buscar_tickets_similares(
                ubicacion=ubi_cand,
                codigo_sucursal=cod_cand,
                activos=act_cand,
                usuario_afectado=usu_cand,
                referencias=ref_cand,
                limite=4,
            )
            antecedentes = [t for t in similares.get("antecedentes", []) if not dup or t["id"] != dup["id"]]

            if antecedentes:
                with st.container(border=True):
                    st.markdown("**🔄 Tickets previos detectados (misma referencia, anexo, usuario o sucursal):**")
                    for s_tk in antecedentes:
                        es_cerrado = s_tk.get("estado") == "Cerrado"
                        sc_txt, sc_abs, sc_agr = st.columns([3.0, 1.35, 0.95], vertical_alignment="center")
                        sc_txt.caption(
                            f"**#{s_tk['id']}** `[{s_tk['estado']}]` · {_formatear_ref_tabla(s_tk)} · "
                            f"**{s_tk['titulo']}** ({s_tk.get('usuario_afectado') or '-'})"
                        )
                        if sc_abs.button(
                            f"📥 Absorber #{s_tk['id']}",
                            key=f"abs_sim_{s_tk['id']}_{form_ver}",
                            type="primary",
                            help="Mantiene este NUEVO ticket como principal y arrastra los códigos, activos y bitácora del anterior.",
                            use_container_width=True,
                        ):
                            st.session_state.borrador_ticket = _preparar_borrador_con_absorcion(b, s_tk)
                            st.session_state.absorber_ticket_obj = dict(s_tk)
                            st.session_state.modal_form_ver = form_ver + 1
                            st.rerun(scope="fragment")

                        if sc_agr.button(
                            f"🔗 En #{s_tk['id']}",
                            key=f"agrupar_sim_{s_tk['id']}_{form_ver}",
                            disabled=es_cerrado,
                            help="Agrupa como nota secundaria dentro del ticket antiguo (solo si sigue abierto).",
                            use_container_width=True,
                        ):
                            nota_rep = (
                                f"[Caso agrupado {id_ges_cand or id_eco_cand or 's/n'}] "
                                f"Reportado por {usu_cand or 'otro usuario'} "
                                f"({_limpiar_texto(b.get('contacto_usuario')) or '-'}). "
                                f"Activos: {act_cand or '-'}. {_limpiar_texto(b.get('descripcion'))}"
                            )
                            db.vincular_caso_en_ticket_padre(
                                s_tk["id"], nuevo_gestick=id_ges_cand, nuevo_econecta=id_eco_cand, nota_adicional=nota_rep
                            )
                            st.session_state.pop("borrador_ticket", None)
                            st.session_state.pop("borrador_ticket_base", None)
                            _fijar_ticket_activo(s_tk["id"])
                            st.session_state.flash_top = f"🔗 Caso agrupado dentro de Ticket #{s_tk['id']}."
                            st.rerun()

            consulta_qdrant = f"{_limpiar_texto(b.get('titulo'))} {ubi_cand or ''} {_limpiar_texto(b.get('descripcion'))}".strip()
            sols_qdrant = ai_engine.buscar_soluciones_similares(consulta_qdrant, limite=2, score_minimo=0.68) if consulta_qdrant else []
            if similares["cerrados"] or sols_qdrant:
                with st.container(border=True):
                    st.markdown("**💡 Soluciones históricas documentadas de referencia:**")
                    for c_tk in similares["cerrados"][:2]:
                        st.success(
                            f"**Ticket Cerrado #{c_tk['id']}** ({c_tk.get('ubicacion') or '-'}) — *{c_tk['titulo']}*\n\n"
                            f"**Solución aplicada:** {c_tk['solucion_final']}"
                        )
                    for q_hit in sols_qdrant:
                        st.info(
                            f"**Memoria Qdrant** ({int(q_hit.get('score', 0) * 100)}% similitud · Ref: `{q_hit.get('etiqueta', '-')}`)\n\n"
                            f"{q_hit.get('texto', '')}"
                        )

        with st.form(f"form_modal_nuevo_ticket_{form_ver}", border=True):
            c1, c2, c3, c4 = st.columns(4)
            f_ges = c1.text_input("ID Gestick", value=_limpiar_texto(b.get("id_gestick")), placeholder="Ej: 647268")
            f_eco = c2.text_input("ID Externo (Econecta / INC)", value=_limpiar_texto(b.get("id_econecta")), placeholder="Ej: 2611-0837")
            f_rel = c3.text_input("Casos Relacionados", value=_limpiar_texto(b.get("casos_relacionados")), placeholder="Ej: 646187")
            cat_cand = _limpiar_texto(b.get("categoria"))
            cat_idx = CATEGORIAS.index(cat_cand) if cat_cand in CATEGORIAS else 0
            f_cat = c4.selectbox("Origen / Categoría", CATEGORIAS, index=cat_idx)

            t1, t2, t3, t4 = st.columns([2.6, 1.1, 0.9, 1.2])
            f_tit = t1.text_input("Título / Resumen *", value=_limpiar_texto(b.get("titulo")))
            est_cand = _limpiar_texto(b.get("estado"))
            est_idx = ESTADOS.index(est_cand) if est_cand in ESTADOS else 1
            f_est = t2.selectbox("Estado Inicial", ESTADOS, index=est_idx)
            f_pri = t3.selectbox("Prioridad", PRIORIDADES, index=1)

            idx_seg_def = 1 if (cat_cand == "Mesa Entel" or est_cand == "Esperando Tercero") else 0
            f_seg_op = t4.selectbox(
                "Recordar seguimiento",
                ["Sin alarma", "⏱️ En 24 horas", "⏱️ En 36 horas", "🌅 Mañana 09:30"],
                index=idx_seg_def,
            )

            u1, u2, u3, u4 = st.columns(4)
            f_usu = u1.text_input("Usuario Afectado", value=_limpiar_texto(b.get("usuario_afectado")))
            f_con = u2.text_input("Contacto FONASA", value=_limpiar_texto(b.get("contacto_usuario")))
            f_ubi = u3.text_input("Ubicación / Sucursal", value=_limpiar_texto(b.get("ubicacion")))
            f_act = u4.text_input("Activos (Anexo, IP, MAC)", value=_limpiar_texto(b.get("activos")))

            f_des = st.text_area("Descripción técnica", value=_limpiar_texto(b.get("descripcion")), height=70)
            f_ava = st.text_input("Avance inicial de bitácora (opcional)", value=_limpiar_texto(b.get("ultimo_avance")))

            lbl_submit = (
                f"✅ Registrar Nuevo Ticket y Absorber #{abs_obj['id']}"
                if abs_obj
                else "✅ Registrar Ticket"
            )
            b_limpiar, b_guardar = st.columns([1, 2])
            limpiar_borrador = b_limpiar.form_submit_button("🧹 Limpiar campos", use_container_width=True)
            guardar_nuevo = b_guardar.form_submit_button(lbl_submit, type="primary", use_container_width=True)

            if limpiar_borrador:
                st.session_state.pop("borrador_ticket", None)
                st.session_state.pop("borrador_ticket_base", None)
                st.session_state.pop("absorber_ticket_obj", None)
                st.session_state.modal_form_ver = form_ver + 1
                st.rerun(scope="fragment")

            if guardar_nuevo:
                if not f_tit.strip():
                    st.error("El título es obligatorio.")
                else:
                    payload_nuevo = {
                        "id_gestick": f_ges.strip() or None,
                        "id_econecta": f_eco.strip() or None,
                        "casos_relacionados": f_rel.strip() or None,
                        "categoria": f_cat,
                        "titulo": f_tit.strip(),
                        "descripcion": f_des.strip() or None,
                        "usuario_afectado": f_usu.strip() or None,
                        "contacto_usuario": f_con.strip() or None,
                        "ubicacion": f_ubi.strip() or None,
                        "codigo_sucursal": _limpiar_texto(b.get("codigo_sucursal")) or None,
                        "activos": f_act.strip() or None,
                        "estado": f_est,
                        "prioridad": f_pri,
                    }
                    if abs_obj:
                        abs_id = abs_obj["id"]
                        nuevo_id = db.crear_ticket_absorbiendo_anterior(
                            payload_nuevo,
                            ticket_anterior_id=abs_id,
                            avance_inicial=f_ava.strip() or None,
                        )
                        ai_engine.eliminar_memoria_por_clave(f"ticket_sol_{abs_id}")
                        msg_ok = f"🔄 Ticket #{nuevo_id} creado absorbiendo historial de #{abs_id}."
                    else:
                        nuevo_id = db.crear_ticket(
                            payload_nuevo,
                            avance_inicial=f_ava.strip() or None,
                        )
                        msg_ok = f"✅ Ticket #{nuevo_id} registrado correctamente."

                    dt_seg = _calcular_fecha_atajo(f_seg_op)
                    if dt_seg:
                        db.programar_seguimiento_ticket(nuevo_id, dt_seg)

                    st.session_state.pop("borrador_ticket", None)
                    st.session_state.pop("borrador_ticket_base", None)
                    st.session_state.pop("absorber_ticket_obj", None)
                    st.session_state.modal_form_ver = form_ver + 1
                    _fijar_ticket_activo(nuevo_id)
                    st.session_state.flash_top = msg_ok
                    st.rerun()

    with tab_rapido:
        st.caption("Ideal para correos aún sin número de ticket, recordatorios técnicos o tareas pendientes a futuro.")
        with st.form("form_pendiente_rapido", clear_on_submit=True):
            r1, r2, r3 = st.columns([2.6, 1.2, 1.2])
            r_tit = r1.text_input("Asunto / Qué hay que hacer o esperar *", placeholder="Ej: Esperar respuesta correo acceso rack Coronel")
            r_cat = r2.selectbox("Tipo", ["Pendiente / Tarea", "Correo", "Mesa Entel", "Seguimiento"])
            r_est = r3.selectbox("Estado", ["Pendiente", "Esperando Tercero", "En Gestión"])

            s1, s2, s3 = st.columns([1.5, 1.3, 1.2])
            r_ubi = s1.text_input("Sucursal / Ubicación (opcional)", placeholder="Ej: Temuco o Miraflores 383")
            r_plazo = s2.selectbox(
                "Cuándo revisar",
                ["🌅 Mañana 09:30", "⏱️ En 24 horas", "⏱️ En 36 horas", "📅 Elegir fecha", "Sin alarma"],
            )
            r_fecha_custom = s3.date_input("Fecha (si eliges fecha)", value=None)

            r_des = st.text_area("Detalle / Correo pegado / Notas (opcional)", height=95)

            if st.form_submit_button("📌 Guardar Pendiente / Correo", type="primary", use_container_width=True):
                if not r_tit.strip():
                    st.error("Escribe un asunto o título breve.")
                else:
                    nid = db.crear_ticket(
                        {
                            "id_gestick": None,
                            "id_econecta": None,
                            "casos_relacionados": None,
                            "categoria": r_cat,
                            "titulo": r_tit.strip(),
                            "descripcion": r_des.strip() or None,
                            "usuario_afectado": None,
                            "contacto_usuario": None,
                            "ubicacion": r_ubi.strip() or None,
                            "codigo_sucursal": None,
                            "activos": None,
                            "estado": r_est,
                            "prioridad": "Media",
                        }
                    )
                    dt_seg = _calcular_fecha_atajo(r_plazo, r_fecha_custom)
                    if dt_seg:
                        db.programar_seguimiento_ticket(nid, dt_seg)
                    _fijar_ticket_activo(nid)
                    st.session_state.flash_top = f"📌 Registro #{nid} guardado en tu bandeja."
                    st.rerun()


def _render_kpis(todos: list[dict]) -> None:
    n_activos = sum(1 for t in todos if t["estado"] in ("Pendiente", "En Gestión"))
    n_terceros = sum(1 for t in todos if t["estado"] == "Esperando Tercero")
    n_vencidos = sum(1 for t in todos if _seguimiento_vencido(t))
    n_por_cerrar = sum(1 for t in todos if t["estado"] == "Resuelto - Falta Cerrar")

    st.markdown(
        f"""
        <div class="noc-kpi-grid">
            <div class="noc-kpi-card kpi-blue">
                <div class="noc-kpi-top"><span>Activos (Pend / Gestión)</span><span>🔵</span></div>
                <div class="noc-kpi-val">{n_activos}</div>
            </div>
            <div class="noc-kpi-card kpi-amber">
                <div class="noc-kpi-top"><span>Esperando 3ro (Entel / Prov)</span><span>🟠</span></div>
                <div class="noc-kpi-val">{n_terceros}</div>
            </div>
            <div class="noc-kpi-card kpi-red">
                <div class="noc-kpi-top"><span>Seguimiento Hoy / Vencido</span><span>🔔</span></div>
                <div class="noc-kpi-val">{n_vencidos}</div>
            </div>
            <div class="noc-kpi-card kpi-emerald">
                <div class="noc-kpi-top"><span>Operativos · Validar Cierre</span><span>🟢</span></div>
                <div class="noc-kpi-val">{n_por_cerrar}</div>
            </div>
        </div>
        """,
        unsafe_allow_html=True,
    )


def _cambiar_estado_rapido(ticket: dict, nuevo_estado: str) -> None:
    if ticket["estado"] == nuevo_estado:
        return
    db.actualizar_ticket(
        ticket["id"],
        id_gestick=ticket.get("id_gestick"),
        id_econecta=ticket.get("id_econecta"),
        casos_relacionados=ticket.get("casos_relacionados"),
        estado=nuevo_estado,
        prioridad=ticket.get("prioridad"),
        ubicacion=ticket.get("ubicacion"),
        activos=ticket.get("activos"),
        solucion_final=ticket.get("solucion_final"),
    )
    db.agregar_avance_ticket(ticket["id"], f"[Cambio rápido de estado] {ticket['estado']} → {nuevo_estado}")
    _fijar_ticket_activo(ticket["id"])
    st.session_state.flash_ticket = f"⚡ Estado cambiado a '{nuevo_estado}'."
    st.rerun()


def _render_timeline_html(avances: list[dict]) -> str:
    items_html = []
    for av in avances:
        creado = av.get("creado_en")
        fecha_txt = creado.strftime("%d/%m/%Y · %H:%M") if isinstance(creado, datetime) else str(creado or "-")
        items_html.append(
            f'<div class="noc-tl-item">'
            f'<span class="noc-tl-dot"></span>'
            f'<div class="noc-tl-time">{html.escape(fecha_txt)}</div>'
            f'<div class="noc-tl-body">{html.escape(av.get("comentario") or "")}</div>'
            f"</div>"
        )
    return f'<div class="noc-timeline">{"".join(items_html)}</div>'


def render() -> None:
    _asegurar_tablas()
    _inyectar_estilos_noc()

    hdr_left, hdr_right = st.columns([3.8, 1.2], vertical_alignment="center")
    with hdr_left:
        st.markdown(
            "### 🎫 Centro de Operaciones NOC "
            "<span style='font-size:0.82rem; font-weight:400; color:rgba(255,255,255,0.5); margin-left:0.4rem;'>"
            "Gestick · Mesa Entel (INC) · Econecta · Correos y Pendientes</span>",
            unsafe_allow_html=True,
        )
    with hdr_right:
        if st.button("➕ Nuevo Ticket / Pendiente", type="primary", use_container_width=True):
            _modal_nuevo_ticket()

    if aviso_top := st.session_state.pop("flash_top", None):
        st.toast(aviso_top, icon="✅")
    if aviso_ticket := st.session_state.pop("flash_ticket", None):
        st.toast(aviso_ticket, icon="✨")

    todos = db.listar_tickets()
    _render_kpis(todos)

    # --- BARRA DE FILTROS EN 1 SOLA FILA ---
    with st.container(border=True):
        f_col_busq, f_col_cat, f_col_foco, f_col_est = st.columns([1.45, 0.95, 1.05, 2.2], vertical_alignment="center")

        f_busq = f_col_busq.text_input(
            "Buscar",
            placeholder="🔎 Gestick, INC, Econecta, anexo, sucursal...",
            label_visibility="collapsed",
        )
        f_categoria = f_col_cat.selectbox("Origen", ["Todas"] + CATEGORIAS, label_visibility="collapsed")
        f_foco = f_col_foco.selectbox(
            "Foco",
            ["📋 Todos", "🔔 Cobrar hoy / Vencidos", "📌 Solo Pendientes / Correos s/n"],
            label_visibility="collapsed",
        )
        f_estados = f_col_est.pills(
            "Estados visibles",
            options=ESTADOS,
            default=["Pendiente", "En Gestión", "Esperando Tercero", "Resuelto - Falta Cerrar"],
            selection_mode="multi",
            label_visibility="collapsed",
        )

    estados_consulta = list(f_estados) if f_estados else ESTADOS
    categoria_consulta = None if f_categoria == "Todas" else f_categoria
    tickets_filtrados = db.listar_tickets(
        estados=estados_consulta,
        categoria=categoria_consulta,
        busqueda=f_busq.strip(),
    )

    if f_foco == "🔔 Cobrar hoy / Vencidos":
        tickets_filtrados = [t for t in tickets_filtrados if _seguimiento_vencido(t)]
    elif f_foco == "📌 Solo Pendientes / Correos s/n":
        tickets_filtrados = [
            t for t in tickets_filtrados
            if t.get("categoria") in ("Pendiente / Tarea", "Correo", "Seguimiento")
            or (not t.get("id_gestick") and not t.get("id_econecta"))
        ]

    tickets_filtrados.sort(
        key=lambda x: (not _seguimiento_vencido(x), -(x["actualizado_en"].timestamp() if isinstance(x.get("actualizado_en"), datetime) else 0))
    )

    if not tickets_filtrados:
        st.info("🔎 No hay registros que coincidan con los filtros seleccionados.")
        return

    df_rows = [
        {
            "id": t["id"],
            "estado": t.get("estado") or "Pendiente",
            "seguimiento": _formatear_seguimiento_tabla(t.get("proximo_seguimiento"), t.get("estado") or ""),
            "referencia": _formatear_ref_tabla(t),
            "titulo": t.get("titulo") or "",
            "ubicacion": t.get("ubicacion") or "—",
            "usuario_afectado": t.get("usuario_afectado") or "—",
            "categoria": t.get("categoria") or "Gestick",
            "actualizado_en": t.get("actualizado_en"),
        }
        for t in tickets_filtrados
    ]

    df_vista = pd.DataFrame(df_rows)
    tabla_ver = st.session_state.get("noc_tabla_ver", 0)

    evento_tabla = st.dataframe(
        df_vista,
        key=f"noc_tabla_tickets_{tabla_ver}",
        use_container_width=True,
        hide_index=True,
        height=245,
        on_select="rerun",
        selection_mode="single-row",
        column_order=["id", "estado", "seguimiento", "referencia", "titulo", "ubicacion", "usuario_afectado", "categoria", "actualizado_en"],
        column_config={
            "id": st.column_config.NumberColumn("ID", format="#%d", width="small"),
            "estado": st.column_config.TextColumn("Estado", width="medium"),
            "seguimiento": st.column_config.TextColumn("Seguimiento", width="medium"),
            "referencia": st.column_config.TextColumn("Referencia / Ticket", width="medium"),
            "titulo": st.column_config.TextColumn("Incidente / Pendiente", width="large"),
            "ubicacion": st.column_config.TextColumn("Ubicación / Sucursal", width="medium"),
            "usuario_afectado": st.column_config.TextColumn("Reportante", width="medium"),
            "categoria": st.column_config.TextColumn("Origen", width="small"),
            "actualizado_en": st.column_config.DatetimeColumn("Actualizado", format="DD/MM HH:mm", width="small"),
        },
    )

    filas_sel = evento_tabla.selection.rows if evento_tabla and evento_tabla.selection else []
    ids_disponibles = {t["id"] for t in tickets_filtrados}

    if filas_sel and 0 <= filas_sel[0] < len(tickets_filtrados):
        sel_id = tickets_filtrados[filas_sel[0]]["id"]
        st.session_state.selected_ticket_id = sel_id
    elif st.session_state.get("selected_ticket_id") in ids_disponibles:
        sel_id = st.session_state.selected_ticket_id
    else:
        sel_id = tickets_filtrados[0]["id"]
        st.session_state.selected_ticket_id = sel_id

    t_sel = next(t for t in tickets_filtrados if t["id"] == sel_id)

    col_ficha, col_bitacora = st.columns([1.25, 1.0], gap="medium")

    # ==================== COLUMNA IZQUIERDA: FICHA, SEGUIMIENTO Y ABSORCIÓN ====================
    with col_ficha:
        with st.container(border=True):
            est_safe = html.escape(t_sel.get("estado") or "Pendiente")
            pri_safe = html.escape(t_sel.get("prioridad") or "Media")
            cat_safe = html.escape(t_sel.get("categoria") or "Gestick")

            badges_html = [
                f'<span class="noc-badge b-slate noc-mono">#{t_sel["id"]}</span>',
                f'<span class="noc-badge {_clase_estado(t_sel.get("estado", ""))}">● {est_safe}</span>',
                f'<span class="noc-badge {_clase_prioridad(t_sel.get("prioridad", ""))}">⚡ {pri_safe}</span>',
                f'<span class="noc-badge b-purple">{cat_safe}</span>',
            ]
            if t_sel.get("id_gestick"):
                badges_html.append(f'<span class="noc-badge b-slate noc-mono">Gestick: {html.escape(str(t_sel["id_gestick"]))}</span>')
            if t_sel.get("id_econecta"):
                ext_str = str(t_sel["id_econecta"])
                lbl_ext = "Entel" if ext_str.upper().startswith("INC") else "Econecta"
                badges_html.append(f'<span class="noc-badge b-slate noc-mono">{lbl_ext}: {html.escape(ext_str)}</span>')
            if t_sel.get("casos_relacionados"):
                badges_html.append(f'<span class="noc-badge b-slate noc-mono">Rel: {html.escape(str(t_sel["casos_relacionados"]))}</span>')

            dt_seg_actual = t_sel.get("proximo_seguimiento")
            if isinstance(dt_seg_actual, datetime) and t_sel.get("estado") != "Cerrado":
                vencido = dt_seg_actual <= datetime.now()
                cls_seg = "b-red" if vencido else "b-blue"
                ico_seg = "🔔 Seguimiento vencido:" if vencido else "⏳ Próximo seguimiento:"
                badges_html.append(
                    f'<span class="noc-badge {cls_seg} noc-mono">{ico_seg} {dt_seg_actual.strftime("%d/%m %H:%M")}</span>'
                )

            st.markdown(
                f'<div class="noc-badge-row">{"".join(badges_html)}</div>'
                f'<div class="noc-ticket-title">{html.escape(t_sel.get("titulo") or "Sin título")}</div>',
                unsafe_allow_html=True,
            )

            info_suc = db.obtener_ficha_sucursal_rapida(t_sel.get("codigo_sucursal"))
            if info_suc:
                dir_s = info_suc.get("direccion_nueva") or info_suc.get("direccion") or "Sin dirección"
                ip_s = f" · 🌐 IP: `{html.escape(str(info_suc['ip_enlace']))}`" if info_suc.get("ip_enlace") else ""
                st.markdown(
                    f'<div class="noc-suc-banner">'
                    f'🏢 <b>{html.escape(str(info_suc["nombre"]))}</b> ({html.escape(str(info_suc["codigo"]))}) · '
                    f'📍 {html.escape(str(dir_s))}{ip_s}'
                    f"</div>",
                    unsafe_allow_html=True,
                )

            tab_resumen, tab_editar, tab_fusion = st.tabs(
                ["📋 Vista Operativa y Reloj", "✏️ Editar y Cerrar", "📥 Absorber Anterior / Duplicado"]
            )

            with tab_resumen:
                desc_raw = (t_sel.get("descripcion") or "").strip()
                desc_safe = (
                    html.escape(desc_raw)
                    if desc_raw
                    else "<span style='color:rgba(255,255,255,0.42);'>Sin descripción detallada registrada.</span>"
                )
                usu_safe = html.escape(t_sel.get("usuario_afectado") or "No aplica / Interno NOC")
                con_safe = html.escape(t_sel.get("contacto_usuario") or "Sin contacto")
                ubi_safe = html.escape(t_sel.get("ubicacion") or "No especificada")
                act_safe = html.escape(t_sel.get("activos") or "Sin activos registrados")

                sol_bloque = (
                    f'<div class="noc-sol-banner"><strong>✅ Solución / Cierre:</strong><br>{html.escape(t_sel["solucion_final"])}</div>'
                    if t_sel.get("solucion_final")
                    else ""
                )

                st.markdown(
                    f"""
                    <div class="noc-desc-box">{desc_safe}</div>
                    <div class="noc-meta-grid">
                        <div class="noc-meta-item">
                            <div class="noc-meta-label">👤 Usuario / Área</div>
                            <div class="noc-meta-value">{usu_safe}</div>
                        </div>
                        <div class="noc-meta-item">
                            <div class="noc-meta-label">📞 Contacto</div>
                            <div class="noc-meta-value">{con_safe}</div>
                        </div>
                        <div class="noc-meta-item">
                            <div class="noc-meta-label">📍 Ubicación / Sucursal</div>
                            <div class="noc-meta-value">{ubi_safe}</div>
                        </div>
                        <div class="noc-meta-item">
                            <div class="noc-meta-label">🖧 Activos (Anexo / IP / MAC)</div>
                            <div class="noc-meta-value noc-mono">{act_safe}</div>
                        </div>
                    </div>
                    {sol_bloque}
                    """,
                    unsafe_allow_html=True,
                )

                st.caption("⏱️ **Agendar próximo seguimiento / espera (1 clic):**")
                s1, s2, s3, s4, s5 = st.columns([1, 1, 1.25, 1.05, 0.8])
                if s1.button("+24h", key=f"seg24_{sel_id}", use_container_width=True):
                    dt = _calcular_fecha_atajo("⏱️ En 24 horas")
                    db.programar_seguimiento_ticket(sel_id, dt, f"[Seguimiento agendado] Revisar en 24h ({dt.strftime('%d/%m %H:%M')}).")
                    _fijar_ticket_activo(sel_id)
                    st.session_state.flash_ticket = "⏱️ Seguimiento agendado en +24 horas."
                    st.rerun()
                if s2.button("+36h", key=f"seg36_{sel_id}", use_container_width=True):
                    dt = _calcular_fecha_atajo("⏱️ En 36 horas")
                    db.programar_seguimiento_ticket(sel_id, dt, f"[Seguimiento agendado] Revisar en 36h ({dt.strftime('%d/%m %H:%M')}).")
                    _fijar_ticket_activo(sel_id)
                    st.session_state.flash_ticket = "⏱️ Seguimiento agendado en +36 horas."
                    st.rerun()
                if s3.button("🌅 Mañana 9:30", key=f"segman_{sel_id}", use_container_width=True):
                    dt = _calcular_fecha_atajo("🌅 Mañana 09:30")
                    db.programar_seguimiento_ticket(sel_id, dt)
                    _fijar_ticket_activo(sel_id)
                    st.session_state.flash_ticket = "🌅 Recordatorio agendado para mañana 09:30."
                    st.rerun()
                with s4.popover("📅 Fecha", use_container_width=True):
                    f_cal = st.date_input("Elegir día", value=None, key=f"cal_seg_{sel_id}")
                    if st.button("Fijar", key=f"btn_cal_{sel_id}", type="primary", use_container_width=True) and f_cal:
                        dt = _calcular_fecha_atajo("📅 Elegir fecha", f_cal)
                        db.programar_seguimiento_ticket(sel_id, dt)
                        _fijar_ticket_activo(sel_id)
                        st.session_state.flash_ticket = f"📅 Seguimiento fijado para el {f_cal.strftime('%d/%m/%Y')}."
                        st.rerun()
                if s5.button("🔕", key=f"segoff_{sel_id}", disabled=not dt_seg_actual, help="Quitar alarma de seguimiento", use_container_width=True):
                    db.programar_seguimiento_ticket(sel_id, None)
                    _fijar_ticket_activo(sel_id)
                    st.session_state.flash_ticket = "🔕 Alarma de seguimiento limpiada."
                    st.rerun()

                st.caption("⚡ **Cambiar estado rápido:**")
                qa1, qa2, qa3 = st.columns(3)
                est_actual = t_sel.get("estado")
                if qa1.button("▶️ En Gestión", key=f"qa_ges_{sel_id}", disabled=(est_actual == "En Gestión"), use_container_width=True):
                    _cambiar_estado_rapido(t_sel, "En Gestión")
                if qa2.button("⏳ Esperando 3ro", key=f"qa_ter_{sel_id}", disabled=(est_actual == "Esperando Tercero"), use_container_width=True):
                    _cambiar_estado_rapido(t_sel, "Esperando Tercero")
                if qa3.button("✔️ Operativo (Validar)", key=f"qa_res_{sel_id}", disabled=(est_actual == "Resuelto - Falta Cerrar"), use_container_width=True):
                    _cambiar_estado_rapido(t_sel, "Resuelto - Falta Cerrar")

                if t_sel.get("categoria") in ("Mesa Entel", "Econecta") or t_sel.get("id_econecta") or est_actual in ("Esperando Tercero", "Resuelto - Falta Cerrar"):
                    with st.expander("📧 Texto listo para cobrar avance / pedir RFO a Entel (copiar en 1 clic)", expanded=False):
                        st.code(_generar_plantilla_entel(t_sel), language=None)

            with tab_editar:
                with st.form(f"edit_ticket_form_{sel_id}", border=False):
                    e1, e2, e3 = st.columns(3)
                    n_ges = e1.text_input("ID Gestick", value=t_sel.get("id_gestick") or "")
                    n_eco = e2.text_input("ID Externo (Econecta / INC)", value=t_sel.get("id_econecta") or "")
                    n_rel = e3.text_input("Casos Relacionados", value=t_sel.get("casos_relacionados") or "")

                    e4, e5, e6 = st.columns(3)
                    idx_cat = CATEGORIAS.index(t_sel["categoria"]) if t_sel.get("categoria") in CATEGORIAS else 0
                    idx_est = ESTADOS.index(t_sel["estado"]) if t_sel.get("estado") in ESTADOS else 1
                    idx_pri = PRIORIDADES.index(t_sel["prioridad"]) if t_sel.get("prioridad") in PRIORIDADES else 1
                    n_cat = e4.selectbox("Categoría", CATEGORIAS, index=idx_cat)
                    n_est = e5.selectbox("Estado", ESTADOS, index=idx_est)
                    n_pri = e6.selectbox("Prioridad", PRIORIDADES, index=idx_pri)

                    e7, e8 = st.columns(2)
                    n_ubi = e7.text_input("Ubicación / Sucursal", value=t_sel.get("ubicacion") or "")
                    n_act = e8.text_input("Activos (Anexo, MAC, IP)", value=t_sel.get("activos") or "")

                    n_sol = st.text_area(
                        "Solución técnica o nota de cierre",
                        value=t_sel.get("solucion_final") or "",
                        height=85,
                        placeholder="Para incidentes técnicos, documenta causa raíz y solución para guardarla en Qdrant...",
                    )

                    b_upd, b_simple, b_qdrant = st.columns([1.0, 1.25, 1.45])
                    guardar_cambios = b_upd.form_submit_button("💾 Guardar", use_container_width=True)
                    cerrar_simple = b_simple.form_submit_button("✅ Finalizar simple (sin IA)", use_container_width=True)
                    cerrar_e_indexar = b_qdrant.form_submit_button("🔒 Cerrar + Indexar Qdrant", type="primary", use_container_width=True)

                    if guardar_cambios or cerrar_simple or cerrar_e_indexar:
                        estado_destino = "Cerrado" if (cerrar_simple or cerrar_e_indexar) else n_est

                        if cerrar_e_indexar and not n_sol.strip():
                            st.error("Escribe la 'Solución técnica' para indexar en Qdrant, o usa '✅ Finalizar simple'.")
                        else:
                            db.guardar_edicion_ticket(
                                sel_id,
                                categoria=n_cat,
                                id_gestick=n_ges,
                                id_econecta=n_eco,
                                casos_relacionados=n_rel,
                                estado=estado_destino,
                                prioridad=n_pri,
                                ubicacion=n_ubi,
                                activos=n_act,
                                solucion_final=n_sol.strip() or ("Finalizado sin incidencia técnica." if cerrar_simple else None),
                                limpiar_seguimiento=(estado_destino == "Cerrado"),
                            )

                            if cerrar_e_indexar and n_sol.strip():
                                _indexar_solucion_qdrant(
                                    ticket_id=sel_id,
                                    titulo=t_sel["titulo"],
                                    solucion_final=n_sol.strip(),
                                    id_gestick=n_ges,
                                    id_econecta=n_eco,
                                    ubicacion=n_ubi,
                                    activos=n_act,
                                )
                                st.session_state.flash_ticket = f"🔒 Ticket #{sel_id} cerrado e indexado en Qdrant."
                            elif cerrar_simple:
                                st.session_state.flash_ticket = f"✅ Registro #{sel_id} finalizado (sin ensuciar Qdrant)."
                            else:
                                st.session_state.flash_ticket = f"💾 Ticket #{sel_id} actualizado."

                            _fijar_ticket_activo(sel_id)
                            st.rerun()

            with tab_fusion:
                st.caption(
                    f"Absorbe dentro de **#{sel_id}** un ticket anterior (incluso si ya estaba **Cerrado** por reincidencia) o un duplicado. "
                    "Este ticket conservará su liderazgo y arrastrará los códigos, activos y toda la bitácora previa del otro caso."
                )
                candidatos_fusion = [t for t in todos if t["id"] != sel_id]
                if not candidatos_fusion:
                    st.info("No hay otros tickets disponibles para absorber.")
                else:
                    mapa_cand = {
                        t["id"]: f"#{t['id']} [{t.get('estado')}] {_formatear_ref_tabla(t)} — {t['titulo']} ({t.get('usuario_afectado') or '-'})"
                        for t in candidatos_fusion
                    }
                    dup_sel_id = st.selectbox(
                        "Selecciona el ticket anterior o duplicado que quieres absorber aquí:",
                        options=list(mapa_cand.keys()),
                        format_func=lambda x: mapa_cand[x],
                        key=f"sel_merge_{sel_id}",
                    )
                    if st.button(f"📥 Absorber Ticket #{dup_sel_id} dentro de #{sel_id}", type="primary", use_container_width=True):
                        if db.fusionar_tickets_existentes(sel_id, dup_sel_id):
                            ai_engine.eliminar_memoria_por_clave(f"ticket_sol_{dup_sel_id}")
                            _fijar_ticket_activo(sel_id)
                            st.session_state.flash_ticket = f"🔄 Ticket #{dup_sel_id} absorbido completamente dentro de #{sel_id}."
                            st.rerun()

    # ==================== COLUMNA DERECHA: BITÁCORA TIMELINE ====================
    with col_bitacora:
        with st.container(border=True):
            avances = db.get_avances_ticket(sel_id)
            st.markdown(
                f"<div style='display:flex; justify-content:space-between; align-items:center; margin-bottom:0.4rem;'>"
                f"<span style='font-size:1.0rem; font-weight:650; color:#F8FAFC;'>🧠 Bitácora Inteligente</span>"
                f"<span class='noc-badge b-slate noc-mono'>{len(avances)} registros</span>"
                f"</div>",
                unsafe_allow_html=True,
            )

            with st.form(f"form_bitacora_{sel_id}", clear_on_submit=True, border=False):
                nuevo_com = st.text_area(
                    "Entrada de bitácora",
                    height=95,
                    placeholder="Pega respuesta nueva de Entel, número INC/Gestick asignado o escribe tus avances...",
                    label_visibility="collapsed",
                )
                btn_ia, btn_raw = st.columns(2)
                usar_ia = btn_ia.form_submit_button("⚡ Procesar con IA", type="primary", use_container_width=True)
                usar_raw = btn_raw.form_submit_button("➕ Nota rápida", use_container_width=True)

                if (usar_ia or usar_raw) and not nuevo_com.strip():
                    st.warning("Escribe o pega contenido antes de registrar.")

                elif usar_ia and nuevo_com.strip():
                    with st.spinner("Sintetizando avance y actualizando ficha con Ollama..."):
                        try:
                            res_ia = ai_engine.procesar_avance_ia(nuevo_com, t_sel, avances)
                            comentario_ia = _limpiar_texto(res_ia.get("resumen_avance")) or nuevo_com.strip()
                            modificados = db.aplicar_avance_inteligente(sel_id, res_ia, comentario_ia)

                            sol_ia = _limpiar_texto(res_ia.get("solucion_final"))
                            if res_ia.get("es_solucion") is True and sol_ia:
                                _indexar_solucion_qdrant(
                                    ticket_id=sel_id,
                                    titulo=t_sel["titulo"],
                                    solucion_final=sol_ia,
                                    id_gestick=res_ia.get("id_gestick") or t_sel.get("id_gestick"),
                                    id_econecta=res_ia.get("id_econecta") or t_sel.get("id_econecta"),
                                    ubicacion=res_ia.get("ubicacion") or t_sel.get("ubicacion"),
                                    activos=res_ia.get("activos") or t_sel.get("activos"),
                                )
                                modificados.append("Indexado en Qdrant")

                            detalle = f" ({', '.join(modificados)})" if modificados else ""
                            _fijar_ticket_activo(sel_id)
                            st.session_state.flash_ticket = f"✨ Avance procesado con IA{detalle}."
                            st.rerun()
                        except Exception as e:
                            st.error(f"Error al procesar avance con IA: {e}")

                elif usar_raw and nuevo_com.strip():
                    db.agregar_avance_ticket(sel_id, nuevo_com.strip())
                    _fijar_ticket_activo(sel_id)
                    st.session_state.flash_ticket = "➕ Nota rápida agregada a la bitácora."
                    st.rerun()

            with st.container(height=330, border=False):
                if avances:
                    st.markdown(_render_timeline_html(avances), unsafe_allow_html=True)
                else:
                    st.markdown(
                        "<div style='text-align:center; padding:2.2rem 1rem; color:rgba(255,255,255,0.42); font-size:0.85rem;'>"
                        "📭 Sin avances registrados todavía.<br>"
                        "<span style='font-size:0.76rem;'>Pega una respuesta de correo o nota arriba para iniciar la trazabilidad.</span>"
                        "</div>",
                        unsafe_allow_html=True,
                    )

            if avances:
                with st.expander("🛠️ Editar o eliminar un registro de bitácora", expanded=False):
                    opciones_av = {
                        av["id"]: f"{_fmt_fecha(av.get('creado_en'))} — {(av.get('comentario') or '')[:55]}..."
                        for av in avances
                    }
                    av_sel_id = st.selectbox(
                        "Selecciona registro",
                        options=list(opciones_av.keys()),
                        format_func=lambda x: opciones_av[x],
                        key=f"sel_edit_av_{sel_id}",
                        label_visibility="collapsed",
                    )
                    av_obj = next(a for a in avances if a["id"] == av_sel_id)
                    txt_edit = st.text_area(
                        "Contenido",
                        value=av_obj.get("comentario") or "",
                        height=90,
                        key=f"txt_edit_av_{sel_id}_{av_sel_id}",
                        label_visibility="collapsed",
                    )
                    c_save_av, c_del_av = st.columns([2, 1])
                    if c_save_av.button("💾 Guardar ajuste", key=f"btn_save_av_{sel_id}_{av_sel_id}", use_container_width=True):
                        if txt_edit.strip():
                            db.editar_avance_ticket(av_sel_id, txt_edit.strip())
                            _fijar_ticket_activo(sel_id)
                            st.session_state.flash_ticket = "✏️ Registro de bitácora actualizado."
                            st.rerun()
                    if c_del_av.button("🗑️ Eliminar", key=f"btn_del_av_{sel_id}_{av_sel_id}", use_container_width=True):
                        db.eliminar_avance_ticket(av_sel_id)
                        _fijar_ticket_activo(sel_id)
                        st.session_state.flash_ticket = "🗑️ Registro eliminado de la bitácora."
                        st.rerun()