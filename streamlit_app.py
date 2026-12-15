"""RackReady.   streamlit run streamlit_app.py"""
import streamlit as st

st.set_page_config(page_title="RackReady", page_icon=":material/dns:", layout="wide")
st.navigation([
    st.Page("views/plan.py", title="Go-live plan", icon=":material/event_available:", default=True),
    st.Page("views/emails.py", title="Supplier emails", icon=":material/mail:", url_path="emails"),
]).run()
