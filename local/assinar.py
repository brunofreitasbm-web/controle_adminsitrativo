"""Assinatura PAdES AD-RB v1.3 (ICP-Brasil) com certificado A1, usando pyHanko.

Cada assinatura tem o carimbo perto do nome (campo de assinatura, com QR pequeno do ITI) e acrescenta
ao fim do PDF uma página de assinatura (dados do documento e do signatário, QR code e instruções),
igual ao app Android e ao app Windows.
"""
import hashlib
import io
import os
import re
import tempfile
from dataclasses import dataclass
from datetime import datetime

import pymupdf as fitz
import qrcode

from asn1crypto import algos, core
from pyhanko.pdf_utils.incremental_writer import IncrementalPdfFileWriter
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.sign import fields, signers
from pyhanko.sign.ades.api import CAdESSignedAttrSpec
from pyhanko.sign.ades.cades_asn1 import (
    SigPolicyQualifierInfo, SigPolicyQualifierInfos, SignaturePolicyId, SignaturePolicyIdentifier,
)
from pyhanko.sign.fields import SigFieldSpec
from pyhanko.stamp import StaticStampStyle

# Política AD-RB v1.3 da LPA do ITI (mesmos valores do app Android).
POLITICA_OID = "2.16.76.1.7.1.11.1.3"
POLITICA_URI = "http://politicas.icpbrasil.gov.br/PA_PAdES_AD_RB_v1_3.der"
POLITICA_SHA256 = bytes.fromhex("23da544aef71f7a75dc85fa6e17a83875741e4baef41ec178258a5c86ace54dd")

LARGURA, ALTURA = 300, 84  # pontos (carimbo em escala 1)
ESCALA_MIN, ESCALA_MAX = 0.5, 1.8
DISTINTIVO = os.path.join(os.path.dirname(os.path.abspath(__file__)), "selo", "carimbo.png")  # capacete e machados, vermelho claro
VALIDADOR_ITI = "https://validar.iti.gov.br"


@dataclass
class Titular:
    nome: str
    documento: str
    rotulo: str
    validade: datetime
    emissor: str
    inicio: datetime
    serie: str


def titular(signer: signers.SimpleSigner) -> Titular:
    cert = signer.signing_cert
    cn = cert.subject.native.get("common_name", "")
    cn = cn[0] if isinstance(cn, list) else cn
    nome, _, resto = cn.partition(":")
    doc = re.sub(r"\D", "", resto)
    fmt = doc
    if len(doc) == 11:
        fmt = f"{doc[:3]}.{doc[3:6]}.{doc[6:9]}-{doc[9:]}"
    elif len(doc) == 14:
        fmt = f"{doc[:2]}.{doc[2:5]}.{doc[5:8]}/{doc[8:12]}-{doc[12:]}"
    emissor = cert.issuer.native.get("common_name", "")
    emissor = emissor[0] if isinstance(emissor, list) else emissor
    return Titular(nome.strip(), fmt, "CNPJ" if len(doc) == 14 else "CPF", cert.not_valid_after, emissor,
                   cert.not_valid_before, format(cert.serial_number, "X"))


def carregar_signer(pfx: bytes, senha: str) -> signers.SimpleSigner:
    s = signers.SimpleSigner.load_pkcs12_data(pfx, other_certs=None, passphrase=senha.encode("utf-8"))
    if s is None:
        raise ValueError("Arquivo sem chave privada")
    return s


def _politica() -> CAdESSignedAttrSpec:
    pid = SignaturePolicyId({
        "sig_policy_id": POLITICA_OID,
        "sig_policy_hash": algos.DigestInfo({
            "digest_algorithm": algos.DigestAlgorithm({"algorithm": "sha256"}),
            "digest": POLITICA_SHA256,
        }),
        "sig_policy_qualifiers": SigPolicyQualifierInfos([
            SigPolicyQualifierInfo({"sig_policy_qualifier_id": "sp_uri", "sig_qualifier": core.IA5String(POLITICA_URI)})
        ]),
    })
    return CAdESSignedAttrSpec(signature_policy_identifier=SignaturePolicyIdentifier(("signature_policy_id", pid)))


