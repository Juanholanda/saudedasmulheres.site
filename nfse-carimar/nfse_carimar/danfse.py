"""Geração local do DANFSe (PDF) a partir do XML da NFS-e, conforme a NT SE/CGNFS-e nº 008
(DANFSe v2.0, versão 1.02 de 14/07/2026).

A NT 008 informa que a API de geração do DANFSe do ADN foi suspensa em 03/08/2026 e que o
documento deve ser gerado pelos sistemas emissores. Regras aplicadas aqui:
- A4 retrato, página única, borda de 1 pt e divisórias de 0,5 pt, margens de 0,30 cm;
- cabeçalho com logomarca NFS-e, "DANFSe v2.0 / Documento Auxiliar da NFS-e", município,
  ambiente gerador e tipo de ambiente; em homologação (tpAmb=2), "NFS-e SEM VALIDADE JURÍDICA"
  em vermelho;
- QR Code para https://www.nfse.gov.br/ConsultaPublica/?tpc=1&chave=<chave>, com texto abaixo;
- títulos de bloco em 7 pt negrito caixa alta, rótulos 6 pt negrito, conteúdo 7 pt;
- fundo cinza 5% no cabeçalho, títulos de bloco, "Emitente da NFS-e" e "Valor Líquido + IBS/CBS";
- só imprime informações que constam do XML da NFS-e.
Fontes: Helvetica (métrica equivalente à Arial, embutida no leitor de PDF).
"""
from __future__ import annotations

from datetime import datetime
from pathlib import Path

from lxml import etree
from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib.colors import Color, black, white
from reportlab.lib.pagesizes import A4
from reportlab.lib.units import cm
from reportlab.lib.utils import ImageReader, simpleSplit
from reportlab.pdfgen import canvas

from .util import brl, formatar_documento

NS = {"n": "http://www.sped.fazenda.gov.br/nfse"}
CINZA_5 = Color(0.95, 0.95, 0.95)
VERMELHO = Color(1, 0, 0)
LOGO = Path(__file__).parent / "recursos" / "logo_nfse.png"
URL_QR = "https://www.nfse.gov.br/ConsultaPublica/?tpc=1&chave="

TP_EMIT = {"1": "Prestador", "2": "Tomador", "3": "Intermediário"}
C_STAT = {"100": "NFS-e Gerada", "102": "NFS-e de Decisão Judicial ou Administrativa",
          "103": "NFS-e Avulsa", "107": "NFS-e MEI"}
FIN = {"0": "NFS-e regular", "1": "NFS-e de crédito", "2": "NFS-e de débito"}
AMB_GER = {"1": "Sistema Próprio do Município", "2": "Sefin Nacional"}
TP_AMB = {"1": "Produção", "2": "Homologação"}
OP_SN = {"1": "Não Optante", "2": "Optante - MEI", "3": "Optante - ME/EPP"}
REG_SN = {"1": "Tributos federais e municipal pelo SN",
          "2": "Federais pelo SN e ISSQN por fora do SN",
          "3": "Federais e municipal por fora do SN"}
TRIB_ISSQN = {"1": "Operação Tributável", "2": "Imunidade", "3": "Exportação de Serviço",
              "4": "Não Incidência"}
RET_ISSQN = {"1": "Não Retido", "2": "Retido pelo Tomador", "3": "Retido pelo Intermediário"}
REG_ESP = {"0": "Nenhum", "1": "Ato Cooperado", "2": "Estimativa", "3": "Microempresa Municipal",
           "4": "Notário ou Registrador", "5": "Profissional Autônomo", "6": "Sociedade de Profissionais",
           "9": "Outros"}


class _X:
    """Leitura simples do XML da NFS-e."""

    def __init__(self, xml: bytes):
        self.raiz = etree.fromstring(xml)
        self.inf = self.raiz.find("n:infNFSe", NS)
        if self.inf is None:
            raise ValueError("XML não é uma NFS-e (infNFSe não encontrado).")
        self.dps = self.inf.find("n:DPS/n:infDPS", NS)

    def t(self, caminho: str, base=None, padrao: str = "") -> str:
        el = (base if base is not None else self.inf).find(caminho, NS)
        return el.text.strip() if el is not None and el.text else padrao

    def d(self, caminho: str) -> str:
        return self.t(caminho, self.dps)

    def g(self, caminho: str, base=None):
        return (base if base is not None else self.inf).find(caminho, NS)


