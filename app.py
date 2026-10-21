import streamlit as st

from database.connection import check_connection

st.set_page_config(page_title="BEING. RMS", page_icon="🧭", layout="wide")

st.title("BEING. Recruitment Management System")
st.caption("Phase 0 — setup check")

try:
    check_connection()
    st.success("Connected to database ✅")
except Exception as error:
    st.error("Could not connect to the database.")
    st.code(str(error))

# streamlit run app.py