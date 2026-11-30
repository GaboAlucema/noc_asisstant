from datetime import datetime
import html
import pandas as pd
import streamlit as st
from services import db, ai_engine

CATEGORIAS = ["Gestick", "Econecta", "Sucursales", "Seguimiento", "Correo"]
ESTADOS = ["Pendiente", "En Gestión", "Esperando Tercero", "Resuelto - Falta Cerrar", "Cerrado"]
PRIORIDADES = ["Baja", "Media", "Alta", "Crítica"]


@st.cache_resource
def _asegurar_tablas():
    db.inicializar_tablas_tickets()
    return True


def _limpiar_texto(valor) -> str:
    """Normaliza salidas potencialmente heterogéneas de Ollama (str, int, list, None)."""
    if valor is None:
        return ""
    if isinstance(valor, list):
        return ", ".join(str(x).strip() for x in valor if str(x).strip())
    return str(valor).strip()


def _fijar_ticket_activo(ticket_id: int) -> None:
    """Fija el ticket activo y resetea la selección posicional previa de la tabla."""
    st.session_state.selected_ticket_id = ticket_id
    st.session_state.noc_tabla_ver = st.session_state.get("noc_tabla_ver", 0) + 1


def _inyectar_estilos_noc() -> None:
    """Inyecta CSS sutil y encapsulado para estética operativa oscura estilo Linear/Datadog."""
    st.markdown(
        """
        <style>
        /* Tarjetas KPI compactas */
        .noc-kpi-grid {
            display: grid;
            grid-template-columns: repeat(4, 1fr);
            gap: 0.75rem;
            margin: 0.35rem 0 1rem 0;
        }
        .noc-kpi-card {
            background: rgba(255, 255, 255, 0.025);
            border: 1px solid rgba(255, 255, 255, 0.08);
            border-radius: 10px;
            padding: 0.75rem 1rem;
            display: flex;
            flex-direction: column;
            justify-content: space-between;
            transition: border-color 0.15s ease, background 0.15s ease;
        }
        .noc-kpi-card:hover {
            background: rgba(255, 255, 255, 0.04);
            border-color: rgba(255, 255, 255, 0.16);
        }
        .noc-kpi-top {
            display: flex;
            align-items: center;
            justify-content: space-between;
            font-size: 0.76rem;
            font-weight: 600;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: rgba(255, 255, 255, 0.62);
        }
        .noc-kpi-dot {
            width: 8px;
            height: 8px;
            border-radius: 50%;
            display: inline-block;
        }
        .noc-kpi-val {
            font-size: 1.65rem;
            font-weight: 700;
            line-height: 1.2;
            margin-top: 0.3rem;
            color: #F8FAFC;
            font-variant-numeric: tabular-nums;
        }
        .kpi-blue { border-left: 3px solid #3B82F6; }
        .kpi-amber { border-left: 3px solid #F59E0B; }
        .kpi-emerald { border-left: 3px solid #10B981; }
        .kpi-slate { border-left: 3px solid #64748B; }

        /* Badges semánticos */
        .noc-badge-row {
            display: flex;
            flex-wrap: wrap;
            gap: 0.4rem;
            align-items: center;
            margin-bottom: 0.65rem;
        }
        .noc-badge {
            display: inline-flex;
            align-items: center;
            gap: 0.3rem;
            padding: 0.18rem 0.58rem;
            border-radius: 999px;
            font-size: 0.73rem;
            font-weight: 600;
            letter-spacing: 0.01em;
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
        .b-red { background: rgba(239, 68, 68, 0.16); color: #FCA5A5; border-color: rgba(239, 68, 68, 0.35); }
        .b-green { background: rgba(16, 185, 129, 0.15); color: #6EE7B7; border-color: rgba(16, 185, 129, 0.32); }
        .b-slate { background: rgba(148, 163, 184, 0.12); color: #CBD5E1; border-color: rgba(148, 163, 184, 0.24); }
        .b-purple { background: rgba(168, 85, 247, 0.14); color: #D8B4FE; border-color: rgba(168, 85, 247, 0.30); }

        /* Ficha técnica de lectura rápida */
        .noc-ticket-title {
            font-size: 1.08rem;
            font-weight: 650;
            color: #F8FAFC;
            line-height: 1.35;
            margin: 0.15rem 0 0.65rem 0;
        }
        .noc-desc-box {
            background: rgba(255, 255, 255, 0.025);
            border: 1px solid rgba(255, 255, 255, 0.07);
            border-radius: 8px;
            padding: 0.65rem 0.8rem;
            font-size: 0.86rem;
            line-height: 1.48;
            color: rgba(248, 250, 252, 0.88);
            margin-bottom: 0.75rem;
            white-space: pre-wrap;
            word-break: break-word;
        }
        .noc-meta-grid {
            display: grid;
            grid-template-columns: repeat(2, minmax(0, 1fr));
            gap: 0.55rem;
            margin-bottom: 0.65rem;
        }
        .noc-meta-item {
            background: rgba(255, 255, 255, 0.02);
            border: 1px solid rgba(255, 255, 255, 0.06);
            border-radius: 8px;
            padding: 0.48rem 0.68rem;
        }
        .noc-meta-label {
            font-size: 0.68rem;
            text-transform: uppercase;
            letter-spacing: 0.04em;
            color: rgba(255, 255, 255, 0.48);
            margin-bottom: 0.12rem;
        }
        .noc-meta-value {
            font-size: 0.83rem;
            font-weight: 500;
            color: #E2E8F0;
            word-break: break-word;
        }
        .noc-sol-banner {
            background: rgba(16, 185, 129, 0.09);
            border: 1px solid rgba(16, 185, 129, 0.28);
            border-radius: 8px;
            padding: 0.55rem 0.75rem;
            font-size: 0.83rem;
            color: #D1FAE5;
            margin-top: 0.4rem;
            white-space: pre-wrap;
        }

        /* Timeline vertical de bitácora */
        .noc-timeline {
            position: relative;
            margin: 0.35rem 0 0.25rem 0.45rem;
            padding-left: 1.15rem;
            border-left: 2px solid rgba(255, 255, 255, 0.10);
        }
        .noc-tl-item {
            position: relative;
            margin-bottom: 0.75rem;
            background: rgba(255, 255, 255, 0.025);
            border: 1px solid rgba(255, 255, 255, 0.07);
            border-radius: 8px;
            padding: 0.55rem 0.75rem;
        }
        .noc-tl-item:last-child {
            margin-bottom: 0.15rem;
        }
        .noc-tl-dot {
            position: absolute;
            left: -1.53rem;
            top: 0.72rem;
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
        .noc-tl-header {
            display: flex;
            align-items: center;
            justify-content: space-between;
            margin-bottom: 0.28rem;
        }
        .noc-tl-time {
            font-family: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
            font-size: 0.71rem;
            color: #93C5FD;
            background: rgba(59, 130, 246, 0.12);
            border: 1px solid rgba(59, 130, 246, 0.24);
            padding: 0.08rem 0.42rem;
            border-radius: 5px;
        }
        .noc-tl-body {
            font-size: 0.84rem;
            line-height: 1.45;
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
    """Regla crítica de negocio: persiste el procedimiento de solución en Qdrant."""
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


@st.dialog("📥 Nuevo Ticket NOC", width="large")
def _modal_nuevo_ticket() -> None:
    st.caption(
        "Pega un bloque crudo de Gestick, Planner o correo Entel/Econecta para autocompletar con IA, o completa los campos directamente."
    )

    form_ver = st.session_state.get("modal_form_ver", 0)
    col_raw, col_btn = st.columns([4, 1], vertical_alignment="bottom")
    raw_ticket = col_raw.text_area(
        "Texto fuente (Gestick / Correo / Planner)",
        height=105,
        placeholder="Ej: Copia y pega la pantalla del Ticket :640766 o correo 'econecta - 2611-0837'...",
        label_visibility="collapsed",
        key=f"modal_raw_input_{form_ver}",
    )
    extraer_click = col_btn.button(
        "⚡ Extraer con IA\n(Regex + Ollama)",
        type="primary",
        use_container_width=True,
    )

    if extraer_click:
        if raw_ticket.strip():
            with st.spinner("Extrayendo códigos, usuario y contexto..."):
                try:
                    st.session_state.borrador_ticket = ai_engine.extraer_ticket_ia(raw_ticket)
                    st.session_state.modal_form_ver = form_ver + 1
                    form_ver = st.session_state.modal_form_ver
                except Exception as e:
                    st.error(f"Error al extraer con IA: {e}")
        else:
            st.warning("Pega primero el texto del caso para extraer con IA.")

    b = st.session_state.get("borrador_ticket", {})

    # Detector automático de duplicados con opción de fusión en 1 clic
    id_ges_cand = _limpiar_texto(b.get("id_gestick")) or None
    id_eco_cand = _limpiar_texto(b.get("id_econecta")) or None
    dup = db.buscar_ticket_duplicado(id_ges_cand, id_eco_cand) if (id_ges_cand or id_eco_cand) else None

    if dup:
        with st.container(border=True):
            d_info, d_act = st.columns([3, 2], vertical_alignment="center")
            d_info.warning(
                f"⚠️ **Duplicado detectado (#{dup['id']}):** {dup['titulo']}\n\n"
                f"`Gestick: {dup.get('id_gestick') or '-'}` · "
                f"`Econecta: {dup.get('id_econecta') or '-'}` · "
                f"`Estado: {dup.get('estado')}`"
            )
            if d_act.button(
                f"🔗 Fusionar avance en Ticket #{dup['id']}",
                type="primary",
                use_container_width=True,
            ):
                partes_fusion = [
                    f"[Actualización cruzada] Econecta: {id_eco_cand or '-'}",
                    _limpiar_texto(b.get("descripcion")),
                    _limpiar_texto(b.get("ultimo_avance")),
                ]
                nota_fusion = " | ".join(p for p in partes_fusion if p)
                db.agregar_avance_ticket(dup["id"], nota_fusion)
                if (id_eco_cand and not dup.get("id_econecta")) or (id_ges_cand and not dup.get("id_gestick")):
                    db.actualizar_ticket(
                        dup["id"],
                        id_gestick=dup.get("id_gestick") or id_ges_cand,
                        id_econecta=dup.get("id_econecta") or id_eco_cand,
                        casos_relacionados=dup.get("casos_relacionados"),
                        estado=dup.get("estado"),
                        prioridad=dup.get("prioridad"),
                        ubicacion=dup.get("ubicacion"),
                        activos=dup.get("activos"),
                        solucion_final=dup.get("solucion_final"),
                    )
                st.session_state.pop("borrador_ticket", None)
                _fijar_ticket_activo(dup["id"])
                st.session_state.flash_top = f"🔗 Información fusionada correctamente en el Ticket #{dup['id']}."
                st.rerun()

    # Radar de incidentes parecidos (misma sucursal/activo, distinto usuario) + Memoria de soluciones cerradas
    if b and not dup:
        ubi_cand = _limpiar_texto(b.get("ubicacion")) or None
        cod_cand = _limpiar_texto(b.get("codigo_sucursal")) or None
        act_cand = _limpiar_texto(b.get("activos")) or None
        similares = db.buscar_tickets_similares(
            ubicacion=ubi_cand,
            codigo_sucursal=cod_cand,
            activos=act_cand,
            limite=3,
        )

        # 1) Tickets activos parecidos en la misma sucursal
        if similares["activos"]:
            with st.container(border=True):
                st.markdown("**📡 Posibles casos relacionados / repetidos activos en la misma sucursal:**")
                for s_tk in similares["activos"]:
                    sc1, sc2 = st.columns([3.2, 1.5], vertical_alignment="center")
                    sc1.caption(
                        f"**#{s_tk['id']}** `[{s_tk['estado']}]` · "
                        f"G:`{s_tk.get('id_gestick') or '-'}` · **{s_tk['titulo']}** "
                        f"(Usuario: {s_tk.get('usuario_afectado') or '-'})"
                    )
                    if sc2.button(
                        f"🔗 Agrupar en #{s_tk['id']}",
                        key=f"agrupar_sim_{s_tk['id']}_{form_ver}",
                        use_container_width=True,
                    ):
                        nota_rep = (
                            f"[Caso repetido / agrupado Gestick {id_ges_cand or '-'}] "
                            f"También reportado por {_limpiar_texto(b.get('usuario_afectado')) or 'otro usuario'} "
                            f"({_limpiar_texto(b.get('contacto_usuario')) or '-'}). "
                            f"Activos: {act_cand or '-'}. {_limpiar_texto(b.get('descripcion'))}"
                        )
                        db.vincular_caso_en_ticket_padre(
                            s_tk["id"],
                            nuevo_gestick=id_ges_cand,
                            nuevo_econecta=id_eco_cand,
                            nota_adicional=nota_rep,
                        )
                        st.session_state.pop("borrador_ticket", None)
                        _fijar_ticket_activo(s_tk["id"])
                        st.session_state.flash_top = f"🔗 Caso agrupado en Ticket #{s_tk['id']} (sumado a Relacionados)."
                        st.rerun()

        # 2) Memoria de casos cerrados similares (PostgreSQL + Qdrant)
        consulta_qdrant = f"{_limpiar_texto(b.get('titulo'))} {ubi_cand or ''} {_limpiar_texto(b.get('descripcion'))}".strip()
        sols_qdrant = ai_engine.buscar_soluciones_similares(consulta_qdrant, limite=2, score_minimo=0.64) if consulta_qdrant else []

        if similares["cerrados"] or sols_qdrant:
            with st.container(border=True):
                st.markdown("**💡 Antecedentes resueltos similares (Reutiliza la solución):**")
                for c_tk in similares["cerrados"][:2]:
                    st.success(
                        f"**Ticket Cerrado #{c_tk['id']}** ({c_tk.get('ubicacion') or '-'}) — *{c_tk['titulo']}*\n\n"
                        f"**Solución aplicada:** {c_tk['solucion_final']}"
                    )
                for q_hit in sols_qdrant:
                    st.info(
                        f"**Memoria Qdrant** (similitud {int(q_hit.get('score', 0) * 100)}% · Ref: `{q_hit.get('etiqueta', '-')}`)\n\n"
                        f"{q_hit.get('texto', '')}"
                    )

    with st.form(f"form_modal_nuevo_ticket_{form_ver}", border=True):
        c1, c2, c3, c4 = st.columns(4)
        f_ges = c1.text_input("ID Gestick", value=_limpiar_texto(b.get("id_gestick")), placeholder="Ej: 640766")
        f_eco = c2.text_input("ID Econecta", value=_limpiar_texto(b.get("id_econecta")), placeholder="Ej: 2611-0837")
        f_rel = c3.text_input(
            "Casos Relacionados",
            value=_limpiar_texto(b.get("casos_relacionados")),
            placeholder="Ej: 642974",
        )
        cat_cand = _limpiar_texto(b.get("categoria"))
        cat_idx = CATEGORIAS.index(cat_cand) if cat_cand in CATEGORIAS else 0
        f_cat = c4.selectbox("Origen / Categoría", CATEGORIAS, index=cat_idx)

        t1, t2, t3 = st.columns([3, 1.2, 1])
        f_tit = t1.text_input("Título / Resumen del incidente *", value=_limpiar_texto(b.get("titulo")))
        est_cand = _limpiar_texto(b.get("estado"))
        est_idx = ESTADOS.index(est_cand) if est_cand in ESTADOS else 1
        f_est = t2.selectbox("Estado Inicial", ESTADOS, index=est_idx)
        f_pri = t3.selectbox("Prioridad", PRIORIDADES, index=1)

        u1, u2, u3, u4 = st.columns(4)
        f_usu = u1.text_input("Usuario Afectado", value=_limpiar_texto(b.get("usuario_afectado")))
        f_con = u2.text_input("Contacto (Correo / Tel)", value=_limpiar_texto(b.get("contacto_usuario")))
        f_ubi = u3.text_input("Ubicación / Sucursal", value=_limpiar_texto(b.get("ubicacion")))
        f_act = u4.text_input("Activos (Anexo, IP, MAC)", value=_limpiar_texto(b.get("activos")))

        f_des = st.text_area("Descripción técnica", value=_limpiar_texto(b.get("descripcion")), height=75)
        f_ava = st.text_input("Avance inicial de bitácora (opcional)", value=_limpiar_texto(b.get("ultimo_avance")))

        b_limpiar, b_guardar = st.columns([1, 2])
        limpiar_borrador = b_limpiar.form_submit_button("🧹 Limpiar campos", use_container_width=True)
        guardar_nuevo = b_guardar.form_submit_button("✅ Registrar Ticket", type="primary", use_container_width=True)

        if limpiar_borrador:
            st.session_state.pop("borrador_ticket", None)
            st.session_state.modal_form_ver = form_ver + 1
            st.rerun(scope="fragment")

        if guardar_nuevo:
            if not f_tit.strip():
                st.error("El campo 'Título / Resumen del incidente' es obligatorio.")
            else:
                avance_limpio = f_ava.strip() or None
                cod_suc = _limpiar_texto(b.get("codigo_sucursal")) or None
                nuevo_id = db.crear_ticket(
                    {
                        "id_gestick": f_ges.strip() or None,
                        "id_econecta": f_eco.strip() or None,
                        "casos_relacionados": f_rel.strip() or None,
                        "categoria": f_cat,
                        "titulo": f_tit.strip(),
                        "descripcion": f_des.strip() or None,
                        "usuario_afectado": f_usu.strip() or None,
                        "contacto_usuario": f_con.strip() or None,
                        "ubicacion": f_ubi.strip() or None,
                        "codigo_sucursal": cod_suc,
                        "activos": f_act.strip() or None,
                        "estado": f_est,
                        "prioridad": f_pri,
                    },
                    avance_inicial=avance_limpio,
                )
                st.session_state.pop("borrador_ticket", None)
                st.session_state.modal_form_ver = form_ver + 1
                _fijar_ticket_activo(nuevo_id)
                st.session_state.flash_top = f"✅ Ticket #{nuevo_id} creado y listo en el inspector."
                st.rerun()


def _render_kpis(todos: list[dict]) -> None:
    n_activos = sum(1 for t in todos if t["estado"] in ("Pendiente", "En Gestión"))
    n_terceros = sum(1 for t in todos if t["estado"] == "Esperando Tercero")
    n_por_cerrar = sum(1 for t in todos if t["estado"] == "Resuelto - Falta Cerrar")
    n_cerrados = sum(1 for t in todos if t["estado"] == "Cerrado")

    st.markdown(
        f"""
        <div class="noc-kpi-grid">
            <div class="noc-kpi-card kpi-blue">
                <div class="noc-kpi-top">
                    <span>Activos (Pend / Gestión)</span>
                    <span class="noc-kpi-dot" style="background:#3B82F6;"></span>
                </div>
                <div class="noc-kpi-val">{n_activos}</div>
            </div>
            <div class="noc-kpi-card kpi-amber">
                <div class="noc-kpi-top">
                    <span>Esperando 3ro</span>
                    <span class="noc-kpi-dot" style="background:#F59E0B;"></span>
                </div>
                <div class="noc-kpi-val">{n_terceros}</div>
            </div>
            <div class="noc-kpi-card kpi-emerald">
                <div class="noc-kpi-top">
                    <span>Resueltos · Falta Cerrar</span>
                    <span class="noc-kpi-dot" style="background:#10B981;"></span>
                </div>
                <div class="noc-kpi-val">{n_por_cerrar}</div>
            </div>
            <div class="noc-kpi-card kpi-slate">
                <div class="noc-kpi-top">
                    <span>Cerrados (Memoria Qdrant)</span>
                    <span class="noc-kpi-dot" style="background:#64748B;"></span>
                </div>
                <div class="noc-kpi-val">{n_cerrados}</div>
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
        fecha_safe = html.escape(fecha_txt)
        comentario_safe = html.escape(av.get("comentario") or "")
        items_html.append(
            f'<div class="noc-tl-item">'
            f'<span class="noc-tl-dot"></span>'
            f'<div class="noc-tl-header"><span class="noc-tl-time">{fecha_safe}</span></div>'
            f'<div class="noc-tl-body">{comentario_safe}</div>'
            f"</div>"
        )
    return f'<div class="noc-timeline">{"".join(items_html)}</div>'


def render() -> None:
    _asegurar_tablas()
    _inyectar_estilos_noc()

    # --- 1. CABECERA COMPACTA + BOTÓN MODAL ---
    hdr_left, hdr_right = st.columns([4, 1], vertical_alignment="center")
    with hdr_left:
        st.markdown(
            "### 🎫 Centro de Operaciones de Tickets "
            "<span style='font-size:0.82rem; font-weight:400; color:rgba(255,255,255,0.5); margin-left:0.4rem;'>"
            "Gestick · Econecta · Sucursales FONASA</span>",
            unsafe_allow_html=True,
        )
    with hdr_right:
        if st.button("➕ Nuevo Ticket", type="primary", use_container_width=True):
            _modal_nuevo_ticket()

    if aviso_top := st.session_state.pop("flash_top", None):
        st.toast(aviso_top, icon="✅")
    if aviso_ticket := st.session_state.pop("flash_ticket", None):
        st.toast(aviso_ticket, icon="✨")

    # --- 2. TARJETAS KPI COMPACTAS ---
    todos = db.listar_tickets()
    _render_kpis(todos)

    # --- 3. BARRA DE FILTROS COMPACTA EN 1 FILA ---
    with st.container(border=True):
        f_col_busq, f_col_cat, f_col_est = st.columns([1.6, 1.0, 2.6], vertical_alignment="center")

        f_busq = f_col_busq.text_input(
            "Buscar ticket",
            placeholder="🔎 Buscar N° Gestick, Econecta, usuario, anexo, sucursal...",
            label_visibility="collapsed",
        )
        f_categoria = f_col_cat.selectbox(
            "Origen",
            ["Todas"] + CATEGORIAS,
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

    if not tickets_filtrados:
        st.info("🔎 No hay tickets que coincidan con los filtros seleccionados.")
        return

    # Construcción del DataFrame maestro
    df_rows = []
    for t in tickets_filtrados:
        ref_ext = "—"
        if t.get("id_gestick") and t.get("id_econecta"):
            ref_ext = f"G:{t['id_gestick']} · E:{t['id_econecta']}"
        elif t.get("id_gestick"):
            ref_ext = f"G:{t['id_gestick']}"
        elif t.get("id_econecta"):
            ref_ext = f"E:{t['id_econecta']}"

        df_rows.append(
            {
                "id": t["id"],
                "prioridad": t.get("prioridad") or "Media",
                "estado": t.get("estado") or "Pendiente",
                "categoria": t.get("categoria") or "Gestick",
                "referencia": ref_ext,
                "titulo": t.get("titulo") or "",
                "usuario_afectado": t.get("usuario_afectado") or "—",
                "ubicacion": t.get("ubicacion") or "—",
                "actualizado_en": t.get("actualizado_en"),
            }
        )

    df_vista = pd.DataFrame(df_rows)
    tabla_ver = st.session_state.get("noc_tabla_ver", 0)

    evento_tabla = st.dataframe(
        df_vista,
        key=f"noc_tabla_tickets_{tabla_ver}",
        use_container_width=True,
        hide_index=True,
        height=250,
        on_select="rerun",
        selection_mode="single-row",
        column_order=[
            "id",
            "estado",
            "prioridad",
            "referencia",
            "titulo",
            "ubicacion",
            "usuario_afectado",
            "categoria",
            "actualizado_en",
        ],
        column_config={
            "id": st.column_config.NumberColumn("ID", format="#%d", width="small"),
            "estado": st.column_config.TextColumn("Estado", width="medium"),
            "prioridad": st.column_config.TextColumn("Prioridad", width="small"),
            "referencia": st.column_config.TextColumn("Gestick / Econecta", width="medium"),
            "titulo": st.column_config.TextColumn("Incidente / Resumen", width="large"),
            "ubicacion": st.column_config.TextColumn("Ubicación / EEDD", width="medium"),
            "usuario_afectado": st.column_config.TextColumn("Usuario", width="medium"),
            "categoria": st.column_config.TextColumn("Origen", width="small"),
            "actualizado_en": st.column_config.DatetimeColumn(
                "Actualizado", format="DD/MM HH:mm", width="small"
            ),
        },
    )

    # Resolución ergonómica de ticket activo (clic directo -> estado fijado -> primer elemento)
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

    # --- 4. PANEL DE TRABAJO MAESTRO-DETALLE (2 COLUMNAS) ---
    col_ficha, col_bitacora = st.columns([1.25, 1.0], gap="medium")

    # ==================== COLUMNA IZQUIERDA: FICHA Y GESTIÓN ====================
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
                badges_html.append(
                    f'<span class="noc-badge b-slate noc-mono">Gestick: {html.escape(str(t_sel["id_gestick"]))}</span>'
                )
            if t_sel.get("id_econecta"):
                badges_html.append(
                    f'<span class="noc-badge b-slate noc-mono">Econecta: {html.escape(str(t_sel["id_econecta"]))}</span>'
                )
            if t_sel.get("casos_relacionados"):
                badges_html.append(
                    f'<span class="noc-badge b-slate noc-mono">Rel: {html.escape(str(t_sel["casos_relacionados"]))}</span>'
                )

            titulo_safe = html.escape(t_sel.get("titulo") or "Sin título")
            st.markdown(
                f'<div class="noc-badge-row">{"".join(badges_html)}</div>'
                f'<div class="noc-ticket-title">{titulo_safe}</div>',
                unsafe_allow_html=True,
            )

            tab_resumen, tab_editar = st.tabs(
                ["📋 Vista Operativa y Acciones", "✏️ Editar Datos y Cierre Qdrant"]
            )

            with tab_resumen:
                desc_raw = (t_sel.get("descripcion") or "").strip()
                desc_safe = (
                    html.escape(desc_raw)
                    if desc_raw
                    else "<span style='color:rgba(255,255,255,0.42);'>Sin descripción detallada registrada.</span>"
                )

                usu_safe = html.escape(t_sel.get("usuario_afectado") or "No especificado")
                con_safe = html.escape(t_sel.get("contacto_usuario") or "Sin contacto")
                ubi_txt = t_sel.get("ubicacion") or "No especificada"
                if t_sel.get("codigo_sucursal"):
                    ubi_txt = f"{ubi_txt} (Cód: {t_sel['codigo_sucursal']})"
                ubi_safe = html.escape(ubi_txt)
                act_safe = html.escape(t_sel.get("activos") or "Sin activos registrados")
                fechas_safe = html.escape(
                    f"Creado: {_fmt_fecha(t_sel.get('creado_en'))} · Act: {_fmt_fecha(t_sel.get('actualizado_en'))}"
                )

                sol_bloque = ""
                if t_sel.get("solucion_final"):
                    sol_bloque = (
                        f'<div class="noc-sol-banner">'
                        f"<strong>✅ Solución documentada:</strong><br>{html.escape(t_sel['solucion_final'])}"
                        f"</div>"
                    )

                st.markdown(
                    f"""
                    <div class="noc-desc-box">{desc_safe}</div>
                    <div class="noc-meta-grid">
                        <div class="noc-meta-item">
                            <div class="noc-meta-label">👤 Usuario Afectado</div>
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
                    <div style="font-size:0.72rem; color:rgba(255,255,255,0.42); margin-bottom:0.5rem;">
                        🕒 {fechas_safe}
                    </div>
                    {sol_bloque}
                    """,
                    unsafe_allow_html=True,
                )

                st.caption("⚡ **Transición rápida de estado (1 clic):**")
                qa1, qa2, qa3 = st.columns(3)
                est_actual = t_sel.get("estado")

                if qa1.button(
                    "▶️ En Gestión",
                    key=f"qa_ges_{sel_id}",
                    disabled=(est_actual == "En Gestión"),
                    use_container_width=True,
                ):
                    _cambiar_estado_rapido(t_sel, "En Gestión")

                if qa2.button(
                    "⏳ Esperando 3ro",
                    key=f"qa_ter_{sel_id}",
                    disabled=(est_actual == "Esperando Tercero"),
                    use_container_width=True,
                ):
                    _cambiar_estado_rapido(t_sel, "Esperando Tercero")

                if qa3.button(
                    "✔️ Resuelto (Por Cerrar)",
                    key=f"qa_res_{sel_id}",
                    disabled=(est_actual == "Resuelto - Falta Cerrar"),
                    use_container_width=True,
                ):
                    _cambiar_estado_rapido(t_sel, "Resuelto - Falta Cerrar")

            with tab_editar:
                with st.form(f"edit_ticket_form_{sel_id}", border=False):
                    e1, e2, e3 = st.columns(3)
                    n_ges = e1.text_input("ID Gestick", value=t_sel.get("id_gestick") or "")
                    n_eco = e2.text_input("ID Econecta", value=t_sel.get("id_econecta") or "")
                    n_rel = e3.text_input("Casos Relacionados", value=t_sel.get("casos_relacionados") or "")

                    e4, e5 = st.columns(2)
                    idx_est = ESTADOS.index(t_sel["estado"]) if t_sel.get("estado") in ESTADOS else 1
                    idx_pri = PRIORIDADES.index(t_sel["prioridad"]) if t_sel.get("prioridad") in PRIORIDADES else 1
                    n_est = e4.selectbox("Estado", ESTADOS, index=idx_est)
                    n_pri = e5.selectbox("Prioridad", PRIORIDADES, index=idx_pri)

                    e6, e7 = st.columns(2)
                    n_ubi = e6.text_input("Ubicación / Sucursal", value=t_sel.get("ubicacion") or "")
                    n_act = e7.text_input("Activos (Anexo, MAC, IP)", value=t_sel.get("activos") or "")

                    n_sol = st.text_area(
                        "Solución aplicada (Al guardar en estado 'Cerrado' se indexa automáticamente en Qdrant)",
                        value=t_sel.get("solucion_final") or "",
                        height=95,
                        placeholder="Describe la causa raíz y el procedimiento técnico aplicado...",
                    )

                    b_upd, b_close = st.columns([1.2, 1.4])
                    guardar_cambios = b_upd.form_submit_button("💾 Guardar Cambios", use_container_width=True)
                    cerrar_e_indexar = b_close.form_submit_button(
                        "🔒 Cerrar e Indexar en Qdrant",
                        type="primary",
                        use_container_width=True,
                    )

                    if guardar_cambios or cerrar_e_indexar:
                        estado_destino = "Cerrado" if cerrar_e_indexar else n_est

                        if cerrar_e_indexar and not n_sol.strip():
                            st.error("Debes documentar la 'Solución aplicada' para cerrar e indexar en Qdrant.")
                        else:
                            db.actualizar_ticket(
                                sel_id,
                                id_gestick=n_ges.strip() or None,
                                id_econecta=n_eco.strip() or None,
                                casos_relacionados=n_rel.strip() or None,
                                estado=estado_destino,
                                prioridad=n_pri,
                                ubicacion=n_ubi.strip() or None,
                                activos=n_act.strip() or None,
                                solucion_final=n_sol.strip() or None,
                            )

                            if estado_destino == "Cerrado" and n_sol.strip():
                                _indexar_solucion_qdrant(
                                    ticket_id=sel_id,
                                    titulo=t_sel["titulo"],
                                    solucion_final=n_sol.strip(),
                                    id_gestick=n_ges.strip() or None,
                                    id_econecta=n_eco.strip() or None,
                                    ubicacion=n_ubi.strip() or None,
                                    activos=n_act.strip() or None,
                                )
                                st.session_state.flash_ticket = (
                                    f"🔒 Ticket #{sel_id} cerrado y solución indexada en Qdrant."
                                )
                            else:
                                st.session_state.flash_ticket = f"💾 Ficha del Ticket #{sel_id} actualizada."

                            _fijar_ticket_activo(sel_id)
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
                    placeholder="Pega correos de Entel, trazas de Gestick, ID Econecta o escribe cómo resolviste el caso...",
                    label_visibility="collapsed",
                )
                btn_ia, btn_raw = st.columns(2)
                usar_ia = btn_ia.form_submit_button(
                    "⚡ Procesar con IA",
                    type="primary",
                    use_container_width=True,
                )
                usar_raw = btn_raw.form_submit_button(
                    "➕ Nota rápida",
                    use_container_width=True,
                )

                if (usar_ia or usar_raw) and not nuevo_com.strip():
                    st.warning("Escribe o pega contenido antes de registrar en la bitácora.")

                elif usar_ia and nuevo_com.strip():
                    with st.spinner("Sintetizando avance y actualizando metadatos con Ollama..."):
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

            # Contenedor con scroll controlado para el Timeline vertical
            with st.container(height=330, border=False):
                if avances:
                    st.markdown(_render_timeline_html(avances), unsafe_allow_html=True)
                else:
                    st.markdown(
                        "<div style='text-align:center; padding:2.2rem 1rem; color:rgba(255,255,255,0.42); font-size:0.85rem;'>"
                        "📭 Sin avances registrados para este ticket.<br>"
                        "<span style='font-size:0.76rem;'>Pega un correo o agrega una nota arriba para iniciar la trazabilidad.</span>"
                        "</div>",
                        unsafe_allow_html=True,
                    )

            # Herramienta de edición/eliminación fuera del scroll del Timeline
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
                        "Contenido del registro",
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