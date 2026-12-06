# Origem dos esquemas XSD

Arquivos oficiais, copiados sem alteração de https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica

| Pasta | Arquivo de origem | Uso |
|---|---|---|
| `producao_restrita/` | `producao-restrita/esquemas-xsd-producao-restrita-20261124.zip` | Homologação (sefin.producaorestrita.nfse.gov.br) |
| `producao/` | `documentacao-atual/esquemas-xsd-v1.01-20260209.zip` (pasta `Schemas/1.01`) | Produção (sefin.nfse.gov.br) |

Diferença relevante entre os dois: no XSD de produção restrita, `finNFSe` fica em `infDPS`
(logo após `tpEmit`) e `indDest`/`dest` ficam em `infDPS` (após `toma`), ambos obrigatórios.
No XSD de produção atual, esses campos ficam dentro do grupo `IBSCBS`.
Quando a Receita publicar nova versão, baixe o zip, substitua a pasta e rode `pytest`.

## Correção aplicada em memória

O XSD de produção (20260209) define `TSSerieDPS` com o padrão `^0{0,4}\d{1,5}$`. Em XSD, `^` e `$`
não são âncoras, então nenhum valor real passa no validador local. Em `nfse_carimar/assinatura.py`
o programa troca, só em memória, por `0{0,4}\d{1,5}` (mesmo significado). Os arquivos aqui não são alterados.
