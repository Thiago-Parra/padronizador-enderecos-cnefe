import base64
import csv
import io
import json
import math
import os
import re
import secrets
import time
from html import escape

import requests
import streamlit as st
from providers import (
    AWS,
    BOTH,
    HF,
    LAMBDA_URL,
    SCORE_TOLERANCE,
    compare,
    consult,
    job_request,
    verify_password,
    version_differences,
)
from streamlit.components.v1 import html as browser_component

PILOT_API = "https://thiagoparra-padronizador-enderecos-cnefe.hf.space"
STATE_API = "https://thiagoparra-padronizador-enderecos-cnefe-sp.hf.space"
HYBRID_STATE_API = "https://thiagoparra-padronizador-enderecos-cnefe-sp-hibrido.hf.space"
NATIONAL_API = "https://thiagoparra-padronizador-enderecos-cnefe-br.hf.space"
NATIONAL_HYBRID_API = "https://thiagoparra-padronizador-enderecos-cnefe-br-hibrido.hf.space"
TRUSTED_APIS = {PILOT_API, STATE_API, HYBRID_STATE_API, NATIONAL_API, NATIONAL_HYBRID_API}
API_URL = os.getenv("CNEFE_API_URL", NATIONAL_HYBRID_API).rstrip("/")
AWS_URL = os.getenv("CNEFE_AWS_API_URL", "").rstrip("/")
snap_url = os.getenv("CNEFE_SNAP_URL", "").rstrip("/")
snap_until = os.getenv("CNEFE_SNAP_UNTIL", "")
if LAMBDA_URL.fullmatch(snap_url) and snap_until.isdecimal() and time.time() < int(snap_until):
    AWS_URL = snap_url
JOBS_URL = os.getenv("CNEFE_JOBS_URL", "").rstrip("/")


def browser_fallback(payload, endpoint):
    if API_URL not in TRUSTED_APIS:
        return
    data = json.dumps({"url": API_URL + endpoint, "payload": payload}).replace("<", "\\u003c")
    browser_component(
        '<button id="send">Consultar diretamente pelo navegador</button>'
        '<pre id="result" role="status" style="white-space:pre-wrap"></pre>'
        "<script>const data = "
        + data
        + """;
        const send = document.getElementById("send");
        const result = document.getElementById("result");
        send.onclick = async () => {
            send.disabled = true;
            result.textContent = "Consultando…";
            const start = performance.now();
            try {
                const response = await fetch(data.url, {
                    method: "POST", headers: {"Content-Type": "application/json"},
                    body: JSON.stringify(data.payload), credentials: "omit",
                    signal: AbortSignal.timeout(60000)
                });
                if (!response.ok) throw new Error("HTTP " + response.status);
                const body = await response.json();
                const items = Array.isArray(body) ? body : [{resultado: body}];
                const lines = items.flatMap(item => {
                    const prefix = item.id ? item.id + " · " : "";
                    if (item.erro) return [prefix + item.erro];
                    const candidates = item.resultado.candidatos;
                    if (!candidates.length) return [prefix + item.resultado.situacao];
                    return candidates.map((c, i) => prefix + (i + 1) + ". " + c.logradouro +
                        " · " + c.municipio + " · Bairro: " + (c.bairro || "—"));
                });
                result.textContent = "Tempo de retorno: " +
                    Math.round(performance.now() - start) + " ms\n\n" + lines.join("\n");
            } catch (error) {
                result.textContent = "A consulta direta falhou: " + error.message;
            } finally {
                send.disabled = false;
            }
        };
        </script>""".replace('ms\n\n"', 'ms\\n\\n"').replace('join("\n")', 'join("\\n")'),
        height=320,
        scrolling=True,
    )


def request_results(payload, endpoint="/v1/padronizar"):
    deadlines = st.session_state.setdefault("retry_after_by_provider", {})
    with st.spinner("Consultando o CNEFE…"):
        replies = consult(targets, endpoint, payload, TRUSTED_APIS, deadlines)
    now = time.monotonic()
    for reply in replies:
        if reply.status == 429 and reply.attempts:
            deadlines[reply.provider] = now + reply.wait
    return replies


