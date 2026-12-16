"""Gera docs/indice.json lendo a pasta pública de planogramas no OneDrive.

Somente leitura: faz apenas requisições GET pelo link público de visualização.
Nunca move, apaga, renomeia ou altera arquivos.
"""
import json
import os
import re
import sys
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from http.cookiejar import CookieJar

HOST = "https://kochhipermercado-my.sharepoint.com"
SITE = "/personal/gc_kochhipermercado_onmicrosoft_com"
RAIZ = SITE + "/Documents/DOCUMENTOS/One Drive/PDF Planogramas"
# Aceita só o código ou o link completo de compartilhamento.
SHARE = os.environ.get("SHARE_TOKEN", "").strip().split("?")[0].rstrip("/").split("/")[-1]
LINK_PUBLICO = f"{HOST}/:f:/g/personal/gc_kochhipermercado_onmicrosoft_com/{SHARE}"
SAIDA = os.path.join(os.path.dirname(__file__), "..", "docs", "indice.json")

RE_LOJA = re.compile(r"\b(AT|SM)\b(?:\s+[A-Z]{1,4})?\s+(\d{1,3}(?:\s*[,e&/-]\s*\d{1,3})*)\b", re.I)

jar = CookieJar()
opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
opener.addheaders = [("User-Agent", "consulta-planogramas/1.0")]


def abrir_sessao_publica():
    """Abre o link público para receber o cookie de visitante (somente leitura)."""
    with opener.open(LINK_PUBLICO, timeout=60) as r:
        r.read()


def listar(pasta):
    q = urllib.parse.quote(pasta.replace("'", "''"))
    url = (f"{HOST}{SITE}/_api/web/GetFolderByServerRelativeUrl('{q}')"
           "?$expand=Folders,Files&$select=ItemCount,Folders/Name,Folders/ServerRelativeUrl,"
           "Files/Name,Files/TimeLastModified")
    req = urllib.request.Request(url, headers={"Accept": "application/json;odata=nometadata"})
    for tentativa in range(4):
        try:
            with opener.open(req, timeout=60) as r:
                return json.load(r)
        except Exception:
            if tentativa == 3:
                raise
            time.sleep(2 * (tentativa + 1))


def lojas(nome):
    base = re.sub(r"\.pdf$", "", nome, flags=re.I)
    achados = list(RE_LOJA.finditer(base))
    if not achados:
        return []
    return sorted({int(n) for n in re.findall(r"\d+", achados[-1].group(2))})


def main():
    if not SHARE:
        sys.exit("Segredo PASTA_MASTER_ONEDRIVE não configurado no repositório. Índice mantido.")
    abrir_sessao_publica()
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
                itens.append([idx, f["Name"], lojas(f["Name"]), f["TimeLastModified"][:10]])
        return [d["ServerRelativeUrl"] for d in dados["Folders"] if d["Name"] != "Forms"]

    fila = [RAIZ]
    with ThreadPoolExecutor(max_workers=16) as ex:
        while fila:
            fila = [p for filhos in ex.map(visitar, fila) for p in filhos]

    if not itens:
        sys.exit("Nenhum PDF encontrado: link público pode ter mudado. Índice mantido.")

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
