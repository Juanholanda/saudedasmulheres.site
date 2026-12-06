"""Carga do certificado A1 (.pfx) e contexto TLS mútuo.

Regras de segurança:
- a senha vem só da variável de ambiente (nunca de argumento, arquivo ou log);
- a chave privada nunca é gravada em disco em texto claro: para o mTLS ela é
  gravada cifrada com uma senha aleatória de uso único, num arquivo temporário
  com permissão 0600, apagado logo após a carga no SSLContext;
- a verificação do certificado do servidor fica sempre ativa.
"""
from __future__ import annotations

import os
import secrets
import ssl
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.serialization import pkcs12
from cryptography.x509.oid import ExtendedKeyUsageOID

from .util import ErroDados

OID_CNPJ_ICP = "2.16.76.1.3.3"
OID_CPF_ICP = "2.16.76.1.3.1"


@dataclass
class Certificado:
    chave: object
    cert: x509.Certificate
    cadeia: list

    @property
    def titular(self) -> str:
        try:
            return self.cert.subject.get_attributes_for_oid(x509.NameOID.COMMON_NAME)[0].value
        except IndexError:
            return self.cert.subject.rfc4514_string()

    @property
    def validade(self) -> datetime:
        return self.cert.not_valid_after_utc

    def cnpj(self) -> str | None:
        """CNPJ do titular (OtherName OID 2.16.76.1.3.3 do padrão ICP-Brasil), se houver."""
        try:
            san = self.cert.extensions.get_extension_for_class(x509.SubjectAlternativeName).value
        except x509.ExtensionNotFound:
            return None
        for nome in san.get_values_for_type(x509.OtherName):
            if nome.type_id.dotted_string == OID_CNPJ_ICP:
                bruto = nome.value
                digitos = "".join(ch for ch in bruto.decode("latin-1", "ignore") if ch.isdigit())
                if len(digitos) >= 14:
                    return digitos[-14:]
        return None

    def resumo(self) -> dict:
        agora = datetime.now(timezone.utc)
        return {
            "titular": self.titular,
            "cnpj": self.cnpj(),
            "valido_ate": self.validade.isoformat(),
            "expirado": self.validade < agora,
            "dias_restantes": (self.validade - agora).days,
        }

    def cert_der_b64(self) -> str:
        import base64

        return base64.b64encode(self.cert.public_bytes(serialization.Encoding.DER)).decode("ascii")

    def contexto_tls(self, cafile: str | None = None) -> ssl.SSLContext:
        """SSLContext com autenticação mútua e verificação do servidor ATIVA."""
        ctx = ssl.create_default_context(cafile=cafile)
        ctx.check_hostname = True
        ctx.verify_mode = ssl.CERT_REQUIRED
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        senha_temp = secrets.token_urlsafe(32).encode()
        pem_chave = self.chave.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(senha_temp),
        )
        pem_cert = self.cert.public_bytes(serialization.Encoding.PEM)
        for c in self.cadeia:
            pem_cert += c.public_bytes(serialization.Encoding.PEM)
        fd, caminho = tempfile.mkstemp(prefix="nfse_", suffix=".pem")
        try:
            os.chmod(caminho, 0o600)
            with os.fdopen(fd, "wb") as f:
                f.write(pem_cert + pem_chave)
            ctx.load_cert_chain(caminho, password=senha_temp)
        finally:
            try:
                os.remove(caminho)
            except FileNotFoundError:
                pass
        return ctx


def carregar_pfx(caminho: Path, senha: str) -> Certificado:
    try:
        dados = Path(caminho).read_bytes()
    except OSError as e:
        raise ErroDados(f"Não foi possível ler o certificado em {caminho}: {e.strerror}") from None
    try:
        chave, cert, cadeia = pkcs12.load_key_and_certificates(dados, senha.encode())
    except ValueError:
        # Não repassar a exceção original: algumas versões ecoam detalhes do arquivo.
        raise ErroDados("Não foi possível abrir o .pfx: senha incorreta ou arquivo inválido.") from None
    if chave is None or cert is None:
        raise ErroDados("O .pfx não contém chave privada e certificado.")
    c = Certificado(chave=chave, cert=cert, cadeia=list(cadeia or []))
    if c.validade < datetime.now(timezone.utc):
        raise ErroDados(f"Certificado expirado em {c.validade:%d/%m/%Y}.")
    try:
        eku = cert.extensions.get_extension_for_class(x509.ExtendedKeyUsage).value
        if ExtendedKeyUsageOID.CLIENT_AUTH not in eku:
            raise ErroDados("O certificado não permite 'Autenticação Cliente' (regra E1200).")
    except x509.ExtensionNotFound:
        pass
    return c
