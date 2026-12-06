---
name: "nfse-api-carimar"
description: "Emitir NFS-e Nacional dos clientes da Carimar pela API da Sefin Nacional (sem navegador) com o comando `nfse`: checa duplicidade, emite, salva XML e DANFSe e devolve um JSON com os anexos e o texto do WhatsApp. Use quando Juan pedir para emitir notas de um cliente cadastrado em clientes/<id>.yaml."
---

# Emissão de NFS-e pela API (comando `nfse`)

Rodar sempre na pasta `nfse-carimar`, com `CARIMAR_PFX_SENHA` já definida pelo Juan. Nunca pedir, digitar ou exibir a senha.

## 1. Montar o pedido (JSON)

```json
{
  "competencia": "2026-12-06",
  "notas": [
    {"ref": "tomador-a-dez", "tomador": "tomador-a"},
    {"ref": "b1", "tomador": "tomador-b", "valor": 2000.00},
    {"ref": "pac1", "tomador": {"cpf": "52998224725", "nome": "NOME DO PACIENTE"}, "valor": "550,00",
     "descricao": "Atendimento odontopediátrico ao paciente ..."}
  ]
}
```

- `tomador`: apelido de um tomador fixo do YAML ou um objeto `{cpf|cnpj, nome, [endereco], [email]}`.
- `valor`: se faltar, o programa usa o `valor_padrao` do tomador. Aceita `3000`, `"3000.00"` ou `"3.000,00"`.
- `descricao`: se faltar, o programa usa o `descricao_modelo` do tomador ou do serviço. Variáveis disponíveis: `{vencimento}`, `{competencia}`, `{tomador}` e as que vierem em `"campos": {...}`.
- `competencia`: pode vir na nota ou no pedido. Se faltar nos dois, vale a data de hoje.
- `ref`: identificador curto da nota. É usado em `--liberar-duplicada`.

## 2. Executar

1. Validação local, sem envio: `nfse emitir-lote --cliente <id> --pedido <arq> --dry-run`. Gera e assina o XML, valida no XSD oficial e não envia nada.
2. Homologação: `nfse emitir-lote --cliente <id> --pedido <arq>`.
3. Produção, em duas fases:
   - `nfse emitir-lote --ambiente producao --cliente <id> --pedido <arq>`. Nada é enviado. O comando devolve o resumo, `codigo_confirmacao` e código de saída 3.
   - **Mostrar ao Juan** prestador, tomador, valor, competência e descrição de cada nota. Esperar o "ok".
   - Repetir o comando com `--confirmar <codigo_confirmacao>`. Se o pedido mudar, o código muda e o programa volta a pedir confirmação.

Códigos de saída: 0 tudo certo; 1 erro geral (o JSON traz `erro`); 2 alguma nota duplicada, com erro ou não enviada; 3 aguardando confirmação.

## 3. Saída JSON (stdout)

```json
{
  "cliente": "cliente-x", "ambiente": "producao", "codigo_confirmacao": "A1B2C3D4",
  "prestador": {"nome": "...", "cnpj": "..."},
  "interrompido": null,
  "notas": [
    {"ref": "tomador-a-dez", "status": "emitida", "numero": "30", "chave": "...", "valor": "3000.00",
     "tomador": "TOMADOR A LTDA", "competencia": "2026-12-06", "descricao": "...",
     "pdf": "C:/.../saida/cliente-x/2026-12/NFSe_30_TOMADOR A.pdf", "xml": "C:/.../NFSe_30_TOMADOR A.xml",
     "erro": null, "riscos_duplicidade": []}
  ],
  "whatsapp": {"contato": "Fulana", "numero": "+55...", "mensagem": "Segue a nota fiscal solicitada.",
               "anexos": ["C:/.../NFSe_30_TOMADOR A.pdf"]},
  "totais": {"emitida": 1, "duplicada": 0, "erro": 0, "aguardando_confirmacao": 0, "nao_enviada": 0, "dry_run": 0}
}
```

Valores de `status`: `emitida`, `duplicada`, `erro`, `nao_enviada` (o lote foi interrompido antes desta nota), `aguardando_confirmacao` e `dry_run`.

Texto do WhatsApp: com 1 nota emitida, "Segue a nota fiscal solicitada."; com mais de 1, "Seguem as notas fiscais solicitadas.". Notas duplicadas ou com erro não entram no texto nem em `anexos`. O envio pelo WhatsApp é feito por outra camada, sempre com o ok do Juan.

## 4. Regras de duplicidade

Antes de emitir, cada nota é comparada com o registro local (`registro/notas.json`) e com as notas anteriores do mesmo pedido. A nota é marcada como `duplicada` e **não é emitida** quando tem:
- mesmo tomador, mesmo valor e mesmo mês de competência; ou
- mesmo tomador e mesmo valor dentro de `duplicidade.janela_dias` (padrão 45); ou
- mesmo valor para outro tomador dentro da janela, se `mesmo_valor_qualquer_tomador: true`.

O programa também consulta o servidor (`HEAD /dps/{id}`): se já existir NFS-e para aquela DPS, a nota vira `duplicada`.

Se o envio anterior caiu no meio (timeout), a DPS fica pendente. Na execução seguinte o programa consulta `GET /dps/{id}` antes de qualquer emissão e registra a nota se ela tiver sido gerada. Ele nunca reenvia às cegas.

Quando houver `duplicada`: mostrar ao Juan os `riscos_duplicidade` (número, tomador, valor e datas da nota parecida). Só se ele confirmar, rodar de novo com `--liberar-duplicada <ref>`.

As notas emitidas pelo portal web não estão no registro. Para que contem na checagem, importe-as com `nfse importar-historico --cliente <id> --arquivo <json>`, uma lista de `{numero, tomador_doc, tomador_nome, valor, competencia, data_emissao}`.

## 5. Erros

- `E0718` (certificado sem representação/procuração) e erros de certificado (E0715-E0717, E1200-E1209): o lote para e `interrompido` informa o cliente, o CNPJ e a mensagem exata. **Não tentar contornar.** Avisar o Juan.
- Os demais erros (por exemplo E0700-E0713 e E0714) marcam só a nota afetada. As outras seguem.
- O texto de `erro` traz o código e a mensagem exata da API e, quando conhecida, uma orientação depois de "->".

## 6. Onde ficam os arquivos

- Produção: `saida/<cliente>/<AAAA-MM da competência>/NFSe_<numero>_<tomador>.pdf` e `.xml`.
- Homologação: `saida/_homologacao/<cliente>/...`. Dry-run: subpasta `dry-run/`.
- Clientes: `clientes/<id>.yaml` (CNPJ, IM, município, códigos de tributação, alíquota, tomadores fixos, WhatsApp, regras de duplicidade).