STAGE_HELP = {
    "fila": "Tempo de espera até o motor de busca ficar livre para atender esta consulta.",
    "carga_uf": "Carregamento dos dados e índices da UF quando ainda não estão disponíveis na memória.",
    "municipio": "Busca do município na UF informada. Se não houver igualdade, a API procura até três municípios candidatos.",
    "sqlite_exato": "Consulta ao SQLite para encontrar logradouros com a mesma grafia normalizada da entrada.",
    "sqlite_catalogo": "Leitura do catálogo de logradouros do município no SQLite para a busca aproximada.",
    "tfidf_municipal": "Leitura e montagem da matriz TF-IDF dos logradouros do município candidato.",
    "tfidf": "Comparação de sequências de caracteres com TF-IDF para selecionar os nomes de rua mais parecidos.",
    "minilm": "O MiniLM transforma o logradouro informado em um vetor, reutilizado entre os municípios candidatos.",
    "vetores": "Leitura dos vetores dos logradouros de referência que serão comparados com a entrada.",
    "similaridade": "Cálculo da similaridade entre o vetor da entrada e os vetores dos logradouros de referência.",
    "arquivo_finalistas": "Leitura dos dados dos logradouros selecionados no arquivo do município.",
    "sqlite_finalistas": "Leitura dos dados dos logradouros selecionados no SQLite.",
    "sqlite_localizacoes": "Busca no SQLite das localidades e dos CEPs associados aos logradouros selecionados.",
    "artefato_localizacoes": "Leitura das localidades e dos CEPs em um arquivo preparado para acelerar a consulta.",
    "atributos": "Cálculo das características usadas para ordenar os candidatos, como semelhança do nome e concordância de bairro e CEP.",
    "api": "Tempo total dentro da API. Já inclui as etapas anteriores e exclui o trânsito pela rede até o Streamlit.",
    "sobrecarga": "Diferença entre o tempo da chamada e o processamento da última tentativa. Inclui rede, infraestrutura e eventuais tentativas anteriores.",
    "total": "Tempo medido pelo Streamlit até receber a resposta completa, sem incluir a exibição no navegador.",
}

TIMING_SUMMARY = {
    "api": "Processamento da API",
    "sobrecarga": "Sobrecarga de comunicação e infraestrutura",
    "total": "Tempo total da chamada",
}


