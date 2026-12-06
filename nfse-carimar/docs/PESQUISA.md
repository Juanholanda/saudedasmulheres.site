# Pesquisa na documentação oficial (06/12/2026)

Fonte: https://www.gov.br/nfse/pt-br/biblioteca/documentacao-tecnica

| Documento | Versão lida |
|---|---|
| Manual dos Contribuintes – Emissor Público Nacional API | v1.0, 17/03/2025 |
| Manual dos Contribuintes – APIs do ADN | v1.1, 03/11/2026 |
| Anexo I – SEFIN_ADN – DPS_NFSe (produção restrita) | v1.01, 24/11/2026 |
| Anexo I – SEFIN_ADN – DPS_NFSe (produção) | v1.01, 09/02/2026 |
| Esquemas XSD (produção restrita) | 24/11/2026 |
| Esquemas XSD (produção) | v1.01, 09/02/2026 |
| NT SE/CGNFS-e 008 – DANFSe | v1.02, 14/07/2026 |
| Guia para utilização das APIs (NFS-e Via), item 1.1.7 | v1.02 |

## Confirmado na documentação

- **Endpoints da Sefin** (Manual dos Contribuintes, item 1): `POST /nfse`, `GET /nfse/{chave}`, `GET` e `HEAD /dps/{id}`, `GET /parametros_municipais/{cod}/convenio`. O `HEAD /dps/{id}` aceita qualquer certificado válido. O `GET /dps/{id}` só devolve a chave se o certificado for de um ator da nota (prestador, tomador ou intermediário).
- **Id da DPS** (Anexo I e XSD `TSIdDPS`): "DPS" + município (7) + tipo de inscrição (1) + CNPJ/CPF (14) + série (5) + número (15), total de 45 posições.
- **Série** (Anexo I, campo `serie`, regra E0010): 1 a 49999 para aplicativo próprio. O Emissor Web usa 70000 a 79999.
- **Certificado de terceiro (regra E0718)**: a DPS deve ser assinada pelo emitente ou por quem tenha representação válida. Quando uma PJ (Carimar) assina por outra PJ (cliente), o sistema verifica primeiro o CNPJ base e depois a procuração ativa no sistema de procurações. Sem representação, a DPS é rejeitada com E0718. O certificado de transmissão (mTLS) só passa pelas validações técnicas E1200 a E1209 (validade, cadeia ICP-Brasil, LCR, uso "Autenticação Cliente", CNPJ/CPF no certificado). Nenhuma regra exige que ele seja do prestador.
- **Procurações na API ADN**: consultar documentos de outro contribuinte exige procuração cadastrada pelo outorgante no Portal de Serviços da RFB. Sem ela, o erro é E2245.
- **DANFSe**: a NT 008 diz que a API de geração do DANFSe (`adn.nfse.gov.br/danfse`) seria suspensa em 03/08/2026 e que o DANFSe deve ser gerado pelo sistema emissor, seguindo o leiaute da NT.
- **IBS/CBS** (Anexo I de produção restrita, regra E0855): o grupo é obrigatório a partir da competência 01/10/2026.
- **Assinatura**: o padrão vem do guia NFS-e Via, que é do mesmo Sistema Nacional. É XMLDSig enveloped, RSA-SHA256, digest SHA-256, transformações enveloped + C14N 1.0, só o certificado final. O XML não pode ter prefixos de namespace (regra E1228).

## Suposições a confirmar em homologação

1. O Swagger da Sefin e do ADN só abre com o certificado (HTTP 403 ou handshake recusado sem ele). Os nomes JSON `dpsXmlGZipB64`, `chaveAcesso`, `nfseXmlGZipB64` e `erros[].Codigo/Descricao` vêm da biblioteca pynfse-nacional e ainda precisam ser conferidos no Swagger.
2. O caminho dos parâmetros municipais: o manual fala em `/parametros_municipais/...` na Sefin, e a página de APIs lista `adn.../parametrizacao`. O programa tenta os dois e informa qual respondeu.
3. Se `adn.../danfse/{chave}` ainda responde. Se não responder, o programa gera o PDF localmente.
4. Se a procuração 00233 basta para a regra E0718, ou seja, se a Carimar pode assinar pelos clientes. Ainda não testado.
5. Os algoritmos de assinatura na Sefin Nacional. O guia oficial é do NFS-e Via; uma rejeição E0714 indicaria diferença.
6. Se a produção já exige IBS/CBS (E0855). As notas de out-dez/2026 emitidas pelo portal saíram sem IBS/CBS para clientes do Simples Nacional.

## pynfse-nacional 0.9.5 (revisada, não usada)

Foi usada só como referência dos nomes de campos JSON. Pontos divergentes:
- assina com `xml-exc-c14n#WithComments`, diferente do C14N 1.0 do guia oficial;
- deriva a URL do DANFSe trocando "sefin." por "adn." na URL da Sefin;
- não trata a regra de leiaute diferente entre produção e produção restrita.

## Divergências entre os XSD

| Campo | Produção restrita (24/11/2026) | Produção (09/02/2026) |
|---|---|---|
| `finNFSe` | em `infDPS`, após `tpEmit` | dentro de `IBSCBS` |
| `indDest`/`dest` | em `infDPS`, após `toma` | dentro de `IBSCBS` |
| `xDescServ` | depois de `cNBS` | antes de `cNBS` |
| `CST`/`cClassTrib` | em `IBSCBS/valores/trib` | em `IBSCBS/valores/trib/gIBSCBS` |
| padrão de `serie` | correto | `^0{0,4}\d{1,5}$` (não funciona em XSD; corrigido em memória) |
