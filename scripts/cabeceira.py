#!/usr/bin/env python3
"""Busca no SACE/SGB o nível diário de estações a montante de Manaus
(Tabatinga e Manacapuru, rio Solimões) e grava src/cabeceira.js.

Fonte: https://sace.sgb.gov.br/niveis/api/dados/amazonas_<pm>_cota.csv (telemetria, cota em cm).
(O endereço antigo relatorio.php deixou de trazer os dados; corrigido em dez/2026.)
Falha ruidosamente (exit 1) se não conseguir ler: nunca grava dado incerto.
"""
import json, re, sys, datetime
from collections import OrderedDict
import requests

BASE = "https://sace.sgb.gov.br/niveis/api/dados/amazonas_%d_cota.csv"
ESTACOES = OrderedDict([
    ("tabatinga",  {"nome": "Tabatinga",  "rio": "Solimões", "pm": 15, "s": 36, "sr": ""}),
    ("manacapuru", {"nome": "Manacapuru", "rio": "Solimões", "pm": 12, "s": 26, "sr": 99}),
])
DIAS = 150


def parse(texto):
    linhas = texto.strip().splitlines()
    if not linhas or linhas[0].split(";")[0].strip() != "data_hora_medicao":
        raise ValueError("cabeçalho do CSV inesperado (site mudou?)")
    por_dia = {}
    for lin in linhas[1:]:
        campos = lin.split(";")
        if len(campos) < 2 or not campos[1].strip():
            continue
        try:
            c = float(campos[1])
        except ValueError:
            continue
        if c == 0:  # preenchimento sem leitura
            continue
        por_dia.setdefault(campos[0][:10], []).append(c / 100.0)
    dias = sorted(por_dia)[-DIAS:]
    serie = [[d, round(sum(por_dia[d]) / len(por_dia[d]), 2)] for d in dias]
    return serie


def historico_salvo():
    """Série diária já gravada em src/cabeceira.js (para somar dias novos sem perder o histórico)."""
    try:
        txt = open("src/cabeceira.js", encoding="utf-8").read()
        dados = json.loads(txt[txt.index("const cabeceira = ") + len("const cabeceira = "):].rstrip().rstrip(";"))
        return {k: v.get("dias", []) for k, v in dados.items()}
    except Exception:
        return {}


def somar(antigo, novo):
    """Junta por data: o dado novo substitui o antigo no mesmo dia."""
    por_dia = {d: v for d, v in antigo}
    por_dia.update({d: v for d, v in novo})
    return [[d, por_dia[d]] for d in sorted(por_dia)][-DIAS:]


def main():
    out = OrderedDict()
    salvo = historico_salvo()
    for chave, e in ESTACOES.items():
        r = requests.get(BASE % e["pm"], headers={"User-Agent": "Mozilla/5.0 RioNegroDashboard"}, timeout=60)
        r.raise_for_status()
        novo = parse(r.text)
        if len(novo) < 2:
            raise ValueError("%s: poucos dias lidos (%d)" % (e["nome"], len(novo)))
        serie = somar(salvo.get(chave, []), novo)
        if len(serie) < 20:
            raise ValueError("%s: histórico curto (%d dias)" % (e["nome"], len(serie)))
        niveis = [x[1] for x in serie]
        if min(niveis) < -2 or max(niveis) > 40:
            raise ValueError("%s: valores fora do intervalo plausível" % e["nome"])
        ultimo = datetime.date.fromisoformat(serie[-1][0])
        if (datetime.date.today() - ultimo).days > 5:
            print("::warning::%s: último dado é de %s" % (e["nome"], ultimo))
        out[chave] = {"nome": e["nome"], "rio": e["rio"], "dias": serie}
        print("%s: %d dias, último %s = %.2f m" % (e["nome"], len(serie), serie[-1][0], serie[-1][1]))
    corpo = ("// Dados do SACE/SGB (sace.sgb.gov.br): gerado automaticamente por scripts/cabeceira.py\n"
             "// Não editar manualmente. Atualizado em %s UTC\n"
             "const cabeceira = %s;\n") % (datetime.datetime.utcnow().strftime("%Y-%m-%d %H:%M"),
                                          json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    open("src/cabeceira.js", "w", encoding="utf-8").write(corpo)


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa
        print("::error::cabeceira.py falhou: %s" % exc)
        sys.exit(1)