def show_replies(replies, payload=None, endpoint="/v1/padronizar"):
    successful = [r for r in replies if r.ok]
    timed = [r for r in replies if r.attempts]
    if timed:
        total = " · ".join(f"{escape(r.provider)} — {r.milliseconds:.0f} ms" for r in timed)
        timings = [r.display_timings() for r in timed]
        # Reunir as etapas exclusivas dos dois ambientes antes do resumo.
        stages = list(dict.fromkeys(k for t in timings for k in t if k not in TIMING_SUMMARY))
        stages.extend(TIMING_SUMMARY)
        details = ""
        if stages:
            headers = "".join(f"<th>{escape(r.provider)} (ms)</th>" for r in timed)
            rows = ""
            for stage in stages:
                values = "".join(
                    f"<td>{t[stage]:.2f}</td>" if stage in t else "<td>—</td>" for t in timings
                )
                help_text = escape(STAGE_HELP.get(stage, "Tempo informado pela API para esta etapa."))
                rows += (
                    f'<tr><th scope="row" tabindex="0" aria-describedby="tempo-{escape(stage)}">'
                    f'{escape(TIMING_SUMMARY.get(stage, stage))} <span aria-hidden="true">ⓘ</span>'
                    f'<span role="tooltip" id="tempo-{escape(stage)}">{help_text}</span></th>{values}</tr>'
                )
            details = (
                f"<details><summary>Tempos por etapa</summary><table><thead><tr><th>Etapa</th>{headers}"
                f"</tr></thead><tbody>{rows}</tbody></table>"
                "<small>Etapas da última tentativa. O total inclui rede e novas tentativas.</small></details>"
            )
        st.html(f'<div class="tempos"><span>Tempo total · {total}</span>{details}</div>')
    if len(replies) == 2:
        if len(successful) == 2:
            delta, versions = compare(*(r.body for r in replies))
            if delta == 0:
                st.success("Respostas equivalentes, incluindo ordem, scores e avisos.")
            elif delta <= SCORE_TOLERANCE:
                st.success("Mesmos candidatos, ordem e avisos. Scores equivalentes dentro da tolerância.")
            else:
                st.warning("Há diferenças nos resultados. Confira as duas respostas abaixo.")
            if math.isfinite(delta) and delta:
                st.caption(
                    f"Diferença absoluta máxima nos scores e probabilidades — {delta:.3g} "
                    f"(tolerância de {SCORE_TOLERANCE:g})."
                )
            if not versions:
                differences, fields = version_differences(*(r.body for r in replies))
                if fields:
                    st.warning("Verifique as diferenças de versão em " + ", ".join(fields) + ".")
                if differences:
                    with st.expander("Detalhes das versões" if fields else "Diferenças de armazenamento"):
                        if not fields:
                            st.caption(
                                "O Hugging Face usa TF-IDF em memória e a AWS usa arquivos por município. "
                                "Essa organização altera o catálogo e o identificador do manifesto."
                            )
                        st.dataframe(
                            differences,
                            column_config={"a": replies[0].provider, "b": replies[1].provider},
                            hide_index=True,
                            width="stretch",
                        )
        else:
            st.info("Comparação indisponível. É preciso receber duas respostas válidas.")
    for reply in replies:
        label = reply.provider
        if reply.ok:
            continue
        if reply.status == 429:
            remaining = math.ceil(st.session_state.retry_after_by_provider.get(label, 0) - time.monotonic())
            st.warning(f"{label} · Limite de consultas (HTTP 429). Aguarde {max(0, remaining)} s.")
            if label == HF and payload:
                browser_fallback(payload, endpoint)
        elif reply.status == 422 and isinstance(reply.body, dict):
            for error in reply.body.get("detail", []):
                st.warning(f"{label} · {error['loc'][-1]} — {error['msg']}")
        elif reply.status == -1:
            st.error(f"{label} · Verifique a configuração da assinatura AWS no servidor.")
        elif reply.status > 0:
            st.error(f"{label} · Resposta indisponível ou inválida (HTTP {reply.status}).")
        else:
            st.error(f"{label} · Não foi possível conectar à API.")
    return successful


LABELS = {
    "exato_literal": "Exato",
    "exato_normalizado": "Exato após normalização",
    "aproximado": "Aproximado",
    "divergente": "Divergente",
    "nao_informado": "Não informado",
}


def recovery_sources(candidate, field="origens_recuperacao_logradouro"):
    labels = {"tfidf": "TF-IDF", "embeddings": "Embeddings", "regra_exata": "Regra exata"}
    sources = candidate.get(field)
    if sources is None and field == "origens_recuperacao_logradouro":
        sources = candidate.get("origens_recuperacao")
    return " + ".join(labels.get(source, source) for source in (sources or []))


