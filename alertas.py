"""Alertas: grava no banco e, se for PERIGO, manda e-mail para o e-mail da conta envolvida.

Níveis: "info" (só aparece na aba Segurança), "atencao" (aparece e notifica) e
"perigo" (aviso vermelho na tela + e-mail).
O envio usa um Gmail com senha de app; a senha é lida do Gerenciador de Credenciais.
"""
import smtplib
import ssl
from email.message import EmailMessage

import banco
import config


def emails_da_conta(con, conta):
    nomes = [c for c in (conta or "").split("+") if c]
    if not nomes:
        nomes = ["conta1", "conta2"]
    marcas = ",".join("?" * len(nomes))
    linhas = con.execute(f"SELECT email FROM contas WHERE conta IN ({marcas})", nomes).fetchall()
    return [r["email"] for r in linhas if r["email"]]


def enviar_email(cfg, destinos, assunto, corpo):
    remetente = cfg.get("gmail_remetente")
    senha = config.ler_senha(remetente)
    if not remetente or not senha:
        raise RuntimeError("Gmail remetente ou senha de app não configurados (aba Configurações).")
    msg = EmailMessage()
    msg["From"] = remetente
    msg["To"] = ", ".join(sorted(set(destinos)))
    msg["Subject"] = assunto
    msg.set_content(corpo)
    with smtplib.SMTP_SSL("smtp.gmail.com", 465, context=ssl.create_default_context(), timeout=30) as s:
        s.login(remetente, senha)
        s.send_message(msg)


def disparar(con, cfg, nivel, conta, titulo, detalhe):
    """Cria o alerta; devolve um dicionário para a janela mostrar."""
    alerta_id = banco.novo_alerta(con, nivel, conta, titulo, detalhe)
    resultado = {"id": alerta_id, "nivel": nivel, "conta": conta, "titulo": titulo, "detalhe": detalhe,
                 "email": None}
    if nivel == "perigo" and cfg.get("alertas_perigo"):
        destinos = emails_da_conta(con, conta) + list(cfg.get("emails_extras") or [])
        if cfg.get("gmail_remetente"):
            destinos.append(cfg["gmail_remetente"])
        try:
            corpo = (f"{titulo}\n\n{detalhe}\n\nConta: {conta}\n\n"
                     "O que fazer se não foi você:\n"
                     "1. Abra https://claude.ai/settings/account e veja 'Sessões ativas' (aparelhos e locais).\n"
                     "2. Encerre o aparelho que você não conhece ou clique em 'Sair de todos os aparelhos'.\n"
                     "3. Troque a senha do e-mail usado para entrar no Claude.\n\n"
                     "— Análise de Tokens (programa no seu PC)")
            enviar_email(cfg, destinos, f"[PERIGO] {titulo}", corpo)
            con.execute("UPDATE alertas SET email_enviado=1 WHERE id=?", (alerta_id,))
            con.commit()
            resultado["email"] = "enviado para " + ", ".join(sorted(set(destinos)))
        except Exception as e:  # sem e-mail configurado o alerta continua na tela
            resultado["email"] = f"não enviado: {e}"
    return resultado
