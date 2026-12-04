"""Panel web del centro de control (Streamlit).

Tres pestañas:
- Estado de la red: indicadores, mapa con los trenes coloreados por retraso,
  anomalías (con botón para que el agente analista las explique) y avisos.
- Consulta: chat en lenguaje natural con el agente asistente.
- Monitorización: métricas del propio sistema y de la ingesta.

Arranque:  streamlit run src/ccf/ui/app.py
"""
import re

import httpx
import pandas as pd
import pydeck as pdk
import streamlit as st

from ccf.config import get_settings

S = get_settings()
st.set_page_config(page_title="Centro de control ferroviario", page_icon="🚆", layout="wide")


def api(method: str, path: str, **kw):
    try:
        r = httpx.request(method, f"{S.api_url}{path}", timeout=S.llm_timeout_s + 10, **kw)
        r.raise_for_status()
        return r.json() if "json" in r.headers.get("content-type", "") else r.text
    except httpx.HTTPStatusError as e:
        st.error(e.response.json().get("detail", str(e)) if "json" in e.response.headers.get("content-type", "") else str(e))
    except httpx.HTTPError as e:
        st.error(f"No se puede conectar con la API ({S.api_url}): {e}")
    return None


def delay_color(d: int) -> list[int]:
    if d < 5:
        return [46, 160, 67, 200]    # en hora
    if d < S.delay_alert_min:
        return [230, 180, 30, 210]   # leve
    if d < 2 * S.delay_alert_min:
        return [240, 120, 30, 220]   # relevante
    return [215, 40, 40, 230]        # grave


st.title("🚆 Centro de control ferroviario")
st.caption("Datos: Renfe y ADIF vía RadarDeTrenes · Avisos de Cercanías: Renfe Data (CC BY 4.0) · Mapa © OpenStreetMap, © CARTO")

tab_estado, tab_chat, tab_monit = st.tabs(["Estado de la red", "Consulta", "Monitorización"])

# ---------------------------------------------------------------- Estado
with tab_estado:
    if st.button("Actualizar", key="refresh"):
        st.rerun()
    status = api("GET", "/status")
    if status:
        c = st.columns(5)
        c[0].metric("Trenes en circulación", status["trenes"])
        c[1].metric(f"Con retraso ≥ {status['umbral_min']} min", status["retrasados"])
        c[2].metric("Retraso medio", f"{status['retraso_medio']} min")
        c[3].metric("Avisos Cercanías", status["avisos_activos"])
        c[4].metric("Anomalías", status["anomalias"])
        if status["datos_de"]:
            st.caption(f"Último dato: {pd.Timestamp(status['datos_de']).tz_convert('Europe/Madrid'):%d/%m/%Y %H:%M:%S}")
        else:
            st.warning("Aún no hay datos. Ejecuta la ingesta: `python -m ccf.data.ingest`")

    col_map, col_side = st.columns([3, 2])
    with col_map:
        trains = api("GET", "/trains") or []
        if trains:
            df = pd.DataFrame(trains)
            tipos = st.multiselect("Tipo", ["long_distance", "commuter"], default=["long_distance", "commuter"],
                                   format_func=lambda x: "Larga/media distancia" if x == "long_distance" else "Cercanías")
            df = df[df["type"].isin(tipos)]
            df["color"] = df["delay_min"].apply(delay_color)
            st.pydeck_chart(pdk.Deck(
                map_style="https://basemaps.cartocdn.com/gl/positron-gl-style/style.json",
                initial_view_state=pdk.ViewState(latitude=40.2, longitude=-3.7, zoom=5.2),
                layers=[pdk.Layer("ScatterplotLayer", df, get_position="[longitude, latitude]",
                                  get_fill_color="color", get_radius=3500, radius_min_pixels=3, pickable=True)],
                tooltip={"text": "{product} {train_code}\n{origin} → {destination}\nRetraso: {delay_min} min"}))
            st.caption("🟢 en hora · 🟡 leve · 🟠 relevante · 🔴 grave")
            st.subheader("Mayores retrasos")
            top = df.sort_values("delay_min", ascending=False).head(15)
            st.dataframe(top[["product", "train_code", "origin", "destination", "next_station", "delay_min"]]
                         .rename(columns={"product": "Producto", "train_code": "Tren", "origin": "Origen",
                                          "destination": "Destino", "next_station": "Próxima", "delay_min": "Retraso (min)"}),
                         hide_index=True, width="stretch")

    with col_side:
        st.subheader("Alertas")
        anomalies = api("GET", "/anomalies") or []
        if not anomalies:
            st.success("Sin situaciones anómalas.")
        for i, a in enumerate(anomalies[:12]):
            icon = "🔴" if a["severity"] == "alta" else "🟠"
            with st.expander(f"{icon} {a['title']}"):
                st.write(a["detail"])
                if st.button("Analizar con IA", key=f"explain-{i}"):
                    with st.spinner("El agente analista está consultando los protocolos..."):
                        res = api("POST", "/anomalies/explain", json={"index": i})
                    if res:
                        st.markdown(res["answer"])
        st.subheader("Avisos de Cercanías")
        for a in (api("GET", "/alerts") or [])[:15]:
            st.markdown(f"**{a['nucleo']}** · {', '.join(a['lines']) or 'general'}  \n{a['text'][:300]}")

# ---------------------------------------------------------------- Chat
with tab_chat:
    st.caption("Pregunta por el estado de la red o por los protocolos. El asistente solo consulta: no ejecuta acciones.")
    if "history" not in st.session_state:
        st.session_state.history = []
    for turn in st.session_state.history:
        with st.chat_message(turn["role"]):
            st.markdown(turn["content"])
    if q := st.chat_input("Ej.: ¿Qué corredores tienen más retrasos ahora y qué dice el protocolo?"):
        with st.chat_message("user"):
            st.markdown(q)
        with st.chat_message("assistant"):
            with st.spinner("Pensando..."):
                res = api("POST", "/chat", json={"question": q, "history": st.session_state.history[-6:]})
            answer = res["answer"] if res else "No he podido responder."
            st.markdown(answer)
            if res and res.get("tools_used"):
                st.caption("Herramientas usadas: " + ", ".join(res["tools_used"]))
        st.session_state.history += [{"role": "user", "content": q}, {"role": "assistant", "content": answer}]

# ---------------------------------------------------------------- Monitorización
with tab_monit:
    st.markdown(f"Panel completo en **[Grafana]({S.grafana_url})**. Resumen rápido:")
    raw = api("GET", "/metrics")
    if isinstance(raw, str):
        def total(name: str, label: str = "") -> float:
            pat = rf"^{name}(\{{[^}}]*{label}[^}}]*\}})? ([0-9.e+-]+)$"
            return sum(float(m.group(2)) for m in re.finditer(pat, raw, re.M))
        n_llm = total("ccf_llm_latency_seconds_count")
        c = st.columns(5)
        c[0].metric("Peticiones a la API", int(total("ccf_http_requests_total")))
        c[1].metric("Llamadas al modelo", int(n_llm))
        c[2].metric("Latencia media del modelo", f"{total('ccf_llm_latency_seconds_sum') / n_llm:.1f} s" if n_llm else "—")
        c[3].metric("Tokens consumidos", int(total("ccf_llm_tokens_total")))
        c[4].metric("Bloqueos de guardrails", int(total("ccf_guardrail_blocks_total")))
    st.subheader("Últimas ingestas")
    runs = api("GET", "/ingest-runs") or []
    if runs:
        st.dataframe(pd.DataFrame(runs), hide_index=True, width="stretch")
