#!/usr/bin/env python3
"""Monitoramento de estações do SACE/SGB (medições a cada ~15 min).

Lê o CSV público de cada estação em
  https://sace.sgb.gov.br/niveis/api/dados/amazonas_<pm>_cota.csv
(formato: data_hora_medicao;indice  ->  "2026-12-25 11:45:00;1842.00", cota em cm).
O SACE grava em horário de BRASÍLIA (UTC-3); aqui convertemos para horário de MANAUS (UTC-4).
Grava src/sace.js com a série horária das últimas 72 h.

Nenhum KPI é calculado aqui: o navegador calcula nível, variação 24h e fase a partir
da série (ver renderSace() em src/index.html).

Falha ruidosamente (exit 1) se algo estiver estranho; nunca grava dado incerto.
Anomalias (salto grande entre leituras, valor fora do intervalo) geram ::warning::
visível na aba Actions, mas não bloqueiam (não há humano para confirmar num cron).
"""
import csv, io, json, sys, time, datetime
from collections import OrderedDict
import requests

BASE = "https://sace.sgb.gov.br/niveis/api/dados/amazonas_%d_cota.csv"
HORAS = 72
SALTO_MAX_CM = 100        # variação máxima plausível entre leituras consecutivas
CM_MIN, CM_MAX = -200, 4000
ATRASO_MAX_H = 72
DESLOC_BRASILIA_MANAUS = datetime.timedelta(hours=1)   # Manaus está 1 h atrás de Brasília

# chave: (nome exibido, rio, código pm do SACE)
ESTACOES = OrderedDict([
    ("manaus",       ("Manaus",                     "Negro",     8)),
    ("cucui",        ("Cucuí",                      "Negro",     28)),
    ("saogabriel",   ("São Gabriel da Cachoeira",   "Negro",     23)),   # estação Curicuriari
    ("barcelos",     ("Barcelos",                   "Negro",     14)),
    ("fonteboa",     ("Fonte Boa",                  "Solimões",  16)),
    ("manacapuru",   ("Manacapuru",                 "Solimões",  12)),
    ("itacoatiara",  ("Itacoatiara",                "Amazonas",  26)),
    ("portovelho",   ("Porto Velho",                "Madeira",   33)),
])
NOTAS = {"saogabriel": "estação Curicuriari"}


def ler_csv(texto):
    """Devolve lista [(datetime, cm)] ordenada, ignorando linhas inválidas."""
    leitor = csv.reader(io.StringIO(texto), delimiter=";")
    cab = next(leitor, None)
    if not cab or cab[0].strip() != "data_hora_medicao":
        raise ValueError("cabeçalho inesperado (site mudou?): %r" % (cab,))
    pontos = []
    for lin in leitor:
        if len(lin) < 2 or not lin[1].strip():
            continue
        try:
            ts = datetime.datetime.strptime(lin[0].strip(), "%Y-%m-%d %H:%M:%S")
            ts = ts - DESLOC_BRASILIA_MANAUS
            cm = float(lin[1])
        except ValueError:
            continue
        pontos.append((ts, cm))
    pontos.sort(key=lambda p: p[0])
    return pontos


def serie_horaria(pontos):
    """Últimas HORAS horas, uma leitura por hora (a mais recente da hora)."""
    fim = pontos[-1][0]
    ini = fim - datetime.timedelta(hours=HORAS)
    por_hora = OrderedDict()
    for ts, cm in pontos:
        if ts >= ini:
            por_hora[ts.strftime("%Y-%m-%dT%H")] = (ts, cm)
    return [[ts.strftime("%Y-%m-%dT%H:%M"), int(round(cm))] for ts, cm in por_hora.values()]


def baixar(url, tentativas=3):
    """GET com novas tentativas: o SACE às vezes demora ou derruba a conexão."""
    ultimo = None
    for i in range(tentativas):
        try:
            r = requests.get(url, headers={"User-Agent": "Mozilla/5.0 RioNegroDashboard"}, timeout=30)
            r.raise_for_status()
            return r.text
        except Exception as exc:  # noqa
            ultimo = exc
            print("tentativa %d/%d falhou (%s): %s" % (i + 1, tentativas, url.rsplit("/", 1)[-1], exc))
            if i < tentativas - 1:
                time.sleep(5)
    raise ultimo


