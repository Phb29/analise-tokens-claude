"""Análise de Tokens — programa de desktop para Windows.

Abas: Ao vivo · Histórico · Plano · Segurança · Configurações.
O trabalho pesado (ler arquivos, internet, e-mail) roda numa thread separada (Trabalhador)
para a janela nunca travar. Fechar a janela só esconde: o programa fica no ícone perto do relógio.
"""
import json
import os
import re
import sys
import traceback
from datetime import datetime, timedelta, timezone
from pathlib import Path

from PySide6.QtCharts import (QBarCategoryAxis, QBarSeries, QBarSet, QChart, QChartView, QDateTimeAxis,
                              QLineSeries, QValueAxis)
from PySide6.QtCore import QDate, QDateTime, QLockFile, QObject, Qt, QThread, QTimer, QUrl, Signal, Slot
from PySide6.QtCore import QPoint, QSize
from PySide6.QtGui import (QAction, QBrush, QColor, QDesktopServices, QFont, QIcon, QPainter, QPen, QPixmap,
                           QPolygon)
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDateEdit, QDialog, QFileDialog, QFormLayout,
                               QFrame, QGroupBox, QHBoxLayout, QHeaderView, QLabel, QLineEdit, QMainWindow, QMenu,
                               QMessageBox, QPushButton, QScrollArea, QSpinBox, QSplitter, QSystemTrayIcon, QTableWidget,
                               QTableWidgetItem, QTabWidget, QTextBrowser, QVBoxLayout, QWidget)

import alertas
import banco
import config
import gmail
import plano
import rede
import relatorio_pdf
import vigia

URL_SESSOES = "https://claude.ai/settings/account"
CORES_NIVEL = {"perigo": "#fde2e1", "atencao": "#fff4d6", "info": "#eef3fb"}
NOME_NIVEL = {"perigo": "PERIGO", "atencao": "Atenção", "info": "Info"}


def log_erro(onde):
    with open(config.DADOS / "erros.log", "a", encoding="utf-8") as f:
        f.write(f"\n[{datetime.now():%d/%m %H:%M:%S}] {onde}\n{traceback.format_exc()}")


def brl(valor):
    """US$ no formato brasileiro: 1.234,56"""
    return "US$ " + f"{valor:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")


RE_EMAIL = re.compile(r"([A-Za-z0-9._%+-]{1,2})[A-Za-z0-9._%+-]*(@[A-Za-z0-9.-]+\.[A-Za-z]{2,})")


def mascarar(texto):
    """fulano@gmail.com -> fu•••••@gmail.com"""
    return RE_EMAIL.sub(lambda m: m.group(1) + "•••••" + m.group(2), texto or "")


def fmt_tokens(n):
    """1234567 -> '1,2 mi'; 451728 -> '452 mil'; 850 -> '850'"""
    n = n or 0
    if n >= 1_000_000:
        return f"{n / 1_000_000:.1f} mi".replace(".", ",")
    if n >= 1_000:
        return f"{n / 1_000:.0f} mil"
    return str(n)


def tokens_texto(r):
    """Linha de tokens de um prompt: total, quanto foi lido (entrada + cache) e quanto foi escrito (saída)."""
    lidos = (r["entrada"] or 0) + (r["cache_leitura"] or 0) + (r["cache_escrita"] or 0)
    return (f"<b>{fmt_tokens(lidos + (r['saida'] or 0))} tokens</b> "
            f"({fmt_tokens(lidos)} lidos · {fmt_tokens(r['saida'])} escritos)")


def data_local(ts, fmt="%d/%m %H:%M"):
    try:
        return datetime.fromisoformat(ts.replace("Z", "+00:00")).astimezone().strftime(fmt)
    except (AttributeError, ValueError):
        return ""


def utc_texto(dt_local):
    return dt_local.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S")


def esc(t):
    return (t or "").replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def icone():
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    p.setBrush(QColor("#2b6cb0"))
    p.setPen(Qt.NoPen)
    p.drawEllipse(2, 2, 60, 60)
    p.setPen(QColor("white"))
    p.setFont(QFont("Segoe UI", 30, QFont.Bold))
    p.drawText(pix.rect(), Qt.AlignCenter, "$")
    p.end()
    return QIcon(pix)


