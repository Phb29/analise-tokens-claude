"""Consumo do plano de cada conta (item 2 do desenho).

Lê o mesmo número que o comando /usage do Claude Code mostra: % usado da janela de
5 horas e da semana. Usa o login que o Claude Code já guardou neste PC, SÓ PARA LER:
nunca renova nem altera o token (isso poderia derrubar o seu Claude Code). Se o token
estiver vencido, espera o próprio Claude Code renovar.

Atenção: o endereço /api/oauth/usage não é documentado oficialmente e pode mudar.

Alerta: se o % subiu e neste PC nenhum arquivo daquela conta mudou no intervalo,
alguém usou a conta em outro lugar (ou você, pelo site/celular).
"""
import json
import time
import urllib.request
from datetime import datetime

import alertas
import banco
import tokens_core as tc

URL = "https://api.anthropic.com/api/oauth/usage"


def _token(conta):
    arq = tc.CONTAS[conta] / ".credentials.json"
    o = json.loads(arq.read_text(encoding="utf-8")).get("claudeAiOauth") or {}
    if o.get("expiresAt", 0) / 1000 <= time.time() + 60:
        return None
    return o.get("accessToken")


def ler_uso(conta):
    token = _token(conta)
    if not token:
        return None
    req = urllib.request.Request(URL, headers={
        "Authorization": "Bearer " + token, "anthropic-beta": "oauth-2025-04-20", "User-Agent": "analise-tokens"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.load(r)


def _uso_local_desde(conta, desde):
    """True se algum arquivo dessa conta mudou neste PC desde `desde` (epoch)."""
    for arq in (tc.CONTAS[conta] / "projects").glob("*/*.jsonl"):
        try:
            if arq.stat().st_mtime >= desde:
                return True
        except OSError:
            pass
    return False


def _data(s):
    try:
        return datetime.fromisoformat(s)
    except (TypeError, ValueError):
        return None


def _mesma_janela(a, b):
    da, db = _data(a), _data(b)
    return da and db and abs((da - db).total_seconds()) < 300


def passo(con, cfg):
    """Lê as duas contas; devolve os alertas disparados."""
    achou = []
    for conta in tc.CONTAS:
        try:
            uso = ler_uso(conta)
        except Exception as e:
            banco.gravar_estado(con, f"plano_erro_{conta}", f"{datetime.now():%d/%m %H:%M} {e}")
            continue
        if not uso:
            continue
        cinco = (uso.get("five_hour") or {})
        sete = (uso.get("seven_day") or {})
        anterior = con.execute("SELECT * FROM plano WHERE conta=? ORDER BY id DESC LIMIT 1", (conta,)).fetchone()
        desde = (_data(anterior["lido_em"]).timestamp() - 30) if anterior else time.time() - 300
        local = _uso_local_desde(conta, desde)
        con.execute("INSERT INTO plano (conta, lido_em, cinco_horas, sete_dias, reset_cinco, reset_sete, uso_local)"
                    " VALUES (?,?,?,?,?,?,?)", (conta, banco.agora(), cinco.get("utilization"),
                                                sete.get("utilization"), cinco.get("resets_at"),
                                                sete.get("resets_at"), int(local)))
        con.commit()
        banco.gravar_estado(con, f"plano_erro_{conta}", None)
        if not anterior or local:
            continue
        limite = cfg.get("limite_subida_plano", 2)
        subida = None
        if _mesma_janela(anterior["reset_cinco"], cinco.get("resets_at")):
            subida = ("janela de 5 horas", anterior["cinco_horas"], cinco.get("utilization"))
        elif _mesma_janela(anterior["reset_sete"], sete.get("resets_at")):
            subida = ("semana", anterior["sete_dias"], sete.get("utilization"))
        if subida and subida[1] is not None and subida[2] is not None and subida[2] - subida[1] >= limite:
            ini = _data(anterior["lido_em"]).astimezone()
            achou.append(alertas.disparar(
                con, cfg, "perigo", conta, f"Plano da {conta} subiu sem uso neste PC",
                f"O plano ({subida[0]}) subiu de {subida[1]:.0f}% para {subida[2]:.0f}% entre "
                f"{ini:%H:%M} e {datetime.now():%H:%M}, mas neste PC não houve nenhum prompt dessa conta.\n"
                "Se não foi você pelo site, app de celular ou app de desktop do Claude, alguém está usando a "
                "sua conta. Veja os aparelhos e locais em claude.ai → Configurações → Conta → Sessões ativas."))
    return achou
