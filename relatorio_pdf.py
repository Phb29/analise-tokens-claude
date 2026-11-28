"""Gera o PDF do histórico (com os filtros que estiverem na tela)."""
import json
from collections import defaultdict
from datetime import datetime
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import cm
from reportlab.platypus import Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle


def _limpo(texto, n=None):
    """A fonte padrão do PDF só tem letras do Windows-1252; troca o resto (emoji etc.) por '?'."""
    t = " ".join((texto or "").split())
    if n and len(t) > n:
        t = t[: n - 1] + "…"
    return escape(t.encode("cp1252", "replace").decode("cp1252"))


def _data_local(ts):
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().strftime("%d/%m/%Y %H:%M")
    except (AttributeError, ValueError):
        return ""


def gerar(caminho, linhas, descricao_filtro, nome="Você"):
    estilos = getSampleStyleSheet()
    pequeno = ParagraphStyle("p", parent=estilos["BodyText"], fontSize=7.5, leading=9.5)
    doc = SimpleDocTemplate(str(caminho), pagesize=landscape(A4), leftMargin=1.2 * cm, rightMargin=1.2 * cm,
                            topMargin=1.2 * cm, bottomMargin=1.2 * cm, title="Relatório de tokens")
    total = sum(r["custo"] for r in linhas)
    por_conta = defaultdict(float)
    for r in linhas:
        por_conta[r["conta"]] += r["custo"]
    historia = [
        Paragraph(f"Relatório de gasto de tokens — {_limpo(nome)}", estilos["Title"]),
        Paragraph(f"Gerado em {datetime.now():%d/%m/%Y %H:%M}. Filtro: {_limpo(descricao_filtro)}", estilos["Normal"]),
        Paragraph(f"<b>{len(linhas)} prompts</b>, custo estimado <b>US$ {total:,.2f}</b>, "
                  f"<b>{sum(r['entrada'] + r['cache_leitura'] + r['cache_escrita'] + r['saida'] for r in linhas):,}"
                  f" tokens</b> — " +
                  " · ".join(f"{_limpo(c)}: US$ {v:,.2f}" for c, v in sorted(por_conta.items())), estilos["Normal"]),
        Paragraph("Valores = preço da API (Interface de Programação de Aplicações) para esses tokens; "
                  "servem para comparar prompts entre si.", pequeno),
        Spacer(1, 8),
    ]
    dados = [["#", "Data", "Conta", "Custo", "Tokens", "Cham.", "Prompt", "Por quê / como economizar"]]
    for n, r in enumerate(linhas, 1):
        motivos = json.loads(r["motivos"] or "[]")
        sugestoes = json.loads(r["sugestoes"] or "[]")
        diag = "<br/>".join(f"• {_limpo(m)}<br/>&nbsp;&nbsp;→ {_limpo(s)}" for m, s in zip(motivos[:2], sugestoes[:2]))
        tokens = r["entrada"] + r["cache_leitura"] + r["cache_escrita"] + r["saida"]
        dados.append([str(n), _data_local(r["inicio"]), r["conta"], f"US$ {r['custo']:.2f}",
                      f"{tokens:,}".replace(",", "."), str(r["chamadas"]),
                      Paragraph(_limpo(r["texto"], 260), pequeno), Paragraph(diag or "—", pequeno)])
    tabela = Table(dados, colWidths=[0.9 * cm, 2.5 * cm, 2.2 * cm, 1.8 * cm, 2.0 * cm, 1.1 * cm, 8.4 * cm, 8.3 * cm],
                   repeatRows=1)
    tabela.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#2b3a55")),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTSIZE", (0, 0), (-1, -1), 7.5),
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, colors.HexColor("#f2f4f8")]),
        ("LINEBELOW", (0, 0), (-1, -1), 0.25, colors.HexColor("#d0d5dd")),
        ("ALIGN", (3, 1), (5, -1), "RIGHT"),
    ]))
    historia.append(tabela)
    doc.build(historia)