def _data(iso: str, com_hora=True) -> str:
    if not iso:
        return "-"
    try:
        dt = datetime.fromisoformat(iso)
    except ValueError:
        return iso
    return dt.strftime("%d/%m/%Y %H:%M:%S" if com_hora else "%d/%m/%Y")


def _cep(c: str) -> str:
    return f"{c[:5]}-{c[5:]}" if len(c) == 8 else (c or "-")


def _fone(f: str) -> str:
    if len(f) == 11:
        return f"({f[:2]}) {f[2:7]}-{f[7:]}"
    if len(f) == 10:
        return f"({f[:2]}) {f[2:6]}-{f[6:]}"
    return f or "-"


def _cod_trib(c: str) -> str:
    return f"{c[:2]}.{c[2:4]}.{c[4:]}" if len(c) == 6 else (c or "-")


def _v(x: str) -> str:
    return brl(x) if x not in ("", None) else "-"


class _Pagina:
    ESQ = 0.30 * cm
    LARG = 20.40 * cm

    def __init__(self, c: canvas.Canvas):
        self.c = c
        self.y = A4[1] - 0.30 * cm  # cursor no topo (coordenada reportlab)

    def titulo(self, texto: str, h=0.42 * cm):
        c = self.c
        c.setFillColor(CINZA_5)
        c.rect(self.ESQ, self.y - h, self.LARG, h, stroke=0, fill=1)
        c.setFillColor(black)
        c.setFont("Helvetica-Bold", 7)
        c.drawString(self.ESQ + 0.1 * cm, self.y - h + 0.12 * cm, texto.upper())
        c.setLineWidth(0.5)
        c.line(self.ESQ, self.y - h, self.ESQ + self.LARG, self.y - h)
        self.y -= h

    def campos(self, linhas: list[list[tuple]], h=0.62 * cm, larg_col=5.10 * cm):
        """linhas: [[(rotulo, valor, n_colunas_ocupadas), ...], ...]"""
        c = self.c
        for linha in linhas:
            x = self.ESQ
            alt = h
            # altura extra para valores longos
            for rot, val, span, *extra in linha:
                largura = larg_col * span - 0.2 * cm
                partes = simpleSplit(str(val), "Helvetica", 7, largura)
                alt = max(alt, (0.30 + 0.26 * len(partes)) * cm)
            for rot, val, span, *extra in linha:
                largura = larg_col * span
                if extra and extra[0] == "sombra":
                    c.setFillColor(CINZA_5)
                    c.rect(x, self.y - alt, largura, alt, stroke=0, fill=1)
                    c.setFillColor(black)
                c.setFont("Helvetica-Bold", 6)
                c.drawString(x + 0.1 * cm, self.y - 0.22 * cm, rot)
                c.setFont("Helvetica", 7)
                partes = simpleSplit(str(val), "Helvetica", 7, largura - 0.2 * cm)
                for i, p in enumerate(partes):
                    c.drawString(x + 0.1 * cm, self.y - (0.48 + 0.26 * i) * cm, p)
                x += largura
            self.y -= alt
        c.setLineWidth(0.5)
        c.line(self.ESQ, self.y, self.ESQ + self.LARG, self.y)

    def texto(self, rotulo: str, texto: str, min_h=1.0 * cm):
        c = self.c
        partes = []
        for paragrafo in (texto or "-").split("\n"):
            partes += simpleSplit(paragrafo, "Helvetica", 7, self.LARG - 0.2 * cm) or [""]
        alt = max(min_h, (0.36 + 0.27 * len(partes)) * cm)
        c.setFont("Helvetica-Bold", 6)
        c.drawString(self.ESQ + 0.1 * cm, self.y - 0.22 * cm, rotulo)
        c.setFont("Helvetica", 7)
        for i, p in enumerate(partes):
            c.drawString(self.ESQ + 0.1 * cm, self.y - (0.48 + 0.27 * i) * cm, p)
        self.y -= alt
        c.setLineWidth(0.5)
        c.line(self.ESQ, self.y, self.ESQ + self.LARG, self.y)

    def aviso(self, texto: str, h=0.45 * cm):
        self.c.setFont("Helvetica", 7)
        self.c.drawString(self.ESQ + 0.1 * cm, self.y - 0.3 * cm, texto)
        self.y -= h
        self.c.setLineWidth(0.5)
        self.c.line(self.ESQ, self.y, self.ESQ + self.LARG, self.y)


