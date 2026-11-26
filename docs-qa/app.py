import html
import re

import streamlit as st

from qa import answer, load_chunks, tokens

st.set_page_config(page_title="Larkspur help desk", layout="wide")
st.title("Larkspur help desk")
st.caption("Answers come from the four policy docs on the shared drive. If they don't cover it, it says so.")


def highlight(text: str, question: str) -> str:
    words = sorted(set(tokens(question)), key=len, reverse=True)
    out = html.escape(text)
    if words:
        out = re.sub(r"\b(" + "|".join(map(re.escape, words)) + r")\b", r"<mark style='background:#EFE2B0;padding:0 2px'>\1</mark>", out, flags=re.I)
    return out


@st.cache_data
def chunks():
    return load_chunks()


q = st.text_input("Question", value=st.query_params.get("q", ""), placeholder="How long do refunds take?")
if q:
    with st.spinner("Searching documents..."):
        res = answer(q, chunks())
    left, right = st.columns([5, 4], gap="large")
    with left:
        st.subheader("Answer")
        if res["sources"]:
            st.markdown(res["answer"])
        else:
            st.warning(res["answer"])
    with right:
        st.subheader("Where that came from")
        if not res["sources"]:
            st.caption("Nothing in the docs matched, so no answer was written.")
        for i, c in res["sources"]:
            st.markdown(
                f"**[{i}]** {c.file.split(' (')[1].rstrip(')')} › {c.section}  \n"
                f"<div style='font-size:0.95em;line-height:1.55;color:#3A423E'>{highlight(c.text, q)}</div>",
                unsafe_allow_html=True,
            )
            st.divider()
