"""Gera docs/indice.json lendo a pasta pública de planogramas no OneDrive.

Somente leitura: faz apenas requisições GET pelo link público de visualização.
Nunca move, apaga, renomeia ou altera arquivos.
"""
import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.cookiejar import CookieJar
from zoneinfo import ZoneInfo

HOST = "https://kochhipermercado-my.sharepoint.com"
SITE = "/personal/gc_kochhipermercado_onmicrosoft_com"
# Uso: python atualizar_indice.py [planogramas|plantas]  (padrão: planogramas)
ALVO = sys.argv[1] if len(sys.argv) > 1 else "planogramas"
if ALVO == "plantas":
    # Pasta de plantas: caminho dentro do OneDrive, informado em PLANTAS_RAIZ.
    RAIZ = SITE + "/Documents/" + os.environ.get("PLANTAS_RAIZ", "").strip("/")
    ARQ_INDICE, ARQ_STATUS, SEGREDO = "indice-plantas.json", "status-plantas.json", "PLANTAS_ONEDRIVE"
    ARQ_MUD = "mudancas-plantas.json"
else:
    RAIZ = SITE + "/Documents/DOCUMENTOS/One Drive/PDF Planogramas"
    ARQ_INDICE, ARQ_STATUS, SEGREDO = "indice.json", "status.json", "PASTA_MASTER_ONEDRIVE"
    ARQ_MUD = "mudancas.json"
# Aceita só o código ou o link completo de compartilhamento.
SHARE = os.environ.get("SHARE_TOKEN", "").strip().split("?")[0].rstrip("/").split("/")[-1]
LINK_PUBLICO = f"{HOST}/:f:/g/personal/gc_kochhipermercado_onmicrosoft_com/{SHARE}"
SAIDA = os.path.join(os.path.dirname(__file__), "..", "docs", ARQ_INDICE)
STATUS = os.path.join(os.path.dirname(__file__), "..", "docs", ARQ_STATUS)
MUDANCAS = os.path.join(os.path.dirname(__file__), "..", "docs", ARQ_MUD)

RE_LOJA = re.compile(r"\b(AT|SM)\b(?:\s+[A-Z]{1,4})?\s+(\d{1,3}(?:\s*[,e&/-]\s*\d{1,3})*)\b", re.I)

# Plantas: "Planta Koch 02 Tijucas" / "Planta Komprão 10 São João Batista" -> loja 2 / loja 10.
RE_PLANTA = re.compile(r"^\s*Planta\s+\S+\s+(\d{1,3})\b", re.I)

jar = CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
opener.addheaders = [("User-Agent", "consulta-planogramas/1.0")]


def abrir_sessao_publica():
    """Abre o link público para receber o cookie de visitante (somente leitura).

    O link de compartilhamento acompanha a pasta: se alguém renomear ou mover a pasta
    raiz (ou as pastas acima dela), o redirecionamento informa o caminho novo.
    """
    global RAIZ
    with opener.open(LINK_PUBLICO, timeout=60) as r:
        final = r.geturl()
        r.read()
    atual = urllib.parse.parse_qs(urllib.parse.urlparse(final).query).get("id", [""])[0]
    if atual.startswith(SITE + "/") and atual != RAIZ:
        print(f"Pasta raiz mudou de lugar: {RAIZ!r} -> {atual!r}. Usando o caminho novo.")
        RAIZ = atual


def listar(pasta):
    q = urllib.parse.quote(pasta.replace("'", "''"))
    url = (f"{HOST}{SITE}/_api/web/GetFolderByServerRelativeUrl('{q}')"
           "?$expand=Folders,Files,Files/ListItemAllFields&$select=ItemCount,Folders/Name,Folders/ServerRelativeUrl,"
           "Files/Name,Files/UniqueId,Files/TimeLastModified,Files/ListItemAllFields/Modified")
    req = urllib.request.Request(url, headers={"Accept": "application/json;odata=nometadata"})
    for tentativa in range(4):
        try:
            with opener.open(req, timeout=60) as r:
                return json.load(r)
        except Exception:
            if tentativa == 3:
                raise
            time.sleep(2 * (tentativa + 1))


def curto(uid):
    """Identificador estável do arquivo (não muda ao renomear ou mover), encurtado."""
    return hashlib.sha1(uid.lower().encode()).hexdigest()[:12]


def data_modificado(f):
    """Data de "Modificado" como o OneDrive mostra (data do conteúdo).

    Files/TimeLastModified muda quando alguém move ou reorganiza as pastas, então não serve.
    ListItemAllFields/Modified vem no horário do site (Costa Oeste dos EUA); converto para Brasília.
    """
    m = (f.get("ListItemAllFields") or {}).get("Modified")
    if m:
        try:
            dt = datetime.fromisoformat(m).replace(tzinfo=ZoneInfo("America/Los_Angeles"))
            return dt.astimezone(ZoneInfo("America/Sao_Paulo")).date().isoformat()
        except Exception:
            return m[:10]
    return f["TimeLastModified"][:10]


def lojas(nome):
    base = re.sub(r"\.pdf$", "", nome, flags=re.I)
    achados = list(RE_LOJA.finditer(base))
    if not achados:
        m = RE_PLANTA.match(base) if ALVO == "plantas" else None
        return [int(m.group(1))] if m else []
    return sorted({int(n) for n in re.findall(r"\d+", achados[-1].group(2))})


class ErroLink(Exception):
    """Falha de acesso ao link público do OneDrive."""


