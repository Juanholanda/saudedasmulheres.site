"""Assinatura XMLDSig (enveloped) da DPS e validação contra o XSD.

Padrão adotado (o Anexo I exige assinatura válida - regras E0714 a E0718 -, mas
não traz os algoritmos; eles estão no "Guia para utilização das APIs" do mesmo
Sistema Nacional NFS-e, item 1.1.7 "Padrão de Assinatura Digital"):
- XML Digital Signature, formato Enveloped, na tag com atributo Id (infDPS);
- RSA-SHA256 (http://www.w3.org/2001/04/xmldsig-more#rsa-sha256);
- digest SHA-256 (http://www.w3.org/2001/04/xmlenc#sha256);
- transformações: enveloped-signature e C14N 1.0 (REC-xml-c14n-20010315);
- cadeia EndCertOnly: só o certificado do titular em X509Data;
- sem prefixos de namespace (regra E1228).
"""
from __future__ import annotations

import base64
import copy
import gzip
import hashlib
from functools import lru_cache
from pathlib import Path

from cryptography import x509
from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.asymmetric import padding
from lxml import etree

from .dps import NS
from .util import ErroDados

DS = "http://www.w3.org/2000/09/xmldsig#"
ALG_C14N = "http://www.w3.org/TR/2001/REC-xml-c14n-20010315"
ALG_ENVELOPED = "http://www.w3.org/2000/09/xmldsig#enveloped-signature"
ALG_RSA_SHA256 = "http://www.w3.org/2001/04/xmldsig-more#rsa-sha256"
ALG_SHA256 = "http://www.w3.org/2001/04/xmlenc#sha256"


def _c14n(el) -> bytes:
    """C14N 1.0 inclusivo, sem comentários, do elemento como subárvore isolada.

    O elemento é copiado para um documento próprio (a cópia herda as declarações de
    namespace em escopo, como manda o C14N inclusivo para o ápice do subconjunto).
    Canonicalizar o subconjunto direto no documento faz o libxml2 emitir xmlns=""
    indevidos quando um ancestral redeclara o namespace padrão (caso de <Signature>
    dentro de <DPS>), o que geraria assinatura que o servidor rejeitaria (E0714).
    """
    copia = copy.deepcopy(el)
    return etree.tostring(copia, method="c14n", exclusive=False, with_comments=False)


def _ds(pai, nome, texto=None, **attrs):
    el = etree.SubElement(pai, f"{{{DS}}}{nome}")
    for k, v in attrs.items():
        el.set(k, v)
    if texto is not None:
        el.text = texto
    return el


def _reler(raiz: etree._Element) -> etree._Element:
    """Serializa e relê o documento.

    Necessário porque, numa árvore montada em memória com SubElement, o C14N do lxml
    pode emitir declarações xmlns="" que não existem no XML serializado; o servidor
    canonicaliza o XML recebido, então digest e assinatura têm de ser calculados sobre
    o documento exatamente como será enviado.
    """
    parser = etree.XMLParser(remove_blank_text=False, resolve_entities=False, no_network=True)
    return etree.fromstring(etree.tostring(raiz, encoding="UTF-8"), parser)


def assinar(raiz: etree._Element, certificado) -> etree._Element:
    """Assina o filho com atributo Id (infDPS) e retorna a NOVA raiz com <Signature>.

    Use sempre o valor retornado (a árvore é relida durante a assinatura).
    """
    raiz = _reler(raiz)
    alvo = next((f for f in raiz if f.get("Id")), None)
    if alvo is None:
        raise ErroDados("Elemento com atributo Id não encontrado para assinar.")
    if raiz.find(f"{{{DS}}}Signature") is not None:
        raise ErroDados("O XML já está assinado.")
    digest = base64.b64encode(hashlib.sha256(_c14n(alvo)).digest()).decode()

    sig = etree.SubElement(raiz, f"{{{DS}}}Signature", nsmap={None: DS})
    si = _ds(sig, "SignedInfo")
    _ds(si, "CanonicalizationMethod", Algorithm=ALG_C14N)
    _ds(si, "SignatureMethod", Algorithm=ALG_RSA_SHA256)
    ref = _ds(si, "Reference", URI="#" + alvo.get("Id"))
    tr = _ds(ref, "Transforms")
    _ds(tr, "Transform", Algorithm=ALG_ENVELOPED)
    _ds(tr, "Transform", Algorithm=ALG_C14N)
    _ds(ref, "DigestMethod", Algorithm=ALG_SHA256)
    _ds(ref, "DigestValue", digest)

    raiz = _reler(raiz)
    sig = raiz.find(f"{{{DS}}}Signature")
    si = sig.find(f"{{{DS}}}SignedInfo")
    valor = certificado.chave.sign(_c14n(si), padding.PKCS1v15(), hashes.SHA256())
    _ds(sig, "SignatureValue", base64.b64encode(valor).decode())
    ki = _ds(sig, "KeyInfo")
    xd = _ds(ki, "X509Data")
    _ds(xd, "X509Certificate", certificado.cert_der_b64())
    raiz = _reler(raiz)
    verificar_assinatura(raiz)  # autoconferência antes de devolver
    return raiz