def dados_anteriores():
    """Estações já gravadas em src/sace.js (para não perder uma estação por falha passageira)."""
    try:
        txt = open("src/sace.js", encoding="utf-8").read()
        return json.loads(txt[txt.index("{\"gerado\""):txt.rindex("};")+1])["estacoes"]
    except Exception:  # noqa
        return {}


def coletar(chave, nome, rio, pm, agora_manaus):
    if True:
        pontos = ler_csv(baixar(BASE % pm))
        if len(pontos) < 24:
            raise ValueError("%s: poucas leituras (%d)" % (nome, len(pontos)))
        ultimo_ts, ultimo_cm = pontos[-1]
        atraso_h = (agora_manaus - ultimo_ts).total_seconds() / 3600.0
        if atraso_h > ATRASO_MAX_H:
            raise ValueError("%s: último dado tem %.0f h (%s)" % (nome, atraso_h, ultimo_ts))
        if atraso_h > 12:
            print("::warning::%s: última medição há %.0f h (%s)" % (nome, atraso_h, ultimo_ts))
        recentes = [p for p in pontos if p[0] >= ultimo_ts - datetime.timedelta(hours=HORAS)]
        for (t0, c0), (t1, c1) in zip(recentes, recentes[1:]):
            if abs(c1 - c0) > SALTO_MAX_CM:
                print("::warning::%s: salto de %.0f cm entre %s e %s" % (nome, c1 - c0, t0, t1))
        for ts, cm in recentes:
            if cm < CM_MIN or cm > CM_MAX:
                raise ValueError("%s: valor fora do intervalo plausível: %.0f cm em %s" % (nome, cm, ts))
        serie = serie_horaria(pontos)
        d = {"nome": nome, "rio": rio, "serie": serie, "ultima": ultimo_ts.strftime("%Y-%m-%dT%H:%M"), "cm": int(round(ultimo_cm))}
        if chave in NOTAS:
            d["nota"] = NOTAS[chave]
        print("%s: %d pontos horários, última %s = %.2f m" % (nome, len(serie), d["ultima"], ultimo_cm / 100.0))
        return d


def main():
    agora_manaus = datetime.datetime.utcnow() - datetime.timedelta(hours=4)
    anterior = dados_anteriores()
    out = OrderedDict()
    falhas = []
    for chave, (nome, rio, pm) in ESTACOES.items():
        try:
            out[chave] = coletar(chave, nome, rio, pm, agora_manaus)
        except Exception as exc:  # noqa
            # Uma estação com problema não derruba as outras: mantém a última série boa
            # (a tela marca ⚠ quando a medição fica velha). Se não houver série boa, falha.
            if chave not in anterior:
                raise
            out[chave] = anterior[chave]
            falhas.append(nome)
            print("::warning::%s: falhou (%s); mantida a última série gravada" % (nome, exc))
    if len(falhas) > len(ESTACOES) // 2:
        raise RuntimeError("falhou em %d de %d estações: %s" % (len(falhas), len(ESTACOES), ", ".join(falhas)))

    corpo = ("// Dados do SACE/SGB (sace.sgb.gov.br): gerado automaticamente por scripts/sace.py\n"
             "// Não editar manualmente. Horário de Manaus. Gerado em %s\n"
             "var sace = {\"gerado\":\"%s\",\"estacoes\":%s};\n") % (
        agora_manaus.strftime("%Y-%m-%d %H:%M"), agora_manaus.strftime("%Y-%m-%dT%H:%M"),
        json.dumps(out, ensure_ascii=False, separators=(",", ":")))
    with open("src/sace.js", "w", encoding="utf-8") as f:
        f.write(corpo)


if __name__ == "__main__":
    if "--selftest" in sys.argv:
        amostra = "data_hora_medicao;indice\n2026-12-24 11:45:00;1828.00\n2026-12-24 12:00:00;1830.00\n2026-12-25 11:45:00;1842.00\n"
        p = ler_csv(amostra)
        assert len(p) == 3 and p[-1][1] == 1842.0, p
        s = serie_horaria(p)
        assert s[-1] == ["2026-12-25T10:45", 1842], s
        print("selftest ok")
        sys.exit(0)
    try:
        main()
    except Exception as exc:  # noqa
        print("::error::sace.py falhou: %s" % exc)
        sys.exit(1)
