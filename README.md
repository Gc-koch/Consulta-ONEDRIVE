# Consulta de Planogramas

Página onde a pessoa informa a loja, escolhe negócio, categoria e subcategoria, e abre o PDF do planograma.

## Como funciona
- `scripts/atualizar_indice.py` lê a pasta pública "PDF Planogramas" do OneDrive pelo link de visualização e gera `docs/indice.json`.
- A automação `.github/workflows/atualizar-indice.yml` roda esse script a cada hora (8h às 19h, seg a sex) ou quando alguém clica em "Run workflow".
- O GitHub Pages publica a pasta `docs/`.

## Regras
- Somente leitura: o script só faz requisições GET pelo link público. Nunca move, apaga, renomeia ou altera arquivos do OneDrive.
- O número da loja vem do final do nome do arquivo, depois de `AT` ou `SM` (ex.: `Acessórios Limpeza 01 AT 12` é da loja 12; `AT 56,69` vale para as lojas 56 e 69).
