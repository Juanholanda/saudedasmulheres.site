"""Leitura da configuração geral (config.yaml) e dos clientes (clientes/<id>.yaml)."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from .util import ErroDados, documento, dinheiro, so_digitos

RAIZ_PROJETO = Path(__file__).resolve().parent.parent

AMBIENTES_PADRAO = {
    "homologacao": {
        "tp_amb": 2,
        "sefin": "https://sefin.producaorestrita.nfse.gov.br/SefinNacional",
        "adn": "https://adn.producaorestrita.nfse.gov.br",
        "leiaute": "producao_restrita",
    },
    "producao": {
        "tp_amb": 1,
        "sefin": "https://sefin.nfse.gov.br/SefinNacional",
        "adn": "https://adn.nfse.gov.br",
        "leiaute": "producao",
    },
}


@dataclass
class Ambiente:
    nome: str
    tp_amb: int
    sefin: str
    adn: str
    leiaute: str  # "producao_restrita" | "producao" -> pasta em schemas/

    @property
    def producao(self) -> bool:
        return self.tp_amb == 1

    @property
    def pasta_xsd(self) -> Path:
        return RAIZ_PROJETO / "schemas" / self.leiaute


@dataclass
class Config:
    caminho: Path | None
    pfx: str | None
    variavel_senha: str
    pasta_clientes: Path
    pasta_saida: Path
    arquivo_registro: Path
    ver_aplic: str
    ambientes: dict = field(default_factory=dict)
    ambiente_padrao: str = "homologacao"

    def ambiente(self, nome: str | None) -> Ambiente:
        nome = nome or self.ambiente_padrao
        if nome not in self.ambientes:
            raise ErroDados(f"Ambiente desconhecido: {nome}. Use: {', '.join(self.ambientes)}")
        a = self.ambientes[nome]
        return Ambiente(nome=nome, tp_amb=int(a["tp_amb"]), sefin=a["sefin"].rstrip("/"),
                        adn=a["adn"].rstrip("/"), leiaute=a["leiaute"])

    def senha_pfx(self) -> str:
        senha = os.environ.get(self.variavel_senha)
        if not senha:
            raise ErroDados(f"Defina a variável de ambiente {self.variavel_senha} com a senha do certificado.")
        return senha

    def caminho_pfx(self) -> Path:
        caminho = os.environ.get("CARIMAR_PFX_CAMINHO") or self.pfx
        if not caminho:
            raise ErroDados("Informe o caminho do .pfx em config.yaml (certificado.caminho_pfx) "
                            "ou na variável CARIMAR_PFX_CAMINHO.")
        p = Path(caminho).expanduser().resolve()
        if p == RAIZ_PROJETO or RAIZ_PROJETO in p.parents:
            raise ErroDados("Por segurança o .pfx não pode ficar dentro da pasta do projeto. Mova-o para fora.")
        if not p.is_file():
            raise ErroDados(f"Certificado não encontrado: {p}")
        return p


def _resolver(base: Path, valor: str) -> Path:
    p = Path(valor).expanduser()
    return p if p.is_absolute() else (base / p).resolve()


def carregar_config(caminho: str | Path | None = None) -> Config:
    caminho = Path(caminho or os.environ.get("CARIMAR_NFSE_CONFIG") or RAIZ_PROJETO / "config.yaml")
    dados = {}
    if caminho.is_file():
        dados = yaml.safe_load(caminho.read_text(encoding="utf-8")) or {}
    base = caminho.parent if caminho.is_file() else RAIZ_PROJETO
    cert = dados.get("certificado") or {}
    pastas = dados.get("pastas") or {}
    ambientes = {k: dict(v) for k, v in AMBIENTES_PADRAO.items()}
    for nome, sobre in (dados.get("ambientes") or {}).items():
        ambientes.setdefault(nome, {}).update(sobre or {})
    return Config(
        caminho=caminho if caminho.is_file() else None,
        pfx=cert.get("caminho_pfx"),
        variavel_senha=cert.get("variavel_senha", "CARIMAR_PFX_SENHA"),
        pasta_clientes=_resolver(base, pastas.get("clientes", "clientes")),
        pasta_saida=_resolver(base, pastas.get("saida", "saida")),
        arquivo_registro=_resolver(base, pastas.get("registro", "registro/notas.json")),
        ver_aplic=str(dados.get("ver_aplic", "CarimarNFSe0.1"))[:20],
        ambientes=ambientes,
        ambiente_padrao=dados.get("ambiente_padrao", "homologacao"),
    )


# ---------------------------------------------------------------- clientes

CAMPOS_OBRIGATORIOS_CLIENTE = ["id", "nome", "prestador", "servico", "tributacao"]


@dataclass
class Cliente:
    dados: dict
    arquivo: Path

    @property
    def id(self) -> str:
        return self.dados["id"]

    @property
    def nome(self) -> str:
        return self.dados["nome"]

    @property
    def cnpj(self) -> str:
        return so_digitos(self.dados["prestador"]["cnpj"])

    @property
    def confirmado(self) -> bool:
        return bool(self.dados.get("confirmado"))

    @property
    def serie(self) -> str:
        return str(self.dados.get("dps", {}).get("serie", "1"))

    @property
    def duplicidade(self) -> dict:
        padrao = {"janela_dias": 45, "mesmo_valor_qualquer_tomador": False, "mesma_competencia": True}
        padrao.update(self.dados.get("duplicidade") or {})
        return padrao

    @property
    def whatsapp(self) -> dict:
        return self.dados.get("whatsapp") or {}

    def tomador(self, chave_ou_dados) -> dict:
        """Resolve o tomador do pedido: apelido de tomador fixo ou objeto com cpf/cnpj."""
        fixos = self.dados.get("tomadores") or {}
        if isinstance(chave_ou_dados, str):
            if chave_ou_dados not in fixos:
                raise ErroDados(f"Tomador '{chave_ou_dados}' não cadastrado em {self.arquivo.name}. "
                                f"Cadastrados: {', '.join(fixos) or 'nenhum'}")
            t = dict(fixos[chave_ou_dados])
            t.setdefault("apelido", chave_ou_dados)
        elif isinstance(chave_ou_dados, dict):
            t = dict(chave_ou_dados)
        else:
            raise ErroDados("Tomador deve ser o apelido de um tomador fixo ou um objeto com cpf/cnpj e nome.")
        doc = t.get("cnpj") or t.get("cpf")
        if not doc:
            raise ErroDados(f"Tomador sem CPF/CNPJ: {t}")
        tipo, num = documento(doc)
        t["tipo_doc"], t["doc"] = tipo, num
        if not t.get("nome"):
            raise ErroDados(f"Tomador {num} sem nome.")
        t.setdefault("apelido", t["nome"])
        return t


def validar_cliente(d: dict, arquivo: Path) -> None:
    faltando = [c for c in CAMPOS_OBRIGATORIOS_CLIENTE if c not in d]
    if faltando:
        raise ErroDados(f"{arquivo.name}: faltam os campos {', '.join(faltando)}")
    p = d["prestador"]
    tipo, _ = documento(p.get("cnpj", ""))
    if tipo != "CNPJ":
        raise ErroDados(f"{arquivo.name}: prestador.cnpj deve ser um CNPJ")
    if len(so_digitos(p.get("municipio_ibge", ""))) != 7:
        raise ErroDados(f"{arquivo.name}: prestador.municipio_ibge deve ter 7 dígitos")
    reg = p.get("regime") or {}
    if reg.get("op_simp_nac") not in (1, 2, 3):
        raise ErroDados(f"{arquivo.name}: prestador.regime.op_simp_nac deve ser 1, 2 ou 3")
    s = d["servico"]
    if len(so_digitos(s.get("c_trib_nac", ""))) != 6:
        raise ErroDados(f"{arquivo.name}: servico.c_trib_nac deve ter 6 dígitos (ex.: 171401)")
    serie = str((d.get("dps") or {}).get("serie", "1"))
    if not serie.isdigit() or not 1 <= int(serie) <= 49999:
        raise ErroDados(f"{arquivo.name}: dps.serie deve estar entre 1 e 49999 (faixa de aplicativo próprio)")
    for apelido, t in (d.get("tomadores") or {}).items():
        documento(t.get("cnpj") or t.get("cpf") or "")
        if "valor_padrao" in t:
            dinheiro(t["valor_padrao"])


def carregar_cliente(cfg: Config, cliente_id: str) -> Cliente:
    arquivo = cfg.pasta_clientes / f"{cliente_id}.yaml"
    if not arquivo.is_file():
        existentes = sorted(p.stem for p in cfg.pasta_clientes.glob("*.yaml"))
        raise ErroDados(f"Cliente '{cliente_id}' não encontrado em {cfg.pasta_clientes}. "
                        f"Disponíveis: {', '.join(existentes) or 'nenhum'}")
    d = yaml.safe_load(arquivo.read_text(encoding="utf-8")) or {}
    validar_cliente(d, arquivo)
    if d["id"] != cliente_id:
        raise ErroDados(f"{arquivo.name}: o campo id ({d['id']}) deve ser igual ao nome do arquivo")
    return Cliente(dados=d, arquivo=arquivo)
