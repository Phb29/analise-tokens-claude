"""Banco de dados SQLite (um arquivo só) com tudo o que o programa observa.

Cada thread (a janela e o vigia) abre a sua própria conexão com conectar().
"""
import json
import sqlite3
from datetime import datetime, timezone

from config import DADOS

ARQUIVO = DADOS / "analise_tokens.db"

ESQUEMA = """
CREATE TABLE IF NOT EXISTS prompts (
    prompt_id TEXT PRIMARY KEY, conta TEXT, sessao TEXT, inicio TEXT, fim TEXT, texto TEXT,
    modelo TEXT, chamadas INTEGER, entrada INTEGER, saida INTEGER, cache_leitura INTEGER,
    cache_escrita INTEGER, custo REAL, custo_subagentes REAL, subagentes INTEGER,
    maior_contexto INTEGER, motivos TEXT, sugestoes TEXT,
    pasta TEXT, acesso TEXT, versao TEXT, ip TEXT, local TEXT,
    notificado INTEGER DEFAULT 0
);
CREATE INDEX IF NOT EXISTS ix_prompts_inicio ON prompts(inicio);
CREATE INDEX IF NOT EXISTS ix_prompts_custo ON prompts(custo);

-- tamanho e data de cada .jsonl: só relemos o que mudou
CREATE TABLE IF NOT EXISTS arquivos (caminho TEXT PRIMARY KEY, tamanho INTEGER, mtime REAL, visto_em REAL);

-- leituras do consumo do plano (% da janela de 5 horas e da semana)
CREATE TABLE IF NOT EXISTS plano (
    id INTEGER PRIMARY KEY, conta TEXT, lido_em TEXT, cinco_horas REAL, sete_dias REAL,
    reset_cinco TEXT, reset_sete TEXT, uso_local INTEGER
);

-- IP público e local deste PC ao longo do tempo
CREATE TABLE IF NOT EXISTS rede (
    id INTEGER PRIMARY KEY, lido_em TEXT, ip TEXT, cidade TEXT, regiao TEXT, pais TEXT, provedor TEXT
);

-- conta logada em cada pasta de configuração (para perceber troca de login)
CREATE TABLE IF NOT EXISTS contas (
    conta TEXT PRIMARY KEY, email TEXT, account_uuid TEXT, plano TEXT, visto_em TEXT
);

CREATE TABLE IF NOT EXISTS alertas (
    id INTEGER PRIMARY KEY, criado_em TEXT, nivel TEXT, conta TEXT, titulo TEXT, detalhe TEXT,
    visto INTEGER DEFAULT 0, email_enviado INTEGER DEFAULT 0
);

-- coisas já vistas (pastas, tipos de acesso, e-mails de login) para alertar só na primeira vez
CREATE TABLE IF NOT EXISTS vistos (tipo TEXT, valor TEXT, primeiro_em TEXT, PRIMARY KEY (tipo, valor));

CREATE TABLE IF NOT EXISTS estado (chave TEXT PRIMARY KEY, valor TEXT);

-- prompts que você apagou: o vigia relê os arquivos do Claude Code e não pode trazê-los de volta
CREATE TABLE IF NOT EXISTS apagados (prompt_id TEXT PRIMARY KEY, apagado_em TEXT);
"""


def agora():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def conectar():
    con = sqlite3.connect(ARQUIVO, timeout=30)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA journal_mode=WAL")  # leitura e escrita ao mesmo tempo sem travar
    con.executescript(ESQUEMA)
    return con


# ------------------------------------------------------------------ estado
def ler_estado(con, chave, padrao=None):
    r = con.execute("SELECT valor FROM estado WHERE chave=?", (chave,)).fetchone()
    return json.loads(r["valor"]) if r else padrao


def gravar_estado(con, chave, valor):
    con.execute("INSERT OR REPLACE INTO estado VALUES (?,?)", (chave, json.dumps(valor)))
    con.commit()


def ja_visto(con, tipo, valor):
    """True se já existia; senão registra e devolve False."""
    if con.execute("SELECT 1 FROM vistos WHERE tipo=? AND valor=?", (tipo, valor)).fetchone():
        return True
    con.execute("INSERT INTO vistos VALUES (?,?,?)", (tipo, valor, agora()))
    con.commit()
    return False


# ------------------------------------------------------------------ prompts
def gravar_prompt(con, p, motivos, sugestoes, ip="", local=""):
    """Insere ou atualiza um prompt. Mantém 'notificado', o IP da primeira vez e junta as contas."""
    if con.execute("SELECT 1 FROM apagados WHERE prompt_id=?", (p["prompt_id"],)).fetchone():
        return  # você apagou este prompt; não volta
    antigo = con.execute("SELECT conta, ip, local, notificado FROM prompts WHERE prompt_id=?",
                         (p["prompt_id"],)).fetchone()
    contas = set(p["conta"].split("+"))
    if antigo:
        contas |= set(antigo["conta"].split("+"))
        ip, local = antigo["ip"] or ip, antigo["local"] or local
    o = p.get("origem") or {}
    con.execute("""INSERT OR REPLACE INTO prompts VALUES
        (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""", (
        p["prompt_id"], "+".join(sorted(contas)), p["sessao"], p["inicio"] or p["fim"], p["fim"],
        p["texto"] or "(sem texto: continuação automática depois de um resumo da conversa)",
        ",".join(p["modelos"]), p["chamadas"], p["entrada"], p["saida"], p["cache_leitura"],
        p["cache_escrita"], round(p["custo"], 6), round(p["custo_subagentes"], 6), p["subagentes"],
        p["maior_contexto"], json.dumps(motivos, ensure_ascii=False), json.dumps(sugestoes, ensure_ascii=False),
        o.get("pasta"), o.get("acesso"), o.get("versao"), ip, local,
        antigo["notificado"] if antigo else 0))


def buscar_prompts(con, de=None, ate=None, conta=None, texto=None, ordem="custo DESC", limite=5000):
    sql, args = "SELECT * FROM prompts WHERE chamadas > 0", []
    if de:
        sql += " AND inicio >= ?"; args.append(de)
    if ate:
        sql += " AND inicio < ?"; args.append(ate)
    if conta:
        sql += " AND conta LIKE ?"; args.append(f"%{conta}%")
    if texto:
        sql += " AND texto LIKE ?"; args.append(f"%{texto}%")
    sql += f" ORDER BY {ordem} LIMIT {int(limite)}"
    return con.execute(sql, args).fetchall()


def apagar_prompts(con, ids=None):
    """Apaga do programa os prompts da lista (ou todos, se ids=None). Os arquivos do Claude Code não mudam."""
    quando = agora()
    if ids is None:
        con.execute("INSERT OR IGNORE INTO apagados SELECT prompt_id, ? FROM prompts", (quando,))
        con.execute("DELETE FROM prompts")
    else:
        con.executemany("INSERT OR IGNORE INTO apagados VALUES (?,?)", [(i, quando) for i in ids])
        con.executemany("DELETE FROM prompts WHERE prompt_id=?", [(i,) for i in ids])
    con.commit()


# ------------------------------------------------------------------ alertas
def novo_alerta(con, nivel, conta, titulo, detalhe):
    cur = con.execute("INSERT INTO alertas (criado_em, nivel, conta, titulo, detalhe) VALUES (?,?,?,?,?)",
                      (agora(), nivel, conta, titulo, detalhe))
    con.commit()
    return cur.lastrowid