def icone_lixeira(cor="#b42318"):
    """Desenha uma lixeira (tampa, alça e corpo com listras) para os botões de apagar."""
    pix = QPixmap(64, 64)
    pix.fill(Qt.transparent)
    p = QPainter(pix)
    p.setRenderHint(QPainter.Antialiasing)
    caneta = QPen(QColor(cor), 5, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
    p.setPen(caneta)
    p.drawLine(10, 16, 54, 16)                      # tampa
    p.drawRect(25, 8, 14, 8)                        # alça
    p.drawPolygon(QPolygon([QPoint(15, 20), QPoint(49, 20), QPoint(45, 58), QPoint(19, 58)]))  # corpo
    for x in (26, 32, 38):                          # listras
        p.drawLine(x, 28, x, 50)
    p.end()
    return QIcon(pix)


def confirmar(pai, titulo, texto):
    """Janelinha de confirmação com botões Sim / Não em português."""
    caixa = QMessageBox(QMessageBox.Warning, titulo, texto, parent=pai)
    sim = caixa.addButton("Sim, apagar", QMessageBox.YesRole)
    caixa.addButton("Não", QMessageBox.NoRole)
    caixa.exec()
    return caixa.clickedButton() is sim


# =============================================================== trabalhador (thread)
class Trabalhador(QObject):
    prompt_novo = Signal(str)
    alerta = Signal(dict)
    atualizado = Signal()

    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg

    @Slot()
    def iniciar(self):
        self.con = banco.conectar()
        self.vigia = vigia.Vigia(self.con, self.cfg)
        self.timers = []
        for ms, func in ((3000, self.passo_arquivos), (300_000, self.passo_plano),
                         (900_000, self.passo_rede), (300_000, self.passo_gmail)):
            t = QTimer(self)
            t.timeout.connect(func)
            t.start(ms)
            self.timers.append(t)
        QTimer.singleShot(0, self.passo_arquivos)
        QTimer.singleShot(1500, self.passo_rede)
        QTimer.singleShot(3000, self.passo_plano)
        QTimer.singleShot(5000, self.passo_gmail)

    def _emitir(self, lista):
        for a in lista:
            self.alerta.emit(a)

    @Slot()
    def passo_arquivos(self):
        if not self.cfg.get("monitoramento"):
            return
        try:
            r = rede.atual(self.con)
            term, al = self.vigia.passo(r["ip"] if r else "", rede.texto_local(r))
            for pid in term:
                self.prompt_novo.emit(pid)
            self._emitir(al)
            if term or al:
                self.atualizado.emit()
        except Exception:
            log_erro("passo_arquivos")

    @Slot()
    def passo_plano(self):
        if self.cfg.get("vigiar_plano"):
            try:
                self._emitir(plano.passo(self.con, self.cfg))
                self.atualizado.emit()
            except Exception:
                log_erro("passo_plano")

    @Slot()
    def passo_rede(self):
        if self.cfg.get("vigiar_rede"):
            try:
                self._emitir(rede.passo(self.con, self.cfg))
                self.atualizado.emit()
            except Exception:
                log_erro("passo_rede")

    @Slot()
    def passo_gmail(self):
        if self.cfg.get("vigiar_gmail"):
            try:
                self._emitir(gmail.passo(self.con, self.cfg))
            except Exception:
                log_erro("passo_gmail")


# =============================================================== aviso vermelho
class AvisoPerigo(QDialog):
    def __init__(self, alerta, ao_ver):
        super().__init__()
        self.setWindowTitle("PERIGO — Análise de Tokens")
        self.setWindowFlags(self.windowFlags() | Qt.WindowStaysOnTopHint)
        self.setStyleSheet("QDialog{background:#b42318} QLabel{color:white} "
                           "QPushButton{background:white;color:#b42318;font-weight:bold;padding:8px 14px;border-radius:4px}")
        lay = QVBoxLayout(self)
        titulo = QLabel(f"⚠  {alerta['titulo']}")
        titulo.setFont(QFont("Segoe UI", 15, QFont.Bold))
        texto = QLabel(alerta["detalhe"] + (f"\n\nConta: {alerta['conta']}" if alerta.get("conta") else "") +
                       (f"\nE-mail: {alerta['email']}" if alerta.get("email") else ""))
        texto.setWordWrap(True)
        texto.setFont(QFont("Segoe UI", 10))
        lay.addWidget(titulo)
        lay.addWidget(texto)
        botoes = QHBoxLayout()
        ver = QPushButton("Ver sessões ativas no claude.ai")
        ver.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(URL_SESSOES)))
        ok = QPushButton("Ok, vi")
        ok.clicked.connect(lambda: (ao_ver(alerta["id"]), self.accept()))
        botoes.addWidget(ver)
        botoes.addStretch()
        botoes.addWidget(ok)
        lay.addLayout(botoes)
        self.resize(560, 260)