st.set_page_config(page_title="Padronizador Enderecos CNEFE", page_icon="📍", layout="wide")
st.html("""
<style>
[data-testid="stMainBlockContainer"] {padding:3.7rem 2.5vw 1rem}
[data-testid="stMainBlockContainer"] [data-testid="stVerticalBlock"] {gap:.35rem}
[data-testid="stMainBlockContainer"] h1 {font-size:1.6rem; padding:0 0 .5rem}
[data-testid="stForm"] {padding:.45rem 1rem}
.tempos {font-size:.9rem}
.tempos > span {float:left; margin:.3rem 1rem .4rem 0}
.tempos tbody tr {cursor:help}
.tempos tbody tr:nth-last-child(3) > * {border-top:2px solid #8095a6}
.tempos tbody tr:last-child > * {font-weight:700}
.tempos tbody th {position:relative; font-weight:400}
.tempos tbody th:focus-visible {outline:2px solid #3387bc}
.tempos [role="tooltip"] {display:none; position:absolute; z-index:5; left:0; bottom:100%;
 width:min(22rem,85vw); background:#15354a; color:white; padding:.6rem .8rem; border-radius:7px;
 font-size:.88rem; line-height:1.4; white-space:normal; box-shadow:0 3px 12px #0003}
.tempos tbody tr:hover [role="tooltip"], .tempos tbody th:focus-visible [role="tooltip"] {display:block}
.tempos summary {cursor:pointer; display:inline-block; border:1px solid #8095a6; border-radius:7px; padding:.25rem .65rem}
.tempos details table {clear:both; margin:.5rem 0; font-variant-numeric:tabular-nums}
.tempos table :is(td,th) {padding:.18rem .75rem; text-align:right}
.tempos table :is(td,th):first-child {text-align:left}
.tempos::after {content:""; display:block; clear:both}
.cnefe .grade {overflow:auto; max-height:65vh; border-radius:8px; border:1px solid #bdccd4}
.cnefe table {width:100%; font-size:.84rem; line-height:1.25; border-collapse:separate; border-spacing:0}
.cnefe table :is(td,th) {padding:3px 8px; vertical-align:middle; border:0; border-right:1px solid #18304a19;
 border-bottom:1px solid #18304a19; text-align:left; max-width:26rem; overflow-wrap:break-word}
.cnefe table th {color:#fff; background:#193b51; text-align:center}
.cnefe table thead {position:sticky; top:0; z-index:1}
.cnefe table thead tr+tr th {background:#28566c}
.cnefe :is(.alta,.baixa) {color:#153728}
.cnefe .alta {background:#dcf5e6}
.cnefe .baixa {background:#fff0b3; color:#573e06}
.cnefe details {width:fit-content; margin:0 0 .4rem auto}
.cnefe summary {cursor:pointer; font-size:.85rem; border:1px solid #8095a6; padding:.3rem .7rem; border-radius:7px}
.cnefe summary::before {content:"Exibir "}
.cnefe details[open] summary::before {content:"Ocultar "}
.cnefe details:not([open]) + .grade .extra {display:none}
.cnefe details[open] + .grade table {width:max-content; min-width:100%}
.cnefe .legenda {display:flex; gap:.6rem; margin-top:.5rem; font-size:.8rem}
.cnefe .legenda span {padding:.14rem .55rem; border-radius:5px}
@media(max-width:760px) {.cnefe table {min-width:780px}}
</style>
""")

st.title("Padronização de Endereços")
description = "Ambiente de execução"
if API_URL == NATIONAL_HYBRID_API:
    description = "CNEFE 2022 · 27 UFs · Busca híbrida"
elif API_URL == NATIONAL_API:
    description = "CNEFE 2022 · 27 UFs · Busca TF-IDF"
elif API_URL in {STATE_API, HYBRID_STATE_API}:
    strategy = "Híbrida" if API_URL == HYBRID_STATE_API else "TF-IDF"
    description = f"CNEFE 2022 · 645 municípios de São Paulo · Busca {strategy}"
elif API_URL == PILOT_API:
    description = "CNEFE 2022 · Piloto em Araçatuba, Birigui e Campinas"


def require_panel_access(verifier):
    """Só libera envio e visualização de lotes da AWS nesta sessão autenticada."""
    now = time.monotonic()
    if now < st.session_state.get("panel_until", 0):
        if st.button("Encerrar acesso à AWS"):
            st.session_state.pop("job_key", None)
            st.session_state.pop("panel_until", None)
            st.session_state.pop("batch_rows", None)
            st.rerun()
        return
    st.session_state.pop("job_key", None)
    st.session_state.pop("batch_rows", None)
    st.info("Acesso reservado à banca. Para consultar sem senha, selecione Hugging Face.")
    if now < st.session_state.get("panel_retry", 0):
        st.warning("Aguarde 15 segundos antes de tentar novamente.")
    with st.form("panel", clear_on_submit=True):
        password = st.text_input("Senha da banca", type="password", max_chars=128)
        submitted = st.form_submit_button("Acessar AWS")
    if submitted and now >= st.session_state.get("panel_retry", 0):
        if verify_password(password, verifier):
            st.session_state["panel_until"] = now + 3600
            st.session_state.pop("panel_failures", None)
            st.rerun()
        failures = st.session_state.get("panel_failures", 0) + 1
        st.session_state["panel_failures"] = failures
        if failures >= 5:
            st.session_state["panel_retry"] = now + 15
        st.error("Senha incorreta.")
    st.stop()


