"""Checagem de duplicidade, montagem do resumo/mensagem e tratamento de erros E07xx."""
import json
from datetime import date, datetime
from pathlib import Path

import pytest

from conftest import ApiFalsa, erro_api
from nfse_carimar.api import ErroConexao
from nfse_carimar.dps import FUSO_MANAUS
from nfse_carimar.fluxo import MSG_UMA, MSG_VARIAS, mensagem_whatsapp, nome_base, processar_lote
from nfse_carimar.registro import Registro, riscos_duplicidade
from nfse_carimar.util import ErroDados, nome_arquivo_seguro

AGORA = datetime(2026, 12, 6, 10, 0, tzinfo=FUSO_MANAUS)
PEDIDO_3 = {"competencia": "2026-12-06", "notas": [
    {"ref": "a1", "tomador": "cliente-a"},
    {"ref": "a2", "tomador": "cliente-a", "valor": "1.234,56", "descricao": "SERVIÇO AVULSO."},
    {"ref": "pf", "tomador": {"cpf": "529.982.247-25", "nome": "FULANO DE TAL"}, "valor": 300,
     "descricao": "Atendimento ao paciente FULANO."}]}


def _lote(cfg, cliente, certificado, pedido, api=None, **kw):
    return processar_lote(cfg, cliente, cfg.ambiente(kw.pop("amb", "homologacao")), pedido,
                          certificado=certificado, cliente_api=api, agora=AGORA, **kw)


# ------------------------------------------------------------------ duplicidade

def test_regras_de_risco():
    regras = {"janela_dias": 45, "mesma_competencia": True, "mesmo_valor_qualquer_tomador": False}
    base = {"tomador_doc": "11444777000161", "valor": "1000.00", "competencia": "2026-12-06"}
    hist = [{**base, "numero": "10", "status": "emitida", "data_emissao": "2026-12-01", "tomador_nome": "A"}]
    assert any("Mesmo tomador, valor e competência" in m for m in riscos_duplicidade(base, hist, regras, date(2026, 12, 6)))
    # competência diferente, mas dentro da janela
    out = riscos_duplicidade({**base, "competencia": "2027-01-02"}, hist, regras, date(2027, 1, 2))
    assert out and "últimos 45 dias" in out[0]
    # fora da janela e outra competência -> sem risco
    assert riscos_duplicidade({**base, "competencia": "2027-03-01"}, hist, regras, date(2027, 3, 1)) == []
    # valor diferente -> sem risco
    assert riscos_duplicidade({**base, "valor": "999.99"}, hist, regras, date(2026, 12, 6)) == []
    # rejeitada não conta
    assert riscos_duplicidade(base, [{**hist[0], "status": "rejeitada"}], regras, date(2026, 12, 6)) == []


def test_mesmo_valor_outro_tomador_quando_ativado():
    regras = {"janela_dias": 60, "mesmo_valor_qualquer_tomador": True}
    hist = [{"tomador_doc": "07707650000110", "tomador_nome": "Santander", "valor": "3888.39",
             "competencia": "2026-10-16", "data_emissao": "2026-10-16", "status": "importada", "numero": "28"}]
    cand = {"tomador_doc": "07207996000150", "valor": "3888.39", "competencia": "2026-12-04"}
    out = riscos_duplicidade(cand, hist, regras, date(2026, 12, 4))
    assert out and "outro tomador" in out[0] and "nº 28" in out[0]


def test_duplicada_no_registro_nao_e_enviada(cfg, cliente, certificado):
    api = ApiFalsa()
    r1 = _lote(cfg, cliente, certificado, {"notas": [{"ref": "a1", "tomador": "cliente-a"}]}, api)
    assert r1["notas"][0]["status"] == "emitida"
    r2 = _lote(cfg, cliente, certificado, {"notas": [{"ref": "a1-de-novo", "tomador": "cliente-a"}]}, api)
    assert r2["notas"][0]["status"] == "duplicada"
    assert "Mesmo tomador, valor e competência" in r2["notas"][0]["riscos_duplicidade"][0]
    assert len(api.enviados) == 1
    assert r2["whatsapp"]["mensagem"] is None and r2["whatsapp"]["anexos"] == []


def test_duplicada_dentro_do_mesmo_lote(cfg, cliente, certificado):
    api = ApiFalsa()
    pedido = {"notas": [{"ref": "x1", "tomador": "cliente-a"}, {"ref": "x2", "tomador": "cliente-a"}]}
    r = _lote(cfg, cliente, certificado, pedido, api)
    assert [n["status"] for n in r["notas"]] == ["emitida", "duplicada"]
    assert len(api.enviados) == 1


def test_liberar_duplicada_explicitamente(cfg, cliente, certificado):
    api = ApiFalsa()
    pedido = {"notas": [{"ref": "x1", "tomador": "cliente-a"}, {"ref": "x2", "tomador": "cliente-a"}]}
    r = _lote(cfg, cliente, certificado, pedido, api, liberar={"x2"})
    assert [n["status"] for n in r["notas"]] == ["emitida", "emitida"]