def _pessoa_linhas(x: _X, base, emit=False) -> list:
    if base is None:
        return []
    doc = x.t("n:CNPJ", base) or x.t("n:CPF", base) or x.t("n:NIF", base)
    if emit:
        end = base.find("n:enderNac", NS)
        cmun, uf, cep = x.t("n:cMun", end), x.t("n:UF", end), x.t("n:CEP", end)
    else:
        end = base.find("n:end", NS)
        en = end.find("n:endNac", NS) if end is not None else None
        cmun, uf, cep = x.t("n:cMun", en) if en is not None else "", "", x.t("n:CEP", en) if en is not None else ""
    municipio = ""  # o XML da DPS traz só o código IBGE; o nome do município do prestador vem de xLocEmi
    endereco = "-"
    if end is not None:
        partes = [x.t("n:xLgr", end), x.t("n:nro", end), x.t("n:xCpl", end), x.t("n:xBairro", end)]
        endereco = ", ".join(p for p in partes if p) or "-"
    return [
        [("CNPJ / CPF / NIF", formatar_documento(doc) if doc else "-", 1),
         ("Indicador Municipal", x.t("n:IM", base) or "-", 1),
         ("Telefone", _fone(x.t("n:fone", base)), 1),
         ("E-mail", x.t("n:email", base) or "-", 1)],
        [("Nome / Nome Empresarial", x.t("n:xNome", base) or "-", 4)],
        [("Endereço", endereco, 2),
         ("Município / UF", (municipio + (f" / {uf}" if uf else "")).strip(" /") or "-", 1),
         ("Código IBGE / CEP", f"{cmun or '-'} / {_cep(cep)}", 1)],
    ]


