"""IP público e local aproximado deste PC (item 3 do desenho).

Pergunta ao ipinfo.io (serviço gratuito) qual é o IP de saída deste PC e a cidade/provedor
desse IP. Só o seu IP é enviado (o mesmo que qualquer site já vê).
Alerta se o país ou o provedor mudar de repente (ex.: VPN, rede estranha).
"""
import json
import urllib.request

import alertas
import banco


def consultar():
    req = urllib.request.Request("https://ipinfo.io/json", headers={"User-Agent": "analise-tokens"})
    with urllib.request.urlopen(req, timeout=15) as r:
        d = json.load(r)
    return {"ip": d.get("ip"), "cidade": d.get("city"), "regiao": d.get("region"),
            "pais": d.get("country"), "provedor": d.get("org")}


def atual(con):
    r = con.execute("SELECT * FROM rede ORDER BY id DESC LIMIT 1").fetchone()
    return dict(r) if r else None


def texto_local(r):
    if not r:
        return ""
    return ", ".join(x for x in (r.get("cidade"), r.get("regiao"), r.get("pais")) if x)


def passo(con, cfg):
    achou = []
    try:
        novo = consultar()
    except Exception as e:
        banco.gravar_estado(con, "rede_erro", str(e))
        return achou
    antes = atual(con)
    con.execute("INSERT INTO rede (lido_em, ip, cidade, regiao, pais, provedor) VALUES (?,?,?,?,?,?)",
                (banco.agora(), novo["ip"], novo["cidade"], novo["regiao"], novo["pais"], novo["provedor"]))
    con.commit()
    banco.gravar_estado(con, "rede_erro", None)
    if antes and antes["pais"] != novo["pais"]:
        achou.append(alertas.disparar(con, cfg, "atencao", "", "Este PC mudou de país na internet",
                                      f"Antes: {texto_local(antes)} ({antes['ip']}). Agora: {texto_local(novo)} "
                                      f"({novo['ip']}). Pode ser VPN; se você não ligou nenhuma, verifique."))
    elif antes and antes["provedor"] != novo["provedor"] and not banco.ja_visto(con, "provedor", novo["provedor"] or ""):
        achou.append(alertas.disparar(con, cfg, "info", "", "Rede nova",
                                      f"Este PC agora sai pela internet por {novo['provedor']} ({texto_local(novo)})."))
    elif not antes:
        banco.ja_visto(con, "provedor", novo["provedor"] or "")
    return achou