def assinar(signer: signers.SimpleSigner, pdf: bytes, pagina: int, x: float, y: float, visivel: bool = True,
            nome_arquivo: str = "documento.pdf", usar_imagem: bool = True,
            imagem_selo: str | bytes | None = None, escala: float = 1.0) -> bytes:
    """escala: tamanho proporcional do carimbo (1 = normal). x, y: fração (0..1) do canto superior esquerdo do carimbo em relação à página [pagina] (do PDF original)."""
    t = titular(signer)
    agora = datetime.now().astimezone()
    n_paginas = _num_paginas(pdf)
    pagina = min(max(pagina, 0), n_paginas - 1)
    com_pagina = _acrescentar_pagina(pdf, _pagina_assinatura(t, nome_arquivo, n_paginas, hashlib.sha256(pdf).hexdigest(),
                                                               agora, pagina + 1 if visivel else None))

    w = IncrementalPdfFileWriter(io.BytesIO(com_pagina), strict=False)
    nome_campo = _nome_campo_livre(com_pagina)
    meta = signers.PdfSignatureMetadata(
        field_name=nome_campo, md_algorithm="sha256", subfilter=fields.SigSeedSubFilter.PADES,
        cades_signed_attr_spec=_politica(), reason="Assinatura digital ICP-Brasil",
    )
    ps = signers.PdfSigner(meta, signer=signer)
    aparencia = None
    if visivel:
        x0, y0, x1, y1 = _mediabox(pdf, pagina)
        pw, ph = x1 - x0, y1 - y0
        escala = min(max(escala, ESCALA_MIN), ESCALA_MAX, pw / LARGURA, ph / ALTURA)
        w_, h_ = LARGURA * escala, ALTURA * escala
        esq = x0 + min(max(x * pw, 0), pw - w_)
        topo = y1 - min(max(y * ph, 0), ph - h_)
        data = agora.strftime("%d/%m/%Y %H:%M:%S %z")
        linhas = ["Assinado digitalmente por:", t.nome, f"{t.rotulo}: {t.documento}" if t.documento else "",
                  f"Data: {data}", f"Detalhes na página de assinatura (p. {n_paginas + 1})"]
        img_efetiva = (imagem_selo if imagem_selo is not None else DISTINTIVO) if usar_imagem else None
        fd, aparencia = tempfile.mkstemp(suffix=".pdf")  # o pyHanko lê o arquivo só na hora de assinar
        with os.fdopen(fd, "wb") as f:
            f.write(_escalar(_carimbo([l for l in linhas if l], LARGURA, ALTURA, imagem_selo=img_efetiva), w_, h_))
        estilo = StaticStampStyle.from_pdf_file(aparencia, border_width=0)
        ps = signers.PdfSigner(
            meta, signer=signer, stamp_style=estilo,
            new_field_spec=SigFieldSpec(nome_campo, on_page=pagina, box=(esq, topo - h_, esq + w_, topo)),
        )
    out = io.BytesIO()
    try:
        ps.sign_pdf(w, output=out)
    finally:
        if aparencia:
            os.remove(aparencia)
    return out.getvalue()


def _num_paginas(pdf: bytes) -> int:
    with fitz.open(stream=pdf, filetype="pdf") as d:
        return len(d)


def _nome_campo_livre(pdf: bytes) -> str:
    """Assinatura1, Assinatura2... (uma coassinatura não pode reutilizar o campo já assinado)."""
    with fitz.open(stream=pdf, filetype="pdf") as d:
        usados = {w.field_name for p in d for w in (p.widgets() or [])}
    n = 1
    while f"Assinatura{n}" in usados:
        n += 1
    return f"Assinatura{n}"


# ---------------------------------------------------------------- página de assinatura

AZUL = (0.12, 0.31, 0.47)
CINZA = (0.35, 0.35, 0.35)
A4_W, A4_H = 595.28, 841.89
MARGEM = 50


def _acrescentar_pagina(pdf: bytes, pagina_pdf: bytes) -> bytes:
    """Acrescenta a página ao fim por atualização incremental (preserva assinaturas anteriores)."""
    fd, caminho = tempfile.mkstemp(suffix=".pdf")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(pdf)
        with fitz.open(caminho) as d, fitz.open(stream=pagina_pdf, filetype="pdf") as extra:
            assinado = any(True for p in d for w in (p.widgets() or []) if w.field_type == fitz.PDF_WIDGET_TYPE_SIGNATURE)
            d.insert_pdf(extra)
            if d.can_save_incrementally():
                d.save(caminho, incremental=True, encryption=fitz.PDF_ENCRYPT_KEEP)
            elif assinado:
                raise ValueError("PDF já assinado e danificado: não dá para acrescentar a página sem invalidar a assinatura anterior")
            else:
                dados = d.tobytes(garbage=0)
                return dados
        with open(caminho, "rb") as f:
            return f.read()
    finally:
        os.remove(caminho)


