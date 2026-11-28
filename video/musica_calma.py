"""Compõe uma música eletrônica calma (estilo chillwave/lo-fi) do zero, sem samples.

Tudo é gerado por síntese: pad de acordes, arpejo com eco, baixo, bumbo e chimbal suaves.
Por ser composta aqui, não tem direito autoral de terceiros.

Uso: python musica_calma.py saida.wav 27
"""
import sys
import wave

import numpy as np

SR = 44100
BPM = 88
BATIDA = 60 / BPM
COMPASSO = 4 * BATIDA


def nota(n):  # número MIDI -> Hz
    return 440.0 * 2 ** ((n - 69) / 12)


def envelope(n_amostras, ataque, soltura):
    env = np.ones(n_amostras)
    a, r = int(ataque * SR), int(soltura * SR)
    if a:
        env[:a] = np.linspace(0, 1, a)
    if r:
        env[-r:] *= np.linspace(1, 0, r)
    return env


def passa_baixa(x, corte):
    """Filtro de um polo: deixa o som mais macio."""
    alfa = 1 - np.exp(-2 * np.pi * corte / SR)
    y = np.empty_like(x)
    acc = 0.0
    for i, v in enumerate(x):
        acc += alfa * (v - acc)
        y[i] = acc
    return y


def main(saida, duracao):
    total = int(duracao * SR)
    esq, dir_ = np.zeros(total), np.zeros(total)
    t_all = np.arange(total) / SR
    # Progressão: Am9 - Fmaj7 - Cmaj7 - Em7 (calma e "positiva")
    acordes = [[57, 60, 64, 67, 71], [53, 57, 60, 64, 69], [48, 55, 60, 64, 67], [52, 55, 59, 62, 67]]
    baixos = [45, 41, 48, 40]
    n_compassos = int(np.ceil(duracao / COMPASSO))

    # Pad: várias ondas levemente desafinadas por nota, ataque lento
    pad = np.zeros(total)
    for c in range(n_compassos):
        ini = int(c * COMPASSO * SR)
        fim = min(total, int((c + 1) * COMPASSO * SR + 0.6 * SR))
        if ini >= total:
            break
        t = np.arange(fim - ini) / SR
        som = np.zeros(fim - ini)
        for n in acordes[c % 4]:
            f = nota(n)
            for desaf in (-0.12, 0.0, 0.12):
                som += np.sin(2 * np.pi * f * (1 + desaf / 100) * t) + 0.3 * np.sin(2 * np.pi * 2 * f * t)
        som *= envelope(len(som), 0.9, 0.9)
        pad[ini:fim] += som
    pad = passa_baixa(pad, 1400) * 0.035

    # Bumbo (entra no 3º compasso) e "sidechain": o pad abaixa um pouco a cada batida
    bumbo = np.zeros(total)
    duck = np.ones(total)
    for b in range(int(duracao / BATIDA) + 1):
        if b < 8:
            continue
        ini = int(b * BATIDA * SR)
        n = min(int(0.35 * SR), total - ini)
        if n <= 0:
            break
        t = np.arange(n) / SR
        freq = 45 + 75 * np.exp(-t * 30)
        bumbo[ini:ini + n] += np.sin(2 * np.pi * np.cumsum(freq) / SR) * np.exp(-t * 9) * 0.32
        duck[ini:ini + n] = np.minimum(duck[ini:ini + n], 0.55 + 0.45 * (1 - np.exp(-t * 12)))
    pad *= duck

    # Chimbal suave nos contratempos (entra no 3º compasso)
    rng = np.random.default_rng(7)
    chimbal = np.zeros(total)
    for b in range(8, int(duracao / BATIDA) + 1):
        ini = int((b + 0.5) * BATIDA * SR)
        n = min(int(0.06 * SR), total - ini)
        if n <= 0:
            break
        ruido = rng.standard_normal(n)
        ruido = ruido - passa_baixa(ruido, 6000)  # só o "chiado" agudo
        chimbal[ini:ini + n] += ruido * np.exp(-np.arange(n) / SR * 60) * 0.05

    # Baixo: senoide macia na fundamental
    baixo = np.zeros(total)
    for c in range(n_compassos):
        for meia in (0, 2):
            ini = int((c * 4 + meia) * BATIDA * SR)
            n = min(int(1.8 * BATIDA * SR), total - ini)
            if n <= 0 or c < 1:
                continue
            t = np.arange(n) / SR
            baixo[ini:ini + n] += np.sin(2 * np.pi * nota(baixos[c % 4]) * t) * envelope(n, 0.02, 0.3) * 0.16

    # Arpejo dedilhado em colcheias com eco pingue-pongue (entra no 2º compasso)
    arp_e, arp_d = np.zeros(total), np.zeros(total)
    padrao = [0, 2, 4, 2, 1, 3, 4, 3]
    for c in range(1, n_compassos):
        notas = acordes[c % 4]
        for i, idx in enumerate(padrao):
            ini = int((c * COMPASSO + i * BATIDA / 2) * SR)
            n = min(int(0.5 * SR), total - ini)
            if n <= 0:
                break
            t = np.arange(n) / SR
            f = nota(notas[idx] + 12)
            som = (np.sin(2 * np.pi * f * t) + 0.25 * np.sin(2 * np.pi * 2 * f * t)) * np.exp(-t * 7) * 0.06
            arp_e[ini:ini + n] += som
            arp_d[ini:ini + n] += som * 0.8
    atraso = int(BATIDA * 0.75 * SR)
    for k, ganho in enumerate((0.45, 0.3, 0.2, 0.12), 1):
        desloc = atraso * k
        alvo = arp_d if k % 2 else arp_e
        origem = arp_e.copy()
        alvo[desloc:] += origem[:-desloc] * ganho

    esq = pad + baixo + bumbo + chimbal * 0.8 + arp_e
    dir_ = pad + baixo + bumbo + chimbal * 1.2 + arp_d
    mix = np.stack([esq, dir_], axis=1)
    mix *= envelope(total, 2.0, 3.0)[:, None]          # entra e sai suave
    mix *= 0.85 / np.max(np.abs(mix))                   # volume sem estourar
    dados = (mix * 32767).astype(np.int16)
    with wave.open(saida, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(SR)
        w.writeframes(dados.tobytes())


if __name__ == "__main__":
    main(sys.argv[1], float(sys.argv[2]) if len(sys.argv) > 2 else 27)
