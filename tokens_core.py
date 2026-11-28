"""Motor da análise de tokens do Claude Code.

Lê os históricos .jsonl (JSON Lines: um JSON por linha), junta todas as chamadas
ao modelo que pertencem a um mesmo prompt seu (inclusive subagentes), calcula o
custo em US$ (dólares) e diz por que o prompt gastou muito e como economizar.
"""
import json
import os
from collections import Counter, defaultdict
from pathlib import Path

PASTA = Path(__file__).resolve().parent
HOME = Path(os.path.expanduser("~"))
# Contas monitoradas: cada conta do Claude Code tem a sua pasta de configuração
# (a padrão ~/.claude e outra apontada por CLAUDE_CONFIG_DIR). Ajuste aqui se as suas forem diferentes.
CONTAS = {"conta1": HOME / ".claude", "conta2": HOME / ".claude-conta2"}

_precos = json.loads((PASTA / "precos.json").read_text(encoding="utf-8"))
# Algumas sessões foram copiadas para várias pastas (importação do PC antigo).
# Cada resposta do modelo tem um id único; guardamos os já somados para não contar em dobro.
JA_CONTADOS = set()


def conta_do_arquivo(caminho):
    texto = str(caminho)
    return "conta2" if ".claude-conta2" in texto else "conta1"


# ---------------------------------------------------------------- custo
def _tabela(modelo):
    tabelas = _precos["modelos"]
    if modelo in tabelas:
        return tabelas[modelo]
    # Modelo desconhecido: usa o primeiro da mesma família (opus, sonnet...).
    for nome, t in tabelas.items():
        if nome.split("-")[1] in modelo:
            return t
    return None


def custo_chamada(modelo, u):
    """Custo em US$ de UMA chamada, separado em entrada/saida/leitura/escrita de cache."""
    t = _tabela(modelo)
    if not t:
        return {"entrada": 0.0, "saida": 0.0, "leitura": 0.0, "escrita": 0.0}
    r = _precos["regras_padrao"]
    entrada = t["entrada"]
    saida = t["saida"]
    leitura = t.get("cache_leitura", entrada * r["cache_leitura_x_entrada"])
    criacao = u.get("cache_creation") or {}
    w5 = criacao.get("ephemeral_5m_input_tokens", 0)
    w1h = criacao.get("ephemeral_1h_input_tokens", 0)
    if not criacao:  # registros antigos sem o detalhe: considera 5 minutos
        w5 = u.get("cache_creation_input_tokens", 0)
    contexto = u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + w5 + w1h
    mult = t.get("longo_multiplicador", 1) if contexto > t.get("longo_acima_de", 10**12) else 1
    m = mult / 1_000_000
    return {
        "entrada": u.get("input_tokens", 0) * entrada * m,
        "saida": u.get("output_tokens", 0) * saida * m,
        "leitura": u.get("cache_read_input_tokens", 0) * leitura * m,
        "escrita": (w5 * r["escrita_5m_x_entrada"] + w1h * r["escrita_1h_x_entrada"]) * entrada * m,
    }


# ---------------------------------------------------------------- leitura
def _texto_do_usuario(msg):
    """Devolve o texto digitado pelo usuário, ou None se for resultado de ferramenta."""
    c = msg.get("content")
    if isinstance(c, str):
        return c
    if isinstance(c, list):
        textos = [b.get("text", "") for b in c if b.get("type") == "text"]
        if textos and not any(b.get("type") == "tool_result" for b in c):
            return "\n".join(textos)
    return None


def _tamanho_resultado(bloco):
    c = bloco.get("content")
    if isinstance(c, str):
        return len(c)
    if isinstance(c, list):
        return sum(len(x.get("text", "")) for x in c if isinstance(x, dict))
    return 0


def _novo_prompt(pid, conta, sessao):
    return {
        "prompt_id": pid, "conta": conta, "contas": {conta}, "arquivos_sub": set(), "sessao": sessao, "texto": "",
        "inicio": None, "fim": None, "modelos": Counter(), "chamadas": 0,
        "entrada": 0, "saida": 0, "cache_leitura": 0, "cache_escrita": 0,
        "custo": 0.0, "custo_subagentes": 0.0, "partes": Counter(), "origem": {}, "subagentes": 0,
        "maior_contexto": 0, "ferramentas": Counter(),
        "resultado_chars": Counter(),  # tamanho do que cada ferramenta devolveu
    }