environment, query_mode = st.columns([1, 1])
targets = {HF: API_URL}
verifier = os.getenv("CNEFE_PANEL_HASH")
local_profile = os.getenv("AWS_PROFILE") == "cnefe" and not os.getenv("SPACE_ID")
dedicated = os.getenv("CNEFE_INVOKE_KEY_ID") and os.getenv("CNEFE_INVOKE_SECRET")
if AWS_URL and LAMBDA_URL.fullmatch(AWS_URL) and (local_profile or (dedicated and verifier)):
    choice = environment.radio(description, [HF, AWS, BOTH], horizontal=True)
    if choice != HF:
        if not local_profile:
            require_panel_access(verifier)
        targets = {AWS: AWS_URL} if choice == AWS else {HF: API_URL, AWS: AWS_URL}

else:
    environment.caption(description + " · Hugging Face")


# No iframe do Space, o navegador pode bloquear o cookie XSRF do upload
# HTTP. Transmita os CSVs pequenos pelo canal da própria sessão Streamlit.
@st.cache_resource
def get_csv_picker():
    return st.components.v2.component(
        "csv_picker",
        html='<input type="file" accept=".csv" aria-label="Arquivo CSV"><div role="status"></div>',
        css="input {font: inherit; max-width:100%} div {margin-top: .4rem}",
        js="""
    export default function(component) {
        const {parentElement, setStateValue, data} = component;
        const input = parentElement.querySelector("input");
        const status = parentElement.querySelector("div");
        input.onchange = () => {
            const file = input.files[0];
            if (!file || !file.name.toLowerCase().endsWith(".csv") ||
                !file.size || file.size > data.limit) {
                status.textContent = "Selecione um CSV não vazio de até " + data.limit / 1024 + " KiB.";
                setStateValue("content", null);
                return;
            }
            status.textContent = "Lendo arquivo…";
            const reader = new FileReader();
            reader.onload = () => {
                if (input.files[0] !== file) return;
                status.textContent = "";
                setStateValue("content", reader.result.split(",")[1]);
            };
            reader.onerror = () => {
                status.textContent = "Não foi possível ler o arquivo.";
                setStateValue("content", null);
            };
            reader.readAsDataURL(file);
        };
    }
    """,
    )


