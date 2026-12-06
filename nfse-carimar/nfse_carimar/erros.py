"""Tratamento das respostas de erro da API (Sefin Nacional / ADN)."""
from __future__ import annotations

from dataclasses import dataclass, field

# Mensagens oficiais (Anexo I, abas RN_RECEP_DPS e RN DPS_NFS-e 1.01) e orientação prática.
ORIENTACAO = {
    "E0700": "IRRF retido deve ser maior que zero e menor que o valor do serviço.",
    "E0701": "CSLL retida deve ser maior que zero e menor que o valor do serviço.",
    "E0702": "Valor aproximado de tributos federais fora da faixa (0 a valor do serviço).",
    "E0703": "Valor aproximado de tributos estaduais fora da faixa (0 a valor do serviço).",
    "E0704": "Valor aproximado de tributos municipais fora da faixa (0 a valor do serviço).",
    "E0706": "Percentual de tributos federais deve estar entre 0 e 100%.",
    "E0707": "Percentual de tributos estaduais deve estar entre 0 e 100%.",
    "E0708": "Percentual de tributos municipais deve estar entre 0 e 100%.",
    "E0710": "MEI não pode informar pTotTribSN. Ajuste tributacao.tot_trib no YAML do cliente.",
    "E0712": "ME/EPP não pode informar indTotTrib. Use p_tot_trib_sn no YAML do cliente.",
    "E0713": "Não optante não pode informar indTotTrib nem pTotTribSN. Use p_fed/p_est/p_mun.",
    "E0714": "Assinatura da DPS inválida: o XML pode ter sido alterado depois de assinado.",
    "E0715": "Certificado da assinatura inválido (validade, cadeia, revogação ou LCR).",
    "E0716": "Certificado da assinatura fora do padrão ICP-Brasil exigido.",
    "E0717": "DPS enviada sem assinatura.",
    "E0718": ("O certificado usado não pertence ao prestador e o sistema não encontrou representação "
              "válida (CNPJ base igual ou procuração ativa). Confira a procuração eletrônica (serviço "
              "00233 - NFS-e) outorgada pelo cliente à Carimar no e-CAC."),
    "E0720": "Com tpRetPisCofins = 0, não informe vRetCSLL.",
    "E0724": "Com retenção de CSLL, informe vRetCSLL.",
    "E0008": "Data/hora de emissão posterior ao processamento: confira o relógio do computador.",
    "E0014": "Série + número de DPS já usados por outra NFS-e deste prestador.",
    "E0015": "Competência posterior à data de emissão.",
    "E0855": "A partir da competência 01/10/2026 o grupo IBS/CBS é obrigatório: configure tributacao.ibscbs.",
    "E1200": "Certificado de transmissão inválido (precisa permitir Autenticação Cliente).",
    "E1203": "Certificado de transmissão expirado.",
    "E1205": "Certificado de transmissão: erro na cadeia de certificação.",
    "E1206": "Certificado de transmissão: erro de acesso à LCR.",
    "E1207": "Certificado de transmissão revogado.",
    "E1208": "Certificado de transmissão não é ICP-Brasil.",
    "E1209": "Certificado de transmissão sem CNPJ/CPF.",
    "E1228": "XML com prefixo de namespace (não permitido).",
    "E1235": "XML não passou na validação de esquema do servidor.",
}

# Erros que indicam problema de certificado/representação: o lote é interrompido.
BLOQUEANTES = {"E0715", "E0716", "E0717", "E0718", "E1200", "E1203", "E1205", "E1206", "E1207",
               "E1208", "E1209"}


@dataclass
class ErroAPI(Exception):
    status: int
    erros: list = field(default_factory=list)  # [{"codigo","descricao","complemento"}]
    bruto: str = ""
    url: str = ""

    def __str__(self) -> str:
        return self.mensagem()

    @property
    def codigos(self) -> list[str]:
        return [e["codigo"] for e in self.erros if e.get("codigo")]

    @property
    def bloqueante(self) -> bool:
        return any(c in BLOQUEANTES for c in self.codigos)

    def mensagem(self) -> str:
        if not self.erros:
            corpo = (self.bruto or "").strip().replace("\n", " ")[:300]
            return f"HTTP {self.status} em {self.url}" + (f": {corpo}" if corpo else "")
        partes = []
        for e in self.erros:
            txt = f"{e.get('codigo') or '?'}: {e.get('descricao') or ''}".strip()
            if e.get("complemento"):
                txt += f" ({e['complemento']})"
            dica = ORIENTACAO.get(e.get("codigo") or "")
            if dica:
                txt += f" -> {dica}"
            partes.append(txt)
        return " | ".join(partes)

    def como_dict(self) -> dict:
        return {"http": self.status, "codigos": self.codigos, "mensagem": self.mensagem(),
                "erros_api": self.erros}


def _pega(d: dict, *nomes):
    baixo = {k.lower(): v for k, v in d.items()}
    for n in nomes:
        if n.lower() in baixo and baixo[n.lower()] not in (None, ""):
            return baixo[n.lower()]
    return None


def extrair_erros(corpo) -> list[dict]:
    """Normaliza a lista de erros da API (chaves variam entre 'erros'/'Erros', 'codigo'/'Codigo')."""
    if not isinstance(corpo, dict):
        return []
    itens = _pega(corpo, "erros", "erro", "errors") or []
    if isinstance(itens, dict):
        itens = [itens]
    saida = []
    for it in itens:
        if isinstance(it, dict):
            saida.append({
                "codigo": _pega(it, "codigo", "code"),
                "descricao": _pega(it, "descricao", "mensagem", "message"),
                "complemento": _pega(it, "complemento", "detail"),
            })
        else:
            saida.append({"codigo": None, "descricao": str(it), "complemento": None})
    if not saida and _pega(corpo, "codigo") and _pega(corpo, "descricao", "mensagem"):
        saida.append({"codigo": _pega(corpo, "codigo"), "descricao": _pega(corpo, "descricao", "mensagem"),
                      "complemento": _pega(corpo, "complemento")})
    return saida