def verificar_assinatura(raiz: etree._Element) -> x509.Certificate:
    """Confere digest e assinatura (como o servidor faria). Retorna o certificado do XML."""
    sig = raiz.find(f"{{{DS}}}Signature")
    if sig is None:
        raise ErroDados("XML sem assinatura.")
    ref = sig.find(f".//{{{DS}}}Reference")
    alvo_id = ref.get("URI", "").lstrip("#")
    alvo = next((f for f in raiz if f.get("Id") == alvo_id), None)
    if alvo is None:
        raise ErroDados("Reference da assinatura não aponta para um elemento do XML.")
    digest = base64.b64encode(hashlib.sha256(_c14n(alvo)).digest()).decode()
    if digest != ref.findtext(f"{{{DS}}}DigestValue"):
        raise ErroDados("DigestValue não confere: o conteúdo foi alterado depois da assinatura.")
    cert = x509.load_der_x509_certificate(base64.b64decode(sig.findtext(f".//{{{DS}}}X509Certificate")))
    si = sig.find(f"{{{DS}}}SignedInfo")
    try:
        cert.public_key().verify(base64.b64decode(sig.findtext(f"{{{DS}}}SignatureValue")),
                                 _c14n(si), padding.PKCS1v15(), hashes.SHA256())
    except InvalidSignature:
        raise ErroDados("SignatureValue inválido.") from None
    return cert


def serializar(raiz: etree._Element) -> bytes:
    """XML final em UTF-8, sem quebras/indentação (alteraria o digest)."""
    return etree.tostring(raiz, xml_declaration=True, encoding="UTF-8")


def gzip_b64(xml: bytes) -> str:
    """Compactação GZip + Base64 exigida no corpo do POST /nfse (campo dpsXmlGZipB64)."""
    return base64.b64encode(gzip.compress(xml)).decode("ascii")


def de_gzip_b64(texto: str) -> bytes:
    return gzip.decompress(base64.b64decode(texto))


# ------------------------------------------------------------------- XSD

# O XSD de produção v1.01 (20260209) define TSSerieDPS com o padrão "^0{0,4}\d{1,5}$".
# Em expressões regulares de XSD, ^ e $ não são âncoras (são caracteres literais), então
# nenhum valor real passaria no validador local (libxml2). O XSD de produção restrita
# (20261124) já corrigiu o padrão. Aqui aplicamos, só em memória, a forma equivalente sem
# âncoras (em XSD o padrão sempre vale para o valor inteiro). O arquivo oficial não é alterado.
_CORRECOES_XSD = {
    "tiposSimples_v1.01.xsd": [(b'value="^0{0,4}\\d{1,5}$"', b'value="0{0,4}\\d{1,5}"')],
}


class _ResolverCorrecoes(etree.Resolver):
    def resolve(self, url, pubid, context):
        nome = Path(url).name
        if nome in _CORRECOES_XSD and Path(url).is_file():
            dados = Path(url).read_bytes()
            for antes, depois in _CORRECOES_XSD[nome]:
                dados = dados.replace(antes, depois)
            return self.resolve_string(dados, context, base_url=url)
        return None


@lru_cache(maxsize=4)
def _schema(pasta: str) -> etree.XMLSchema:
    parser = etree.XMLParser(no_network=True, resolve_entities=False, load_dtd=False)
    parser.resolvers.add(_ResolverCorrecoes())
    doc = etree.parse(str(Path(pasta) / "DPS_v1.01.xsd"), parser)
    return etree.XMLSchema(doc)


def validar_xsd(xml: bytes | etree._Element, pasta_xsd: Path) -> list[str]:
    """Retorna a lista de erros de esquema (vazia = válido)."""
    doc = etree.fromstring(xml) if isinstance(xml, bytes) else xml
    schema = _schema(str(pasta_xsd))
    if schema.validate(doc):
        return []
    return [f"linha {e.line}: {e.message}" for e in schema.error_log]
