"""Teste ponta a ponta com um certificado de mentira (não usa o seu A1)."""
import datetime
import io
import tempfile
from pathlib import Path

import pymupdf as fitz
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from pyhanko.pdf_utils.reader import PdfFileReader
from pyhanko.sign.validation import validate_pdf_signature

import assinar
import cofre

k = rsa.generate_private_key(65537, 2048)
n = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "JOAO DA SILVA:12345678909")])
c = (x509.CertificateBuilder().subject_name(n).issuer_name(n).public_key(k.public_key()).serial_number(1)
     .not_valid_before(datetime.datetime(2025, 1, 1)).not_valid_after(datetime.datetime(2030, 1, 1)).sign(k, hashes.SHA256()))
pfx = serialization.pkcs12.serialize_key_and_certificates(b"t", k, c, None, serialization.BestAvailableEncryption(b"123"))

tmp = Path(tempfile.mkdtemp())
cofre.DADOS, cofre.PFX, cofre.SENHA = tmp, tmp / "c.pfx", tmp / "s.bin"
cofre.salvar(pfx, "minhasenha")
assert cofre.carregar()[1] == "minhasenha"
print("senha cifrada em disco:", cofre.SENHA.read_bytes() != b"minhasenha")

d = fitz.open(); d.new_page(); d.new_page()
sg = assinar.carregar_signer(pfx, "123")
print(assinar.titular(sg))
for vis in (True, False):
    out = assinar.assinar(sg, d.tobytes(), 1, .1, .8, vis, nome_arquivo="contrato.pdf")
    sig = PdfFileReader(io.BytesIO(out)).embedded_signatures[0]
    st = validate_pdf_signature(sig)
    with fitz.open(stream=out, filetype="pdf") as r:
        texto = r[-1].get_text()
        assert len(r) == 3 and "PÁGINA DE ASSINATURA DIGITAL" in texto and "contrato.pdf" in texto, "página de assinatura"
        assert bool(r[1].widgets() and list(r[1].widgets())) == vis, "carimbo na página escolhida"
    assert st.intact  # "valid" exige cadeia confiável; o certificado do teste é autoassinado
    print("visivel", vis, "| integra:", st.intact, "| PAdES:", sig.sig_object["/SubFilter"],
          "| política ICP-Brasil:", bytes([0x60,0x4c,1,7,1,0x0b,1,3]) in sig.pkcs7_content, "| páginas: 3")

# coassinatura: acrescenta outra página e mantém a primeira assinatura íntegra
out2 = assinar.assinar(sg, out, 0, .5, .8, True, nome_arquivo="saida.pdf")
sigs = PdfFileReader(io.BytesIO(out2)).embedded_signatures
assert len(sigs) == 2 and all(validate_pdf_signature(x).intact for x in sigs)
with fitz.open(stream=out2, filetype="pdf") as r:
    assert len(r) == 4
print("coassinatura: 2 assinaturas íntegras, 4 páginas")
(tmp / "saida.pdf").write_bytes(out)
print("pdf em", tmp / "saida.pdf")

# --- Teste do botão Compartilhar (WhatsApp Web) ---
from unittest.mock import patch
import app as app_mod

app_mod.SAIDA = tmp
client = app_mod.app.test_client()
headers = {"Host": "127.0.0.1:5055", "X-Token": app_mod.TOKEN}
abertas = []
with patch.object(app_mod.webbrowser, "open", side_effect=lambda u, **kw: abertas.append(u) or True), \
     patch.object(app_mod, "_copiar_arquivos_clipboard", return_value=True):
    resp = client.post("/api/compartilhar-whatsapp", json={"arquivos": ["saida.pdf"]}, headers=headers)
    assert resp.status_code == 200, resp.get_data(as_text=True)
    dados = resp.get_json()
    assert dados["ok"] is True and dados["copiado"] is True
    assert len(abertas) == 1 and abertas[0].startswith("https://web.whatsapp.com/send?text=")
    assert "saida.pdf" in abertas[0]
    # Path traversal deve ser bloqueado (404)
    resp_bad = client.post("/api/compartilhar-whatsapp", json={"arquivos": ["../app.py"]}, headers=headers)
    assert resp_bad.status_code == 404
    # Sem token CSRF deve retornar 403
    resp_csrf = client.post("/api/compartilhar-whatsapp", json={"arquivos": ["saida.pdf"]}, headers={"Host": "127.0.0.1:5055"})
    assert resp_csrf.status_code == 403
