import streamlit as st
from ui import tab_tickets, tab_secretaria, tab_migracion, tab_directorio

st.set_page_config(page_title="NOC Assistant", page_icon="🛠️", layout="wide")
st.title("🛠️ NOC Assistant — FONASA")

t1, t2, t3, t4 = st.tabs([
    "🎫 Tickets NOC",
    "💬 Secretaria y Memoria",
    "🌐 Migración Nacional",
    "📋 Directorio y Tareas"
])

with t1:
    tab_tickets.render()
with t2:
    tab_secretaria.render()
with t3:
    tab_migracion.render()
with t4:
    tab_directorio.render()