def _texto(p, x, y, s, tam=10, fonte="helv", cor=(0, 0, 0)):
    p.insert_text((x, y), s, fontsize=tam, fontname=fonte, color=cor)


def _paragrafo(p, x, y, largura, s, tam=10, fonte="helv", cor=(0, 0, 0)) -> float:
    """Escreve com quebra por largura; y é a linha de base (de cima para baixo). Devolve o y da próxima linha."""
    linha = ""
    for palavra in s.split(" "):
        cand = f"{linha} {palavra}" if linha else palavra
        if linha and fitz.get_text_length(cand, fontname=fonte, fontsize=tam) > largura:
            _texto(p, x, y, linha, tam, fonte, cor)
            y += tam * 1.4
            linha = palavra
        else:
            linha = cand
    if linha:
        _texto(p, x, y, linha, tam, fonte, cor)
        y += tam * 1.4
    return y


def _ajustar(texto, fonte, base, maximo) -> float:
    nat = fitz.get_text_length(texto, fontname=fonte, fontsize=base)
    return max(base * maximo / nat, 5) if nat > maximo else base


def _qr(p, x, y, tamanho, texto=VALIDADOR_ITI):
    """QR code vetorial (retângulos), canto superior esquerdo em (x, y)."""
    q = qrcode.QRCode(error_correction=qrcode.constants.ERROR_CORRECT_M, border=0)
    q.add_data(texto)
    q.make(fit=True)
    m = q.get_matrix()
    c = tamanho / len(m)
    sh = p.new_shape()
    for i, linha in enumerate(m):
        for j, v in enumerate(linha):
            if v:
                sh.draw_rect(fitz.Rect(x + j * c, y + i * c, x + (j + 1) * c, y + (i + 1) * c))
    sh.finish(color=None, fill=(0, 0, 0), width=0)
    sh.commit()


def _carimbo(linhas, w, h, imagem_selo: str | bytes | None = DISTINTIVO) -> bytes:
    """Aparência do carimbo (igual aos apps Android e Windows): imagem/distintivo opcional à esquerda,
    dados do signatário e QR code do validador do ITI, com moldura preta."""
    d = fitz.open()
    p = d.new_page(width=w, height=h)
    p.draw_rect(fitz.Rect(0.5, 0.5, w - 0.5, h - 0.5), color=(0, 0, 0), width=1)
    esq = 6
    if w > 200 and imagem_selo:
        alt = h - 10
        larg = alt * 240 / 290
        ret = fitz.Rect(5, 5, 5 + larg, 5 + alt)
        if isinstance(imagem_selo, (bytes, bytearray)):
            p.insert_image(ret, stream=bytes(imagem_selo), keep_proportion=True)
            esq = 5 + larg + 8
        elif isinstance(imagem_selo, (str, os.PathLike)) and os.path.exists(imagem_selo):
            p.insert_image(ret, filename=str(imagem_selo), keep_proportion=True)
            esq = 5 + larg + 8
    qr = min(h - 22, 62)
    dir_ = w - 5
    if w - esq > 150 + qr:
        _qr(p, w - 6 - qr, (h - qr) / 2, qr)
        dir_ = w - 6 - qr - 6
    y = 18
    for i, l in enumerate(linhas):
        fonte = "hebo" if i == 1 else "helv"
        base = 9.5 if i == 1 else 7 if i == len(linhas) - 1 else 8
        _texto(p, esq, y, l, _ajustar(l, fonte, base, dir_ - esq), fonte)
        y += 12.5 if i == 1 else 11.5
    dados = d.tobytes()
    d.close()
    return dados


def _escalar(pdf: bytes, w: float, h: float) -> bytes:
    """Redesenha o carimbo no tamanho pedido: imagem, texto e QR code crescem ou encolhem juntos."""
    with fitz.open(stream=pdf, filetype="pdf") as src, fitz.open() as d:
        p = d.new_page(width=w, height=h)
        p.show_pdf_page(p.rect, src, 0)
        return d.tobytes()


