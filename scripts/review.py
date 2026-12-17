"""Execute a partir da raiz com streamlit run scripts/review.py."""

import hashlib
import json
import sqlite3
from contextlib import closing
from pathlib import Path

import streamlit as st

from address_standardizer.datasets import split
from address_standardizer.review import annotate, catalog, reviews

st.set_page_config(page_title="Revisão CNEFE", layout="wide")
root = Path("data/manual-review")
source = (root / "queries.jsonl").read_bytes()
tasks = [json.loads(line) for line in source.splitlines() if line.strip()]
# Uma nova amostra não deve herdar decisões tomadas para IDs reutilizados.
store = root / f"reviews-{hashlib.sha256(source).hexdigest()[:16]}.sqlite"
done = reviews(store)
st.title("Revisão manual de endereços")
st.progress(len(done) / len(tasks), text=f"{len(done)} de {len(tasks)} revisadas")
with st.sidebar:
    st.header("Amostra do piloto")
    reviewer = st.text_input("Revisor", key="reviewer")
    cities = sorted({t["entrada"]["municipio"] for t in tasks})
    for name in cities:
        group = [t for t in tasks if t["entrada"]["municipio"] == name]
        st.write(f"{name} · {sum(t['id'] in done for t in group)} / {len(group)}")
    city = st.selectbox("Município de referência", ["Todos", *cities])
    status = st.radio("Situação", ["Pendentes", "Revisadas", "Todas"])
    if done:
        export = "".join(
            json.dumps(done[t["id"]], ensure_ascii=False) + "\n" for t in tasks if t["id"] in done
        )
        st.download_button("Exportar revisadas", export.encode(), "revisadas.jsonl", "application/x-ndjson")
    st.caption("O arquivo contém apenas tarefas confirmadas. Salve antes de mudar de tarefa.")

visible = {
    t["id"]: t
    for t in tasks
    if city in ("Todos", t["entrada"]["municipio"])
    and (status == "Todas" or (t["id"] in done) == (status == "Revisadas"))
}
if message := st.session_state.pop("saved", None):
    st.success(message)
if not visible:
    st.info("Nenhuma tarefa neste filtro.")
    st.stop()
key = st.selectbox("Tarefa", list(visible))
task = visible[key]
current = done.get(key, task)
entry = current["entrada"].copy()
negative = task["tipo_erro"] == "sem_correspondente"
st.subheader(task["entrada"]["municipio"] + " · SP")
if negative:
    st.warning("Crie uma rua plausível ausente do catálogo. Confira também grafias alternativas.")
else:
    st.write("Referência sorteada", task["referencia_para_revisao"]["logradouro"])
    st.caption(
        "Escreva uma consulta plausível. Se houver ambiguidade, marque todas as localizações compatíveis."
    )
if key in done:
    st.info("Última revisão por " + current["anotador"] + ". Salvar substituirá esta revisão.")

with closing(sqlite3.connect("file:artifacts/pilot/reference.sqlite?mode=ro", uri=True)) as db:
    term = st.text_input("Pesquisar trecho no catálogo do município", key=f"term-{key}")
    picked = st.session_state.get(f"loc-{key}", current["localizacoes_aceitaveis"])
    extra = list(current["logradouros_aceitaveis"])
    for loc in picked:
        extra.append(db.execute("SELECT logradouro_id FROM localizacoes WHERE id=?", (loc,)).fetchone()[0])
    rows = catalog(db, task, term, extra) if term.strip() or not negative else {}
    if negative:
        from address_standardizer.normalization import normalize

        rows = {k: v for k, v in rows.items() if normalize(term) in normalize(v["Logradouro"])}
    if rows:
        st.dataframe(
            [{k: v for k, v in row.items() if k != "rua"} for row in rows.values()],
            hide_index=True,
            width="stretch",
        )
    elif term.strip():
        st.info("Nenhuma ocorrência literal normalizada desse trecho.")
    locations = []
    if not negative:
        options = [i for i, r in rows.items() if split(r["Logradouro"]) == "teste"]
        if len(rows) != len(options):
            st.warning("Há ruas fora do teste. Se forem respostas válidas, deixe a tarefa pendente.")
        locations = st.multiselect(
            "Localizações aceitáveis",
            options,
            default=[i for i in picked if i in options],
            format_func=lambda i: " · ".join(str(x) for x in list(rows[i].values())[1:] if x) + f" ({i[:6]})",
            key=f"loc-{key}",
        )
    with st.form(f"review-{key}", enter_to_submit=False):
        left, right = st.columns(2)
        for field, label, col in [
            ("municipio", "Município informado", left),
            ("logradouro", "Logradouro informado", right),
            ("bairro", "Bairro", left),
            ("cep", "CEP", right),
            ("numero", "Número", left),
        ]:
            value = col.text_input(label, entry.get(field) or "", key=f"{field}-{key}")
            entry[field] = value if value or field in ("municipio", "logradouro") else None
        kind = current["tipo_erro"]
        if not negative:
            kind = right.text_input(
                "Tipo de erro",
                "" if kind == "a_definir_pelo_revisor" else kind,
                placeholder="Ex. abreviação, omissão, sem erro",
                key=f"kind-{key}",
            )
        notes = st.text_area("Observações", current["observacoes"], key=f"notes-{key}")
        confirmed = st.checkbox(
            "Conferi a ausência no catálogo" if negative else "Conferi todos os rótulos", key=f"confirm-{key}"
        )
        if st.form_submit_button("Salvar revisão", type="primary"):
            try:
                record = annotate(db, task, entry, kind, reviewer, notes, locations, confirmed)
            except ValueError as error:
                st.error(str(error))
            else:
                reviews(store, record)
                st.session_state.saved = f"Tarefa {key} salva."
                st.rerun()