# =============================================================== janela
class Janela(QMainWindow):
    def __init__(self, cfg):
        super().__init__()
        self.cfg = cfg
        self.con = banco.conectar()
        self.avisos_abertos = []
        self.lixeira_icone = icone_lixeira()
        self.setWindowTitle("Análise de Tokens — Claude Code")
        self.setWindowIcon(icone())
        self.resize(1250, 780)

        abas = QTabWidget()
        abas.addTab(self._aba_ao_vivo(), "Ao vivo")
        abas.addTab(self._aba_historico(), "Histórico")
        abas.addTab(self._aba_plano(), "Plano")
        abas.addTab(self._aba_seguranca(), "Segurança")
        abas.addTab(self._aba_config(), "Configurações")
        self.abas = abas
        self.setCentralWidget(abas)
        self._bandeja()

        self.thread = QThread()
        self.trab = Trabalhador(cfg)
        self.trab.moveToThread(self.thread)
        self.thread.started.connect(self.trab.iniciar)
        self.trab.prompt_novo.connect(self.ao_prompt_novo)
        self.trab.alerta.connect(self.ao_alerta)
        self.trab.atualizado.connect(self.atualizar_tudo)
        self.thread.start()

        relogio = QTimer(self)
        relogio.timeout.connect(self.atualizar_tudo)
        relogio.start(30_000)
        QTimer.singleShot(500, self.atualizar_tudo)
        QTimer.singleShot(800, self.filtrar)

    # ------------------------------------------------------------ bandeja (perto do relógio)
    def _bandeja(self):
        self.tray = QSystemTrayIcon(icone(), self)
        self.tray.setToolTip("Análise de Tokens")
        menu = QMenu()
        abrir = QAction("Abrir", self)
        abrir.triggered.connect(self.mostrar)
        self.acao_monitor = QAction("Monitoramento ligado", self, checkable=True)
        self.acao_monitor.setChecked(self.cfg["monitoramento"])
        self.acao_monitor.toggled.connect(self.definir_monitoramento)
        self.acao_notif = QAction("Avisar a cada prompt", self, checkable=True)
        self.acao_notif.setChecked(self.cfg["notificar_prompts"])
        self.acao_notif.toggled.connect(self.definir_notificacao)
        sair = QAction("Sair", self)
        sair.triggered.connect(self.sair)
        for a in (abrir, None, self.acao_monitor, self.acao_notif, None, sair):
            menu.addSeparator() if a is None else menu.addAction(a)
        self.tray.setContextMenu(menu)
        self.tray.activated.connect(lambda motivo: self.mostrar() if motivo == QSystemTrayIcon.Trigger else None)
        self.tray.show()

    def mostrar(self):
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def closeEvent(self, ev):
        ev.ignore()
        self.hide()
        if not banco.ler_estado(self.con, "avisou_bandeja", False):
            self.tray.showMessage("Análise de Tokens", "Continuo rodando aqui perto do relógio. "
                                  "Clique com o botão direito para desligar ou sair.", QSystemTrayIcon.Information)
            banco.gravar_estado(self.con, "avisou_bandeja", True)

    def sair(self):
        self.thread.quit()
        self.thread.wait(5000)
        self.tray.hide()
        QApplication.quit()

    # ------------------------------------------------------------ liga/desliga
    def definir_monitoramento(self, ligado):
        self.cfg["monitoramento"] = ligado
        config.salvar(self.cfg)
        self.acao_monitor.setChecked(ligado)
        self.bt_monitor.setChecked(ligado)
        self.bt_monitor.setText("Monitoramento: LIGADO" if ligado else "Monitoramento: DESLIGADO")
        self.bt_monitor.setStyleSheet("background:%s;color:white;font-weight:bold;padding:8px 16px;border-radius:4px"
                                      % ("#2f855a" if ligado else "#718096"))
        self.chk_cfg["monitoramento"].setChecked(ligado)

    def definir_notificacao(self, ligado):
        self.cfg["notificar_prompts"] = ligado
        config.salvar(self.cfg)
        self.acao_notif.setChecked(ligado)
        self.chk_notif.setChecked(ligado)
        self.chk_cfg["notificar_prompts"].setChecked(ligado)

    # ------------------------------------------------------------ olhinho dos e-mails
    def em(self, texto):
        """Devolve o texto com os e-mails escondidos, a não ser que o olhinho esteja aberto."""
        return texto if self.cfg.get("mostrar_emails") else mascarar(texto)

    def _texto_olho(self):
        self.bt_olho.setText("👁  Esconder e-mails" if self.cfg.get("mostrar_emails") else "🙈  Mostrar e-mails")

    def definir_olho(self, mostrar):
        self.cfg["mostrar_emails"] = mostrar
        config.salvar(self.cfg)
        self._texto_olho()
        self.atualizar_tudo()
        self.filtrar()

    # ------------------------------------------------------------ aba Ao vivo
    def _aba_ao_vivo(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        topo = QHBoxLayout()
        self.bt_monitor = QPushButton(checkable=True)
        self.bt_monitor.toggled.connect(self.definir_monitoramento)
        self.chk_notif = QCheckBox("Avisar a cada prompt (balão do Windows)")
        self.chk_notif.setChecked(self.cfg["notificar_prompts"])
        self.chk_notif.toggled.connect(self.definir_notificacao)
        self.bt_olho = QPushButton(checkable=True)
        self.bt_olho.setChecked(bool(self.cfg.get("mostrar_emails")))
        self.bt_olho.toggled.connect(self.definir_olho)
        self._texto_olho()
        topo.addWidget(self.bt_monitor)
        topo.addWidget(self.chk_notif)
        topo.addStretch()
        topo.addWidget(self.bt_olho)
        lay.addLayout(topo)
        cartoes = QHBoxLayout()
        self.cartao_hoje, self.cartao_c1, self.cartao_c2 = (QLabel() for _ in range(3))
        for c in (self.cartao_hoje, self.cartao_c1, self.cartao_c2):
            c.setStyleSheet("background:#f4f6fa;border:1px solid #d9dee7;border-radius:6px;padding:10px")
            c.setTextFormat(Qt.RichText)
            c.setMinimumHeight(70)
            cartoes.addWidget(c, 1)
        lay.addLayout(cartoes)
        lay.addWidget(QLabel("<b>Últimos prompts</b>"))
        # Lista em cartões: cada prompt é um quadro com o texto e o botão de apagar ao lado.
        self.pagina = 0
        self.rolagem = QScrollArea()
        self.rolagem.setWidgetResizable(True)
        self.rolagem.setStyleSheet("QScrollArea{background:white;border:1px solid #d9dee7}")
        lay.addWidget(self.rolagem, 1)
        paginas = QHBoxLayout()
        self.bt_ant = QPushButton("◀  Anterior")
        self.bt_ant.clicked.connect(lambda: self.mudar_pagina(-1))
        self.lbl_pagina = QLabel()
        self.bt_prox = QPushButton("Próxima  ▶")
        self.bt_prox.clicked.connect(lambda: self.mudar_pagina(1))
        apagar_todos = QPushButton(icone_lixeira(), "  Apagar todos")
        apagar_todos.setStyleSheet("color:#b42318;padding:5px 12px")
        apagar_todos.clicked.connect(self.apagar_todos)
        for x in (self.bt_ant, self.lbl_pagina, self.bt_prox):
            paginas.addWidget(x)
        paginas.addStretch()
        paginas.addWidget(apagar_todos)
        lay.addLayout(paginas)
        return w

    POR_PAGINA = 20

    def mudar_pagina(self, passo):
        self.pagina = max(0, self.pagina + passo)
        self.atualizar_ao_vivo()
        self.rolagem.verticalScrollBar().setValue(0)

    def apagar_um(self, prompt_id):
        if not confirmar(self, "Apagar", "Tem certeza que quer apagar esta conversa do histórico?"):
            return
        banco.apagar_prompts(self.con, [prompt_id])
        self.atualizar_ao_vivo()
        self.filtrar()

    def apagar_todos(self):
        if not confirmar(self, "Apagar todos", "Tem certeza que quer apagar TODAS as conversas do histórico?\n"
                         "(As conversas do Claude Code não são apagadas. Prompts novos continuam aparecendo.)"):
            return
        banco.apagar_prompts(self.con)
        self.pagina = 0
        self.atualizar_tudo()
        self.filtrar()

    def atualizar_ao_vivo(self):
        con, nome = self.con, self.cfg.get("nome_usuario", "Você")
        hoje = utc_texto(datetime.now().astimezone().replace(hour=0, minute=0, second=0, microsecond=0))
        linhas = con.execute("SELECT conta, sum(custo) c, count(*) n, sum(entrada+cache_leitura+cache_escrita+saida) t "
                             "FROM prompts WHERE inicio >= ? AND chamadas>0 GROUP BY conta", (hoje,)).fetchall()
        total = sum(r["c"] for r in linhas)
        total_tok = sum(r["t"] or 0 for r in linhas)
        detalhe = "<br>".join(f"{r['conta']}: {brl(r['c'])} · {fmt_tokens(r['t'])} tokens ({r['n']} prompts)"
                              for r in linhas) or "nenhum prompt hoje"
        self.cartao_hoje.setText(f"<b>Hoje</b> · <span style='font-size:16pt'>{brl(total)}</span> · "
                                 f"<b>{fmt_tokens(total_tok)} tokens</b><br>{detalhe}")
        for conta, cartao in (("conta1", self.cartao_c1), ("conta2", self.cartao_c2)):
            r = con.execute("SELECT * FROM plano WHERE conta=? ORDER BY id DESC LIMIT 1", (conta,)).fetchone()
            email = con.execute("SELECT email FROM contas WHERE conta=?", (conta,)).fetchone()
            erro = banco.ler_estado(con, f"plano_erro_{conta}")
            if r:
                cartao.setText(f"<b>Plano {conta}</b> <small>{esc(self.em(email['email'] if email else ''))}</small><br>"
                               f"5 horas: <b>{r['cinco_horas']:.0f}%</b> · semana: <b>{r['sete_dias']:.0f}%</b><br>"
                               f"<small>lido {data_local(r['lido_em'], '%H:%M')}</small>")
            else:
                cartao.setText(f"<b>Plano {conta}</b><br>{'erro: ' + esc(erro) if erro else 'aguardando leitura…'}")
        total_prompts = con.execute("SELECT count(*) FROM prompts WHERE chamadas>0 AND texto != ''").fetchone()[0]
        n_paginas = max(1, -(-total_prompts // self.POR_PAGINA))
        self.pagina = min(self.pagina, n_paginas - 1)
        self.lbl_pagina.setText(f"Página {self.pagina + 1} de {n_paginas}  ({total_prompts} prompts)")
        self.bt_ant.setEnabled(self.pagina > 0)
        self.bt_prox.setEnabled(self.pagina < n_paginas - 1)
        conteudo = QWidget()
        conteudo.setStyleSheet("background:white")
        coluna = QVBoxLayout(conteudo)
        for r in con.execute("SELECT * FROM prompts WHERE chamadas>0 AND texto != '' ORDER BY inicio DESC "
                             "LIMIT ? OFFSET ?", (self.POR_PAGINA, self.pagina * self.POR_PAGINA)):
            sug = json.loads(r["sugestoes"] or "[]")
            mot = json.loads(r["motivos"] or "[]")
            cor = "#b42318" if r["custo"] >= 2 else "#b7791f" if r["custo"] >= 0.5 else "#2f855a"
            melhora = (f"<br><span style='color:#555'><b>Por quê:</b> {esc(mot[0])}</span>"
                       f"<br><span style='color:#2b6cb0'><b>Pode melhorar:</b> {esc(sug[0])}</span>") if sug else ""
            texto = esc(self.em(" ".join(r["texto"].split())[:220]))
            quadro = QFrame()
            quadro.setStyleSheet("QFrame{border-bottom:1px solid #e3e7ee}")
            linha = QHBoxLayout(quadro)
            rotulo = QLabel(f"<b>{esc(nome)} · {esc(r['conta'])}</b> — {data_local(r['inicio'])} — "
                            f"<b style='color:{cor}'>{brl(r['custo'])}</b> — {tokens_texto(r)} — "
                            f"{r['chamadas']} chamadas<br><i>“{texto}”</i>{melhora}")
            rotulo.setTextFormat(Qt.RichText)
            rotulo.setWordWrap(True)
            rotulo.setStyleSheet("border:none")
            rotulo.setTextInteractionFlags(Qt.TextSelectableByMouse)
            lixeira = QPushButton()
            lixeira.setIcon(self.lixeira_icone)
            lixeira.setIconSize(QSize(20, 20))
            lixeira.setToolTip("Apagar esta conversa do histórico")
            lixeira.setFixedSize(34, 34)
            lixeira.setCursor(Qt.PointingHandCursor)
            lixeira.setStyleSheet("QPushButton{border:none;border-radius:6px;background:transparent}"
                                  "QPushButton:hover{background:#fde2e1}")
            lixeira.clicked.connect(lambda _=False, pid=r["prompt_id"]: self.apagar_um(pid))
            linha.addWidget(rotulo, 1)
            linha.addWidget(lixeira, 0, Qt.AlignTop)
            coluna.addWidget(quadro)
        coluna.addStretch()
        posicao = self.rolagem.verticalScrollBar().value()
        self.rolagem.setWidget(conteudo)
        self.rolagem.verticalScrollBar().setValue(posicao)

    def ao_prompt_novo(self, prompt_id):
        if not self.cfg.get("notificar_prompts"):
            return
        r = self.con.execute("SELECT * FROM prompts WHERE prompt_id=?", (prompt_id,)).fetchone()
        if not r:
            return
        sug = json.loads(r["sugestoes"] or "[]")
        total = r["entrada"] + r["cache_leitura"] + r["cache_escrita"] + r["saida"]
        corpo = " ".join(r["texto"].split())[:120] + (f"\nPode melhorar: {sug[0]}" if sug else "")
        self.tray.showMessage(f"{self.cfg.get('nome_usuario', 'Você')} · {r['conta']} — {brl(r['custo'])} · "
                              f"{fmt_tokens(total)} tokens", corpo,
                              QSystemTrayIcon.Information, 8000)

    # ------------------------------------------------------------ aba Histórico
    def _aba_historico(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        f = QHBoxLayout()
        self.chk_data = QCheckBox("Filtrar por data:")
        self.de = QDateEdit(QDate.currentDate().addDays(-30), calendarPopup=True)
        self.ate = QDateEdit(QDate.currentDate(), calendarPopup=True)
        for d in (self.de, self.ate):
            d.setDisplayFormat("dd/MM/yyyy")
        self.cb_conta = QComboBox()
        self.cb_conta.addItems(["Todas as contas", "conta1", "conta2"])
        self.cb_ordem = QComboBox()
        self.ordens = {"Mais caro primeiro": "custo DESC", "Mais barato primeiro": "custo ASC",
                       "Mais recente primeiro": "inicio DESC", "Mais antigo primeiro": "inicio ASC"}
        self.cb_ordem.addItems(list(self.ordens))
        self.busca = QLineEdit(placeholderText="buscar no texto do prompt…")
        bt = QPushButton("Filtrar")
        bt.clicked.connect(self.filtrar)
        self.busca.returnPressed.connect(self.filtrar)
        pdf = QPushButton("Gerar PDF")
        pdf.clicked.connect(self.gerar_pdf)
        apagar = QPushButton(icone_lixeira(), " Apagar selecionados")
        apagar.clicked.connect(self.apagar_selecionados)
        for x in (self.chk_data, self.de, QLabel("até"), self.ate, self.cb_conta, self.cb_ordem, self.busca, bt, pdf,
                  apagar):
            f.addWidget(x)
        lay.addLayout(f)
        self.resumo_hist = QLabel()
        lay.addWidget(self.resumo_hist)
        div = QSplitter(Qt.Vertical)
        self.tabela = QTableWidget(0, 8)
        self.tabela.setHorizontalHeaderLabels(["Data", "Conta", "Custo (US$)", "Chamadas", "Tokens lidos",
                                               "Tokens escritos", "Modelo", "Prompt"])
        self.tabela.horizontalHeader().setSectionResizeMode(7, QHeaderView.Stretch)
        self.tabela.setSelectionBehavior(QTableWidget.SelectRows)
        self.tabela.setSelectionMode(QTableWidget.ExtendedSelection)  # Ctrl/Shift para marcar vários
        self.tabela.setEditTriggers(QTableWidget.NoEditTriggers)
        # A ordem vem do banco (caixa "Mais caro primeiro"...). Clicar no título Data ou Custo inverte a ordem.
        self.tabela.horizontalHeader().sectionClicked.connect(self.ordenar_por_coluna)
        self.tabela.itemSelectionChanged.connect(self.mostrar_detalhe)
        self.detalhe = QTextBrowser()
        div.addWidget(self.tabela)
        div.addWidget(self.detalhe)
        div.setSizes([480, 220])
        lay.addWidget(div, 1)
        return w

    def _filtros(self):
        de = ate = None
        desc = []
        if self.chk_data.isChecked():
            d0 = self.de.date().toPython()
            d1 = self.ate.date().toPython() + timedelta(days=1)
            de = utc_texto(datetime(d0.year, d0.month, d0.day).astimezone())
            ate = utc_texto(datetime(d1.year, d1.month, d1.day).astimezone())
            desc.append(f"de {self.de.date().toString('dd/MM/yyyy')} até {self.ate.date().toString('dd/MM/yyyy')}")
        else:
            desc.append("todas as datas")
        conta = None if self.cb_conta.currentIndex() == 0 else self.cb_conta.currentText()
        desc.append(conta or "todas as contas")
        texto = self.busca.text().strip() or None
        if texto:
            desc.append(f'texto contém "{texto}"')
        desc.append(self.cb_ordem.currentText().lower())
        return dict(de=de, ate=ate, conta=conta, texto=texto, ordem=self.ordens[self.cb_ordem.currentText()]), \
            ", ".join(desc)

    def filtrar(self):
        filtros, _ = self._filtros()
        linhas = banco.buscar_prompts(self.con, **filtros)
        self.linhas_hist = linhas
        t = self.tabela
        t.setRowCount(len(linhas))
        for i, r in enumerate(linhas):
            valores = [data_local(r["inicio"], "%d/%m/%Y %H:%M"), r["conta"], round(r["custo"], 2), r["chamadas"],
                       r["entrada"] + r["cache_leitura"] + r["cache_escrita"], r["saida"], r["modelo"],
                       self.em(" ".join((r["texto"] or "").split())[:200])]
            for j, v in enumerate(valores):
                it = QTableWidgetItem()
                it.setData(Qt.DisplayRole, v)
                if j == 0:
                    it.setData(Qt.UserRole, r["prompt_id"])
                    it.setData(Qt.UserRole + 1, r["inicio"] or "")
                t.setItem(i, j, it)
        t.resizeColumnsToContents()
        t.horizontalHeader().setSectionResizeMode(7, QHeaderView.Stretch)
        total = sum(r["custo"] for r in linhas)
        self.resumo_hist.setText(f"<b>{len(linhas)}</b> prompts · total <b>{brl(total)}</b>"
                                 + (" (mostrando no máximo 5000)" if len(linhas) >= 5000 else ""))

    def apagar_selecionados(self):
        linhas = sorted({i.row() for i in self.tabela.selectedItems()})
        if not linhas:
            QMessageBox.information(self, "Apagar", "Selecione um ou mais prompts na tabela (Ctrl ou Shift para vários).")
            return
        if not confirmar(self, "Apagar", f"Tem certeza que quer apagar {len(linhas)} conversa(s) do histórico?"):
            return
        banco.apagar_prompts(self.con, [self.tabela.item(i, 0).data(Qt.UserRole) for i in linhas])
        self.filtrar()
        self.atualizar_tudo()

    def ordenar_por_coluna(self, coluna):
        pares = {0: ("Mais recente primeiro", "Mais antigo primeiro"),
                 2: ("Mais caro primeiro", "Mais barato primeiro")}
        if coluna not in pares:
            return
        a, b = pares[coluna]
        self.cb_ordem.setCurrentText(b if self.cb_ordem.currentText() == a else a)
        self.filtrar()

    def mostrar_detalhe(self):
        itens = self.tabela.selectedItems()
        if not itens:
            return
        pid = self.tabela.item(itens[0].row(), 0).data(Qt.UserRole)
        r = self.con.execute("SELECT * FROM prompts WHERE prompt_id=?", (pid,)).fetchone()
        if not r:
            return
        mot = json.loads(r["motivos"] or "[]")
        sug = json.loads(r["sugestoes"] or "[]")
        diag = "".join(f"<li><b>Por quê:</b> {esc(m)}<br><b>Economizar:</b> {esc(s)}</li>" for m, s in zip(mot, sug)) \
            or "<li>Nada fora do normal.</li>"
        self.detalhe.setHtml(
            f"<h3>{brl(r['custo'])} · {esc(r['conta'])} · {data_local(r['inicio'], '%d/%m/%Y %H:%M')}</h3>"
            f"<p style='white-space:pre-wrap'>{esc(self.em((r['texto'] or '')[:4000]))}</p><ul>{diag}</ul>"
            f"<p style='color:#555'>Chamadas: {r['chamadas']} · entrada {r['entrada']:,} · cache lido "
            f"{r['cache_leitura']:,} · cache gravado {r['cache_escrita']:,} · saída {r['saida']:,} · "
            f"subagentes {r['subagentes']} ({brl(r['custo_subagentes'])}) · modelo {esc(r['modelo'])}<br>"
            f"Pasta: {esc(r['pasta'])} · acesso: {esc(r['acesso'])} · versão {esc(r['versao'])} · "
            f"IP: {esc(r['ip'])} {esc(r['local'])} · sessão {esc(r['sessao'])}</p>")

    def gerar_pdf(self):
        filtros, desc = self._filtros()
        linhas = banco.buscar_prompts(self.con, **filtros)
        if not linhas:
            QMessageBox.information(self, "PDF", "Nenhum prompt com esse filtro.")
            return
        padrao = Path.home() / "Desktop" / f"relatorio_tokens_{datetime.now():%Y%m%d_%H%M}.pdf"
        caminho, _ = QFileDialog.getSaveFileName(self, "Salvar PDF", str(padrao), "PDF (*.pdf)")
        if not caminho:
            return
        try:
            relatorio_pdf.gerar(caminho, linhas, desc, self.cfg.get("nome_usuario", "Você"))
            os.startfile(caminho)
        except Exception as e:
            log_erro("gerar_pdf")
            QMessageBox.warning(self, "PDF", f"Não consegui gerar o PDF: {e}")

    # ------------------------------------------------------------ aba Plano (gráficos)
    def _aba_plano(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        lay.addWidget(QLabel("Consumo do plano nas últimas 48 horas (o mesmo número do /usage). "
                             "Se a linha sobe e neste PC não houve prompt, aparece um alerta na aba Segurança."))
        self.graf_plano = QChartView()
        self.graf_plano.setRenderHint(QPainter.Antialiasing)
        self.graf_custo = QChartView()
        self.graf_custo.setRenderHint(QPainter.Antialiasing)
        lay.addWidget(self.graf_plano, 1)
        lay.addWidget(self.graf_custo, 1)
        return w

    def atualizar_plano(self):
        chart = QChart()
        chart.setTitle("Plano: % usado")
        eixo_x = QDateTimeAxis()
        eixo_x.setFormat("dd/MM HH:mm")
        eixo_y = QValueAxis()
        eixo_y.setRange(0, 100)
        eixo_y.setLabelFormat("%d%%")
        chart.addAxis(eixo_x, Qt.AlignBottom)
        chart.addAxis(eixo_y, Qt.AlignLeft)
        desde = utc_texto(datetime.now().astimezone() - timedelta(hours=48))
        tem = False
        for conta in ("conta1", "conta2"):
            for campo, rotulo in (("cinco_horas", "5 horas"), ("sete_dias", "semana")):
                s = QLineSeries()
                s.setName(f"{conta} · {rotulo}")
                s.setPointsVisible(True)
                for r in self.con.execute("SELECT lido_em, cinco_horas, sete_dias FROM plano WHERE conta=? AND "
                                          "lido_em >= ? ORDER BY id", (conta, desde)):
                    if r[campo] is not None:
                        ts = datetime.fromisoformat(r["lido_em"]).timestamp() * 1000
                        s.append(ts, r[campo])
                        tem = True
                chart.addSeries(s)
                s.attachAxis(eixo_x)
                s.attachAxis(eixo_y)
        if tem:
            agora = QDateTime.currentDateTime()
            eixo_x.setRange(agora.addSecs(-48 * 3600), agora.addSecs(600))
        self.graf_plano.setChart(chart)

        chart2 = QChart()
        chart2.setTitle("Custo estimado por dia (últimos 14 dias)")
        dias = [(datetime.now().astimezone() - timedelta(days=i)).replace(hour=0, minute=0, second=0, microsecond=0)
                for i in range(13, -1, -1)]
        series = QBarSeries()
        maior = 0.01
        # Conta exata: sessões copiadas nas duas pastas ficam numa barra própria, sem contar em dobro.
        for conta, rotulo in (("conta1", "conta1"), ("conta2", "conta2"), ("conta1+conta2", "sessões nas duas")):
            conj = QBarSet(rotulo)
            for d in dias:
                v = self.con.execute("SELECT coalesce(sum(custo),0) FROM prompts WHERE conta = ? AND inicio>=? "
                                     "AND inicio<?", (conta, utc_texto(d),
                                                      utc_texto(d + timedelta(days=1)))).fetchone()[0]
                conj.append(v)
                maior = max(maior, v)
            series.append(conj)
        chart2.addSeries(series)
        ex = QBarCategoryAxis()
        ex.append([d.strftime("%d/%m") for d in dias])
        ey = QValueAxis()
        ey.setRange(0, maior * 1.15)
        ey.setLabelFormat("US$ %.0f")
        chart2.addAxis(ex, Qt.AlignBottom)
        chart2.addAxis(ey, Qt.AlignLeft)
        series.attachAxis(ex)
        series.attachAxis(ey)
        self.graf_custo.setChart(chart2)

    # ------------------------------------------------------------ aba Segurança
    def _aba_seguranca(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        self.info_seg = QLabel()
        self.info_seg.setTextFormat(Qt.RichText)
        self.info_seg.setWordWrap(True)
        self.info_seg.setStyleSheet("background:#f4f6fa;border:1px solid #d9dee7;border-radius:6px;padding:10px")
        lay.addWidget(self.info_seg)
        botoes = QHBoxLayout()
        ver = QPushButton("Abrir sessões ativas no claude.ai (aparelhos e locais)")
        ver.clicked.connect(lambda: QDesktopServices.openUrl(QUrl(URL_SESSOES)))
        vistos = QPushButton("Marcar todos como vistos")
        vistos.clicked.connect(self.marcar_vistos)
        botoes.addWidget(ver)
        botoes.addWidget(vistos)
        botoes.addStretch()
        lay.addLayout(botoes)
        self.tab_alertas = QTableWidget(0, 6)
        self.tab_alertas.setHorizontalHeaderLabels(["Data", "Nível", "Conta", "Alerta", "Detalhe", "E-mail"])
        self.tab_alertas.horizontalHeader().setSectionResizeMode(4, QHeaderView.Stretch)
        self.tab_alertas.setEditTriggers(QTableWidget.NoEditTriggers)
        self.tab_alertas.setWordWrap(True)
        lay.addWidget(self.tab_alertas, 1)
        return w

    def atualizar_seguranca(self):
        con = self.con
        rd = rede.atual(con)
        contas = con.execute("SELECT * FROM contas ORDER BY conta").fetchall()
        n_novos = con.execute("SELECT count(*) FROM alertas WHERE visto=0 AND nivel!='info'").fetchone()[0]
        caixas = self.cfg.get("gmail_caixas") or []
        gm = ("desligado" if not self.cfg.get("vigiar_gmail") else
              "; ".join(f"{esc(self.em(c))}: {esc(self.em(banco.ler_estado(con, 'gmail_erro_' + c) or 'ok'))}"
                        for c in caixas)
              or "nenhuma caixa configurada")
        email_ok = "configurado" if self.cfg.get("gmail_remetente") and config.ler_senha(self.cfg["gmail_remetente"]) \
            else "<span style='color:#b42318'>NÃO configurado (aba Configurações) — alertas só na tela</span>"
        self.info_seg.setText(
            f"<b>Alertas não vistos:</b> <span style='color:{'#b42318' if n_novos else '#2f855a'}'>{n_novos}</span><br>"
            f"<b>Este PC:</b> {esc(rede.texto_local(rd))} · IP {esc(rd['ip'] if rd else '')} · "
            f"{esc(rd['provedor'] if rd else '')}<br>"
            + "".join(f"<b>{esc(c['conta'])}:</b> {esc(self.em(c['email']))} (plano {esc(c['plano'])})<br>"
                      for c in contas)
            + f"<b>Envio de e-mail:</b> {email_ok}<br><b>Gmail (e-mails de login):</b> {gm}<br>"
            "<small>O programa vê tudo o que acontece neste PC e o consumo do plano. Uso em outro aparelho aparece "
            "como subida do plano sem prompt aqui; o aparelho e o local exatos ficam em claude.ai → Sessões ativas."
            "</small>")
        linhas = con.execute("SELECT * FROM alertas ORDER BY id DESC LIMIT 500").fetchall()
        t = self.tab_alertas
        t.setRowCount(len(linhas))
        for i, r in enumerate(linhas):
            valores = [data_local(r["criado_em"], "%d/%m/%Y %H:%M"), NOME_NIVEL.get(r["nivel"], r["nivel"]),
                       r["conta"], r["titulo"], r["detalhe"], "enviado" if r["email_enviado"] else ""]
            for j, v in enumerate(valores):
                it = QTableWidgetItem(self.em(v or ""))
                it.setBackground(QBrush(QColor(CORES_NIVEL.get(r["nivel"], "white"))))
                if not r["visto"]:
                    f = it.font()
                    f.setBold(True)
                    it.setFont(f)
                t.setItem(i, j, it)
        t.resizeRowsToContents()
        t.resizeColumnToContents(0)
        t.resizeColumnToContents(3)
        self.abas.setTabText(3, f"Segurança ({n_novos})" if n_novos else "Segurança")

    def marcar_vistos(self, alerta_id=None):
        if alerta_id:
            self.con.execute("UPDATE alertas SET visto=1 WHERE id=?", (alerta_id,))
        else:
            self.con.execute("UPDATE alertas SET visto=1")
        self.con.commit()
        self.atualizar_seguranca()

    def ao_alerta(self, a):
        if a["nivel"] == "perigo":
            if self.cfg.get("alertas_perigo"):
                a = dict(a, detalhe=self.em(a["detalhe"]), email=self.em(a.get("email") or ""))
                aviso = AvisoPerigo(a, self.marcar_vistos)
                self.avisos_abertos.append(aviso)
                aviso.show()
                aviso.raise_()
            self.tray.showMessage("PERIGO: " + a["titulo"], a["detalhe"][:200], QSystemTrayIcon.Critical, 15000)
        elif a["nivel"] == "atencao":
            self.tray.showMessage("Atenção: " + a["titulo"], a["detalhe"][:200], QSystemTrayIcon.Warning, 8000)
        self.atualizar_seguranca()

    # ------------------------------------------------------------ aba Configurações
    def _aba_config(self):
        w = QWidget()
        lay = QVBoxLayout(w)
        g1 = QGroupBox("O que fica ligado")
        f1 = QFormLayout(g1)
        self.nome = QLineEdit(self.cfg.get("nome_usuario", "Você"))
        f1.addRow("Seu nome nos avisos:", self.nome)
        rotulos = {
            "monitoramento": "Monitorar os prompts do Claude Code neste PC",
            "notificar_prompts": "Balão do Windows a cada prompt",
            "alertas_perigo": "Aviso vermelho na tela + e-mail quando houver PERIGO",
            "vigiar_plano": "Ler o consumo do plano a cada 5 min (detecta uso em outro aparelho)",
            "vigiar_rede": "Ver IP e local deste PC a cada 15 min",
            "vigiar_gmail": "Procurar no Gmail e-mails de login da Anthropic que você não pediu",
            "iniciar_com_windows": "Abrir sozinho quando o Windows ligar",
        }
        self.chk_cfg = {}
        for chave, texto in rotulos.items():
            c = QCheckBox(texto)
            c.setChecked(bool(self.cfg.get(chave)))
            self.chk_cfg[chave] = c
            f1.addRow(c)
        self.limite = QSpinBox()
        self.limite.setRange(1, 50)
        self.limite.setValue(int(self.cfg.get("limite_subida_plano", 2)))
        self.limite.setSuffix(" pontos de %")
        f1.addRow("Alertar se o plano subir sem uso aqui em pelo menos:", self.limite)
        lay.addWidget(g1)

        g2 = QGroupBox("E-mail (Gmail com senha de app)")
        f2 = QFormLayout(g2)
        self.remetente = QLineEdit(self.cfg.get("gmail_remetente", ""))
        self.caixas = QLineEdit(", ".join(self.cfg.get("gmail_caixas") or []))
        self.extras = QLineEdit(", ".join(self.cfg.get("emails_extras") or []))
        f2.addRow("Gmail que ENVIA os alertas:", self.remetente)
        f2.addRow("Gmails onde PROCURAR e-mails de login (separe por vírgula):", self.caixas)
        f2.addRow("Outros e-mails que recebem os alertas:", self.extras)
        linha_senha = QHBoxLayout()
        self.email_senha = QLineEdit(placeholderText="e-mail")
        self.senha = QLineEdit(placeholderText="senha de app de 16 letras")
        self.senha.setEchoMode(QLineEdit.Password)
        bt_senha = QPushButton("Guardar senha no Windows")
        bt_senha.clicked.connect(self.guardar_senha)
        for x in (self.email_senha, self.senha, bt_senha):
            linha_senha.addWidget(x)
        f2.addRow("Senha de app:", linha_senha)
        f2.addRow(QLabel("<small>A senha fica no Gerenciador de Credenciais do Windows, nunca em arquivo. "
                         "Os alertas vão também para o e-mail de cada conta do Claude.</small>"))
        lay.addWidget(g2)

        botoes = QHBoxLayout()
        salvar = QPushButton("Salvar configurações")
        salvar.clicked.connect(self.salvar_config)
        teste = QPushButton("Enviar e-mail de teste")
        teste.clicked.connect(self.email_teste)
        pasta = QPushButton("Abrir pasta de dados")
        pasta.clicked.connect(lambda: os.startfile(config.DADOS))
        for b in (salvar, teste, pasta):
            botoes.addWidget(b)
        botoes.addStretch()
        lay.addLayout(botoes)
        lay.addStretch()
        return w

    def _lista(self, texto):
        return [x.strip() for x in texto.split(",") if x.strip()]

    def salvar_config(self):
        antes_inicio = bool(self.cfg.get("iniciar_com_windows"))
        for chave, c in self.chk_cfg.items():
            self.cfg[chave] = c.isChecked()
        self.cfg.update(nome_usuario=self.nome.text().strip() or "Você", limite_subida_plano=self.limite.value(),
                        gmail_remetente=self.remetente.text().strip(), gmail_caixas=self._lista(self.caixas.text()),
                        emails_extras=self._lista(self.extras.text()))
        config.salvar(self.cfg)
        if antes_inicio != self.cfg["iniciar_com_windows"]:
            try:
                config.aplicar_inicio_com_windows(self.cfg["iniciar_com_windows"])
            except Exception as e:
                QMessageBox.warning(self, "Iniciar com o Windows", str(e))
        self.definir_monitoramento(self.cfg["monitoramento"])
        self.definir_notificacao(self.cfg["notificar_prompts"])
        QMessageBox.information(self, "Configurações", "Salvo.")
        self.atualizar_seguranca()

    def guardar_senha(self):
        email, senha = self.email_senha.text().strip(), self.senha.text().replace(" ", "")
        if not email or not senha:
            QMessageBox.warning(self, "Senha", "Preencha o e-mail e a senha de app.")
            return
        config.guardar_senha(email, senha)
        self.senha.clear()
        QMessageBox.information(self, "Senha", f"Senha de {email} guardada no Gerenciador de Credenciais.")
        self.atualizar_seguranca()

    def email_teste(self):
        self.salvar_config()
        destinos = alertas.emails_da_conta(self.con, "") + self.cfg.get("emails_extras", []) + \
            ([self.cfg["gmail_remetente"]] if self.cfg.get("gmail_remetente") else [])
        try:
            alertas.enviar_email(self.cfg, destinos, "Teste — Análise de Tokens",
                                 "Se você recebeu este e-mail, os alertas de perigo vão chegar aqui.")
            QMessageBox.information(self, "E-mail", "Enviado para: " + ", ".join(sorted(set(destinos))))
        except Exception as e:
            QMessageBox.warning(self, "E-mail", f"Falhou: {e}")

    # ------------------------------------------------------------ atualização geral
    def atualizar_tudo(self):
        try:
            self.atualizar_ao_vivo()
            self.atualizar_seguranca()
            self.atualizar_plano()
        except Exception:
            log_erro("atualizar_tudo")


def main():
    app = QApplication(sys.argv)
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName("Análise de Tokens")
    # Tema claro fixo: o Windows está no modo escuro e deixava os cartões ilegíveis.
    app.setStyle("Fusion")
    app.styleHints().setColorScheme(Qt.ColorScheme.Light)
    trava = QLockFile(str(config.DADOS / "app.lock"))
    if not trava.tryLock(100):
        QMessageBox.information(None, "Análise de Tokens", "O programa já está aberto (veja o ícone perto do relógio).")
        return
    cfg = config.carregar()
    janela = Janela(cfg)
    janela.definir_monitoramento(cfg["monitoramento"])
    if "--minimizado" not in sys.argv:
        janela.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
