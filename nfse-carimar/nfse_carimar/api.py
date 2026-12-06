"""Cliente HTTP (mTLS) da Sefin Nacional NFS-e e do ADN.

Endpoints (Manual dos Contribuintes - Emissor Público Nacional API v1.0, 17/03/2025,
e página "APIs - Prod. Restrita e Produção" em gov.br/nfse):
- POST {sefin}/nfse                      recepção da DPS (JSON: dpsXmlGZipB64)
- GET  {sefin}/nfse/{chaveAcesso}        consulta NFS-e
- GET  {sefin}/dps/{id}                  chave de acesso a partir do Id da DPS
- HEAD {sefin}/dps/{id}                  só informa se já existe NFS-e para a DPS
- GET  {sefin}/parametros_municipais/{codigoMunicipio}/convenio
- GET  {adn}/danfse/{chaveAcesso}        DANFSe em PDF (API suspensa a partir de 03/08/2026
                                         segundo a NT 008; o programa gera o PDF localmente
                                         quando ela não responde)
- GET  {adn}/contribuintes/DFe/{NSU}     distribuição de DF-e (cnpjConsulta via procuração)
Nomes de campos JSON a confirmar no Swagger (só abre com o certificado).
"""
from __future__ import annotations

import os

import requests
from requests.adapters import HTTPAdapter

from .assinatura import de_gzip_b64, gzip_b64
from .erros import ErroAPI, _pega, extrair_erros

TIMEOUT = (15, 90)


class ErroConexao(Exception):
    """Falha de rede/TLS. `incerto=True` quando a DPS pode ter sido recebida."""

    def __init__(self, msg: str, incerto: bool = False):
        super().__init__(msg)
        self.incerto = incerto


class _AdaptadorTLS(HTTPAdapter):
    def __init__(self, contexto, **kw):
        self._contexto = contexto
        super().__init__(max_retries=0, **kw)

    def init_poolmanager(self, *a, **kw):
        kw["ssl_context"] = self._contexto
        return super().init_poolmanager(*a, **kw)

    def proxy_manager_for(self, proxy, **kw):
        kw["ssl_context"] = self._contexto
        return super().proxy_manager_for(proxy, **kw)


def _cafile() -> str | None:
    for var in ("REQUESTS_CA_BUNDLE", "SSL_CERT_FILE"):
        if os.environ.get(var):
            return os.environ[var]
    try:
        import certifi

        return certifi.where()
    except ImportError:  # pragma: no cover
        return None


