"""Vigia dos arquivos do Claude Code (itens 1, 4 e 5 do desenho).

A cada passo:
  - vê quais .jsonl mudaram (tamanho/data) e relê só esses;
  - grava os prompts no banco com custo, motivo e sugestão;
  - devolve os prompts que acabaram de terminar (para o "Ao vivo");
  - confere de onde veio cada prompt novo (pasta, tipo de acesso, usuário do Windows, horário);
  - confere qual conta está logada em cada pasta de configuração.
"""
import getpass
import json
import time
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

import alertas
import banco
import tokens_core as tc

ESPERA_FIM = 15  # segundos sem mudança no arquivo = o Claude terminou de responder
ARQUIVO_CONTA = {"conta1": tc.HOME / ".claude.json", "conta2": tc.CONTAS["conta2"] / ".claude.json"}
CREDENCIAIS = {c: p / ".credentials.json" for c, p in tc.CONTAS.items()}


def _mtime_sessao(arq):
    """Maior data de modificação entre a sessão e os subagentes dela."""
    st = arq.stat()
    tamanho, mtime = st.st_size, st.st_mtime
    pasta_sub = arq.with_suffix("") / "subagents"
    if pasta_sub.is_dir():
        for s in pasta_sub.glob("*.jsonl"):
            ss = s.stat()
            tamanho += ss.st_size
            mtime = max(mtime, ss.st_mtime)
    return tamanho, mtime


def _hora_local(ts):
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone()
    except (AttributeError, ValueError):
        return None


class Vigia:
    def __init__(self, con, cfg):
        self.con = con
        self.cfg = cfg
        self.usuario_windows = getpass.getuser()

    # ---------------------------------------------------------------- arquivos
    def passo(self, ip="", local=""):
        """Devolve (prompts_terminados, alertas_disparados)."""
        con = self.con
        importado = banco.ler_estado(con, "importado", False)
        conhecidos = {r["caminho"]: r for r in con.execute("SELECT * FROM arquivos")}
        terminados, disparados = [], []
        agora = time.time()
        for arq in tc.todas_as_sessoes():
            chave = str(arq)
            try:
                tamanho, mtime = _mtime_sessao(arq)
            except OSError:
                continue
            antigo = conhecidos.get(chave)
            mudou = not antigo or antigo["tamanho"] != tamanho or antigo["mtime"] != mtime
            # Relê também quando acabou de "assentar" (para fechar o último prompt da sessão).
            assentou = antigo and not mudou and antigo["visto_em"] < mtime + ESPERA_FIM <= agora
            if not (mudou or assentou):
                continue
            prompts = tc.ler_sessao(arq, contados=set())
            ultimo = max((p for p in prompts.values() if p["texto"]), key=lambda p: p["inicio"] or "", default=None)
            parado = agora - mtime >= ESPERA_FIM
            for p in prompts.values():
                if not p["chamadas"]:
                    continue
                achados = tc.diagnosticar(p)
                banco.gravar_prompt(con, p, [m for m, _ in achados], [s for _, s in achados], ip, local)
                terminou = p is not ultimo or parado
                if importado and terminou and p["texto"]:
                    r = con.execute("SELECT notificado FROM prompts WHERE prompt_id=?", (p["prompt_id"],)).fetchone()
                    if r and not r["notificado"]:
                        con.execute("UPDATE prompts SET notificado=1 WHERE prompt_id=?", (p["prompt_id"],))
                        terminados.append(p["prompt_id"])
                        disparados += self._checar_origem(p)
                elif not importado:
                    con.execute("UPDATE prompts SET notificado=1 WHERE prompt_id=?", (p["prompt_id"],))
                    self._registrar_origem(p)
            con.execute("INSERT OR REPLACE INTO arquivos VALUES (?,?,?,?)", (chave, tamanho, mtime, agora))
            con.commit()
        if not importado:
            banco.gravar_estado(con, "importado", True)
        disparados += self.checar_contas()
        return terminados, disparados

    # ---------------------------------------------------------------- origem do prompt
    def _registrar_origem(self, p):
        o = p.get("origem") or {}
        if o.get("pasta"):
            banco.ja_visto(self.con, "pasta", o["pasta"].lower())
        if o.get("acesso"):
            banco.ja_visto(self.con, "acesso", o["acesso"])

    def _checar_origem(self, p):
        con, cfg, achou = self.con, self.cfg, []
        o = p.get("origem") or {}
        conta = p["conta"]
        pasta = (o.get("pasta") or "")
        if pasta and not banco.ja_visto(con, "pasta", pasta.lower()):
            achou.append(alertas.disparar(con, cfg, "info", conta, "Pasta nova usada no Claude Code",
                                          f"Primeiro prompt na pasta {pasta}."))
        partes = Path(pasta).parts if pasta else ()
        if len(partes) > 2 and partes[1].lower() == "users" and partes[2].lower() != self.usuario_windows.lower():
            achou.append(alertas.disparar(con, cfg, "perigo", conta, "Claude Code usado por outro usuário do Windows",
                                          f"O prompt veio da pasta {pasta}, que é do usuário '{partes[2]}', "
                                          f"e não de '{self.usuario_windows}'."))
        if o.get("acesso") and not banco.ja_visto(con, "acesso", o["acesso"]):
            achou.append(alertas.disparar(con, cfg, "atencao", conta, "Forma de acesso nova",
                                          f"Primeira vez que a conta é usada pelo tipo de acesso '{o['acesso']}' "
                                          f"(versão {o.get('versao')})."))
        hora = _hora_local(p["inicio"])
        if hora:
            horas = Counter()
            for r in con.execute("SELECT inicio FROM prompts WHERE inicio IS NOT NULL"):
                h = _hora_local(r["inicio"])
                if h:
                    horas[h.hour] += 1
            total = sum(horas.values())
            if total >= 200 and horas[hora.hour] <= max(1, total * 0.005):
                achou.append(alertas.disparar(con, cfg, "atencao", conta, "Uso em horário incomum",
                                              f"Prompt às {hora:%H:%M}; você quase nunca usa nesse horário."))
        return achou

    # ---------------------------------------------------------------- contas logadas
    def checar_contas(self):
        achou = []
        for conta, arq in ARQUIVO_CONTA.items():
            try:
                o = json.loads(arq.read_text(encoding="utf-8")).get("oauthAccount") or {}
                plano = json.loads(CREDENCIAIS[conta].read_text(encoding="utf-8")).get(
                    "claudeAiOauth", {}).get("subscriptionType", "")
            except (OSError, ValueError):
                continue
            if not o.get("accountUuid"):
                continue
            antigo = self.con.execute("SELECT * FROM contas WHERE conta=?", (conta,)).fetchone()
            if antigo and antigo["account_uuid"] != o["accountUuid"]:
                achou.append(alertas.disparar(
                    self.con, self.cfg, "perigo", conta, "Outra conta entrou no Claude Code",
                    f"A pasta da {conta} estava logada em {antigo['email']} e agora está em {o.get('emailAddress')}."))
            self.con.execute("INSERT OR REPLACE INTO contas VALUES (?,?,?,?,?)",
                             (conta, o.get("emailAddress"), o["accountUuid"], plano,
                              datetime.now(timezone.utc).isoformat(timespec="seconds")))
        self.con.commit()
        return achou
