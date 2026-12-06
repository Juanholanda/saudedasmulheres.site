"""Camada HTTP (respostas e erros da API), segurança do certificado e DANFSe."""
import json
import ssl
from datetime import date, datetime

import pytest

from conftest import SENHA_TESTE, gzip_b64, nfse_de_dps
from nfse_carimar import cli
from nfse_carimar.api import ClienteNFSe, ErroConexao
from nfse_carimar.assinatura import assinar, de_gzip_b64, serializar
from nfse_carimar.certificado import carregar_pfx
from nfse_carimar.danfse import gerar_danfse
from nfse_carimar.dps import FUSO_MANAUS, DadosNota, montar_dps
from nfse_carimar.erros import ErroAPI, extrair_erros
from nfse_carimar.util import ErroDados


class Resp:
    def __init__(self, status, corpo=None, texto="", url="https://x", content=b""):
        self.status_code, self._corpo, self.url = status, corpo, url
        self.text = texto or (json.dumps(corpo) if corpo is not None else "")
        self.content = content or self.text.encode()

    def json(self):
        if self._corpo is None:
            raise ValueError
        return self._corpo


class Sessao:
    def __init__(self, respostas):
        self.respostas, self.chamadas = list(respostas), []

    def request(self, metodo, url, **kw):
        self.chamadas.append((metodo, url, kw))
        r = self.respostas.pop(0)
        if isinstance(r, Exception):
            raise r
        return r


def _api(cfg, respostas):
    s = Sessao(respostas)
    return ClienteNFSe(cfg.ambiente("homologacao"), None, sessao=s), s


def test_post_nfse_envia_gzip_base64_e_le_resposta(cfg):
    nfse = b"<NFSe/>"
    api, s = _api(cfg, [Resp(201, {"chaveAcesso": "1" * 50, "idDps": "DPS1", "nfseXmlGZipB64": gzip_b64(nfse),
                                   "alertas": [{"codigo": "A1"}]})])
    r = api.emitir(b"<DPS/>")
    metodo, url, kw = s.chamadas[0]
    assert metodo == "POST" and url.endswith("/SefinNacional/nfse")
    assert de_gzip_b64(kw["json"]["dpsXmlGZipB64"]) == b"<DPS/>"
    assert r["chave"] == "1" * 50 and r["nfse_xml"] == nfse and r["alertas"]


@pytest.mark.parametrize("corpo", [
    {"erros": [{"Codigo": "E0718", "Descricao": "A assinatura deve ser feita...", "Complemento": None}]},
    {"Erros": [{"codigo": "E0718", "descricao": "A assinatura deve ser feita..."}]},
    {"erro": {"codigo": "E0718", "descricao": "A assinatura deve ser feita..."}},
])
def test_erro_da_api_em_varios_formatos(cfg, corpo):
    api, _ = _api(cfg, [Resp(400, corpo)])
    with pytest.raises(ErroAPI) as e:
        api.emitir(b"<DPS/>")
    assert e.value.codigos == ["E0718"] and e.value.bloqueante
    assert "A assinatura deve ser feita..." in e.value.mensagem()
    assert "procuração eletrônica" in e.value.mensagem()


def test_erro_500_na_emissao_e_incerto(cfg):
    api, _ = _api(cfg, [Resp(503, texto="Service Unavailable")])
    with pytest.raises(ErroConexao) as e:
        api.emitir(b"<DPS/>")
    assert e.value.incerto


def test_timeout_na_emissao_e_incerto(cfg):
    import requests

    api, _ = _api(cfg, [requests.exceptions.ReadTimeout()])
    with pytest.raises(ErroConexao) as e:
        api.emitir(b"<DPS/>")
    assert e.value.incerto


def test_head_e_get_dps(cfg):
    api, s = _api(cfg, [Resp(200), Resp(404), Resp(200, {"chaveAcesso": "9" * 50}), Resp(404)])
    assert api.existe_dps("DPSx") is True
    assert api.existe_dps("DPSx") is False
    assert api.chave_por_dps("DPSx") == "9" * 50
    assert api.chave_por_dps("DPSx") is None
    assert s.chamadas[0][0] == "HEAD" and s.chamadas[0][1].endswith("/dps/DPSx")


def test_erro_sem_json_mostra_http(cfg):
    api, _ = _api(cfg, [Resp(403, texto="<html>403 - Forbidden</html>")])
    with pytest.raises(ErroAPI) as e:
        api.consultar_nfse("1" * 50)
    assert "HTTP 403" in str(e.value)