def test_dps_ja_existente_no_servidor_vira_duplicada(cfg, cliente, certificado):
    from nfse_carimar.dps import id_dps

    ident = id_dps("1302603", cliente.cnpj, "1", 1)
    api = ApiFalsa(existentes={ident: "X" * 50})
    r = _lote(cfg, cliente, certificado, {"notas": [{"ref": "a1", "tomador": "cliente-a"}]}, api)
    assert r["notas"][0]["status"] == "duplicada"
    assert ident in r["notas"][0]["erro"]
    assert api.enviados == []


def test_envio_pendente_e_resolvido_antes_de_emitir(cfg, cliente, certificado, monkeypatch):
    monkeypatch.setattr("nfse_carimar.fluxo.time.sleep", lambda s: None)
    api = ApiFalsa(erros=[ErroConexao("Tempo esgotado.", incerto=True)])
    # simula: servidor gerou a nota, mas a resposta não chegou e a consulta também falhou
    api.chave_por_dps = lambda ident: None
    r1 = _lote(cfg, cliente, certificado, {"notas": [{"ref": "a1", "tomador": "cliente-a"}]}, api)
    assert r1["notas"][0]["status"] == "erro" and "INCERTA" in r1["notas"][0]["erro"]
    reg = Registro(cfg.arquivo_registro)
    assert reg.pendentes("exemplo", "homologacao")
    # na próxima execução a consulta acha a nota: ela é registrada e a nova checagem acusa duplicidade
    api2 = ApiFalsa()
    xml_dps = api.enviados[0]
    api2.emitir(xml_dps)  # "servidor" já tinha gerado
    api2.enviados.clear()
    r2 = _lote(cfg, cliente, certificado, {"notas": [{"ref": "a1", "tomador": "cliente-a"}]}, api2)
    assert r2["notas"][0]["status"] == "duplicada"
    assert api2.enviados == []
    pend = Registro(cfg.arquivo_registro).notas_cliente("exemplo", "homologacao")[0]
    assert pend["status"] == "emitida" and Path(pend["pdf"]).is_file()


# ------------------------------------------------------------------ resumo e mensagem

def test_mensagem_whatsapp():
    assert mensagem_whatsapp(0) is None
    assert mensagem_whatsapp(1) == MSG_UMA == "Segue a nota fiscal solicitada."
    assert mensagem_whatsapp(3) == MSG_VARIAS == "Seguem as notas fiscais solicitadas."


def test_resumo_completo_do_lote(cfg, cliente, certificado):
    api = ApiFalsa()
    r = _lote(cfg, cliente, certificado, PEDIDO_3, api)
    json.dumps(r, ensure_ascii=False)  # serializável
    assert [n["status"] for n in r["notas"]] == ["emitida"] * 3
    assert r["whatsapp"]["mensagem"] == MSG_VARIAS
    assert r["whatsapp"]["contato"] == "Nome do contato"
    for n in r["notas"]:
        assert Path(n["pdf"]).is_absolute() and Path(n["pdf"]).is_file()
        assert Path(n["xml"]).is_absolute() and Path(n["xml"]).is_file()
        assert Path(n["pdf"]).read_bytes().startswith(b"%PDF")
        assert n["pdf_origem"] == "local_nt008"
        assert "/_homologacao/exemplo/2026-12/" in n["pdf"].replace("\\", "/")
        assert Path(n["pdf"]).name.startswith(f"NFSe_{n['numero']}_")
    assert r["whatsapp"]["anexos"] == [n["pdf"] for n in r["notas"]]
    assert r["notas"][0]["descricao"] == "PRESTAÇÃO DE SERVIÇO - VENCIMENTO 20/01/2027."
    assert r["notas"][1]["valor"] == "1234.56"
    assert r["totais"]["emitida"] == 3


def test_resumo_exclui_erros_e_duplicadas_da_mensagem(cfg, cliente, certificado):
    api = ApiFalsa(erros=[None, erro_api("E0700", "Valor de IRRF inválido")])
    pedido = {"notas": PEDIDO_3["notas"] + [{"ref": "dup", "tomador": "cliente-a"}]}
    r = _lote(cfg, cliente, certificado, pedido, api)
    st = {n["ref"]: n["status"] for n in r["notas"]}
    assert st == {"a1": "emitida", "a2": "erro", "pf": "emitida", "dup": "duplicada"}
    assert r["whatsapp"]["mensagem"] == MSG_VARIAS
    assert len(r["whatsapp"]["anexos"]) == 2
    erro = next(n for n in r["notas"] if n["ref"] == "a2")["erro"]
    assert "E0700: Valor de IRRF inválido" in erro


def test_uma_emitida_mensagem_no_singular(cfg, cliente, certificado):
    api = ApiFalsa(erros=[erro_api("E0714", "Arquivo enviado com erro na assinatura.")])
    pedido = {"notas": [{"ref": "a", "tomador": "cliente-a"},
                        {"ref": "b", "tomador": "cliente-a", "valor": 50, "descricao": "OUTRO."}]}
    r = _lote(cfg, cliente, certificado, pedido, api)
    assert [n["status"] for n in r["notas"]] == ["erro", "emitida"]  # E0714 não interrompe o lote
    assert r["whatsapp"]["mensagem"] == MSG_UMA


