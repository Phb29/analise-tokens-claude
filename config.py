"""Configurações do programa (o que está ligado/desligado) e pastas de dados.

Os dados ficam em %LOCALAPPDATA%\\AnaliseTokens, assim o .exe funciona de qualquer lugar.
Senhas (Gmail) NUNCA ficam aqui: vão para o Gerenciador de Credenciais do Windows (keyring).
"""
import json
import os
import sys
from pathlib import Path

DADOS = Path(os.environ.get("LOCALAPPDATA", Path.home())) / "AnaliseTokens"
DADOS.mkdir(parents=True, exist_ok=True)
ARQUIVO = DADOS / "config.json"
SERVICO_KEYRING = "AnaliseTokens-Gmail"

PADRAO = {
    "nome_usuario": "Você",
    "mostrar_emails": False,         # olhinho: e-mails aparecem como fu•••••@gmail.com até você clicar no olhinho
    "monitoramento": True,           # vigiar os arquivos do Claude Code
    "notificar_prompts": False,      # balão do Windows a cada prompt (padrão: desligado, você olha quando quiser)
    "alertas_perigo": True,          # aviso vermelho + e-mail quando algo suspeito acontecer
    "vigiar_plano": True,            # ler o consumo do plano a cada 5 minutos
    "vigiar_rede": True,             # descobrir IP público e local deste PC
    "vigiar_gmail": False,           # procurar e-mails de login da Anthropic no Gmail
    "gmail_remetente": "",           # Gmail que envia os alertas (a senha de app fica no keyring)
    "gmail_caixas": [],              # Gmails onde procurar e-mails de login (cada um com senha de app no keyring)
    "emails_extras": [],             # outros e-mails que também recebem os alertas
    "limite_subida_plano": 2,        # pontos de % que o plano pode subir sem uso local antes de alertar
    "iniciar_com_windows": False,
}


def carregar():
    dados = dict(PADRAO)
    if ARQUIVO.exists():
        try:
            dados.update(json.loads(ARQUIVO.read_text(encoding="utf-8")))
        except ValueError:
            pass
    return dados


def salvar(cfg):
    ARQUIVO.write_text(json.dumps(cfg, indent=2, ensure_ascii=False), encoding="utf-8")


# ------------------------------------------------------------- senhas (keyring)
def guardar_senha(email, senha):
    import keyring
    keyring.set_password(SERVICO_KEYRING, email, senha)


def ler_senha(email):
    import keyring
    return keyring.get_password(SERVICO_KEYRING, email) if email else None


# ------------------------------------------------------------- iniciar com o Windows
def aplicar_inicio_com_windows(ligado):
    """Cria/remove a entrada em HKCU\\...\\Run para abrir o programa ao ligar o PC."""
    import winreg
    chave = r"Software\Microsoft\Windows\CurrentVersion\Run"
    if getattr(sys, "frozen", False):
        comando = f'"{sys.executable}" --minimizado'
    else:
        pythonw = Path(sys.executable).with_name("pythonw.exe")
        comando = f'"{pythonw}" "{Path(__file__).with_name("app.py")}" --minimizado'
    with winreg.OpenKey(winreg.HKEY_CURRENT_USER, chave, 0, winreg.KEY_SET_VALUE) as k:
        if ligado:
            winreg.SetValueEx(k, "AnaliseTokens", 0, winreg.REG_SZ, comando)
        else:
            try:
                winreg.DeleteValue(k, "AnaliseTokens")
            except FileNotFoundError:
                pass