def ler_arquivo(caminho, prompts, sessao=None, prompt_forcado=None, contados=None):
    """Lê um .jsonl e soma as chamadas em `prompts` (dicionário prompt_id -> dados).

    prompt_forcado: usado nos subagentes; tudo do arquivo vai para o prompt pai.
    contados: conjunto de ids já somados (padrão: o global, para o ranking não contar cópias em dobro).
    """
    contados = JA_CONTADOS if contados is None else contados
    caminho = Path(caminho)
    conta = conta_do_arquivo(caminho)
    sessao = sessao or caminho.stem
    e_sub = prompt_forcado is not None
    atual = prompt_forcado
    vistos = {}  # message.id -> (prompt, modelo, usage): cada resposta é gravada várias vezes
    nome_ferramenta = {}
    with open(caminho, encoding="utf-8", errors="replace") as f:
        for linha in f:
            # Linhas de controle (api-request-blob etc.) começam com {"type": e são enormes; pula rápido.
            if linha.startswith('{"type":'):
                continue
            try:
                d = json.loads(linha)
            except ValueError:
                continue
            tipo = d.get("type")
            if tipo == "user":
                pid = d.get("promptId")
                if pid and not e_sub:
                    atual = pid
                if not atual:
                    continue
                p = prompts.setdefault(atual, _novo_prompt(atual, conta, sessao))
                msg = d.get("message") or {}
                if not e_sub:
                    if not p["origem"]:
                        # De onde o prompt veio: pasta, tipo de acesso (cli, vscode, sdk...) e versão.
                        p["origem"] = {"pasta": d.get("cwd"), "acesso": d.get("entrypoint"),
                                       "versao": d.get("version"), "tipo_usuario": d.get("userType")}
                    texto = _texto_do_usuario(msg)
                    if texto and not p["texto"] and not d.get("isMeta"):
                        p["texto"] = texto.strip()
                        p["inicio"] = d.get("timestamp")
                if isinstance(msg.get("content"), list):
                    for b in msg["content"]:
                        if isinstance(b, dict) and b.get("type") == "tool_result":
                            nome = nome_ferramenta.get(b.get("tool_use_id"), "?")
                            p["resultado_chars"][nome] += _tamanho_resultado(b)
            elif tipo == "assistant" and atual:
                msg = d.get("message") or {}
                modelo = msg.get("model", "")
                if modelo.startswith("<"):  # <synthetic>: mensagem que não foi ao modelo
                    continue
                for b in msg.get("content") or []:
                    if isinstance(b, dict) and b.get("type") == "tool_use":
                        nome_ferramenta[b.get("id")] = b.get("name", "?")
                        p = prompts.setdefault(atual, _novo_prompt(atual, conta, sessao))
                        p["ferramentas"][b.get("name", "?")] += 1
                if msg.get("usage"):
                    vistos[msg.get("id") or d.get("uuid")] = (atual, modelo, msg["usage"], d.get("timestamp"))
    for chave, (pid, modelo, u, ts) in vistos.items():
        p = prompts.setdefault(pid, _novo_prompt(pid, conta, sessao))
        p["contas"].add(conta)
        p["conta"] = "+".join(sorted(p["contas"]))
        if chave in contados:
            continue
        contados.add(chave)
        partes = custo_chamada(modelo, u)
        custo = sum(partes.values())
        for k, v in partes.items():
            p["partes"][k] += v
        escrita = u.get("cache_creation_input_tokens", 0)
        p["chamadas"] += 1
        p["modelos"][modelo] += 1
        p["entrada"] += u.get("input_tokens", 0)
        p["saida"] += u.get("output_tokens", 0)
        p["cache_leitura"] += u.get("cache_read_input_tokens", 0)
        p["cache_escrita"] += escrita
        p["custo"] += custo
        if e_sub:
            p["custo_subagentes"] += custo
        else:
            ctx = u.get("input_tokens", 0) + u.get("cache_read_input_tokens", 0) + escrita
            p["maior_contexto"] = max(p["maior_contexto"], ctx)
        if ts and (not p["fim"] or ts > p["fim"]):
            p["fim"] = ts
    return prompts