def test_nome_de_arquivo_padronizado():
    assert nome_base("123", "João & Filhos / Ltda.") == "NFSe_123_Joao Filhos Ltda"
    assert nome_arquivo_seguro("A:B*C?<>|\"D") == "ABCD"
    assert nome_arquivo_seguro("Héloïsa  Ferreira") == "Heloisa Ferreira"


def test_dry_run_assina_valida_e_nao_envia(cfg, cliente, certificado):
    r = _lote(cfg, cliente, certificado, PEDIDO_3, None, dry_run=True)
    assert [n["status"] for n in r["notas"]] == ["dry_run"] * 3
    assert all(n["assinado"] for n in r["notas"])
    assert all(Path(n["xml"]).is_file() for n in r["notas"])
    assert r["whatsapp"]["mensagem"] is None
    assert not cfg.arquivo_registro.exists()  # nada registrado


# ------------------------------------------------------------------ produção

def test_producao_exige_cliente_confirmado(cfg, cliente, certificado):
    with pytest.raises(ErroDados, match="confirmado: false"):
        _lote(cfg, cliente, certificado, PEDIDO_3, ApiFalsa(), amb="producao")


def test_producao_exige_codigo_de_confirmacao(cfg, cliente, certificado):
    cliente.dados["confirmado"] = True
    api = ApiFalsa()
    r = _lote(cfg, cliente, certificado, PEDIDO_3, api, amb="producao")
    assert [n["status"] for n in r["notas"]] == ["aguardando_confirmacao"] * 3
    assert api.enviados == [] and "--confirmar" in r["acao_necessaria"]
    for n in r["notas"]:
        assert n["tomador"] and n["valor"] and n["competencia"] and n["descricao"]
    assert r["prestador"]["cnpj"] == cliente.cnpj
    errado = _lote(cfg, cliente, certificado, PEDIDO_3, api, amb="producao", codigo_confirmado="ERRADO")
    assert api.enviados == [] and errado["notas"][0]["status"] == "aguardando_confirmacao"
    ok = _lote(cfg, cliente, certificado, PEDIDO_3, api, amb="producao", codigo_confirmado=r["codigo_confirmacao"])
    assert [n["status"] for n in ok["notas"]] == ["emitida"] * 3
    assert "/saida/exemplo/2026-12/" in ok["notas"][0]["pdf"].replace("\\", "/")


def test_codigo_muda_se_pedido_mudar(cfg, cliente, certificado):
    cliente.dados["confirmado"] = True
    r1 = _lote(cfg, cliente, certificado, PEDIDO_3, ApiFalsa(), amb="producao")
    outro = json.loads(json.dumps(PEDIDO_3))
    outro["notas"][2]["valor"] = 301
    r2 = _lote(cfg, cliente, certificado, outro, ApiFalsa(), amb="producao")
    assert r1["codigo_confirmacao"] != r2["codigo_confirmacao"]


# ------------------------------------------------------------------ erros E07xx

def test_e0718_interrompe_lote_e_informa_cliente(cfg, cliente, certificado):
    msg = ("A assinatura deve ser feita com o certificado digital do emitente da DPS ou possuir uma "
           "representação concedida pelo emitente.")
    api = ApiFalsa(erros=[erro_api("E0718", msg)])
    r = _lote(cfg, cliente, certificado, PEDIDO_3, api)
    assert [n["status"] for n in r["notas"]] == ["erro", "nao_enviada", "nao_enviada"]
    assert len(api.enviados) == 1
    assert "E0718" in r["interrompido"] and "exemplo" in r["interrompido"] and cliente.cnpj in r["interrompido"]
    assert msg in r["notas"][0]["erro"]  # mensagem exata da API preservada
    assert r["notas"][0]["codigos_erro"] == ["E0718"]
    assert r["whatsapp"]["mensagem"] is None
    reg = Registro(cfg.arquivo_registro).notas_cliente("exemplo", "homologacao")
    assert reg[0]["status"] == "rejeitada"


@pytest.mark.parametrize("codigo", ["E0715", "E0716", "E0717"])
def test_erros_de_certificado_da_assinatura_interrompem(cfg, cliente, certificado, codigo):
    api = ApiFalsa(erros=[erro_api(codigo, "Certificado")])
    r = _lote(cfg, cliente, certificado, PEDIDO_3, api)
    assert r["interrompido"] and r["notas"][1]["status"] == "nao_enviada"


@pytest.mark.parametrize("codigo", ["E0700", "E0701", "E0710", "E0712", "E0713", "E0714", "E0720", "E0724"])
def test_demais_e07xx_nao_interrompem(cfg, cliente, certificado, codigo):
    api = ApiFalsa(erros=[erro_api(codigo, "Regra")])
    r = _lote(cfg, cliente, certificado, PEDIDO_3, api)
    assert r["interrompido"] is None
    assert [n["status"] for n in r["notas"]] == ["erro", "emitida", "emitida"]
