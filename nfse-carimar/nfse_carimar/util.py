"""Funções auxiliares: documentos (CPF/CNPJ), valores, datas e nomes de arquivo."""
from __future__ import annotations

import re
import unicodedata
from datetime import date, datetime
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

MANAUS_IBGE = "1302603"


class ErroDados(ValueError):
    """Dado de entrada inválido (configuração ou pedido)."""


def so_digitos(valor: str | int | None) -> str:
    return re.sub(r"\D", "", str(valor or ""))


def cpf_valido(cpf: str) -> bool:
    d = so_digitos(cpf)
    if len(d) != 11 or d == d[0] * 11:
        return False
    for n in (9, 10):
        soma = sum(int(d[i]) * (n + 1 - i) for i in range(n))
        dv = (soma * 10) % 11 % 10
        if dv != int(d[n]):
            return False
    return True


def cnpj_valido(cnpj: str) -> bool:
    d = so_digitos(cnpj)
    if len(d) != 14 or d == d[0] * 14:
        return False
    pesos1 = [5, 4, 3, 2, 9, 8, 7, 6, 5, 4, 3, 2]
    pesos2 = [6] + pesos1
    for pesos, pos in ((pesos1, 12), (pesos2, 13)):
        soma = sum(int(d[i]) * pesos[i] for i in range(pos))
        resto = soma % 11
        dv = 0 if resto < 2 else 11 - resto
        if dv != int(d[pos]):
            return False
    return True


def documento(valor: str) -> tuple[str, str]:
    """Retorna ("CNPJ"|"CPF", só dígitos), validando o dígito verificador."""
    d = so_digitos(valor)
    if len(d) == 14:
        if not cnpj_valido(d):
            raise ErroDados(f"CNPJ inválido (dígito verificador): {valor}")
        return "CNPJ", d
    if len(d) == 11:
        if not cpf_valido(d):
            raise ErroDados(f"CPF inválido (dígito verificador): {valor}")
        return "CPF", d
    raise ErroDados(f"Documento deve ter 11 (CPF) ou 14 (CNPJ) dígitos: {valor}")


def formatar_documento(valor: str) -> str:
    d = so_digitos(valor)
    if len(d) == 14:
        return f"{d[:2]}.{d[2:5]}.{d[5:8]}/{d[8:12]}-{d[12:]}"
    if len(d) == 11:
        return f"{d[:3]}.{d[3:6]}.{d[6:9]}-{d[9:]}"
    return str(valor)


def dinheiro(valor) -> Decimal:
    """Converte para Decimal com 2 casas. Aceita 3000, "3000.00" e "3.000,00"."""
    if isinstance(valor, Decimal):
        v = valor
    else:
        s = str(valor).strip().replace("R$", "").strip()
        if "," in s:
            s = s.replace(".", "").replace(",", ".")
        try:
            v = Decimal(s)
        except InvalidOperation as e:
            raise ErroDados(f"Valor inválido: {valor!r}") from e
    return v.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def dec_xml(valor) -> str:
    """Formato dos tipos TSDec*V2 do XSD: ponto decimal, 2 casas (ex.: 3000.00)."""
    return f"{dinheiro(valor):.2f}"


def brl(valor) -> str:
    s = f"{dinheiro(valor):,.2f}"
    return "R$ " + s.replace(",", "X").replace(".", ",").replace("X", ".")


def parse_data(valor) -> date:
    if isinstance(valor, datetime):
        return valor.date()
    if isinstance(valor, date):
        return valor
    s = str(valor).strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(s, fmt).date()
        except ValueError:
            pass
    raise ErroDados(f"Data inválida (use AAAA-MM-DD ou DD/MM/AAAA): {valor!r}")


def add_meses(d: date, meses: int, dia: int) -> date:
    import calendar

    ano = d.year + (d.month - 1 + meses) // 12
    mes = (d.month - 1 + meses) % 12 + 1
    ultimo = calendar.monthrange(ano, mes)[1]
    return date(ano, mes, min(dia, ultimo))


def nome_arquivo_seguro(texto: str, max_len: int = 80) -> str:
    """Mantém só letras, números, espaço e . _ - (acentos são removidos)."""
    s = unicodedata.normalize("NFKD", str(texto))
    s = "".join(c for c in s if not unicodedata.combining(c))
    s = re.sub(r"[^A-Za-z0-9 ._-]", "", s)
    s = re.sub(r"\s+", " ", s).strip(" .")
    return (s[:max_len].strip(" .")) or "SEM_NOME"