class ClienteNFSe:
    def __init__(self, ambiente, certificado, sessao: requests.Session | None = None):
        self.ambiente = ambiente
        if sessao is None:
            sessao = requests.Session()
            ctx = certificado.contexto_tls(cafile=_cafile())
            adaptador = _AdaptadorTLS(ctx)
            sessao.mount("https://", adaptador)
            sessao.verify = True  # nunca desativar
            sessao.headers.update({"Accept": "application/json", "User-Agent": "carimar-nfse"})
        self.sessao = sessao

    # ------------------------------------------------------------ baixo nível
    def _req(self, metodo: str, url: str, *, incerto_se_falhar=False, **kw) -> requests.Response:
        try:
            return self.sessao.request(metodo, url, timeout=TIMEOUT, **kw)
        except requests.exceptions.SSLError as e:
            raise ErroConexao(f"Falha TLS/mTLS com {url}: {e.__class__.__name__}. Confira certificado, "
                              "senha e cadeia ICP-Brasil.") from None
        except requests.exceptions.Timeout:
            raise ErroConexao(f"Tempo esgotado em {metodo} {url}.", incerto=incerto_se_falhar) from None
        except requests.exceptions.ConnectionError as e:
            raise ErroConexao(f"Sem conexão com {url}: {e.__class__.__name__}.",
                              incerto=incerto_se_falhar) from None

    @staticmethod
    def _json(resp):
        try:
            return resp.json()
        except ValueError:
            return None

    def _erro(self, resp) -> ErroAPI:
        corpo = self._json(resp)
        return ErroAPI(status=resp.status_code, erros=extrair_erros(corpo),
                       bruto=resp.text[:2000] if corpo is None else str(corpo)[:2000], url=resp.url)

    # ------------------------------------------------------------ operações
    def emitir(self, xml_assinado: bytes) -> dict:
        url = f"{self.ambiente.sefin}/nfse"
        resp = self._req("POST", url, json={"dpsXmlGZipB64": gzip_b64(xml_assinado)},
                         incerto_se_falhar=True)
        if resp.status_code >= 500:
            # Servidor falhou depois de receber: a NFS-e pode ou não ter sido gerada.
            raise ErroConexao(f"HTTP {resp.status_code} na emissão; situação incerta.", incerto=True)
        corpo = self._json(resp) or {}
        if resp.status_code not in (200, 201) or extrair_erros(corpo):
            raise self._erro(resp)
        chave = _pega(corpo, "chaveAcesso", "chave")
        xml_b64 = _pega(corpo, "nfseXmlGZipB64")
        return {
            "chave": chave,
            "id_dps": _pega(corpo, "idDps", "idDPS"),
            "nfse_xml": de_gzip_b64(xml_b64) if xml_b64 else None,
            "alertas": _pega(corpo, "alertas") or [],
            "data_processamento": _pega(corpo, "dataHoraProcessamento"),
        }

    def existe_dps(self, id_dps: str) -> bool:
        resp = self._req("HEAD", f"{self.ambiente.sefin}/dps/{id_dps}")
        if resp.status_code in (200, 204):
            return True
        if resp.status_code == 404:
            return False
        raise self._erro(resp)

    def chave_por_dps(self, id_dps: str) -> str | None:
        resp = self._req("GET", f"{self.ambiente.sefin}/dps/{id_dps}")
        if resp.status_code == 404:
            return None
        if resp.status_code != 200:
            raise self._erro(resp)
        return _pega(self._json(resp) or {}, "chaveAcesso", "chave")

    def consultar_nfse(self, chave: str) -> bytes:
        resp = self._req("GET", f"{self.ambiente.sefin}/nfse/{chave}")
        if resp.status_code != 200:
            raise self._erro(resp)
        b64 = _pega(self._json(resp) or {}, "nfseXmlGZipB64")
        if not b64:
            raise ErroAPI(status=resp.status_code, bruto="Resposta sem nfseXmlGZipB64", url=resp.url)
        return de_gzip_b64(b64)

    def danfse(self, chave: str) -> bytes:
        resp = self._req("GET", f"{self.ambiente.adn}/danfse/{chave}", headers={"Accept": "application/pdf"})
        if resp.status_code != 200 or not resp.content.startswith(b"%PDF"):
            raise self._erro(resp)
        return resp.content

    def parametros_convenio(self, codigo_municipio: str) -> dict:
        """Tenta o caminho do manual (Sefin) e, se não houver, o da API de parametrização (ADN)."""
        tentativas = [
            f"{self.ambiente.sefin}/parametros_municipais/{codigo_municipio}/convenio",
            f"{self.ambiente.adn}/parametrizacao/{codigo_municipio}/convenio",
        ]
        falhas = []
        for url in tentativas:
            resp = self._req("GET", url)
            if resp.status_code == 200:
                return {"url": url, "resposta": self._json(resp) if self._json(resp) is not None else resp.text}
            falhas.append(self._erro(resp).mensagem())
        raise ErroConexao("Parâmetros municipais não obtidos: " + " || ".join(falhas))

    def parametros_servico(self, codigo_municipio: str, codigo_servico: str) -> dict:
        tentativas = [
            f"{self.ambiente.sefin}/parametros_municipais/{codigo_municipio}/{codigo_servico}",
            f"{self.ambiente.adn}/parametrizacao/{codigo_municipio}/{codigo_servico}",
        ]
        falhas = []
        for url in tentativas:
            resp = self._req("GET", url)
            if resp.status_code == 200:
                return {"url": url, "resposta": self._json(resp) if self._json(resp) is not None else resp.text}
            falhas.append(self._erro(resp).mensagem())
        raise ErroConexao("Parâmetros do serviço não obtidos: " + " || ".join(falhas))