def test_extrair_erros_vazio():
    assert extrair_erros(None) == [] and extrair_erros({"chaveAcesso": "x"}) == []


# ------------------------------------------------------------------ segurança

def test_contexto_tls_verifica_servidor(certificado):
    ctx = certificado.contexto_tls()
    assert ctx.verify_mode == ssl.CERT_REQUIRED and ctx.check_hostname is True


def test_senha_errada_nao_vaza(pfx_teste):
    with pytest.raises(ErroDados) as e:
        carregar_pfx(pfx_teste, "errada")
    assert "errada" not in str(e.value)


def test_cnpj_extraido_do_certificado(certificado):
    assert certificado.cnpj() == "11444777000161"
    assert certificado.resumo()["expirado"] is False


def test_pfx_dentro_do_projeto_e_recusado(cfg, monkeypatch):
    from nfse_carimar.config import RAIZ_PROJETO

    monkeypatch.setenv("CARIMAR_PFX_CAMINHO", str(RAIZ_PROJETO / "carimar.pfx"))
    with pytest.raises(ErroDados, match="fora"):
        cfg.caminho_pfx()


def test_sem_variavel_de_senha(cfg, monkeypatch):
    monkeypatch.delenv("CARIMAR_PFX_SENHA")
    with pytest.raises(ErroDados, match="CARIMAR_PFX_SENHA"):
        cfg.senha_pfx()


def test_cli_dry_run_nao_expoe_senha(cfg, tmp_path, capsys):
    pedido = tmp_path / "p.json"
    pedido.write_text(json.dumps({"notas": [{"tomador": "cliente-a"}]}), encoding="utf-8")
    rc = cli.main(["--config", str(cfg.caminho), "emitir-lote", "--cliente", "exemplo", "--pedido", str(pedido),
                   "--dry-run"])
    out = capsys.readouterr()
    assert rc == 0
    assert SENHA_TESTE not in out.out and SENHA_TESTE not in out.err
    assert json.loads(out.out)["notas"][0]["status"] == "dry_run"
    for arq in (tmp_path / "saida").rglob("*"):
        if arq.is_file():
            assert SENHA_TESTE.encode() not in arq.read_bytes()


def test_cli_producao_so_com_flag_explicita(cfg, tmp_path, capsys):
    cfg_txt = cfg.caminho.read_text() + "ambiente_padrao: producao\n"
    cfg.caminho.write_text(cfg_txt)
    pedido = tmp_path / "p.json"
    pedido.write_text(json.dumps({"notas": [{"tomador": "cliente-a"}]}), encoding="utf-8")
    rc = cli.main(["--config", str(cfg.caminho), "emitir-lote", "--cliente", "exemplo", "--pedido", str(pedido)])
    assert rc == 1 and "explícito" in capsys.readouterr().err


# ------------------------------------------------------------------ DANFSe

def _nfse(cfg, cliente, certificado, amb="homologacao"):
    nota = DadosNota(tomador=cliente.tomador("cliente-a"), valor="3000", competencia=date(2026, 12, 6),
                     descricao="PRESTAÇÃO DE SERVIÇO - " + "DESCRIÇÃO LONGA " * 40, n_dps=5,
                     dh_emi=datetime(2026, 12, 6, 9, tzinfo=FUSO_MANAUS))
    xml = serializar(assinar(montar_dps(cliente, cfg.ambiente(amb), nota, "T"), certificado))
    return nfse_de_dps(xml, 42)


def _texto_pdf(pdf: bytes) -> bytes:
    import shutil
    import subprocess

    if not shutil.which("pdftotext"):
        pytest.skip("pdftotext não instalado")
    return subprocess.run(["pdftotext", "-", "-"], input=pdf, capture_output=True, check=True).stdout


def test_danfse_homologacao_uma_pagina_com_aviso(cfg, cliente, certificado, tmp_path):
    pdf = gerar_danfse(_nfse(cfg, cliente, certificado), tmp_path / "d.pdf").read_bytes()
    assert pdf.startswith(b"%PDF") and pdf.count(b"/Type /Page\n") + pdf.count(b"/Type /Page ") == 1
    txt = _texto_pdf(pdf)
    assert b"SEM VALIDADE JUR" in txt and b"DANFSe v2.0" in txt and b"3.000,00" in txt


def test_danfse_producao_sem_aviso(cfg, cliente, certificado, tmp_path):
    txt = _texto_pdf(gerar_danfse(_nfse(cfg, cliente, certificado, "producao"), tmp_path / "d.pdf").read_bytes())
    assert b"SEM VALIDADE" not in txt
