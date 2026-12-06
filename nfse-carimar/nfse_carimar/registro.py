"""Registro local (JSON) das DPS/NFS-e enviadas e regras de duplicidade."""
from __future__ import annotations

import json
import os
import time
from contextlib import contextmanager
from datetime import date, datetime
from pathlib import Path

from .util import dinheiro, parse_data

STATUS_CONTA_DUPLICIDADE = {"emitida", "enviando", "importada", "incerta"}


class Registro:
    def __init__(self, arquivo: Path):
        self.arquivo = Path(arquivo)
        self.dados = {"versao": 1, "notas": [], "sequencias": {}}
        if self.arquivo.is_file():
            self.dados = json.loads(self.arquivo.read_text(encoding="utf-8"))
            self.dados.setdefault("notas", [])
            self.dados.setdefault("sequencias", {})

    # ----------------------------------------------------------- persistência
    def salvar(self) -> None:
        self.arquivo.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.arquivo.with_suffix(".tmp")
        tmp.write_text(json.dumps(self.dados, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.arquivo)

    @staticmethod
    @contextmanager
    def trava(arquivo: Path, espera_s: float = 10):
        """Impede duas execuções simultâneas usando o mesmo registro."""
        arquivo = Path(arquivo)
        arquivo.parent.mkdir(parents=True, exist_ok=True)
        lock = arquivo.with_suffix(".lock")
        inicio = time.monotonic()
        while True:
            try:
                fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
                os.write(fd, str(os.getpid()).encode())
                os.close(fd)
                break
            except FileExistsError:
                if time.monotonic() - inicio > espera_s:
                    raise RuntimeError(f"Outra execução está usando o registro ({lock}). Se não houver, apague o "
                                       "arquivo .lock.") from None
                time.sleep(0.3)
        try:
            yield
        finally:
            try:
                os.remove(lock)
            except FileNotFoundError:
                pass

    # ----------------------------------------------------------- sequência DPS
    @staticmethod
    def _chave_seq(ambiente: str, cnpj: str, serie: str) -> str:
        return f"{ambiente}|{cnpj}|{int(serie)}"

    def proximo_numero(self, ambiente: str, cnpj: str, serie: str) -> int:
        """Reserva o próximo nDPS. Números nunca são reaproveitados."""
        k = self._chave_seq(ambiente, cnpj, serie)
        usados = [n["n_dps"] for n in self.dados["notas"]
                  if n.get("ambiente") == ambiente and n.get("cnpj_prestador") == cnpj
                  and int(n.get("serie", 0)) == int(serie) and n.get("n_dps")]
        atual = max([self.dados["sequencias"].get(k, 0)] + usados)
        self.dados["sequencias"][k] = atual + 1
        return atual + 1

    def ajustar_sequencia(self, ambiente: str, cnpj: str, serie: str, ultimo: int) -> None:
        k = self._chave_seq(ambiente, cnpj, serie)
        self.dados["sequencias"][k] = max(self.dados["sequencias"].get(k, 0), int(ultimo))

    # ----------------------------------------------------------- notas
    def adicionar(self, nota: dict) -> dict:
        nota.setdefault("registrado_em", datetime.now().isoformat(timespec="seconds"))
        self.dados["notas"].append(nota)
        return nota

    def por_id(self, id_dps: str) -> dict | None:
        return next((n for n in self.dados["notas"] if n.get("id_dps") == id_dps), None)

    def pendentes(self, cliente: str, ambiente: str) -> list[dict]:
        return [n for n in self.dados["notas"] if n.get("cliente") == cliente
                and n.get("ambiente") == ambiente and n.get("status") in ("enviando", "incerta")]

    def notas_cliente(self, cliente: str, ambiente: str) -> list[dict]:
        return [n for n in self.dados["notas"] if n.get("cliente") == cliente and n.get("ambiente") == ambiente]


def riscos_duplicidade(candidata: dict, existentes: list[dict], regras: dict, hoje: date) -> list[str]:
    """Compara uma nota candidata com as já registradas/planejadas.

    candidata/existentes: dicts com tomador_doc, valor, competencia (AAAA-MM-DD),
    data_emissao (AAAA-MM-DD), numero, status.
    """
    motivos = []
    valor = dinheiro(candidata["valor"])
    comp = parse_data(candidata["competencia"])
    janela = int(regras.get("janela_dias", 45))
    for n in existentes:
        if n.get("status") not in STATUS_CONTA_DUPLICIDADE and n.get("status") != "planejada":
            continue
        if n.get("ignorar_duplicidade"):
            continue
        if dinheiro(n["valor"]) != valor:
            continue
        ident = f"nº {n['numero']}" if n.get("numero") else f"DPS {n.get('n_dps') or n.get('ref', '?')}"
        desc = (f"{ident} ({n.get('status')}) para {n.get('tomador_nome') or n.get('tomador_doc')}, "
                f"valor {valor}, competência {n.get('competencia')}, emitida em {n.get('data_emissao') or '-'}")
        mesmo_tomador = n.get("tomador_doc") == candidata["tomador_doc"]
        n_comp = parse_data(n["competencia"]) if n.get("competencia") else None
        n_data = parse_data(n.get("data_emissao") or n.get("competencia"))
        dias = abs((hoje - n_data).days)
        if mesmo_tomador and regras.get("mesma_competencia", True) and n_comp and \
                (n_comp.year, n_comp.month) == (comp.year, comp.month):
            motivos.append(f"Mesmo tomador, valor e competência: {desc}")
        elif mesmo_tomador and dias <= janela:
            motivos.append(f"Mesmo tomador e valor nos últimos {janela} dias: {desc}")
        elif not mesmo_tomador and regras.get("mesmo_valor_qualquer_tomador") and dias <= janela:
            motivos.append(f"Mesmo valor para outro tomador nos últimos {janela} dias: {desc}")
    return motivos
