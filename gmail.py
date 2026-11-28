"""Procura no Gmail e-mails da Anthropic com link/código de login (item 6 do desenho).

Para entrar no Claude em um aparelho novo, a Anthropic manda um link ou código para o seu
e-mail. Se chegar um desses sem você ter pedido, alguém está tentando entrar na conta.
Usa IMAP (protocolo de leitura de e-mail) com a senha de app guardada no Gerenciador de
Credenciais. Só lê o cabeçalho (remetente, assunto, data), nunca apaga nada.
Na primeira vez, só registra o que já existe (sem alertar).
"""
import email
import imaplib
from datetime import datetime, timedelta
from email.header import decode_header, make_header
from email.utils import parsedate_to_datetime

import alertas
import banco
import config

# Sem a palavra "code" sozinha: senão qualquer e-mail sobre o "Claude Code" viraria alerta.
PALAVRAS = ("log in", "login", "sign in", "sign-in", "secure link", "magic link", "verification",
            "verify", "código de", "codigo de", "entrar", "one-time")


def _assunto(bruto):
    try:
        return str(make_header(decode_header(bruto or "")))
    except Exception:
        return bruto or ""


def checar_caixa(con, cfg, caixa):
    senha = config.ler_senha(caixa)
    if not senha:
        raise RuntimeError(f"sem senha de app para {caixa}")
    base = f"gmail_base_{caixa}"
    primeira = not banco.ler_estado(con, base, False)
    desde = (datetime.now() - timedelta(days=30 if primeira else 3)).strftime("%d-%b-%Y")
    achou = []
    with imaplib.IMAP4_SSL("imap.gmail.com", 993, timeout=30) as m:
        m.login(caixa, senha)
        m.select("INBOX", readonly=True)
        _, dados = m.search(None, f'(FROM "anthropic.com" SINCE {desde})')
        for num in (dados[0] or b"").split():
            _, partes = m.fetch(num, "(BODY.PEEK[HEADER.FIELDS (SUBJECT DATE MESSAGE-ID FROM)])")
            cab = email.message_from_bytes(partes[0][1])
            mid = cab.get("Message-ID") or f"{caixa}-{num.decode()}"
            assunto = _assunto(cab.get("Subject"))
            if banco.ja_visto(con, "email_login", mid) or primeira:
                continue
            if any(p in assunto.lower() for p in PALAVRAS):
                try:
                    quando = parsedate_to_datetime(cab.get("Date")).astimezone()
                    quando_txt = f"{quando:%d/%m %H:%M}"
                except Exception:
                    quando_txt = cab.get("Date", "?")
                conta = next((r["conta"] for r in con.execute("SELECT conta FROM contas WHERE lower(email)=?",
                                                              (caixa.lower(),))), "")
                achou.append(alertas.disparar(
                    con, cfg, "perigo", conta, "E-mail de login da Anthropic",
                    f"Chegou em {caixa} às {quando_txt}: \"{assunto}\".\n"
                    "Se não foi você pedindo para entrar, alguém está tentando acessar a sua conta. "
                    "Não clique no link; veja claude.ai → Configurações → Conta → Sessões ativas."))
    banco.gravar_estado(con, base, True)
    return achou


def passo(con, cfg):
    achou = []
    for caixa in cfg.get("gmail_caixas") or []:
        try:
            achou += checar_caixa(con, cfg, caixa)
            banco.gravar_estado(con, f"gmail_erro_{caixa}", None)
        except Exception as e:
            banco.gravar_estado(con, f"gmail_erro_{caixa}", str(e))
    return achou