def _pagina_assinatura(t: Titular, nome: str, paginas: int, sha256: str, agora: datetime, pagina_carimbo) -> bytes:
    d = fitz.open()
    p = d.new_page(width=A4_W, height=A4_H)
    larg = A4_W - 2 * MARGEM

    _texto(p, MARGEM, 72, "PÁGINA DE ASSINATURA DIGITAL", 17, "hebo", AZUL)
    p.draw_line((MARGEM, 82), (A4_W - MARGEM, 82), color=AZUL, width=1.2)

    _texto(p, MARGEM, 110, "Documento", 11, "hebo", AZUL)
    y = 127
    y = _paragrafo(p, MARGEM, y, larg, f"Arquivo: {nome}")
    y = _paragrafo(p, MARGEM, y, larg, f"Páginas do documento assinado: {paginas} (esta página de assinatura é a {paginas + 1}ª)")
    y = _paragrafo(p, MARGEM, y, larg, "Impressão digital (SHA-256) do documento recebido para assinatura:")
    _texto(p, MARGEM, y, sha256, 8.6, "cour")

    # Quadro do signatário
    topo, alt = A4_H - 600, 130
    _texto(p, MARGEM, topo - 14, "Assinatura", 11, "hebo", AZUL)
    p.draw_rect(fitz.Rect(MARGEM, topo, MARGEM + larg, topo + alt), color=AZUL, fill=(0.94, 0.96, 0.98), width=1)
    p.draw_rect(fitz.Rect(MARGEM, topo, MARGEM + 5, topo + alt), color=None, fill=AZUL)
    fmt = "%d/%m/%Y"
    linhas = [
        "ASSINADO DIGITALMENTE POR",
        t.nome,
        f"{t.rotulo}: {t.documento}" if t.documento else None,
        "Data e hora: " + agora.strftime("%d/%m/%Y às %H:%M:%S (%z)"),
        f"Certificado ICP-Brasil emitido por: {t.emissor}" if t.emissor else None,
        f"Nº de série do certificado: {t.serie} (válido de {t.inicio.strftime(fmt)} a {t.validade.strftime(fmt)})",
        f"Padrão: PAdES AD-RB v1.3 (política ICP-Brasil {POLITICA_OID}), SHA-256",
    ]
    y = topo + 20
    for i, l in enumerate(x for x in linhas if x):
        fonte, base = ("hebo", 8.5) if i == 0 else ("hebo", 14) if i == 1 else ("helv", 9)
        _texto(p, MARGEM + 18, y, l, _ajustar(l, fonte, base, larg - 30), fonte, AZUL if i == 0 else (0, 0, 0))
        y += 17 if i == 1 else 14

    # Verificação
    vy = topo + alt + 34
    _texto(p, MARGEM, vy, "Como verificar a autenticidade", 11, "hebo", AZUL)
    qr = 118
    _qr(p, MARGEM, vy + 12, qr)
    _texto(p, MARGEM + 6, vy + 12 + qr + 11, "validar.iti.gov.br", 7.5, "helv", CINZA)
    tx = MARGEM + qr + 18
    ty = vy + 22
    for passo in [
        "1. Leia o QR code ao lado ou acesse validar.iti.gov.br (Verificador oficial do ITI, gratuito).",
        "2. Envie este arquivo PDF. Use o arquivo digital original: uma cópia impressa, digitalizada ou \"printada\" não contém a assinatura.",
        "3. O verificador confere se o certificado pertence à ICP-Brasil, se estava válido na data, se o documento não foi "
        "alterado depois de assinado e se a política de assinatura foi seguida.",
        f"No computador, o Adobe Acrobat Reader também mostra o painel de assinaturas ao clicar no carimbo de assinatura da página {pagina_carimbo}."
        if pagina_carimbo else "No computador, o Adobe Acrobat Reader também mostra a assinatura no painel de assinaturas.",
    ]:
        ty = _paragrafo(p, tx, ty, A4_W - MARGEM - tx, passo, 9.5) + 4

    fy = A4_H - 120
    p.draw_line((MARGEM, fy - 14), (A4_W - MARGEM, fy - 14), color=(0.8, 0.8, 0.8), width=0.6)
    for s in [
        "Documento assinado digitalmente com certificado digital ICP-Brasil, nos termos da Medida Provisória nº 2.200-2/2001 "
        "(art. 10, § 1º), que lhe confere presunção de veracidade em relação ao signatário, e da Lei nº 14.063/2020 "
        "(assinatura eletrônica qualificada).",
        "A validade jurídica está na assinatura criptográfica embutida neste arquivo, não na aparência desta página. "
        "Qualquer alteração no documento, inclusive nesta página, é detectada pelo verificador.",
    ]:
        fy = _paragrafo(p, MARGEM, fy, larg, s, 8, cor=CINZA) + 4
    dados = d.tobytes()
    d.close()
    return dados


def _mediabox(pdf: bytes, pagina: int):
    import pymupdf as fitz
    with fitz.open(stream=pdf, filetype="pdf") as d:
        p = d[pagina]
        r = p.mediabox
        return (r.x0, r.y0, r.x1, r.y1)
