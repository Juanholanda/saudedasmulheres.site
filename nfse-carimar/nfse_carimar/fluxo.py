"""Fluxo completo: pedido -> checagem de duplicidade -> emissão -> XML + DANFSe -> resumo JSON."""
from __future__ import annotations

import hashlib
import json
import time
from datetime import date, datetime
from pathlib import Path

from lxml import etree

from .api import ErroConexao
from .assinatura import assinar, serializar, validar_xsd
from .dps import FUSO_MANAUS, NS, DadosNota, id_dps, montar_dps
from .erros import ErroAPI
from .registro import Registro, riscos_duplicidade
from .util import ErroDados, add_meses, dinheiro, nome_arquivo_seguro, parse_data

MSG_UMA = "Segue a nota fiscal solicitada."
MSG_VARIAS = "Seguem as notas fiscais solicitadas."


# ---------------------------------------------------------------- pedido

def carregar_pedido(caminho: Path) -> dict:
    try:
        dados = json.loads(Path(caminho).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise ErroDados(f"Pedido não encontrado: {caminho}") from None
    except json.JSONDecodeError as e:
        raise ErroDados(f"Pedido com JSON inválido ({caminho}): linha {e.lineno}, {e.msg}") from None
    if not isinstance(dados.get("notas"), list) or not dados["notas"]:
        raise ErroDados("O pedido precisa de uma lista 'notas' com pelo menos uma nota.")
    return dados


class _Campos(dict):
    def __missing__(self, chave):
        raise ErroDados(f"O modelo de descrição usa {{{chave}}}, mas a nota não informa '{chave}'.")


def resolver_notas(cliente, pedido: dict, hoje: date) -> list[dict]:
    """Transforma o pedido em notas completas (tomador, valor, competência, descrição)."""
    notas = []
    serv = cliente.dados["servico"]
    for i, item in enumerate(pedido["notas"], start=1):
        ref = str(item.get("ref") or f"nota{i}")
        tomador = cliente.tomador(item.get("tomador"))
        valor = item.get("valor", tomador.get("valor_padrao"))
        if valor is None:
            raise ErroDados(f"{ref}: informe o valor (o tomador não tem valor_padrao).")
        competencia = parse_data(item.get("competencia") or pedido.get("competencia") or hoje)
        venc = item.get("vencimento")
        regra = tomador.get("vencimento")
        if not venc and regra:
            venc = add_meses(hoje, int(regra.get("meses_apos_emissao", 1)), int(regra["dia"]))
        campos = _Campos({k: v for k, v in (item.get("campos") or {}).items()})
        campos.setdefault("tomador", tomador["nome"])
        campos.setdefault("competencia", competencia.strftime("%m/%Y"))
        if venc:
            campos.setdefault("vencimento", parse_data(venc).strftime("%d/%m/%Y"))
        descricao = item.get("descricao")
        if not descricao:
            modelo = tomador.get("descricao_modelo") or serv.get("descricao_modelo")
            if not modelo:
                raise ErroDados(f"{ref}: informe 'descricao' (não há descricao_modelo no cliente/tomador).")
            descricao = modelo.format_map(campos)
        notas.append({
            "ref": ref,
            "tomador": tomador,
            "tomador_doc": tomador["doc"],
            "tomador_nome": tomador["nome"],
            "tomador_arquivo": tomador.get("nome_arquivo") or tomador.get("apelido") or tomador["nome"],
            "valor": dinheiro(valor),
            "competencia": competencia,
            "descricao": " ".join(descricao.split()),
            "info_complementar": item.get("info_complementar"),
            "vencimento": parse_data(venc).isoformat() if venc else None,
        })
    return notas


def codigo_confirmacao(cliente_id: str, ambiente: str, notas: list[dict], liberar=()) -> str:
    base = json.dumps([cliente_id, ambiente, sorted(liberar)] + [
        [n["ref"], n["tomador_doc"], str(n["valor"]), n["competencia"].isoformat(), n["descricao"]]
        for n in notas], ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(base.encode()).hexdigest()[:8].upper()


def mensagem_whatsapp(qtd_emitidas: int) -> str | None:
    if qtd_emitidas <= 0:
        return None
    return MSG_UMA if qtd_emitidas == 1 else MSG_VARIAS


def pasta_saida(cfg, ambiente, cliente_id: str, competencia: date) -> Path:
    base = cfg.pasta_saida if ambiente.producao else cfg.pasta_saida / "_homologacao"
    return base / cliente_id / competencia.strftime("%Y-%m")


def nome_base(numero: str, tomador: str) -> str:
    return nome_arquivo_seguro(f"NFSe_{numero}_{tomador}", max_len=120)


def dados_nfse(xml_nfse: bytes) -> dict:
    raiz = etree.fromstring(xml_nfse)
    inf = raiz.find(f"{{{NS}}}infNFSe")
    return {
        "chave": (inf.get("Id") or "")[3:],
        "numero": inf.findtext(f"{{{NS}}}nNFSe"),
        "data_processamento": inf.findtext(f"{{{NS}}}dhProc"),
    }


# ---------------------------------------------------------------- arquivos

def salvar_documentos(cfg, ambiente, cliente_id: str, nota: dict, xml_nfse: bytes, cliente_api,
                      gerar_pdf_local) -> dict:
    info = dados_nfse(xml_nfse)
    pasta = pasta_saida(cfg, ambiente, cliente_id, nota["competencia"])
    pasta.mkdir(parents=True, exist_ok=True)
    base = nome_base(info["numero"], nota["tomador_arquivo"])
    caminho_xml = pasta / f"{base}.xml"
    caminho_pdf = pasta / f"{base}.pdf"
    caminho_xml.write_bytes(xml_nfse)
    origem_pdf = "local_nt008"
    if cliente_api is not None:
        try:
            caminho_pdf.write_bytes(cliente_api.danfse(info["chave"]))
            origem_pdf = "api_adn"
        except (ErroAPI, ErroConexao):
            gerar_pdf_local(xml_nfse, caminho_pdf)
    else:
        gerar_pdf_local(xml_nfse, caminho_pdf)
    return {**info, "xml": str(caminho_xml.resolve()), "pdf": str(caminho_pdf.resolve()),
            "pdf_origem": origem_pdf}


# ---------------------------------------------------------------- lote

def processar_lote(cfg, cliente, ambiente, pedido: dict, *, certificado=None, cliente_api=None,
                   dry_run=False, codigo_confirmado: str | None = None, liberar: set | None = None,
                   agora: datetime | None = None, gerar_pdf_local=None) -> dict:
    """Executa o pedido. Retorna o resumo (dict) que vai para o stdout em JSON."""
    from .danfse import gerar_danfse

    gerar_pdf_local = gerar_pdf_local or gerar_danfse
    liberar = set(liberar or ())
    agora = (agora or datetime.now(FUSO_MANAUS)).astimezone(FUSO_MANAUS)
    hoje = agora.date()
    notas = resolver_notas(cliente, pedido, hoje)
    codigo = codigo_confirmacao(cliente.id, ambiente.nome, notas, liberar)
    resumo = {
        "cliente": cliente.id,
        "prestador": {"nome": cliente.nome, "cnpj": cliente.cnpj},
        "ambiente": ambiente.nome,
        "dry_run": dry_run,
        "codigo_confirmacao": codigo,
        "interrompido": None,
        "notas": [],
        "whatsapp": {"contato": cliente.whatsapp.get("contato"), "numero": cliente.whatsapp.get("numero"),
                     "mensagem": None, "anexos": []},
    }

    if ambiente.producao and not cliente.confirmado:
        raise ErroDados(f"{cliente.arquivo.name}: dados do cliente ainda não conferidos (confirmado: false). "
                        "Produção bloqueada.")

    with Registro.trava(cfg.arquivo_registro):
        reg = Registro(cfg.arquivo_registro)

        # 1) Resolver envios pendentes (ex.: queda de conexão no meio de um POST anterior).
        if cliente_api is not None and not dry_run:
            for pend in reg.pendentes(cliente.id, ambiente.nome):
                try:
                    chave = cliente_api.chave_por_dps(pend["id_dps"])
                except (ErroAPI, ErroConexao) as e:
                    raise ErroDados(f"Há envio pendente ({pend['id_dps']}) e não foi possível consultá-lo: {e}. "
                                    "Nada foi emitido.") from None
                if chave:
                    xml = cliente_api.consultar_nfse(chave)
                    pend.update(status="emitida", chave=chave, numero=dados_nfse(xml)["numero"])
                    nota_pend = {**pend, "competencia": parse_data(pend["competencia"]),
                                 "tomador_arquivo": pend.get("tomador_arquivo") or pend["tomador_nome"]}
                    pend.update({k: v for k, v in salvar_documentos(
                        cfg, ambiente, cliente.id, nota_pend, xml, cliente_api, gerar_pdf_local).items()
                        if k in ("xml", "pdf")})
                else:
                    pend["status"] = "nao_emitida"
                reg.salvar()

        # 2) Checagem de duplicidade (registro local + notas anteriores deste mesmo lote).
        existentes = reg.notas_cliente(cliente.id, ambiente.nome)
        planejadas = []
        for n in notas:
            motivos = riscos_duplicidade(
                {**n, "competencia": n["competencia"].isoformat()}, existentes + planejadas,
                cliente.duplicidade, hoje)
            n["riscos"] = motivos
            if not motivos or n["ref"] in liberar:
                planejadas.append({"ref": n["ref"], "tomador_doc": n["tomador_doc"], "tomador_nome": n["tomador_nome"],
                                   "valor": str(n["valor"]), "competencia": n["competencia"].isoformat(),
                                   "data_emissao": hoje.isoformat(), "status": "planejada"})

        a_emitir = [n for n in notas if not n["riscos"] or n["ref"] in liberar]

        # 3) Produção exige confirmação explícita do resumo exibido.
        precisa_confirmar = ambiente.producao and not dry_run and a_emitir and codigo_confirmado != codigo
        interromper = None

        for n in notas:
            item = {
                "ref": n["ref"], "status": None, "numero": None, "chave": None,
                "valor": f"{n['valor']:.2f}", "tomador": n["tomador_nome"], "tomador_doc": n["tomador_doc"],
                "competencia": n["competencia"].isoformat(), "descricao": n["descricao"],
                "pdf": None, "xml": None, "erro": None, "riscos_duplicidade": n["riscos"],
            }
            resumo["notas"].append(item)
            if n["riscos"] and n["ref"] not in liberar:
                item["status"] = "duplicada"
                item["erro"] = ("Risco de duplicidade: não emitida. Para emitir mesmo assim, confirme e rode de "
                                f"novo com --liberar-duplicada {n['ref']}.")
                continue
            if interromper:
                item["status"] = "nao_enviada"
                item["erro"] = f"Lote interrompido: {interromper}"
                continue
            if precisa_confirmar:
                item["status"] = "aguardando_confirmacao"
                continue

            # 4) Monta, assina e valida a DPS.
            n_dps = reg.proximo_numero(ambiente.nome, cliente.cnpj, cliente.serie)
            dados = DadosNota(tomador=n["tomador"], valor=n["valor"], competencia=n["competencia"],
                              descricao=n["descricao"], n_dps=n_dps, info_complementar=n["info_complementar"],
                              dh_emi=agora)
            try:
                raiz = montar_dps(cliente, ambiente, dados, cfg.ver_aplic)
                if certificado is not None:
                    raiz = assinar(raiz, certificado)
                xml = serializar(raiz)
                erros_xsd = validar_xsd(xml, ambiente.pasta_xsd)
            except ErroDados as e:
                item.update(status="erro", erro=str(e))
                continue
            ident = id_dps(cliente.dados["prestador"]["municipio_ibge"], cliente.cnpj, cliente.serie, n_dps)
            item["id_dps"] = ident
            if erros_xsd:
                item.update(status="erro", erro="XML não passou no XSD oficial: " + "; ".join(erros_xsd[:5]))
                continue
            if dry_run:
                pasta = pasta_saida(cfg, ambiente, cliente.id, n["competencia"]) / "dry-run"
                pasta.mkdir(parents=True, exist_ok=True)
                arq = pasta / f"{nome_arquivo_seguro('DPS_' + ident + '_' + n['tomador_arquivo'], 120)}.xml"
                arq.write_bytes(xml)
                item.update(status="dry_run", xml=str(arq.resolve()),
                            assinado=certificado is not None)
                continue

            # 5) Confirmação no servidor: a DPS já existe?
            try:
                if cliente_api.existe_dps(ident):
                    item.update(status="duplicada", erro=(
                        f"Já existe NFS-e para a DPS {ident}. Pode ser emissão anterior não registrada: "
                        f"rode 'nfse consultar --cliente {cliente.id} --dps-id {ident}'."))
                    reg.ajustar_sequencia(ambiente.nome, cliente.cnpj, cliente.serie, n_dps)
                    reg.salvar()
                    continue
            except (ErroAPI, ErroConexao) as e:
                item.update(status="erro", erro=f"Falha ao checar a DPS no servidor: {e}")
                interromper = interromper or "falha de comunicação"
                continue

            # 6) Envio. O registro é gravado ANTES do POST para recuperar quedas de conexão.
            entrada = reg.adicionar({
                "cliente": cliente.id, "ambiente": ambiente.nome, "cnpj_prestador": cliente.cnpj,
                "serie": cliente.serie, "n_dps": n_dps, "id_dps": ident, "ref": n["ref"],
                "tomador_doc": n["tomador_doc"], "tomador_nome": n["tomador_nome"],
                "tomador_arquivo": n["tomador_arquivo"], "valor": f"{n['valor']:.2f}",
                "competencia": n["competencia"].isoformat(), "descricao": n["descricao"],
                "data_emissao": hoje.isoformat(), "status": "enviando",
            })
            reg.salvar()
            try:
                ret = cliente_api.emitir(xml)
                xml_nfse = ret["nfse_xml"] or cliente_api.consultar_nfse(ret["chave"])
            except ErroAPI as e:
                entrada.update(status="rejeitada", erro=e.mensagem(), codigos=e.codigos)
                reg.salvar()
                item.update(status="erro", erro=e.mensagem(), codigos_erro=e.codigos)
                if e.bloqueante:
                    interromper = (f"erro {', '.join(e.codigos)} no cliente {cliente.id} "
                                   f"(CNPJ {cliente.cnpj}): {e.mensagem()}")
                    resumo["interrompido"] = interromper
                continue
            except ErroConexao as e:
                chave = _recuperar(cliente_api, ident) if e.incerto else None
                if not chave:
                    entrada["status"] = "incerta" if e.incerto else "nao_emitida"
                    reg.salvar()
                    item.update(status="erro", erro=(f"{e} Situação {'INCERTA' if e.incerto else 'não emitida'}"
                                                     f" da DPS {ident}; nada será reenviado automaticamente."))
                    interromper = interromper or str(e)
                    resumo["interrompido"] = interromper
                    continue
                ret = {"chave": chave, "alertas": []}
                xml_nfse = cliente_api.consultar_nfse(chave)

            docs = salvar_documentos(cfg, ambiente, cliente.id, n, xml_nfse, cliente_api, gerar_pdf_local)
            entrada.update(status="emitida", chave=docs["chave"], numero=docs["numero"],
                           xml=docs["xml"], pdf=docs["pdf"])
            reg.salvar()
            item.update(status="emitida", numero=docs["numero"], chave=docs["chave"], xml=docs["xml"],
                        pdf=docs["pdf"], pdf_origem=docs["pdf_origem"], alertas=ret.get("alertas") or [])

    emitidas = [i for i in resumo["notas"] if i["status"] == "emitida"]
    resumo["whatsapp"]["mensagem"] = mensagem_whatsapp(len(emitidas))
    resumo["whatsapp"]["anexos"] = [i["pdf"] for i in emitidas]
    resumo["totais"] = {s: sum(1 for i in resumo["notas"] if i["status"] == s)
                        for s in ("emitida", "duplicada", "erro", "aguardando_confirmacao", "nao_enviada", "dry_run")}
    if any(i["status"] == "aguardando_confirmacao" for i in resumo["notas"]):
        resumo["acao_necessaria"] = (
            "PRODUÇÃO: confira prestador, tomador, valor, competência e descrição acima. Para emitir, rode o "
            f"mesmo comando com --confirmar {codigo}.")
    return resumo


def _recuperar(cliente_api, ident: str, tentativas: int = 3) -> str | None:
    for i in range(tentativas):
        try:
            chave = cliente_api.chave_por_dps(ident)
            if chave:
                return chave
        except (ErroAPI, ErroConexao):
            pass
        time.sleep(2 * (i + 1))
    return None
