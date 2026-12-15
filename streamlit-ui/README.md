---
title: Consulta de endereços CNEFE
emoji: 📍
colorFrom: green
colorTo: blue
sdk: docker
app_port: 8501
---

# Consulta de endereços CNEFE

Interface Streamlit para a API nacional de padronização de endereços do CNEFE 2022. A configuração padrão consulta o Space da API híbrida, que cobre as 27 UFs e combina TF-IDF e embeddings na recuperação aproximada de municípios e logradouros. Os campos do formulário são enviados à API somente ao consultar. [Documentação da API](https://thiagoparra-padronizador-enderecos-cnefe-br-hibrido.hf.space/docs).

Para executar localmente nesta pasta:

```sh
pip install -r requirements.txt
streamlit run app.py
```

A variável opcional `CNEFE_API_URL` aponta para a URL base da API.

No modo **Lote CSV**, envie até 20 endereços em UTF-8:

```csv
id,uf,municipio,logradouro,bairro,cep,numero
001,SP,Araçatuba,RUA BARSIL,,,007
002,SP,Birigui,RUA BRASIL,,,
```

O download traz uma linha por sugestão, com o ID original e a posição no
ranqueamento. Itens com erro ou sem candidatos também recebem uma linha.

## Ambientes de execução

A opção padrão usa o Hugging Face. Para habilitar AWS Lambda e Comparar ambos,
configure a variável CNEFE_AWS_API_URL com a Function URL protegida por IAM.
A interface pública exige a senha da banca para as duas opções que usam a AWS.
A sessão dura uma hora. Para encerrar antes, selecione Encerrar acesso à AWS.
As chaves exclusivas de invocação e o verificador da senha ficam nos segredos
do Space. A opção Hugging Face permanece aberta.

Comparar ambos envia os mesmos dados às duas APIs. Os tempos incluem rede.
A comparação verifica a ordem das sugestões, os avisos e os campos retornados.
Os scores admitem diferença absoluta de até 0,000001. Cada provedor produz seu próprio CSV.