def ler_sessao(caminho_sessao, prompts=None, contados=None):
    """Lê a sessão principal e os subagentes dela (pasta <sessão>/subagents)."""
    prompts = {} if prompts is None else prompts
    caminho_sessao = Path(caminho_sessao)
    ler_arquivo(caminho_sessao, prompts, contados=contados)
    pasta_sub = caminho_sessao.with_suffix("") / "subagents"
    for sub in sorted(pasta_sub.glob("*.jsonl")) if pasta_sub.is_dir() else []:
        pai = _prompt_do_subagente(sub)
        if pai:
            ler_arquivo(sub, prompts, sessao=caminho_sessao.stem, prompt_forcado=pai, contados=contados)
            if pai in prompts:
                prompts[pai]["arquivos_sub"].add(sub.name)
                prompts[pai]["subagentes"] = len(prompts[pai]["arquivos_sub"])
    return prompts


def _prompt_do_subagente(caminho):
    with open(caminho, encoding="utf-8", errors="replace") as f:
        for linha in f:
            if '"promptId"' in linha:
                try:
                    return json.loads(linha).get("promptId")
                except ValueError:
                    pass
    return None


def todas_as_sessoes():
    for conta, pasta in CONTAS.items():
        for arq in (pasta / "projects").glob("*/*.jsonl"):
            yield arq


# ---------------------------------------------------------------- diagnóstico
def diagnosticar(p):
    """Lista de (motivo, sugestão) explicando onde foi o dinheiro desse prompt."""
    achados = []
    custo = p["custo"] or 1e-9
    leitura_media = p["cache_leitura"] / max(p["chamadas"], 1)

    if p["maior_contexto"] > 150_000:
        achados.append((
            f"Conversa longa: cada chamada relia até {p['maior_contexto']:,} tokens de contexto (releitura = {p['partes']['leitura'] / custo:.0%} do custo).",
            "Comece uma conversa nova (/clear) quando mudar de assunto, ou use /compact para resumir o histórico."))
    if p["chamadas"] >= 15:
        achados.append((
            f"{p['chamadas']} idas ao modelo, e cada uma relê o contexto inteiro (média de {leitura_media:,.0f} tokens lidos do cache).",
            "Peça a tarefa de forma mais fechada (arquivo, função e resultado esperado) para gastar menos tentativas, e junte comandos pequenos em um só."))
    if p["partes"]["escrita"] > 0.3 * custo and p["cache_escrita"] > 50_000:
        achados.append((
            f"{p['cache_escrita']:,} tokens regravados no cache ({p['partes']['escrita'] / custo:.0%} do custo): o cache tinha expirado ou mudado e o contexto inteiro foi reenviado.",
            "O cache se perde após pausas longas e quando CLAUDE.md, ferramentas ou o modelo mudam. Evite trocar de modelo no meio e retome logo ou comece do zero."))
    if p["custo_subagentes"] > 0.4 * custo:
        achados.append((
            f"Os subagentes ({p['subagentes']}) custaram {p['custo_subagentes'] / custo:.0%} do prompt; cada um começa do zero.",
            "Só peça agentes para buscas realmente amplas; para 1 ou 2 arquivos, deixe o Claude ler direto."))
    grandes = [(n, c) for n, c in p["resultado_chars"].most_common(3) if c > 40_000]
    for nome, chars in grandes:
        achados.append((
            f"A ferramenta {nome} devolveu ~{chars // 4:,} tokens de conteúdo, que ficaram no contexto.",
            "Peça para ler só o trecho (offset/limit, grep, head) ou para filtrar a saída do comando antes de mostrar."))
    if p["saida"] > 20_000 or p["partes"]["saida"] > 0.4 * custo:
        achados.append((
            f"Muito texto gerado: {p['saida']:,} tokens de saída ({p['partes']['saida'] / custo:.0%} do custo; é o token mais caro, 5x a entrada).",
            "Peça respostas diretas, ou edições pontuais (Edit) em vez de reescrever o arquivo inteiro."))
    mod = p["modelos"].most_common(1)
    if mod and ("opus" in mod[0][0] or "fable" in mod[0][0]) and p["chamadas"] <= 2 and p["saida"] < 1500:
        achados.append((
            "Tarefa simples respondida com um modelo caro.",
            "Para perguntas rápidas, troque para Sonnet ou Haiku com /model ou use esforço baixo (/effort)."))
    return achados


def resumo_texto(texto, n=90):
    t = " ".join((texto or "").split())
    return t if len(t) <= n else t[: n - 1] + "…"