def gerar_danfse(xml_nfse: bytes, destino: Path) -> Path:
    x = _X(xml_nfse)
    destino = Path(destino)
    destino.parent.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(destino), pagesize=A4)
    chave = x.inf.get("Id", "")[3:]  # sem o prefixo "NFS"
    c.setTitle(f"DANFSe {chave}")
    c.setAuthor("carimar-nfse")
    p = _Pagina(c)
    tp_amb = x.d("n:tpAmb")

    # ---------------- cabeçalho (1,16 cm)
    h = 1.16 * cm
    c.setFillColor(CINZA_5)
    c.rect(p.ESQ, p.y - h, p.LARG, h, stroke=0, fill=1)
    c.setFillColor(black)
    if LOGO.is_file():
        c.drawImage(ImageReader(str(LOGO)), 0.49 * cm, p.y - 0.14 * cm - 0.85 * cm, width=4.0 * cm,
                    height=0.85 * cm, preserveAspectRatio=True, mask="auto")
    meio = 5.41 * cm + 10.19 * cm / 2
    c.setFont("Helvetica-Bold", 9)
    c.drawCentredString(meio, p.y - 0.40 * cm, "DANFSe v2.0")
    c.drawCentredString(meio, p.y - 0.75 * cm, "Documento Auxiliar da NFS-e")
    if tp_amb == "2":
        c.setFillColor(VERMELHO)
        c.drawCentredString(meio, p.y - 1.08 * cm, "NFS-e SEM VALIDADE JURÍDICA")
        c.setFillColor(black)
    uf_emit = x.t("n:emit/n:enderNac/n:UF")
    c.setFont("Helvetica", 8)
    c.drawString(15.72 * cm, p.y - 0.40 * cm, f"Município: {x.t('n:xLocEmi')} / {uf_emit}")
    c.setFont("Helvetica", 6)
    c.drawString(15.72 * cm, p.y - 0.75 * cm, f"Ambiente Gerador: {AMB_GER.get(x.t('n:ambGer'), '-')}")
    c.drawString(15.72 * cm, p.y - 1.00 * cm, f"Tipo de Ambiente: {TP_AMB.get(tp_amb, '-')}")
    p.y -= h
    c.line(p.ESQ, p.y, p.ESQ + p.LARG, p.y)

    # ---------------- dados da NFS-e (+ QR Code à direita)
    topo_dados = p.y
    c.setFont("Helvetica-Bold", 7)
    c.drawString(p.ESQ + 0.1 * cm, p.y - 0.25 * cm, "CHAVE DE ACESSO DA NFS-E")
    c.setFont("Helvetica", 7)
    c.drawString(p.ESQ + 0.1 * cm, p.y - 0.55 * cm, chave)
    p.y -= 0.77 * cm

    def linha_id(itens):
        for i, (rot, val, *extra) in enumerate(itens):
            x0 = p.ESQ + i * 5.10 * cm
            if extra:
                c.setFillColor(CINZA_5)
                c.rect(x0, p.y - 0.67 * cm, 5.10 * cm, 0.67 * cm, stroke=0, fill=1)
                c.setFillColor(black)
            c.setFont("Helvetica-Bold", 7)
            c.drawString(x0 + 0.1 * cm, p.y - 0.25 * cm, rot)
            c.setFont("Helvetica", 7)
            v = val if len(val) <= 37 else val[:37] + "..."
            c.drawString(x0 + 0.1 * cm, p.y - 0.55 * cm, v)
        p.y -= 0.67 * cm

    linha_id([("NÚMERO DA NFS-E", x.t("n:nNFSe")),
              ("COMPETÊNCIA DA NFS-E", _data(x.d("n:dCompet"), False)),
              ("DATA E HORA DA EMISSÃO DA NFS-E", _data(x.t("n:dhProc")))])
    linha_id([("NÚMERO DA DPS", x.d("n:nDPS")), ("SÉRIE DA DPS", x.d("n:serie")),
              ("DATA E HORA DA EMISSÃO DA DPS", _data(x.d("n:dhEmi")))])
    fin = x.d("n:finNFSe") or x.d("n:IBSCBS/n:finNFSe") or "0"
    linha_id([("EMITENTE DA NFS-E", TP_EMIT.get(x.d("n:tpEmit"), "-"), "sombra"),
              ("SITUAÇÃO DA NFS-E", C_STAT.get(x.t("n:cStat"), x.t("n:cStat"))),
              ("FINALIDADE", FIN.get(fin, fin))])
    # QR Code (X 17,48 cm; Y 1,67 cm a partir do topo da folha; 1,52 x 1,52 cm)
    qr = QrCodeWidget(URL_QR + chave)
    b = qr.getBounds()
    lado = 1.52 * cm
    d = Drawing(lado, lado, transform=[lado / (b[2] - b[0]), 0, 0, lado / (b[3] - b[1]), 0, 0])
    d.add(qr)
    renderPDF.draw(d, c, 17.48 * cm, A4[1] - 1.67 * cm - lado)
    c.setFont("Helvetica", 6)
    for i, t in enumerate(["A autenticidade desta NFS-e pode ser verificada",
                           "pela leitura deste código QR ou pela consulta da",
                           "chave de acesso no portal nacional da NFS-e"]):
        c.drawString(15.80 * cm, A4[1] - 3.42 * cm - i * 0.22 * cm, t)
    p.y = min(p.y, topo_dados - 2.84 * cm)
    c.line(p.ESQ, p.y, p.ESQ + p.LARG, p.y)

    # ---------------- prestador
    emit = x.g("n:emit")
    prest_dps = x.dps.find("n:prest", NS)
    p.titulo("Prestador / Fornecedor")
    linhas = _pessoa_linhas(x, emit, emit=True)
    linhas[2][1] = ("Município / UF", f"{x.t('n:xLocEmi')} / {x.t('n:enderNac/n:UF', emit)}", 1)
    reg = prest_dps.find("n:regTrib", NS)
    linhas.append([("Simples Nacional na Data de Competência", OP_SN.get(x.t("n:opSimpNac", reg), "-"), 2),
                   ("Regime de Apuração Tributária pelo SN",
                    REG_SN.get(x.t("n:regApTribSN", reg), "-"), 2)])
    p.campos(linhas)

    # ---------------- tomador
    toma = x.dps.find("n:toma", NS)
    if toma is None:
        p.titulo("Tomador / Adquirente da Operação")
        p.aviso("TOMADOR/ADQUIRENTE DA OPERAÇÃO NÃO IDENTIFICADO NA NFS-e")
    else:
        p.titulo("Tomador / Adquirente da Operação")
        p.campos(_pessoa_linhas(x, toma))

    # ---------------- destinatário e intermediário
    p.titulo("Destinatário da Operação")
    dest = x.dps.find("n:dest", NS)
    if dest is None:
        dest = x.dps.find("n:IBSCBS/n:dest", NS)
    if dest is None:
        p.aviso("O DESTINATÁRIO É O PRÓPRIO TOMADOR/ADQUIRENTE DA OPERAÇÃO")
    else:
        p.campos(_pessoa_linhas(x, dest))
    interm = x.dps.find("n:interm", NS)
    p.titulo("Intermediário da Operação")
    if interm is None:
        p.aviso("INTERMEDIÁRIO DA OPERAÇÃO NÃO IDENTIFICADO NA NFS-e")
    else:
        p.campos(_pessoa_linhas(x, interm))

    # ---------------- serviço
    cserv = x.dps.find("n:serv/n:cServ", NS)
    p.titulo("Serviço Prestado")
    c_mun = x.t("n:cTribMun", cserv)
    p.campos([
        [("Código de Tributação Nacional / Municipal",
          _cod_trib(x.t("n:cTribNac", cserv)) + (f" / {c_mun}" if c_mun else ""), 1),
         ("Código da NBS", x.t("n:cNBS", cserv) or "-", 1),
         ("Local da Prestação", x.t("n:xLocPrestacao"), 2)],
        [("Descrição do Código de Tributação Nacional / Municipal",
          x.t("n:xTribNac") + (f" / {x.t('n:xTribMun')}" if x.t("n:xTribMun") else ""), 4)],
    ])
    p.texto("Descrição do Serviço", x.t("n:xDescServ", cserv), min_h=1.3 * cm)

    # ---------------- tributação municipal
    tm = x.dps.find("n:valores/n:trib/n:tribMun", NS)
    val = x.g("n:valores")
    p.titulo("Tributação Municipal (ISSQN)")
    p.campos([
        [("Tipo de Tributação do ISSQN", TRIB_ISSQN.get(x.t("n:tribISSQN", tm), "-"), 1),
         ("Município de Incidência do ISSQN", x.t("n:xLocIncid") or "-", 1),
         ("Regime Especial de Tributação", REG_ESP.get(x.t("n:regTrib/n:regEspTrib", prest_dps), "-"), 1),
         ("Retenção do ISSQN", RET_ISSQN.get(x.t("n:tpRetISSQN", tm), "-"), 1)],
        [("BC ISSQN", _v(x.t("n:vBC", val)), 1),
         ("Alíquota Aplicada", (x.t("n:pAliqAplic", val) + " %") if x.t("n:pAliqAplic", val) else "-", 1),
         ("ISSQN Apurado", _v(x.t("n:vISSQN", val)), 1),
         ("Desconto Incondicionado", _v(x.d("n:valores/n:vDescCondIncond/n:vDescIncond")), 1)],
    ])

    # ---------------- tributação federal
    tf = x.dps.find("n:valores/n:trib/n:tribFed", NS)
    p.titulo("Tributação Federal (Exceto CBS)")
    if tf is None:
        p.aviso("Sem retenções federais informadas na NFS-e")
    else:
        p.campos([[("IRRF", _v(x.t("n:vRetIRRF", tf)), 1),
                   ("Contribuição Previdenciária - Retida", _v(x.t("n:vRetCP", tf)), 1),
                   ("PIS - Débito Apuração Própria", _v(x.t("n:piscofins/n:vPis", tf)), 1),
                   ("COFINS - Débito Apuração Própria", _v(x.t("n:piscofins/n:vCofins", tf)), 1)]])

    # ---------------- IBS / CBS
    ib = x.g("n:IBSCBS")
    ib_dps = x.dps.find("n:IBSCBS", NS)
    p.titulo("Tributação IBS / CBS")
    if ib is None and ib_dps is None:
        p.aviso("IBS/CBS não informados nesta NFS-e")
    else:
        tot = ib.find("n:totCIBS", NS) if ib is not None else None
        vals = ib.find("n:valores", NS) if ib is not None else None
        p.campos([
            [("CST / cClassTrib", f"{x.t('n:valores/n:trib/n:CST', ib_dps) or '-'} / "
                                  f"{x.t('n:valores/n:trib/n:cClassTrib', ib_dps) or '-'}", 1),
             ("Indicador de Operação / Município de Incidência",
              f"{x.t('n:cIndOp', ib_dps) or '-'} / {x.t('n:xLocalidadeIncid', ib) if ib is not None else '-'}", 2),
             ("Base de Cálculo Após Exclusões e Reduções", _v(x.t("n:vBC", vals)) if vals is not None else "-", 1)],
            [("Alíquota IBS Estadual / Municipal",
              f"{x.t('n:uf/n:pIBSUF', vals) or '-'} % / {x.t('n:mun/n:pIBSMun', vals) or '-'} %"
              if vals is not None else "-", 1),
             ("Valor Total Apurado do IBS", _v(x.t("n:gIBS/n:vIBSTot", tot)) if tot is not None else "-", 1),
             ("Alíquota da CBS", f"{x.t('n:fed/n:pCBS', vals) or '-'} %" if vals is not None else "-", 1),
             ("Valor Total Apurado da CBS", _v(x.t("n:gCBS/n:vCBS", tot)) if tot is not None else "-", 1)],
        ])

    # ---------------- valor total
    v_serv = x.d("n:valores/n:vServPrest/n:vServ")
    v_liq = x.t("n:vLiq", val)
    tot_nf = x.t("n:totCIBS/n:vTotNF", ib) if ib is not None else ""
    v_ibscbs = ""
    if tot_nf and v_liq:
        from decimal import Decimal
        v_ibscbs = f"{Decimal(tot_nf) - Decimal(v_liq):.2f}"
    p.titulo("Valor Total da NFS-e")
    p.campos([
        [("Valor da Operação / Serviço", _v(v_serv), 1),
         ("Desconto Condicionado", _v(x.d("n:valores/n:vDescCondIncond/n:vDescCond")), 1),
         ("Total das Retenções (ISSQN / Federais)", _v(x.t("n:vTotalRet", val)), 1),
         ("Valor Líquido da NFS-e", _v(v_liq), 1)],
        [("Total do IBS/CBS", _v(v_ibscbs), 2),
         ("Valor Líquido da NFS-e + IBS/CBS", _v(tot_nf or v_liq), 2, "sombra")],
    ])

    # ---------------- informações complementares
    info = []
    if x.d("n:serv/n:infoCompl/n:xInfComp"):
        info.append(x.d("n:serv/n:infoCompl/n:xInfComp"))
    if x.t("n:xOutInf"):
        info.append(x.t("n:xOutInf"))
    tt = x.dps.find("n:valores/n:trib/n:totTrib", NS)
    if tt is not None:
        if x.t("n:pTotTribSN", tt):
            info.append(f"Totais aproximados dos tributos (Simples Nacional): {x.t('n:pTotTribSN', tt)} %")
        elif tt.find("n:pTotTrib", NS) is not None:
            info.append("Totais aproximados dos tributos: Federais "
                        f"{x.t('n:pTotTrib/n:pTotTribFed', tt)} %, Estaduais {x.t('n:pTotTrib/n:pTotTribEst', tt)} %,"
                        f" Municipais {x.t('n:pTotTrib/n:pTotTribMun', tt)} %")
    p.titulo("Informações Complementares")
    p.texto("", "\n".join(info) or "-", min_h=0.8 * cm)

    # borda da página (1 pt)
    c.setLineWidth(1)
    c.rect(p.ESQ, p.y, p.LARG, A4[1] - 0.30 * cm - p.y)
    if p.y < 0.3 * cm:
        raise ValueError("O conteúdo não coube em uma página (exigência da NT 008).")
    c.showPage()
    c.save()
    return destino
