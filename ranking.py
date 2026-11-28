"""Ranking dos prompts das duas contas, do que mais gastou ao que menos gastou.

Uso:  python ranking.py            -> gera saida/ranking.csv e saida/ranking.html
      python ranking.py --top 30   -> também mostra os 30 primeiros no terminal
"""
import argparse
import csv
import html
import time
from pathlib import Path

import tokens_core as tc

SAIDA = tc.PASTA / "saida"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--top", type=int, default=15)
    args = ap.parse_args()

    inicio = time.time()
    prompts = {}
    sessoes = list(tc.todas_as_sessoes())
    for i, arq in enumerate(sessoes, 1):
        tc.ler_sessao(arq, prompts)
        if i % 20 == 0 or i == len(sessoes):
            print(f"\rlendo sessões {i}/{len(sessoes)}", end="", flush=True)
    print(f"  ({time.time() - inicio:.0f}s)")

    lista = sorted((p for p in prompts.values() if p["chamadas"]), key=lambda p: p["custo"], reverse=True)
    SAIDA.mkdir(exist_ok=True)
    gravar_csv(lista)
    gravar_html(lista)

    total = sum(p["custo"] for p in lista)
    print(f"\n{len(lista)} prompts | custo estimado total US$ {total:,.2f}")
    for conta in sorted({p["conta"] for p in lista}):
        c = sum(p["custo"] for p in lista if p["conta"] == conta)
        print(f"  {conta}: US$ {c:,.2f}")
    print(f"\nTop {args.top}:")
    for n, p in enumerate(lista[: args.top], 1):
        print(f"{n:>3}. US$ {p['custo']:7.2f} | {p['conta']} | {p['chamadas']:>3} chamadas | {tc.resumo_texto(p['texto'], 70)}")
    print(f"\nArquivos: {SAIDA / 'ranking.csv'}\n          {SAIDA / 'ranking.html'}")


def gravar_csv(lista):
    campos = ["posicao", "custo_usd", "conta", "data", "prompt", "modelo", "chamadas", "entrada",
              "saida", "cache_leitura", "cache_escrita", "custo_subagentes", "maior_contexto", "sessao", "motivos"]
    with open(SAIDA / "ranking.csv", "w", newline="", encoding="utf-8-sig") as f:  # utf-8-sig: o Excel lê os acentos
        w = csv.writer(f, delimiter=";")
        w.writerow(campos)
        for n, p in enumerate(lista, 1):
            motivos = " | ".join(m for m, _ in tc.diagnosticar(p))
            w.writerow([n, f"{p['custo']:.4f}".replace(".", ","), p["conta"], (p["inicio"] or "")[:16],
                        tc.resumo_texto(p["texto"], 300), ",".join(p["modelos"]), p["chamadas"], p["entrada"],
                        p["saida"], p["cache_leitura"], p["cache_escrita"],
                        f"{p['custo_subagentes']:.4f}".replace(".", ","), p["maior_contexto"], p["sessao"], motivos])


def gravar_html(lista):
    total = sum(p["custo"] for p in lista) or 1
    linhas = []
    for n, p in enumerate(lista, 1):
        diag = "".join(f"<li><b>Por quê:</b> {html.escape(m)}<br><b>Economizar:</b> {html.escape(s)}</li>"
                       for m, s in tc.diagnosticar(p)) or "<li>Nada fora do normal.</li>"
        linhas.append(f"""<tr><td>{n}</td><td class=num>US$ {p['custo']:.2f}</td>
<td class=num>{p['custo'] / total:.1%}</td><td>{p['conta']}</td><td>{(p['inicio'] or '')[:10]}</td>
<td><details><summary>{html.escape(tc.resumo_texto(p['texto'], 110))}</summary>
<p class=txt>{html.escape(p['texto'][:2000])}</p><ul>{diag}</ul></details></td>
<td class=num>{p['chamadas']}</td><td class=num>{p['entrada'] + p['cache_leitura'] + p['cache_escrita']:,}</td>
<td class=num>{p['saida']:,}</td><td>{html.escape(', '.join(p['modelos']))}</td></tr>""")
    pagina = f"""<!doctype html><meta charset=utf-8><title>Ranking de tokens</title>
<style>body{{font:14px system-ui;margin:24px;color:#222}}table{{border-collapse:collapse;width:100%}}
td,th{{border-bottom:1px solid #ddd;padding:6px;vertical-align:top;text-align:left}}th{{background:#f3f3f3;position:sticky;top:0}}
.num{{text-align:right;white-space:nowrap}}summary{{cursor:pointer}}.txt{{white-space:pre-wrap;color:#555}}li{{margin:6px 0}}</style>
<h1>Ranking de prompts por custo (duas contas)</h1>
<p>{len(lista)} prompts, custo estimado total <b>US$ {total:,.2f}</b>. Clique no prompt para ver o texto, o motivo e a sugestão.</p>
<table><tr><th>#</th><th>Custo</th><th>% do total</th><th>Conta</th><th>Data</th><th>Prompt</th>
<th>Chamadas</th><th>Tokens lidos</th><th>Tokens escritos</th><th>Modelo</th></tr>{''.join(linhas[:2000])}</table>"""
    (SAIDA / "ranking.html").write_text(pagina, encoding="utf-8")


if __name__ == "__main__":
    main()