print("compartilhar WhatsApp Web: OK (URL válida, CSRF e path traversal protegidos)")

# --- Teste do auto-atualizador Git (fast-forward + proteção de alterações locais) ---
import subprocess
import atualizador

git_tmp = Path(tempfile.mkdtemp())
bare = git_tmp / "origin.git"
clone_a = git_tmp / "a"
clone_b = git_tmp / "b"
subprocess.run(["git", "init", "--bare", str(bare)], check=True, capture_output=True)
subprocess.run(["git", "clone", str(bare), str(clone_a)], check=True, capture_output=True)
for k_cfg, v_cfg in (("user.name", "Teste"), ("user.email", "t@example.com")):
    subprocess.run(["git", "-C", str(clone_a), "config", k_cfg, v_cfg], check=True)
(clone_a / "arq.txt").write_text("v1\n", encoding="utf-8")
subprocess.run(["git", "-C", str(clone_a), "add", "arq.txt"], check=True)
subprocess.run(["git", "-C", str(clone_a), "commit", "-m", "v1"], check=True, capture_output=True)
subprocess.run(["git", "-C", str(clone_a), "branch", "-M", "main"], check=True)
subprocess.run(["git", "-C", str(clone_a), "push", "-u", "origin", "main"], check=True, capture_output=True)

subprocess.run(["git", "clone", "-b", "main", str(bare), str(clone_b)], check=True, capture_output=True)
# Novo commit no clone_a -> push para origin
(clone_a / "arq.txt").write_text("v2\n", encoding="utf-8")
subprocess.run(["git", "-C", str(clone_a), "commit", "-am", "v2"], check=True, capture_output=True)
subprocess.run(["git", "-C", str(clone_a), "push", "origin", "main"], check=True, capture_output=True)

repo_orig, dados_orig = atualizador.REPO, atualizador.DADOS
try:
    atualizador.REPO = clone_b
    atualizador.DADOS = clone_b / ".dados_teste"
    atualizador.LOG_ARQUIVO = atualizador.DADOS / "atualizacao.log"

    # 1) Clone limpo deve atualizar automaticamente
    res_upd = atualizador.atualizar()
    assert res_upd.status == "atualizado", res_upd
    assert (clone_b / "arq.txt").read_text(encoding="utf-8").strip() == "v2"

    # 2) Novo commit remoto + alteração local não salva -> NÃO sobrescreve
    (clone_a / "arq.txt").write_text("v3\n", encoding="utf-8")
    subprocess.run(["git", "-C", str(clone_a), "commit", "-am", "v3"], check=True, capture_output=True)
    subprocess.run(["git", "-C", str(clone_a), "push", "origin", "main"], check=True, capture_output=True)
    (clone_b / "arq.txt").write_text("edicao-local\n", encoding="utf-8")
    res_dirty = atualizador.atualizar()
    assert res_dirty.status == "sujo", res_dirty
    assert (clone_b / "arq.txt").read_text(encoding="utf-8").strip() == "edicao-local"
finally:
    atualizador.REPO = repo_orig
    atualizador.DADOS = dados_orig
    atualizador.LOG_ARQUIVO = dados_orig / "atualizacao.log"
print("auto-atualizador Git: OK (fast-forward automático + proteção de alterações locais)")