def read_csv_upload(label, key, limit):
    st.write(label)
    result = get_csv_picker()(key=key, data={"limit": limit}, on_content_change=lambda: None)
    encoded = result.content
    if not encoded:
        return None
    try:
        if not isinstance(encoded, str) or len(encoded) > 4 * ((limit + 2) // 3):
            raise ValueError
        raw = base64.b64decode(encoded, validate=True)
        if not 0 < len(raw) <= limit:
            raise ValueError
        raw.decode("utf-8-sig")
    except ValueError:
        st.error(f"Selecione um CSV UTF-8 válido de até {limit // 1024} KiB.")
        return None
    st.caption(f"CSV recebido · {len(raw)} bytes")
    return raw


def run_csv_batch():
    st.caption("CSV UTF-8 · Até 20 endereços. Para até 1.000, selecione AWS Lambda → CSV assíncrono.")
    st.caption(
        "Obrigatórias: id, uf, municipio, logradouro. Opcionais: bairro, cep, numero e complemento. Separe por vírgula ou ponto e vírgula."
    )
    upload = read_csv_upload("Arquivo de endereços", "batch_csv", 65536)
    limit = st.number_input("Máximo de correspondências por endereço", 1, 10, 10, key="batch_limit")
    if st.button("Consultar lote", disabled=upload is None, type="primary"):
        st.session_state.pop("batch_rows", None)
        try:
            content = upload.decode("utf-8-sig")
            header = next((line for line in content.splitlines() if line.strip()), "")
            delimiter = ";" if header.count(";") > header.count(",") else ","
            reader = csv.DictReader(io.StringIO(content), delimiter=delimiter, strict=True)
            required = {"id", "uf", "municipio", "logradouro"}
            if not required.issubset(reader.fieldnames or []):
                raise ValueError("Inclua as colunas id, uf, municipio e logradouro.")
            fields = ("uf", "municipio", "logradouro", "bairro", "cep", "numero", "complemento")
            items = []
            for row in reader:
                identifier = (row.get("id") or "").strip()
                if len(items) == 20 or not 1 <= len(identifier) <= 150:
                    raise ValueError(
                        "Use até 20 linhas com IDs de 1 a 150 caracteres. Para até 1.000, selecione AWS Lambda → CSV assíncrono."
                    )
                address = {field: (row.get(field) or "").strip() or None for field in fields}
                items.append({"id": identifier, "endereco": address})
            if not items:
                raise ValueError("Inclua pelo menos um endereço.")
            payload = {"enderecos": items, "max_correspondencias": limit}
            endpoint = "/v1/padronizar/lote"
            st.session_state["batch_rows"] = (tuple(targets), request_results(payload, endpoint), payload)
        except UnicodeError:
            st.error("Salve o CSV em UTF-8 e envie novamente.")
        except (ValueError, csv.Error) as error:
            st.error(str(error))
    batch = st.session_state.get("batch_rows")
    if batch and batch[0] == tuple(targets):
        for reply in show_replies(batch[1], batch[2], "/v1/padronizar/lote"):
            st.subheader(reply.provider)
            render_batch(reply)


def render_table(items, batch=False):
    """Alterna colunas no navegador, sem repetir consultas nem alterar o CSV."""

    def heading(label, extra=False):
        style = ' class="extra"' if extra else ""
        return f'<th{style} rowspan="2" scope="col">{label}</th>'

    headers = (heading("ID") if batch else "") + heading("Ordem")
    headers += '<th scope="colgroup" colspan="3">Logradouro</th>'
    headers += "".join(
        heading(x) for x in ("Número", "Complemento", "Bairro", "Município", "UF", "Compatibilidade estimada")
    )
    headers += "".join(heading(x, True) for x in ("Score de Ordenação", "Baixa confiança", "Avisos"))
    headers += '<th class="extra" scope="colgroup" colspan="2">Origem da Recuperação</th>'
    headers += '<th class="extra" scope="colgroup" colspan="5">Correspondência</th>'
    sub = "".join(f'<th scope="col">{x}</th>' for x in ("Tipo", "Título", "Nome"))
    sub += "".join(
        f'<th class="extra" scope="col">{x}</th>'
        for x in ("Município", "Logradouro", "UF", "Município", "Logradouro", "Bairro", "CEP")
    )
    rows = []
    for item in items:
        result = item.get("resultado") or {}
        prefix = [item["id"]] if batch else []
        if not result.get("candidatos"):
            message = item.get("erro") or result.get("situacao", "Sem resultados")
            rows.append(f'<tr><td>{escape(str(item["id"]))}</td><td colspan="10">{escape(message)}</td></tr>')
        for rank, c in enumerate(result.get("candidatos", []), 1):
            low = c["baixa_confianca"]
            probability = c["probabilidade"]
            main = [
                *prefix,
                rank,
                c["tipo_logradouro"],
                c["titulo_logradouro"],
                c["nome_logradouro"],
                result.get("numero_formatado"),
                result.get("complemento_formatado"),
                c["bairro"],
                c["municipio"],
                c["uf"],
                f"{probability:.1%}".replace(".", ",") if probability is not None else "—",
            ]
            matches = c["correspondencias"]
            warnings = list(dict.fromkeys([*(result.get("avisos", []) if batch else []), *c["avisos"]]))
            details = [
                f"{c['score_ordenacao']:.4f}".replace(".", ","),
                "Sim" if low else "Não",
                ", ".join(warnings),
                recovery_sources(c, "origens_recuperacao_municipio"),
                recovery_sources(c),
                *(
                    LABELS.get(matches[k], matches[k])
                    for k in ("uf", "municipio", "logradouro", "bairro", "cep")
                ),
            ]
            cells = "".join(f"<td>{escape(str(v or '—'))}</td>" for v in main)
            cells += "".join(f'<td class="extra">{escape(str(v or "—"))}</td>' for v in details)
            level = "baixa" if low else "alta"
            rows.append(f'<tr class="{level}" title="Confiança {level}">{cells}</tr>')
    st.html(f"""
    <section class="cnefe">
      <details><summary>colunas adicionais</summary></details>
      <div class="grade" tabindex="0" role="region" aria-label="Sugestões">
        <table><thead><tr>{headers}</tr><tr>{sub}</tr></thead><tbody>{"".join(rows)}</tbody></table>
      </div>
      <div class="legenda"><span class="alta">Alta confiança</span><span class="baixa">Baixa confiança</span></div>
    </section>""")


def render_batch(reply):
    rows = []
    for item in reply.body:
        result = item["resultado"] or {}
        base = {
            "id": item["id"],
            "situacao": result.get("situacao", "erro"),
            "erro": item["erro"],
            "numero_formatado": result.get("numero_formatado"),
            "complemento_formatado": result.get("complemento_formatado"),
            "avisos_consulta": ", ".join(result.get("avisos", [])),
        }
        candidates = result.get("candidatos") or []
        for rank, candidate in enumerate(candidates, 1):
            row = base | {"ordem": rank}
            row.update({k: v for k, v in candidate.items() if not isinstance(v, (dict, list))})
            row["origens_recuperacao_logradouro"] = recovery_sources(candidate)
            row["origens_recuperacao_municipio"] = recovery_sources(
                candidate, "origens_recuperacao_municipio"
            )
            row.update({f"correspondencia_{k}": v for k, v in candidate["correspondencias"].items()})
            row["avisos"] = ", ".join(candidate["avisos"])
            rows.append(row)
        if not candidates:
            rows.append(base)
    output = io.StringIO()
    columns = list(dict.fromkeys(key for row in rows for key in row))
    origin_columns = ["origens_recuperacao_municipio", "origens_recuperacao_logradouro"]
    if all(column in columns for column in origin_columns):
        columns = [column for column in columns if column not in origin_columns] + origin_columns
    if "logradouro" in columns:
        formatted = ["numero_formatado", "complemento_formatado"]
        columns = [name for name in columns if name not in formatted]
        pos = columns.index("logradouro") + 1
        columns[pos:pos] = formatted
    render_table(reply.body, batch=True)
    writer = csv.DictWriter(output, fieldnames=columns)
    writer.writeheader()
    for row in rows:
        # Evita que planilhas interpretem texto de entrada como fórmula.
        writer.writerow(
            {
                key: "'" + value
                if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@"))
                else value
                for key, value in row.items()
            }
        )
    st.download_button(
        "Baixar resultados em CSV",
        output.getvalue().encode("utf-8-sig"),
        f"resultados-cnefe-{reply.provider.split()[0].lower()}.csv",
        "text/csv",
    )


def run_jobs():
    st.subheader("Processamento em segundo plano")
    st.caption(
        "CSV UTF-8 de até 1 MiB e 1.000 linhas, com vírgula ou ponto e vírgula. "
        "Inclua id único, uf, municipio e logradouro. Opcionais: bairro, cep, numero e complemento."
    )
    st.caption("Use dados de demonstração. Disponível por 24 horas. Arquivos privados com expiração no S3.")
    file = read_csv_upload("CSV para processamento assíncrono", "job_csv", 1048576)
    limit = st.number_input("Máximo de correspondências", 1, 10, 10, key="job_limit")
    with st.expander("Retomar um trabalho"):
        with st.form("resume", clear_on_submit=True):
            token = st.text_input("Chave de acesso do trabalho", type="password", max_chars=64)
            if st.form_submit_button("Retomar"):
                if not re.fullmatch("[a-f0-9]{64}", token):
                    st.error("Chave inválida.")
                    st.stop()
                st.session_state.job_key = token
    new = st.button("Enviar novo trabalho", disabled=file is None, type="primary")
    if new:
        st.session_state.job_key = secrets.token_hex(32)
    key = st.session_state.get("job_key")
    if not key:
        return
    with st.expander("Guardar chave privada para retomar depois"):
        st.caption("Quem tiver a senha da banca e esta chave poderá consultar o resultado.")
        st.code(key, language=None)
    try:
        if new or st.button("Repetir envio interrompido com a mesma chave", disabled=file is None):
            job_request(JOBS_URL, key, "enviar", file, limit)
        st.button("Atualizar andamento")
        status = job_request(JOBS_URL, key, "status")
        st.caption("Trabalho " + status["job_id"])
        n, total = status["processados"], status["total"]
        st.progress(
            n / total, text=f"{status['status']} · {n} de {total} endereços · {status['falhas']} com erro"
        )
        if status["status"] == "concluido":
            link = job_request(JOBS_URL, key, "resultado")["url"]
            st.link_button("Baixar CSV de resultados", link)
            st.caption("O link expira em até cinco minutos. Atualize o andamento para renová-lo.")
        elif status["status"] == "falhou":
            st.error("O processamento falhou após as tentativas. Informe o ID do trabalho ao responsável.")
    except requests.HTTPError as exc:
        st.error(
            {
                400: "Confira formato, tamanho e IDs do arquivo.",
                404: "Trabalho inexistente ou expirado.",
                409: "Chave já usada com outro arquivo ou limite.",
            }.get(
                exc.response.status_code,
                "Serviço indisponível. Atualize ou repita o envio com a mesma chave.",
            )
        )
    except (requests.RequestException, ValueError):
        st.error("Falha na comunicação. Preserve a chave e tente novamente.")


modes = ["Individual", "Lote CSV"]
if list(targets) == [AWS] and LAMBDA_URL.fullmatch(JOBS_URL):
    modes.append("CSV assíncrono")
mode = query_mode.radio("Modo de consulta", modes, horizontal=True)
if mode == "CSV assíncrono":
    run_jobs()
    st.stop()
if mode == "Lote CSV":
    run_csv_batch()
    st.stop()

with st.form("address"):
    state, city, road, number = st.columns([1, 3, 6, 2])
    uf = state.text_input("UF", "SP", max_chars=2)
    municipality = city.text_input("Município", "Araçatuba", max_chars=150)
    street = road.text_input("Logradouro", placeholder="Ex.: RUA BARSIL", max_chars=300)
    numero = number.text_input("Número (opcional)", max_chars=100)
    extra, neighborhood, postcode, count, search = st.columns(
        [3, 3, 1.7, 1.8, 2.5], vertical_alignment="bottom"
    )
    complemento = extra.text_input("Complemento (opcional)", max_chars=300)
    bairro = neighborhood.text_input("Bairro (opcional)", max_chars=200)
    cep = postcode.text_input("CEP (opcional)")
    limit = count.number_input("Máx. sugestões", 1, 10, 10, key="individual_limit")
    with search:
        submitted = st.form_submit_button("Buscar logradouro", type="primary", width="stretch")

if not submitted:
    st.stop()
if not all(value.strip() for value in (uf, municipality, street)):
    st.warning("Preencha UF, município e logradouro.")
    st.stop()

payload = {
    "max_correspondencias": limit,
    "uf": uf.strip(),
    "municipio": municipality.strip(),
    "logradouro": street.strip(),
    "bairro": bairro.strip() or None,
    "cep": cep.strip() or None,
    "numero": numero.strip() or None,
    "complemento": complemento.strip() or None,
}


def render_result(result):
    status = result["situacao"]
    if "cep_invalido_ignorado" in result["avisos"]:
        st.warning("CEP inválido. A busca foi realizada sem usar o CEP.")
    if status == "fora_cobertura":
        st.info("O município está fora da cobertura da referência.")
    elif status == "sem_resultados":
        st.info("Nenhum logradouro encontrado.")
    elif status == "correspondencia_exata_logradouro":
        st.caption("Logradouro com correspondência exata.")

    if result["candidatos"]:
        render_table([{"resultado": result}])


for reply in show_replies(request_results(payload), payload):
    if len(targets) > 1:
        st.subheader(reply.provider)
    render_result(reply.body)
