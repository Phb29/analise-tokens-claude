# Análise de Tokens — monitor de custo e segurança do Claude Code

Programa de desktop para **Windows** que mostra, em tempo real, **quanto cada prompt do Claude Code custou**, **quantos tokens gastou**, **por que gastou** e **o que fazer para gastar menos**. Ele também **vigia as suas contas** e avisa se alguém estiver usando a sua conta em outro lugar.

> **Este programa não gasta nenhum token.** Ele não conversa com o Claude nem com nenhuma outra IA (Inteligência Artificial). Ele lê os registros que o próprio Claude Code já grava no seu computador e faz as contas localmente, com Python.

![Tela "Ao vivo"](docs/ao-vivo.png)

*(Os prints usam dados de exemplo.)*

---

## Por que eu criei

Muita gente indica *skills* e truques para "economizar token", mas quase ninguém mostra **onde o dinheiro realmente vai**. Quando analisei o meu próprio histórico, vi que na maioria dos prompts o gasto **não** estava no texto que eu escrevia nem na resposta do Claude. Estava em **reler o contexto da conversa inteira** a cada mensagem.

Funciona assim: a cada chamada, o modelo recebe de novo todo o histórico da conversa. Numa conversa longa, uma pergunta simples como "como centralizar uma div?" pode reler mais de 200 mil tokens. Para enxergar isso prompt a prompt, e mudar o meu jeito de usar, eu precisava de uma ferramenta que:

1. mostrasse o custo e os tokens de **cada prompt**, do mais caro ao mais barato;
2. explicasse **o motivo** do gasto e sugerisse **o que fazer diferente**;
3. juntasse **as duas contas** que eu uso no mesmo PC;
4. aproveitasse que já estava vigiando tudo para **me avisar se outra pessoa usar a minha conta**.

---

## O que ele faz

### 1. Custo por prompt, em tempo real
- **Ao vivo:** cada prompt aparece no formato *"Você · conta1 — US$ 0,47 — 575 mil tokens (571 mil lidos · 4 mil escritos) — 2 chamadas"*, com **Por quê** e **Pode melhorar**.
- **Cartões do topo:**
  - quanto você gastou hoje, em dinheiro e em tokens, por conta;
  - o consumo do plano de cada conta, na janela de 5 horas e na semana.
- **Avisos:** um balão do Windows a cada prompt, que você liga e desliga quando quiser.
- **Organização:** lista paginada de 20 em 20, com uma lixeira para apagar um prompt ou todos. O apagar tira o prompt só do programa; as conversas do Claude Code não são tocadas.
- **Olhinho 👁:** esconde ou mostra os e-mails das contas (`vo•••••@gmail.com`), útil para tirar prints.

### 2. Histórico com filtros e PDF (Portable Document Format)

![Histórico](docs/historico.png)

- **Ordenação:** do mais caro ao mais barato, ou do mais recente ao mais antigo.
- **Filtros:** por data e por conta, mais busca por texto.
- **Detalhe:** clicando num prompt aparecem o texto inteiro, todos os motivos e as sugestões. Também aparecem as quantidades de tokens, os subagentes, o modelo, a pasta e o tipo de acesso.
- **Gerar PDF:** cria um relatório com o que estiver filtrado na tela.

### 3. Gráficos do plano e do custo

![Plano](docs/plano.png)

- **Plano:** a % usada nas últimas 48 horas, o mesmo número que o comando `/usage` mostra.
- **Custo:** o custo estimado por dia nos últimos 14 dias.

### 4. Segurança: "tem mais alguém usando a minha conta?"

![Alerta de perigo](docs/alerta-perigo.png)

| O que vigia | Quando avisa |
|---|---|
| **Consumo do plano** (a cada 5 min) | O plano subiu e **neste PC não houve nenhum prompt** daquela conta. Alguém usou a conta em outro lugar. |
| **Conta logada** em cada pasta do Claude Code | Outra conta entrou no lugar da sua. |
| **Origem de cada prompt** | O Claude Code foi usado por outro usuário do Windows, por uma forma de acesso nunca vista ou num horário em que você quase nunca usa. |
| **IP (endereço na internet) e local deste PC** (a cada 15 min) | O PC mudou de país ou de provedor de repente, como numa VPN (rede privada virtual) que você não ligou. |
| **Gmail** (opcional) | Chegou um e-mail da Anthropic com link ou código de login que você **não pediu**. |

