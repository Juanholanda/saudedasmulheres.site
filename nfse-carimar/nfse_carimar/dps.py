"""Montagem do XML da DPS (Declaração de Prestação de Serviço), leiaute 1.01.

Fontes (gov.br/nfse, Documentação Técnica):
- XSD: schemas/producao_restrita (20261124) e schemas/producao (v1.01 20260209)
- Anexo I - SEFIN_ADN - DPS_NFSe, abas "LEIAUTE DPS_NFS-e 1.01" e "RN DPS_NFS-e 1.01"

A ordem dos elementos segue o XSD. As diferenças entre os dois leiautes estão
documentadas em schemas/ORIGEM.md e tratadas pelo parâmetro `leiaute`.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone

from lxml import etree

from .util import ErroDados, dec_xml, dinheiro, so_digitos

NS = "http://www.sped.fazenda.gov.br/nfse"
VERSAO = "1.01"
FUSO_MANAUS = timezone(timedelta(hours=-4))


@dataclass
class DadosNota:
    """Uma nota já resolvida (tomador, valores, descrição) pronta para virar DPS."""
    tomador: dict
    valor: object
    competencia: date
    descricao: str
    n_dps: int
    info_complementar: str | None = None
    dh_emi: datetime | None = None


def id_dps(c_loc_emi: str, cnpj_cpf: str, serie: str, n_dps: int) -> str:
    """'DPS' + cMun(7) + tpInsc(1) + inscrição(14) + série(5) + nDPS(15) = 45 posições."""
    doc = so_digitos(cnpj_cpf)
    tp_insc = "2" if len(doc) == 14 else "1"
    ident = (f"DPS{so_digitos(c_loc_emi):0>7}{tp_insc}{doc:0>14}"
             f"{int(serie):05d}{int(n_dps):015d}")
    assert len(ident) == 45, ident
    return ident


def _sub(pai, nome, texto=None):
    el = etree.SubElement(pai, f"{{{NS}}}{nome}")
    if texto is not None:
        el.text = str(texto)
    return el


def _opt(pai, nome, valor):
    if valor not in (None, ""):
        _sub(pai, nome, valor)


def _pessoa(pai, nome_grupo: str, t: dict, *, exige_nome: bool):
    g = _sub(pai, nome_grupo)
    _sub(g, t["tipo_doc"], t["doc"])
    _opt(g, "IM", t.get("im"))
    if t.get("nome") or exige_nome:
        _sub(g, "xNome", t["nome"].strip()[:300])
    end = t.get("endereco")
    if end:
        e = _sub(g, "end")
        en = _sub(e, "endNac")
        _sub(en, "cMun", so_digitos(end["municipio_ibge"]))
        _sub(en, "CEP", so_digitos(end["cep"]))
        _sub(e, "xLgr", end["logradouro"])
        _sub(e, "nro", end.get("numero") or "S/N")
        _opt(e, "xCpl", end.get("complemento"))
        _sub(e, "xBairro", end["bairro"])
    _opt(g, "fone", so_digitos(t.get("fone")) or None)
    _opt(g, "email", t.get("email"))
    return g


def montar_dps(cliente, ambiente, nota: DadosNota, ver_aplic: str) -> etree._Element:
    """Retorna o elemento <DPS> (sem assinatura)."""
    d = cliente.dados
    prest = d["prestador"]
    reg = prest["regime"]
    serv = d["servico"]
    trib = d["tributacao"]
    leiaute = ambiente.leiaute
    c_loc_emi = so_digitos(prest["municipio_ibge"])
    valor = dinheiro(nota.valor)
    if valor <= 0:
        raise ErroDados("O valor do serviço deve ser maior que zero.")
    if not nota.descricao or not nota.descricao.strip():
        raise ErroDados("A descrição do serviço é obrigatória.")
    if len(nota.descricao) > 2000:
        raise ErroDados("A descrição do serviço passa de 2000 caracteres.")

    dh = (nota.dh_emi or datetime.now(FUSO_MANAUS)).astimezone(FUSO_MANAUS).replace(microsecond=0)
    # E0015: competência <= data de emissão; E0008: emissão <= processamento.
    if nota.competencia > dh.date():
        raise ErroDados(f"Competência {nota.competencia} posterior à data de emissão {dh.date()} (regra E0015).")

    raiz = etree.Element(f"{{{NS}}}DPS", nsmap={None: NS})
    raiz.set("versao", VERSAO)
    inf = _sub(raiz, "infDPS")
    inf.set("Id", id_dps(c_loc_emi, cliente.cnpj, cliente.serie, nota.n_dps))

    _sub(inf, "tpAmb", ambiente.tp_amb)
    _sub(inf, "dhEmi", dh.isoformat())
    _sub(inf, "verAplic", ver_aplic)
    _sub(inf, "serie", str(int(cliente.serie)))
    _sub(inf, "nDPS", str(int(nota.n_dps)))
    _sub(inf, "dCompet", nota.competencia.isoformat())
    _sub(inf, "tpEmit", "1")  # 1 = Prestador
    if leiaute == "producao_restrita":
        _sub(inf, "finNFSe", "0")  # 0 = NFS-e regular
    _sub(inf, "cLocEmi", c_loc_emi)

    # Prestador: com tpEmit=1 não se informa xNome (E0121) nem end (E0128).
    p = _sub(inf, "prest")
    _sub(p, "CNPJ", cliente.cnpj)
    _opt(p, "IM", prest.get("im"))
    _opt(p, "fone", so_digitos(prest.get("fone")) or None)
    _opt(p, "email", prest.get("email"))
    rt = _sub(p, "regTrib")
    _sub(rt, "opSimpNac", reg["op_simp_nac"])
    if reg["op_simp_nac"] == 3:  # E0166 / E0162
        if reg.get("reg_ap_trib_sn") not in (1, 2, 3):
            raise ErroDados("prestador.regime.reg_ap_trib_sn é obrigatório para ME/EPP (1, 2 ou 3).")
        _sub(rt, "regApTribSN", reg["reg_ap_trib_sn"])
    _sub(rt, "regEspTrib", reg.get("reg_esp_trib", 0))

    _pessoa(inf, "toma", nota.tomador, exige_nome=True)

    ibscbs = trib.get("ibscbs")
    if leiaute == "producao_restrita":
        _sub(inf, "indDest", "0")  # 0 = destinatário é o próprio tomador

    # Serviço
    s = _sub(inf, "serv")
    lp = _sub(s, "locPrest")
    _sub(lp, "cLocPrestacao", so_digitos(serv.get("local_prestacao_ibge") or c_loc_emi))
    cs = _sub(s, "cServ")
    _sub(cs, "cTribNac", so_digitos(serv["c_trib_nac"]))
    _opt(cs, "cTribMun", so_digitos(serv.get("c_trib_mun")) or None)
    desc = nota.descricao.strip()
    if leiaute == "producao":
        _sub(cs, "xDescServ", desc)
        _opt(cs, "cNBS", so_digitos(serv.get("c_nbs")) or None)
    else:
        _opt(cs, "cNBS", so_digitos(serv.get("c_nbs")) or None)
        _sub(cs, "xDescServ", desc)
    if nota.info_complementar:
        ic = _sub(s, "infoCompl")
        _sub(ic, "xInfComp", nota.info_complementar.strip()[:2000])

    # Valores
    v = _sub(inf, "valores")
    vsp = _sub(v, "vServPrest")
    _sub(vsp, "vServ", dec_xml(valor))
    t = _sub(v, "trib")
    tm = _sub(t, "tribMun")
    _sub(tm, "tribISSQN", trib.get("trib_issqn", 1))
    _sub(tm, "tpRetISSQN", trib["tp_ret_issqn"])
    if trib.get("p_aliq") is not None:
        _sub(tm, "pAliq", dec_xml(trib["p_aliq"]))

    pc = trib.get("pis_cofins")
    ret_fed = trib.get("retencoes_federais") or {}
    if pc or ret_fed:
        tf = _sub(t, "tribFed")
        if pc:
            g = _sub(tf, "piscofins")
            _sub(g, "CST", str(pc["cst"]).zfill(2))
            if pc.get("p_aliq_pis") is not None:
                aliq_pis, aliq_cof = dinheiro(pc["p_aliq_pis"]), dinheiro(pc["p_aliq_cofins"])
                _sub(g, "vBCPisCofins", dec_xml(valor))
                _sub(g, "pAliqPis", dec_xml(aliq_pis))
                _sub(g, "pAliqCofins", dec_xml(aliq_cof))
                _sub(g, "vPis", dec_xml(valor * aliq_pis / 100))
                _sub(g, "vCofins", dec_xml(valor * aliq_cof / 100))
            _sub(g, "tpRetPisCofins", pc.get("tp_ret", 0))
        for campo, tag in (("cp", "vRetCP"), ("irrf", "vRetIRRF"), ("csll", "vRetCSLL")):
            if ret_fed.get(campo) is not None:
                _sub(tf, tag, dec_xml(ret_fed[campo]))

    tt = _sub(t, "totTrib")
    tot = trib["tot_trib"]
    if "p_tot_trib_sn" in tot:
        _sub(tt, "pTotTribSN", dec_xml(tot["p_tot_trib_sn"]))
    elif "p_fed" in tot:
        g = _sub(tt, "pTotTrib")
        _sub(g, "pTotTribFed", dec_xml(tot["p_fed"]))
        _sub(g, "pTotTribEst", dec_xml(tot.get("p_est", 0)))
        _sub(g, "pTotTribMun", dec_xml(tot.get("p_mun", 0)))
    elif "ind_tot_trib" in tot:
        _sub(tt, "indTotTrib", "0")
    else:
        raise ErroDados("tributacao.tot_trib deve ter p_tot_trib_sn, p_fed/p_est/p_mun ou ind_tot_trib.")

    # IBS/CBS (opcional por cliente; ver regras E0855/E1515/E1517 no Anexo I)
    if ibscbs:
        g = _sub(inf, "IBSCBS")
        if leiaute == "producao":
            _sub(g, "finNFSe", "0")
        _opt(g, "indFinal", ibscbs.get("ind_final"))
        _sub(g, "cIndOp", so_digitos(ibscbs["c_ind_op"]))
        if leiaute == "producao":
            _sub(g, "indDest", "0")
        gv = _sub(g, "valores")
        gt = _sub(gv, "trib")
        # produção restrita: trib/{CST, cClassTrib, gIBSCBS?}; produção: trib/gIBSCBS/{CST, cClassTrib}
        alvo = _sub(gt, "gIBSCBS") if leiaute == "producao" else gt
        _sub(alvo, "CST", str(ibscbs["cst"]).zfill(3))
        _sub(alvo, "cClassTrib", str(ibscbs["c_class_trib"]).zfill(6))
    return raiz
