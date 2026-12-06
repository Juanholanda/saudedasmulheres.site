"""Fixtures: certificado de TESTE autoassinado (imita o leiaute ICP-Brasil), config e API falsa."""
from __future__ import annotations

import base64
import gzip
import json
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID
from lxml import etree

from nfse_carimar.certificado import carregar_pfx
from nfse_carimar.config import RAIZ_PROJETO, carregar_cliente, carregar_config
from nfse_carimar.dps import NS
from nfse_carimar.erros import ErroAPI

SENHA_TESTE = "senha-de-teste-123"
CNPJ_CARIMAR_TESTE = "11444777000161"


@pytest.fixture(scope="session")
def pfx_teste(tmp_path_factory) -> Path:
    chave = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    nome = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, f"CARIMAR TESTE:{CNPJ_CARIMAR_TESTE}")])
    # OtherName 2.16.76.1.3.3 (CNPJ) codificado como OCTET STRING, como na ICP-Brasil
    outro = x509.OtherName(x509.ObjectIdentifier("2.16.76.1.3.3"),
                           b"\x04\x0e" + CNPJ_CARIMAR_TESTE.encode())
    agora = datetime.now(timezone.utc)
    cert = (x509.CertificateBuilder().subject_name(nome).issuer_name(nome).public_key(chave.public_key())
            .serial_number(x509.random_serial_number()).not_valid_before(agora - timedelta(days=1))
            .not_valid_after(agora + timedelta(days=365))
            .add_extension(x509.SubjectAlternativeName([outro]), critical=False)
            .add_extension(x509.KeyUsage(True, True, True, False, False, False, False, False, False), critical=True)
            .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.CLIENT_AUTH]), critical=False)
            .sign(chave, hashes.SHA256()))
    dados = pkcs12.serialize_key_and_certificates(
        b"teste", chave, cert, None, serialization.BestAvailableEncryption(SENHA_TESTE.encode()))
    caminho = tmp_path_factory.mktemp("cert_fora_do_projeto") / "teste.pfx"
    caminho.write_bytes(dados)
    return caminho


@pytest.fixture
def certificado(pfx_teste):
    return carregar_pfx(pfx_teste, SENHA_TESTE)


@pytest.fixture
def cfg(tmp_path, pfx_teste, monkeypatch):
    (tmp_path / "clientes").mkdir()
    shutil.copy(RAIZ_PROJETO / "clientes" / "exemplo.yaml", tmp_path / "clientes" / "exemplo.yaml")
    (tmp_path / "config.yaml").write_text(
        f"certificado:\n  caminho_pfx: '{pfx_teste.as_posix()}'\n"
        "pastas:\n  clientes: clientes\n  saida: saida\n  registro: registro/notas.json\n", encoding="utf-8")
    monkeypatch.setenv("CARIMAR_PFX_SENHA", SENHA_TESTE)
    monkeypatch.delenv("CARIMAR_PFX_CAMINHO", raising=False)
    return carregar_config(tmp_path / "config.yaml")


@pytest.fixture
def cliente(cfg):
    return carregar_cliente(cfg, "exemplo")


def nfse_de_dps(xml_dps: bytes, numero: int, chave: str | None = None) -> bytes:
    """Monta um XML de NFS-e mínimo envolvendo a DPS (como o servidor devolveria)."""
    dps = etree.fromstring(xml_dps)
    inf_dps = dps.find(f"{{{NS}}}infDPS")
    cnpj = inf_dps.findtext(f"{{{NS}}}prest/{{{NS}}}CNPJ")
    chave = chave or f"130260322{cnpj}{numero:013d}2612{numero:09d}1"
    n = etree.Element(f"{{{NS}}}NFSe", nsmap={None: NS})
    n.set("versao", "1.01")
    inf = etree.SubElement(n, f"{{{NS}}}infNFSe")
    inf.set("Id", "NFS" + chave)
    for tag, val in (("xLocEmi", "Manaus"), ("xLocPrestacao", "Manaus"), ("nNFSe", str(numero)),
                     ("cLocIncid", "1302603"), ("xLocIncid", "Manaus"),
                     ("xTribNac", "Advocacia."), ("verAplic", "SefinNac"), ("ambGer", "2"), ("tpEmis", "1"),
                     ("procEmi", "1"), ("cStat", "100"), ("dhProc", "2026-12-06T10:00:00-04:00"),
                     ("nDFSe", str(numero))):
        etree.SubElement(inf, f"{{{NS}}}{tag}").text = val
    emit = etree.SubElement(inf, f"{{{NS}}}emit")
    for tag, val in (("CNPJ", cnpj), ("xNome", "EMPRESA EXEMPLO LTDA")):
        etree.SubElement(emit, f"{{{NS}}}{tag}").text = val
    end = etree.SubElement(emit, f"{{{NS}}}enderNac")
    for tag, val in (("xLgr", "RUA TESTE"), ("nro", "1"), ("xBairro", "CENTRO"), ("cMun", "1302603"),
                     ("UF", "AM"), ("CEP", "69000000")):
        etree.SubElement(end, f"{{{NS}}}{tag}").text = val
    val = etree.SubElement(inf, f"{{{NS}}}valores")
    vserv = inf_dps.findtext(f".//{{{NS}}}vServ")
    for tag, v in (("vBC", vserv), ("pAliqAplic", "2.00"), ("vISSQN", "0.00"), ("vLiq", vserv)):
        etree.SubElement(val, f"{{{NS}}}{tag}").text = v
    inf.append(dps)
    return etree.tostring(n, xml_declaration=True, encoding="UTF-8")


class ApiFalsa:
    """Imita ClienteNFSe sem rede. `erros_por_ref` mapeia ordem de envio -> ErroAPI."""

    def __init__(self, erros=None, existentes=None):
        self.enviados: list[bytes] = []
        self.erros = list(erros or [])
        self.existentes = dict(existentes or {})  # id_dps -> chave
        self.nfse: dict[str, bytes] = {}
        self.danfse_disponivel = False

    def existe_dps(self, id_dps):
        return id_dps in self.existentes

    def chave_por_dps(self, id_dps):
        return self.existentes.get(id_dps)

    def emitir(self, xml):
        self.enviados.append(xml)
        if self.erros:
            erro = self.erros.pop(0)
            if erro is not None:
                raise erro
        numero = len(self.nfse) + 101
        nfse = nfse_de_dps(xml, numero)
        chave = etree.fromstring(nfse).find(f"{{{NS}}}infNFSe").get("Id")[3:]
        self.nfse[chave] = nfse
        dps_id = etree.fromstring(xml).find(f"{{{NS}}}infDPS").get("Id")
        self.existentes[dps_id] = chave
        return {"chave": chave, "nfse_xml": nfse, "alertas": []}

    def consultar_nfse(self, chave):
        return self.nfse[chave]

    def danfse(self, chave):
        if self.danfse_disponivel:
            return b"%PDF-1.4 falso"
        raise ErroAPI(status=501, bruto="API do DANFSe suspensa", url="adn/danfse")


def erro_api(codigo, descricao, status=400):
    return ErroAPI(status=status, erros=[{"codigo": codigo, "descricao": descricao, "complemento": None}])


def gzip_b64(dados: bytes) -> str:
    return base64.b64encode(gzip.compress(dados)).decode()


def escrever_pedido(pasta: Path, pedido: dict) -> Path:
    p = pasta / "pedido.json"
    p.write_text(json.dumps(pedido, ensure_ascii=False), encoding="utf-8")
    return p
