"""Geração e assinatura da DPS: XSD oficial, assinatura XMLDSig e regras do Anexo I."""
from datetime import date, datetime

import pytest
from lxml import etree

from nfse_carimar.assinatura import (ALG_C14N, ALG_ENVELOPED, ALG_RSA_SHA256, DS, assinar, de_gzip_b64,
                                     gzip_b64, serializar, validar_xsd, verificar_assinatura)
from nfse_carimar.dps import FUSO_MANAUS, NS, DadosNota, id_dps, montar_dps
from nfse_carimar.util import ErroDados

AGORA = datetime(2026, 12, 6, 10, 30, tzinfo=FUSO_MANAUS)


def _nota(cliente, **kw):
    base = dict(tomador=cliente.tomador("cliente-a"), valor="1000", competencia=date(2026, 12, 6),
                descricao="PRESTAÇÃO DE SERVIÇO - TESTE.", n_dps=7, dh_emi=AGORA)
    base.update(kw)
    return DadosNota(**base)


@pytest.mark.parametrize("amb_nome", ["homologacao", "producao"])
def test_dps_assinada_valida_no_xsd_oficial(cfg, cliente, certificado, amb_nome):
    amb = cfg.ambiente(amb_nome)
    raiz = montar_dps(cliente, amb, _nota(cliente), "Teste1")
    raiz = assinar(raiz, certificado)
    xml = serializar(raiz)
    assert validar_xsd(xml, amb.pasta_xsd) == []
    assert verificar_assinatura(etree.fromstring(xml)) is not None


def test_dps_com_ibscbs_e_piscofins_valida_nos_dois_leiautes(cfg, cliente, certificado):
    cliente.dados["prestador"]["regime"] = {"op_simp_nac": 1, "reg_esp_trib": 0}
    cliente.dados["servico"]["c_nbs"] = "109059000"
    cliente.dados["tributacao"].update({
        "p_aliq": 5.00, "tot_trib": {"p_fed": 11.33, "p_est": 0, "p_mun": 5},
        "pis_cofins": {"cst": "01", "p_aliq_pis": 0.65, "p_aliq_cofins": 3.00, "tp_ret": 0},
        "ibscbs": {"c_ind_op": "100301", "cst": "000", "c_class_trib": "000001"}})
    for nome in ("homologacao", "producao"):
        amb = cfg.ambiente(nome)
        raiz = montar_dps(cliente, amb, _nota(cliente, valor="2350.41"), "Teste1")
        raiz = assinar(raiz, certificado)
        assert validar_xsd(serializar(raiz), amb.pasta_xsd) == [], nome
        inf = raiz.find(f"{{{NS}}}infDPS")
        assert inf.findtext(f".//{{{NS}}}vPis") == "15.28"
        assert inf.findtext(f".//{{{NS}}}vCofins") == "70.51"


def test_finnfse_e_inddest_conforme_leiaute(cfg, cliente):
    pr = montar_dps(cliente, cfg.ambiente("homologacao"), _nota(cliente), "T")
    inf = pr.find(f"{{{NS}}}infDPS")
    tags = [etree.QName(e).localname for e in inf]
    assert tags.index("finNFSe") == tags.index("tpEmit") + 1
    assert tags.index("indDest") == tags.index("toma") + 1
    prod = montar_dps(cliente, cfg.ambiente("producao"), _nota(cliente), "T")
    assert prod.find(f"{{{NS}}}infDPS/{{{NS}}}finNFSe") is None


def test_id_dps_45_posicoes():
    ident = id_dps("1302603", "11222333000181", "1", 29)
    assert ident == "DPS130260321122233300018100001000000000000029"
    assert len(ident) == 45
    assert id_dps("1302603", "52998224725", "1", 1)[10] == "1"  # CPF -> tipo 1


def test_campos_do_prestador_quando_emitente_e_prestador(cfg, cliente):
    raiz = montar_dps(cliente, cfg.ambiente("homologacao"), _nota(cliente), "T")
    prest = raiz.find(f"{{{NS}}}infDPS/{{{NS}}}prest")
    assert prest.find(f"{{{NS}}}xNome") is None  # E0121
    assert prest.find(f"{{{NS}}}end") is None    # E0128
    assert raiz.findtext(f".//{{{NS}}}tpEmit") == "1"
    assert raiz.findtext(f".//{{{NS}}}tpAmb") == "2"
    assert raiz.findtext(f".//{{{NS}}}dhEmi") == "2026-12-06T10:30:00-04:00"


def test_assinatura_segue_padrao_e_sem_prefixos(cfg, cliente, certificado):
    raiz = montar_dps(cliente, cfg.ambiente("homologacao"), _nota(cliente), "T")
    raiz = assinar(raiz, certificado)
    xml = serializar(raiz).decode()
    assert "ds:" not in xml and "ns0:" not in xml  # E1228
    sig = raiz.find(f"{{{DS}}}Signature")
    assert sig.find(f".//{{{DS}}}SignatureMethod").get("Algorithm") == ALG_RSA_SHA256
    assert sig.find(f".//{{{DS}}}CanonicalizationMethod").get("Algorithm") == ALG_C14N
    algs = [t.get("Algorithm") for t in sig.iter(f"{{{DS}}}Transform")]
    assert algs == [ALG_ENVELOPED, ALG_C14N]
    ref = sig.find(f".//{{{DS}}}Reference").get("URI")
    assert ref == "#" + raiz.find(f"{{{NS}}}infDPS").get("Id")
    assert len(sig.findall(f".//{{{DS}}}X509Certificate")) == 1  # EndCertOnly


def test_assinatura_confere_com_biblioteca_independente(cfg, cliente, certificado):
    signxml = pytest.importorskip("signxml")
    from cryptography.hazmat.primitives import serialization

    raiz = montar_dps(cliente, cfg.ambiente("homologacao"), _nota(cliente), "T")
    raiz = assinar(raiz, certificado)
    pem = certificado.cert.public_bytes(serialization.Encoding.PEM)
    res = signxml.XMLVerifier().verify(serializar(raiz), x509_cert=pem,
                                       expect_config=signxml.SignatureConfiguration(require_x509=False))
    assert res.signed_xml is not None


def test_alteracao_apos_assinar_e_detectada(cfg, cliente, certificado):
    raiz = montar_dps(cliente, cfg.ambiente("homologacao"), _nota(cliente), "T")
    raiz = assinar(raiz, certificado)
    raiz.find(f".//{{{NS}}}vServ").text = "9999.00"
    with pytest.raises(ErroDados, match="DigestValue"):
        verificar_assinatura(raiz)


def test_gzip_base64_ida_e_volta():
    assert de_gzip_b64(gzip_b64(b"<DPS/>")) == b"<DPS/>"


def test_competencia_futura_rejeitada(cfg, cliente):
    with pytest.raises(ErroDados, match="E0015"):
        montar_dps(cliente, cfg.ambiente("homologacao"), _nota(cliente, competencia=date(2027, 1, 1)), "T")


def test_xsd_acusa_erro_de_leiaute(cfg, cliente):
    raiz = montar_dps(cliente, cfg.ambiente("homologacao"), _nota(cliente), "T")
    raiz.find(f".//{{{NS}}}cTribNac").text = "17.14.01"
    erros = validar_xsd(serializar(raiz), cfg.ambiente("homologacao").pasta_xsd)
    assert erros and "cTribNac" in erros[0]
