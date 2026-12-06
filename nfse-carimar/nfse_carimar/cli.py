"""Linha de comando `nfse`.

Saída: JSON no stdout (para outra camada consumir); mensagens para pessoas no stderr.
Códigos de saída: 0 ok | 1 erro geral | 2 alguma nota com erro ou duplicada |
3 produção aguardando confirmação.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .api import ClienteNFSe, ErroConexao
from .certificado import carregar_pfx
from .config import carregar_cliente, carregar_config
from .erros import ErroAPI
from .fluxo import carregar_pedido, processar_lote, resolver_notas, salvar_documentos
from .registro import Registro, riscos_duplicidade
from .util import ErroDados, MANAUS_IBGE, documento, parse_data


def _saida(obj) -> None:
    print(json.dumps(obj, ensure_ascii=False, indent=2, default=str))


def _aviso(msg: str) -> None:
    print(msg, file=sys.stderr)


def _ambiente(cfg, args):
    nome = args.ambiente or cfg.ambiente_padrao
    if nome == "producao" and args.ambiente != "producao":
        raise ErroDados("Produção só com --ambiente producao explícito na linha de comando.")
    return cfg.ambiente(nome)


def _certificado(cfg):
    return carregar_pfx(cfg.caminho_pfx(), cfg.senha_pfx())


def _api(cfg, amb, cert):
    return ClienteNFSe(amb, cert)


# ------------------------------------------------------------------ comandos

def cmd_testar_conexao(cfg, args):
    amb = _ambiente(cfg, args)
    cert = _certificado(cfg)
    api = _api(cfg, amb, cert)
    resultado = {"ambiente": amb.nome, "sefin": amb.sefin, "certificado": cert.resumo()}
    mun = args.municipio or MANAUS_IBGE
    resultado["parametros_convenio"] = api.parametros_convenio(mun)
    if args.servico:
        resultado["parametros_servico"] = api.parametros_servico(mun, args.servico)
    _saida(resultado)
    return 0


def cmd_parametros(cfg, args):
    return cmd_testar_conexao(cfg, args)


def _executar_lote(cfg, args, pedido):
    amb = _ambiente(cfg, args)
    cliente = carregar_cliente(cfg, args.cliente)
    if not cliente.confirmado:
        _aviso(f"ATENÇÃO: {cliente.arquivo.name} ainda está com 'confirmado: false'.")
    cert = None
    api = None
    if args.dry_run:
        try:
            cert = _certificado(cfg)
        except ErroDados as e:
            _aviso(f"Dry-run sem assinatura ({e}).")
    else:
        cert = _certificado(cfg)
        api = _api(cfg, amb, cert)
    resumo = processar_lote(cfg, cliente, amb, pedido, certificado=cert, cliente_api=api,
                            dry_run=args.dry_run, codigo_confirmado=args.confirmar,
                            liberar=set(args.liberar_duplicada or []))
    _saida(resumo)
    if resumo.get("acao_necessaria"):
        _aviso(resumo["acao_necessaria"])
        return 3
    if resumo["interrompido"]:
        _aviso(f"LOTE INTERROMPIDO: {resumo['interrompido']}")
    ruins = [n for n in resumo["notas"] if n["status"] in ("erro", "duplicada", "nao_enviada")]
    return 2 if ruins else 0


def cmd_emitir_lote(cfg, args):
    return _executar_lote(cfg, args, carregar_pedido(Path(args.pedido)))


def cmd_emitir(cfg, args):
    nota = {"ref": args.ref or "nota1", "valor": args.valor}
    if args.tomador:
        nota["tomador"] = args.tomador
    elif args.tomador_doc:
        tipo, num = documento(args.tomador_doc)
        if not args.tomador_nome:
            raise ErroDados("Informe --tomador-nome junto com --tomador-doc.")
        nota["tomador"] = {tipo.lower(): num, "nome": args.tomador_nome}
    else:
        raise ErroDados("Informe --tomador (apelido cadastrado) ou --tomador-doc/--tomador-nome.")
    for campo in ("descricao", "competencia", "vencimento"):
        if getattr(args, campo):
            nota[campo] = getattr(args, campo)
    return _executar_lote(cfg, args, {"notas": [nota]})


def cmd_checar_duplicidade(cfg, args):
    amb = _ambiente(cfg, args)
    cliente = carregar_cliente(cfg, args.cliente)
    from datetime import date

    hoje = date.today()
    notas = resolver_notas(cliente, carregar_pedido(Path(args.pedido)), hoje)
    reg = Registro(cfg.arquivo_registro)
    existentes = reg.notas_cliente(cliente.id, amb.nome)
    saida, planejadas = [], []
    for n in notas:
        riscos = riscos_duplicidade({**n, "competencia": n["competencia"].isoformat()},
                                    existentes + planejadas, cliente.duplicidade, hoje)
        saida.append({"ref": n["ref"], "tomador": n["tomador_nome"], "valor": f"{n['valor']:.2f}",
                      "competencia": n["competencia"].isoformat(), "risco": bool(riscos), "motivos": riscos})
        if not riscos:
            planejadas.append({"tomador_doc": n["tomador_doc"], "tomador_nome": n["tomador_nome"],
                               "valor": str(n["valor"]), "competencia": n["competencia"].isoformat(),
                               "data_emissao": hoje.isoformat(), "status": "planejada", "ref": n["ref"]})
    pend = reg.pendentes(cliente.id, amb.nome)
    _saida({"cliente": cliente.id, "ambiente": amb.nome, "notas": saida,
            "envios_pendentes": [p["id_dps"] for p in pend]})
    return 2 if any(s["risco"] for s in saida) or pend else 0


def cmd_consultar(cfg, args):
    amb = _ambiente(cfg, args)
    api = _api(cfg, amb, _certificado(cfg))
    res = {"ambiente": amb.nome}
    if args.dps_id:
        res["dps_id"] = args.dps_id
        res["existe_nfse"] = api.existe_dps(args.dps_id)
        res["chave"] = api.chave_por_dps(args.dps_id) if res["existe_nfse"] else None
    if args.chave or res.get("chave"):
        from .fluxo import dados_nfse

        xml = api.consultar_nfse(args.chave or res["chave"])
        res.update(dados_nfse(xml))
    _saida(res)
    return 0


def cmd_baixar(cfg, args):
    amb = _ambiente(cfg, args)
    cliente = carregar_cliente(cfg, args.cliente)
    api = _api(cfg, amb, _certificado(cfg))
    from .danfse import gerar_danfse
    from .dps import NS
    from lxml import etree

    xml = api.consultar_nfse(args.chave)
    dps = etree.fromstring(xml).find(f".//{{{NS}}}infDPS")
    nota = {"competencia": parse_data(dps.findtext(f"{{{NS}}}dCompet")),
            "tomador_arquivo": args.tomador_nome or dps.findtext(f"{{{NS}}}toma/{{{NS}}}xNome") or "TOMADOR"}
    _saida(salvar_documentos(cfg, amb, cliente.id, nota, xml, api, gerar_danfse))
    return 0


def cmd_validar_cliente(cfg, args):
    cliente = carregar_cliente(cfg, args.cliente)
    _saida({"cliente": cliente.id, "arquivo": str(cliente.arquivo), "confirmado": cliente.confirmado,
            "tomadores": list((cliente.dados.get("tomadores") or {}).keys()), "ok": True})
    return 0


def cmd_importar_historico(cfg, args):
    """Importa notas já emitidas fora do programa (ex.: Emissor Nacional web) para a checagem."""
    amb = _ambiente(cfg, args)
    cliente = carregar_cliente(cfg, args.cliente)
    itens = json.loads(Path(args.arquivo).read_text(encoding="utf-8"))
    with Registro.trava(cfg.arquivo_registro):
        reg = Registro(cfg.arquivo_registro)
        novos = 0
        for it in itens:
            tipo, num = documento(it["tomador_doc"])
            ja = any(n.get("numero") == str(it["numero"]) and n.get("cliente") == cliente.id
                     and n.get("ambiente") == amb.nome for n in reg.dados["notas"])
            if ja:
                continue
            reg.adicionar({"cliente": cliente.id, "ambiente": amb.nome, "cnpj_prestador": cliente.cnpj,
                           "numero": str(it["numero"]), "tomador_doc": num,
                           "tomador_nome": it.get("tomador_nome", ""), "valor": str(it["valor"]),
                           "competencia": parse_data(it["competencia"]).isoformat(),
                           "data_emissao": parse_data(it.get("data_emissao") or it["competencia"]).isoformat(),
                           "status": "importada", "ignorar_duplicidade": bool(it.get("ignorar_duplicidade")),
                           "origem": "importacao"})
            novos += 1
        reg.salvar()
    _saida({"cliente": cliente.id, "importadas": novos})
    return 0


# ------------------------------------------------------------------ parser

def montar_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="nfse", description="Emissão de NFS-e Nacional (API Sefin) - Carimar")
    p.add_argument("--config", help="caminho do config.yaml (padrão: ./config.yaml)")
    sub = p.add_subparsers(dest="comando", required=True)

    def base(sp, cliente=True):
        sp.add_argument("--ambiente", choices=["homologacao", "producao"])
        if cliente:
            sp.add_argument("--cliente", required=True, help="id do cliente (nome do arquivo em clientes/)")
        return sp

    s = base(sub.add_parser("testar-conexao", help="Etapa 1: mTLS + parâmetros municipais"), cliente=False)
    s.add_argument("--municipio", help="código IBGE (padrão: Manaus 1302603)")
    s.add_argument("--servico", help="código de tributação nacional (6 dígitos) para consultar alíquota")
    s.set_defaults(func=cmd_testar_conexao)

    s = base(sub.add_parser("parametros", help="consulta parâmetros municipais"), cliente=False)
    s.add_argument("--municipio")
    s.add_argument("--servico")
    s.set_defaults(func=cmd_parametros)

    for nome, func, ajuda in (("emitir-lote", cmd_emitir_lote, "emite todas as notas de um pedido JSON"),
                              ("emitir", cmd_emitir, "emite uma nota")):
        s = base(sub.add_parser(nome, help=ajuda))
        if nome == "emitir-lote":
            s.add_argument("--pedido", required=True)
        else:
            s.add_argument("--tomador", help="apelido de tomador cadastrado no YAML")
            s.add_argument("--tomador-doc")
            s.add_argument("--tomador-nome")
            s.add_argument("--valor", required=True)
            s.add_argument("--descricao")
            s.add_argument("--competencia")
            s.add_argument("--vencimento")
            s.add_argument("--ref")
        s.add_argument("--dry-run", action="store_true", help="gera, assina e valida no XSD; não envia")
        s.add_argument("--confirmar", metavar="CODIGO", help="código de confirmação exibido (produção)")
        s.add_argument("--liberar-duplicada", action="append", metavar="REF",
                       help="emite a nota REF mesmo com risco de duplicidade (após conferência)")
        s.set_defaults(func=func)

    s = base(sub.add_parser("checar-duplicidade", help="só checa o pedido contra o registro local"))
    s.add_argument("--pedido", required=True)
    s.set_defaults(func=cmd_checar_duplicidade)

    s = base(sub.add_parser("consultar", help="consulta por chave ou Id da DPS"), cliente=False)
    s.add_argument("--chave")
    s.add_argument("--dps-id")
    s.set_defaults(func=cmd_consultar)

    s = base(sub.add_parser("baixar", help="baixa XML e DANFSe de uma NFS-e"))
    s.add_argument("--chave", required=True)
    s.add_argument("--tomador-nome", help="nome usado no arquivo (padrão: nome do tomador no XML)")
    s.set_defaults(func=cmd_baixar)

    s = base(sub.add_parser("validar-cliente", help="confere o YAML do cliente"))
    s.set_defaults(func=cmd_validar_cliente)

    s = base(sub.add_parser("importar-historico", help="importa notas emitidas fora do programa"))
    s.add_argument("--arquivo", required=True)
    s.set_defaults(func=cmd_importar_historico)
    return p


def main(argv=None) -> int:
    args = montar_parser().parse_args(argv)
    try:
        cfg = carregar_config(args.config)
        return args.func(cfg, args)
    except ErroAPI as e:
        _saida({"erro": e.como_dict()})
        _aviso(f"ERRO DA API: {e.mensagem()}")
        return 1
    except (ErroDados, ErroConexao, RuntimeError) as e:
        _saida({"erro": {"mensagem": str(e)}})
        _aviso(f"ERRO: {e}")
        return 1


if __name__ == "__main__":
    sys.exit(main())
