# carimar-nfse

Emissão de NFS-e Nacional pela API oficial da Sefin Nacional, sem navegador. Faz a checagem de duplicidade, emite, baixa o XML, gera o DANFSe em PDF, salva tudo na pasta do cliente e imprime um resumo JSON com o texto pronto para o WhatsApp. O programa **não envia** nada por WhatsApp.

## Instalação

Requer Python 3.10 ou mais recente.

```bash
cd nfse-carimar
python -m venv .venv
.venv\Scripts\activate          # Windows  (Linux/macOS: source .venv/bin/activate)
pip install -e ".[dev]"
pytest                          # 58 testes; nenhum acessa a internet
```

## Configuração

1. Copie `config.exemplo.yaml` para `config.yaml`. Esse arquivo não é versionado.
2. Coloque o certificado A1 da Carimar (`.pfx`) **fora** desta pasta. O programa recusa um `.pfx` que esteja dentro do projeto. Informe o caminho em `certificado.caminho_pfx` ou na variável `CARIMAR_PFX_CAMINHO`.
3. A senha do certificado vem **só** da variável de ambiente `CARIMAR_PFX_SENHA`. Ela nunca entra em arquivo, log ou saída.

```powershell
# Windows (PowerShell), só na sessão atual:
$env:CARIMAR_PFX_SENHA = Read-Host "Senha do certificado"
```

```bash
# Linux/macOS, sem ecoar a senha na tela:
read -rs CARIMAR_PFX_SENHA && export CARIMAR_PFX_SENHA
```

4. Crie um arquivo por cliente em `clientes/<id>.yaml`, a partir de `clientes/exemplo.yaml`. A produção só funciona com `confirmado: true`.

| Variável | Uso |
|---|---|
| `CARIMAR_PFX_SENHA` | senha do .pfx (obrigatória) |
| `CARIMAR_PFX_CAMINHO` | caminho do .pfx (opcional; sobrepõe o config.yaml) |
| `CARIMAR_NFSE_CONFIG` | caminho de outro config.yaml (opcional) |

## Comandos

```bash
nfse testar-conexao                                  # Etapa 1: mTLS + parâmetros de Manaus (homologação)
nfse emitir-lote --cliente cliente-x --pedido pedidos/dez.json --dry-run
nfse emitir-lote --cliente cliente-x --pedido pedidos/dez.json
nfse emitir --cliente cliente-x --tomador tomador-a --valor 3000
nfse checar-duplicidade --cliente cliente-y --pedido pedidos/x.json
nfse consultar --dps-id DPS1302603...   |   nfse consultar --chave <50 dígitos>
nfse baixar --cliente cliente-x --chave <50 dígitos>
nfse importar-historico --cliente cliente-y --arquivo historicos/cliente-y.json
```

O ambiente padrão é a homologação. A produção exige `--ambiente producao`, e cada envio em produção exige `--confirmar <código>`, que aparece no resumo da primeira execução.

Saídas:
- produção: `saida/<cliente>/<AAAA-MM>/NFSe_<numero>_<tomador>.pdf` e `.xml`;
- homologação: mesma estrutura, dentro de `saida/_homologacao/`;
- registro das notas e da numeração das DPS: `registro/notas.json`.

Veja `skill/SKILL.md` para o formato do pedido, a saída JSON e as regras de duplicidade.

## Avisos

- Os YAMLs de clientes, os pedidos, as saídas e o registro ficam fora do git (`.gitignore`), porque têm CPF/CNPJ de tomadores.
- Os XSD oficiais ficam em `schemas/`. Veja `schemas/ORIGEM.md` para trocar de versão.