Os casos de **PERIGO** abrem um aviso vermelho na tela e mandam **e-mail para o endereço da conta envolvida**. O aviso tem um botão que abre a página **Sessões ativas** do claude.ai, onde aparecem os aparelhos e locais logados e onde dá para derrubar qualquer acesso.

**Limite honesto:** o programa enxerga tudo o que acontece **neste PC**. Se alguém usar a sua conta **em outro aparelho**, você percebe pela subida do plano sem uso local, mas o IP e o aparelho da outra pessoa só aparecem no claude.ai, em Configurações → Conta → Sessões ativas.

---

## Como funciona por dentro

```
 Claude Code grava cada conversa em:
   ~/.claude/projects/**/<sessão>.jsonl          (conta1)
   ~/.claude-conta2/projects/**/<sessão>.jsonl   (conta2)
                │
                ▼
   vigia.py ── a cada 3 s, relê só os arquivos que mudaram
                │
                ▼
   tokens_core.py ── junta as chamadas de cada prompt, calcula o custo e o diagnóstico
                │
                ▼
   banco.py (SQLite) ──► app.py (janelas: Ao vivo, Histórico, Plano, Segurança)
                ▲
   plano.py (consumo do plano) · rede.py (IP e local) · gmail.py (e-mails de login)
                │
                ▼
   alertas.py ── aviso vermelho na tela + e-mail
```

### Como o custo é calculado
Cada resposta do Claude Code fica gravada com um bloco `usage`, que traz 4 contadores:

| Contador | O que é | Preço relativo |
|---|---|---|
| `input_tokens` | entrada nova | 1x |
| `cache_read_input_tokens` | contexto **relido** do cache | ~0,05x a 0,1x (barato, mas repete a cada chamada) |
| `cache_creation_input_tokens` | contexto **gravado** no cache | 1,25x (5 min) ou 2x (1 hora) |
| `output_tokens` | o que o Claude escreveu | ~5x (o mais caro) |

Os preços de cada modelo ficam em [`precos.json`](precos.json). Eu conferi o cálculo contra o custo que o próprio Claude Code registra, e ele bate até o centavo. Os valores são o **preço da API (Interface de Programação de Aplicações)** para aqueles tokens. No plano por assinatura a cobrança é outra, mas o número serve muito bem para comparar um prompt com outro.

Três detalhes que fazem diferença na conta:
- **Uma vez só:** o Claude Code grava a mesma resposta várias vezes, uma por bloco de conteúdo. O programa conta cada resposta **uma única vez**, pelo identificador dela; sem isso, o total sairia ~2x maior.
- **Subagentes:** o custo dos subagentes entra no prompt que os chamou.
- **Um prompt inteiro:** um prompt costuma gerar várias chamadas ao modelo, uma para cada uso de ferramenta. O programa soma todas elas.

### Como o "por quê" é decidido (sem IA)
São regras fixas em [`tokens_core.py`](tokens_core.py), na função `diagnosticar()`:

| Sinal | Explicação mostrada | Sugestão |
|---|---|---|
| Contexto > 150 mil tokens | Conversa longa, relida a cada chamada | `/clear` ao mudar de assunto, ou `/compact` |
| 15 chamadas ou mais | Muitas idas ao modelo | Pedir a tarefa de forma mais fechada |
| Gravação de cache > 30% do custo | O cache expirou ou mudou | Retomar logo ou começar do zero; não trocar de modelo no meio |
| Subagentes > 40% do custo | Cada subagente começa do zero | Só usar agentes em buscas amplas |
| Ferramenta devolveu muito texto | Arquivo ou saída grande entrou no contexto | Ler só o trecho (offset/limit, grep, head) |
| Saída > 20 mil tokens | Muito texto gerado | Respostas diretas, edições pontuais |
| Modelo caro numa pergunta simples | Opus ou Fable para algo rápido | `/model` Sonnet ou Haiku, ou `/effort` baixo |

---

## Privacidade e segurança