# --- Teste de imagem opcional e upload de imagem personalizada do carimbo ---
# 1) Assinatura sem imagem no carimbo (usar_imagem=False)
out_sem_img = assinar.assinar(sg, d.tobytes(), 0, .1, .8, True, nome_arquivo="sem_img.pdf", usar_imagem=False)
sig_sem = PdfFileReader(io.BytesIO(out_sem_img)).embedded_signatures[0]
assert validate_pdf_signature(sig_sem).intact

# 2) Upload, validação de erros e restauração via endpoints /api/selo/*
pix_teste = fitz.Pixmap(fitz.csRGB, fitz.IRect(0, 0, 32, 32), False)
pix_teste.set_rect(pix_teste.irect, (40, 90, 140))
png_teste = pix_teste.tobytes("png")

st_ini = client.get("/api/selo/status", headers=headers).get_json()
assert st_ini["ok"] is True and st_ini["personalizada"] is False

# Formato inválido -> 400
r_fmt = client.post("/api/selo/imagem", data={"imagem": (io.BytesIO(b"texto"), "logo.txt")}, headers=headers)
assert r_fmt.status_code == 400

# Tamanho > 5 MB -> 400
r_big = client.post("/api/selo/imagem", data={"imagem": (io.BytesIO(b"\x89PNG" + b"0" * (5 * 1024 * 1024 + 10)), "grande.png")}, headers=headers)
assert r_big.status_code == 400

# Upload válido -> 200 e status personalizada=True
r_ok = client.post("/api/selo/imagem", data={"imagem": (io.BytesIO(png_teste), "nova_logo.png")}, headers=headers)
assert r_ok.status_code == 200 and r_ok.get_json()["personalizada"] is True
assert client.get("/api/selo/imagem", headers=headers).status_code == 200

# Assinatura usando a imagem personalizada
out_custom = assinar.assinar(sg, d.tobytes(), 0, .1, .8, True, nome_arquivo="custom.pdf",
                             usar_imagem=True, imagem_selo=str(app_mod._selo_custom_path()))
assert validate_pdf_signature(PdfFileReader(io.BytesIO(out_custom)).embedded_signatures[0]).intact

# Restaurar padrão -> remove personalizada
r_del = client.delete("/api/selo/imagem", headers=headers)
assert r_del.status_code == 200 and r_del.get_json()["personalizada"] is False
print("imagem opcional do carimbo (checkbox + upload + validações + restaurar padrão): OK")

# --- Tamanho do carimbo (escala proporcional, com limites e sem sair da página) ---
for esc, esperado in ((0.5, 0.5), (1, 1), (1.8, 1.8), (9, 1.8), (0.01, 0.5)):
    o = assinar.assinar(sg, d.tobytes(), 0, .02, .3, True, escala=esc)
    assert validate_pdf_signature(PdfFileReader(io.BytesIO(o)).embedded_signatures[0]).intact
    with fitz.open(stream=o, filetype="pdf") as r:
        ret = next(r[0].widgets()).rect
        assert abs(ret.width - 300 * esperado) < 1 and abs(ret.height - 84 * esperado) < 1, (esc, ret)
r_prev = client.post("/api/preview", data={"pdf": (io.BytesIO(d.tobytes()), "a.pdf")}, headers=headers)
assert float(r_prev.headers["X-Largura"]) == 595 and float(r_prev.headers["X-Altura"]) == 842
with patch.object(app_mod, "_signer", return_value=sg):
    r_ass = client.post("/api/assinar", data={"pdf": (io.BytesIO(d.tobytes()), "tam.pdf"), "x": ".02", "y": ".3", "escala": "1.5"}, headers=headers)
assert r_ass.get_json()["resultados"][0]["ok"], r_ass.get_json()
with fitz.open(tmp / "tam_assinado.pdf") as r:
    assert abs(next(r[0].widgets()).rect.width - 450) < 1
print("tamanho do carimbo: OK (50% a 180%, proporcional)")