def salvar_status(ok, erro=""):
    """Grava docs/status.json só quando a situação muda, para o site avisar falhas do link."""
    try:
        with open(STATUS, encoding="utf-8") as f:
            anterior = json.load(f)
        if anterior.get("ok") == ok and anterior.get("erro") == erro:
            return
    except (OSError, ValueError):
        pass
    desde = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with open(STATUS, "w", encoding="utf-8") as f:
        json.dump({"ok": ok, "erro": erro, "desde": desde}, f, ensure_ascii=False)


def registrar_mudancas(anterior, pastas, itens):
    """Compara com a lista anterior (pelo identificador do arquivo) e grava o que foi movido ou renomeado."""
    velho = {i[4]: (anterior["pastas"][i[0]], i[1]) for i in anterior["itens"] if len(i) > 4}
    if not velho:
        return  # lista anterior sem identificadores: nada a comparar
    novo = {i[4]: (pastas[i[0]], i[1]) for i in itens}
    movidos = [(velho[u], novo[u]) for u in velho if u in novo and velho[u][0] != novo[u][0]]
    renomeados = [1 for u in velho if u in novo and velho[u][0] == novo[u][0] and velho[u][1] != novo[u][1]]
    removidos = sum(1 for u in velho if u not in novo)
    if not movidos and not renomeados:
        return
    pares = Counter((v[0], n[0]) for v, n in movidos if v[0] != n[0])
    evento = {
        "quando": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "arquivos_movidos": len(movidos), "arquivos_renomeados": len(renomeados), "arquivos_removidos": removidos,
        "pastas": [{"de": de or "/", "para": para or "/", "arquivos": q} for (de, para), q in pares.most_common(5)],
    }
    with open(MUDANCAS, "w", encoding="utf-8") as f:
        json.dump(evento, f, ensure_ascii=False)
    print(f"Mudança de estrutura: {len(movidos)} movidos, {len(renomeados)} renomeados, {removidos} removidos.")


def main():
    try:
        gerar()
    except ErroLink as e:
        salvar_status(False, str(e))
        sys.exit(f"Erro no link do OneDrive: {e} Índice mantido.")
    except urllib.error.HTTPError as e:
        if e.code == 404:
            salvar_status(False, "A pasta compartilhada não foi encontrada (apagada ou deixou de ser compartilhada).")
        else:
            salvar_status(False, "Não foi possível acessar a pasta do OneDrive.")
        sys.exit(f"Erro no link do OneDrive: {e!r}. Índice mantido.")
    except Exception as e:
        salvar_status(False, "Não foi possível acessar a pasta do OneDrive.")
        sys.exit(f"Erro no link do OneDrive: {e!r}. Índice mantido.")
    salvar_status(True)


def gerar():
    if not SHARE:
        raise ErroLink("Segredo " + SEGREDO + " não configurado no repositório.")
    try:
        abrir_sessao_publica()
    except Exception as e:
        raise ErroLink("O link público do OneDrive não abriu (pode ter sido removido ou expirado).") from e
    pastas, itens, divergentes = [], [], []

    def visitar(caminho):
        dados = listar(caminho)
        rel = caminho[len(RAIZ):].lstrip("/")
        visiveis = len(dados["Files"]) + len(dados["Folders"])
        if visiveis != dados["ItemCount"]:
            divergentes.append(f"{rel or '/'} ({visiveis}/{dados['ItemCount']})")
        pdfs = [f for f in dados["Files"] if f["Name"].lower().endswith(".pdf")]
        if pdfs:
            idx = len(pastas)
            pastas.append(rel)
            for f in pdfs:
                itens.append([idx, f["Name"], lojas(f["Name"]), data_modificado(f), curto(f["UniqueId"])])
        return [d["ServerRelativeUrl"] for d in dados["Folders"] if d["Name"] != "Forms"]

    fila = [RAIZ]
    with ThreadPoolExecutor(max_workers=16) as ex:
        while fila:
            fila = [p for filhos in ex.map(visitar, fila) for p in filhos]

    if not itens:
        raise ErroLink("Nenhum PDF encontrado pelo link público (o compartilhamento pode ter mudado).")

    # Ordem fixa, para o arquivo só mudar quando os PDFs mudarem.
    ordem = sorted(range(len(pastas)), key=lambda i: pastas[i])
    novo_idx = {antigo: novo for novo, antigo in enumerate(ordem)}
    pastas = [pastas[i] for i in ordem]
    itens = sorted(([novo_idx[i[0]], *i[1:]] for i in itens), key=lambda i: (i[0], i[1]))

    indice = {
        "gerado": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "host": HOST, "raiz": RAIZ, "share": SHARE,
        "pastas": pastas, "itens": itens,
    }
    os.makedirs(os.path.dirname(SAIDA), exist_ok=True)
    try:
        with open(SAIDA, encoding="utf-8") as f:
            anterior = json.load(f)
        if anterior.get("pastas") == pastas and anterior.get("itens") == itens:
            print(f"Sem mudanças: {len(itens)} PDFs.")
            return
        registrar_mudancas(anterior, pastas, itens)
    except (OSError, ValueError):
        pass
    with open(SAIDA, "w", encoding="utf-8") as f:
        json.dump(indice, f, ensure_ascii=False, separators=(",", ":"))
    sem_loja = sum(1 for i in itens if not i[2])
    print(f"{len(itens)} PDFs em {len(pastas)} pastas; {sem_loja} sem número de loja.")
    if divergentes:
        print(f"Atenção: {len(divergentes)} pastas com itens não visíveis pelo link público:")
        for d in sorted(divergentes)[:50]:
            print("  -", d)


if __name__ == "__main__":
    main()