- **Tudo local:** os dados ficam em `%LOCALAPPDATA%\AnaliseTokens` (banco SQLite e configurações).
- **Login do Claude Code:** é usado só para **ler** o consumo do plano. O programa nunca renova nem altera o token, para não derrubar o seu Claude Code, e nunca o mostra na tela nem em log.
- **Senha do Gmail:** fica no **Gerenciador de Credenciais do Windows** (`keyring`), nunca em arquivo.
- **O que sai para a internet:**
  - a consulta do consumo do plano, para `api.anthropic.com`;
  - a consulta do IP, para `ipinfo.io`;
  - e, se você ligar, o Gmail (IMAP para ler cabeçalhos e SMTP para enviar alertas).
- **Atenção:** o endereço `/api/oauth/usage`, usado para ler o plano, **não é documentado oficialmente** pela Anthropic e pode mudar. Se mudar, o cartão do plano mostra o erro e o resto do programa continua funcionando.

---

## Como instalar e usar

Requisitos: **Windows 10/11**, **Python 3.10+** e o **Claude Code** instalado e logado.

```bash
git clone https://github.com/Phb29/analise-tokens-claude.git
cd analise-tokens-claude
pip install -r requirements.txt
python app.py
```

Na primeira vez ele importa todo o histórico (alguns segundos). Depois disso, fica no **ícone $ perto do relógio**. Fechar a janela só a esconde; para sair, clique com o botão direito no ícone e escolha **Sair**.

### Gerar o `.exe`
```bash
python -m PyInstaller --noconfirm --windowed --name AnaliseTokens --icon icone.ico --add-data "precos.json;." app.py
```
O programa fica em `dist\AnaliseTokens\AnaliseTokens.exe`.

### Configurar os alertas por e-mail (opcional)
1. No Google, ligue a verificação em duas etapas e crie uma **senha de app** em myaccount.google.com → Segurança → Senhas de app.
2. No programa, abra **Configurações**:
   - preencha o "Gmail que ENVIA";
   - clique em **Guardar senha no Windows**;
   - clique em **Enviar e-mail de teste**.
3. Para o alerta de e-mail de login, preencha as caixas do Gmail e marque **Procurar no Gmail e-mails de login**.

### Usa só uma conta, ou pastas diferentes?
As contas ficam em `CONTAS`, no topo de [`tokens_core.py`](tokens_core.py). O padrão é `~/.claude` (conta1) e `~/.claude-conta2` (conta2, apontada pela variável `CLAUDE_CONFIG_DIR`). Se a segunda pasta não existir, o programa simplesmente não mostra nada dela.

### Só quero o ranking, sem janela
```bash
python ranking.py --top 30
```
Gera `saida/ranking.csv` (para o Excel) e `saida/ranking.html`.

---

## Estrutura dos arquivos

| Arquivo | O que faz |
|---|---|
| `app.py` | As janelas (PySide6/Qt), o ícone na bandeja e a thread que faz o trabalho pesado sem travar a tela |
| `tokens_core.py` | O motor: lê os `.jsonl`, agrupa as chamadas por prompt, calcula o custo e faz o diagnóstico |
| `vigia.py` | Vê quais arquivos mudaram, grava os prompts no banco e checa a origem e a conta logada |
| `plano.py` | Lê o consumo do plano e detecta subida sem uso neste PC |
| `rede.py` | IP público e local deste PC |
| `gmail.py` | Procura e-mails de login da Anthropic (IMAP, só leitura) |
| `alertas.py` | Registra os alertas e manda e-mail nos casos de perigo |
| `banco.py` | Banco SQLite: prompts, plano, rede, contas, alertas e apagados |
| `config.py` | O que fica ligado ou desligado, pasta de dados e senhas no keyring |
| `relatorio_pdf.py` | Monta o PDF do histórico |
| `ranking.py` | Ranking pela linha de comando (CSV e HTML) |
| `precos.json` | Preço por milhão de tokens de cada modelo |
| `video/musica_calma.py` | Extra: compõe uma música eletrônica calma, sem direitos autorais, para o vídeo de demonstração |

---

## Licença

[MIT](LICENSE): use, modifique e compartilhe à vontade.

Feito por **Paulo Henrique Batista de Jesus**, com a ajuda do Claude Code.
