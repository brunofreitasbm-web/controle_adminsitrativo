"""Assinador de PDF local (A1, PAdES AD-RB). Roda só em 127.0.0.1 — nada sai do seu computador."""
import hmac
import io
import os
import re
import secrets
import subprocess
import sys
import time
import urllib.parse
import webbrowser
from pathlib import Path

import pymupdf as fitz
from flask import Flask, abort, jsonify, render_template_string, request, send_file

import assinar
import atualizador
import cofre

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
WHATSAPP_WEB_BASE = "https://web.whatsapp.com/send?text="
MAX_SELO_BYTES = 5 * 1024 * 1024  # 5 MB
EXTENSOES_IMAGEM = {".png", ".jpg", ".jpeg", ".webp"}


def _selo_custom_path() -> Path:
    return cofre.DADOS / "selo_custom.png"

app = Flask(__name__)
app.config["MAX_CONTENT_LENGTH"] = 200 * 1024 * 1024
SAIDA = Path.home() / "Downloads" / "Assinados"


TOKEN = secrets.token_urlsafe(32)  # novo a cada execução; só a nossa página (mesma origem) o conhece
HOSTS = {"127.0.0.1:5055", "localhost:5055"}


@app.before_request
def proteger():
    # Anti DNS-rebinding: só aceita Host local. Anti-CSRF: exige o token num header customizado
    # (sites externos não conseguem enviá-lo sem preflight CORS, que não aprovamos).
    if request.host not in HOSTS:
        abort(403)
    if request.path.startswith("/api/"):
        if not hmac.compare_digest(request.headers.get("X-Token", ""), TOKEN):
            abort(403)
        origem = request.headers.get("Origin")
        if origem and origem not in {"http://" + h for h in HOSTS}:
            abort(403)


def _signer():
    if not cofre.existe():
        return None
    pfx, senha = cofre.carregar()
    return assinar.carregar_signer(pfx, senha)


@app.get("/")
def index():
    return render_template_string(HTML, token=TOKEN)


@app.get("/api/certificado")
def cert_info():
    try:
        s = _signer()
    except Exception as e:  # noqa: BLE001
        return jsonify(ok=False, erro=str(e))
    if not s:
        return jsonify(ok=False)
    t = assinar.titular(s)
    return jsonify(ok=True, nome=t.nome, documento=f"{t.rotulo} {t.documento}", emissor=t.emissor,
                   validade=t.validade.strftime("%d/%m/%Y"), vencido=t.validade.timestamp() < time.time())


@app.post("/api/certificado")
def cert_salvar():
    pfx = request.files["pfx"].read()
    senha = request.form["senha"]
    try:
        assinar.carregar_signer(pfx, senha)
    except Exception:  # noqa: BLE001
        return jsonify(ok=False, erro="Senha incorreta ou arquivo inválido"), 400
    cofre.salvar(pfx, senha)
    return jsonify(ok=True)


@app.delete("/api/certificado")
def cert_remover():
    cofre.remover()
    return jsonify(ok=True)


@app.post("/api/preview")
def preview():
    pdf = request.files["pdf"].read()
    pagina = int(request.form.get("pagina", 0))
    with fitz.open(stream=pdf, filetype="pdf") as d:
        n = len(d)
        pg = d[min(max(pagina, 0), n - 1)]
        larg, alt = pg.mediabox.width, pg.mediabox.height
        png = pg.get_pixmap(dpi=70).tobytes("png")
    r = send_file(io.BytesIO(png), mimetype="image/png")
    r.headers["X-Paginas"] = str(n)
    r.headers["X-Largura"], r.headers["X-Altura"] = str(larg), str(alt)  # em pontos
    return r


@app.post("/api/assinar")
def assinar_pdfs():
    s = _signer()
    if not s:
        return jsonify(erro="Cadastre o certificado primeiro"), 400
    x, y = float(request.form["x"]), float(request.form["y"])
    escala = float(request.form.get("escala", 1))
    pagina = int(request.form.get("pagina", 0))
    visivel = request.form.get("visivel", "1") == "1"
    usar_imagem = request.form.get("usar_imagem", "1") == "1"
    custom = _selo_custom_path()
    imagem_selo = str(custom) if custom.is_file() else None
    SAIDA.mkdir(parents=True, exist_ok=True)
    resultados = []
    for f in request.files.getlist("pdf"):
        base = re.sub(r"[^\w.\- ]", "_", Path(f.filename).stem)
        try:
            dados = f.read()
            with fitz.open(stream=dados, filetype="pdf") as d:
                pg = min(pagina, len(d) - 1)
            destino = SAIDA / f"{base}_assinado.pdf"
            destino.write_bytes(assinar.assinar(
                s, dados, pg, x, y, visivel,
                nome_arquivo=f.filename or "documento.pdf",
                usar_imagem=usar_imagem,
                imagem_selo=imagem_selo,
                escala=escala,
            ))
            resultados.append({"arquivo": destino.name, "ok": True})
        except Exception as e:  # noqa: BLE001
            resultados.append({"arquivo": f.filename, "ok": False, "erro": str(e)})
    return jsonify(pasta=str(SAIDA), resultados=resultados)


@app.get("/api/selo/status")
def selo_status():
    custom = _selo_custom_path().is_file()
    padrao = os.path.isfile(assinar.DISTINTIVO)
    ativa = "personalizada" if custom else ("padrao" if padrao else "nenhuma")
    return jsonify(ok=True, personalizada=custom, padrao=padrao, ativa=ativa)


@app.get("/api/selo/imagem")
def selo_imagem():
    custom = _selo_custom_path()
    alvo = custom if custom.is_file() else Path(assinar.DISTINTIVO)
    if not alvo.is_file():
        abort(404)
    r = send_file(alvo, mimetype="image/png")
    r.headers["Cache-Control"] = "no-store"
    return r


@app.post("/api/selo/imagem")
def selo_upload():
    arq = request.files.get("imagem")
    if not arq or not arq.filename:
        return jsonify(ok=False, erro="Selecione um arquivo de imagem."), 400
    ext = Path(arq.filename).suffix.lower()
    if ext not in EXTENSOES_IMAGEM:
        return jsonify(ok=False, erro="Formato não suportado. Use PNG, JPG ou WebP."), 400
    dados = arq.read(MAX_SELO_BYTES + 1)
    if len(dados) == 0:
        return jsonify(ok=False, erro="Arquivo vazio."), 400
    if len(dados) > MAX_SELO_BYTES:
        return jsonify(ok=False, erro="Imagem muito grande (máximo 5 MB)."), 400
    try:
        # Valida que é uma imagem legível e normaliza como PNG local (sem envio externo)
        pix = fitz.Pixmap(dados)
        png_bytes = pix.tobytes("png")
    except Exception:  # noqa: BLE001
        return jsonify(ok=False, erro="Arquivo inválido ou imagem corrompida."), 400
    cofre.DADOS.mkdir(parents=True, exist_ok=True)
    _selo_custom_path().write_bytes(png_bytes)
    return jsonify(ok=True, personalizada=True, ativa="personalizada")


@app.delete("/api/selo/imagem")
def selo_restaurar():
    custom = _selo_custom_path()
    if custom.is_file():
        custom.unlink()
    padrao = os.path.isfile(assinar.DISTINTIVO)
    return jsonify(ok=True, personalizada=False, padrao=padrao, ativa="padrao" if padrao else "nenhuma")


@app.post("/api/abrir-pasta")
def abrir_pasta():
    SAIDA.mkdir(parents=True, exist_ok=True)
    os.startfile(SAIDA)  # abre no Explorer (só Windows)
    return jsonify(ok=True)


def _copiar_arquivos_clipboard(caminhos: list[Path]) -> bool:
    """Copia os arquivos para a Área de Transferência do Windows (CF_HDROP) para colar com Ctrl+V."""
    if sys.platform != "win32" or not caminhos:
        return False
    try:
        cmd = "$p = @($input | Where-Object { $_ -ne '' }); if ($p.Count -gt 0) { Set-Clipboard -LiteralPath $p }"
        entrada = "\n".join(str(c) for c in caminhos) + "\n"
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            input=entrada,
            text=True,
            capture_output=True,
            timeout=10,
            creationflags=_NO_WINDOW,
        )
        return r.returncode == 0
    except Exception:  # noqa: BLE001
        return False


def _url_whatsapp_web(caminhos: list[Path]) -> str:
    """Monta a URL do WhatsApp Web com o texto codificado contendo o(s) arquivo(s) assinado(s)."""
    if len(caminhos) == 1:
        texto = f"Segue o documento assinado digitalmente: {caminhos[0].name}\n{caminhos[0]}"
    else:
        lista = "\n".join(f"- {c.name}" for c in caminhos)
        texto = f"Seguem os documentos assinados digitalmente:\n{lista}"
    return WHATSAPP_WEB_BASE + urllib.parse.quote(texto, safe="")


@app.post("/api/compartilhar-whatsapp")
def compartilhar_whatsapp():
    dados = request.get_json(silent=True) or {}
    nomes = dados.get("arquivos") or []
    if not isinstance(nomes, list) or not nomes:
        return jsonify(ok=False, erro="Nenhum arquivo informado"), 400
    base = SAIDA.resolve()
    caminhos: list[Path] = []
    for nome in nomes:
        alvo = (SAIDA / Path(str(nome)).name).resolve()
        if alvo.parent != base or not alvo.is_file():
            return jsonify(ok=False, erro=f"Arquivo não encontrado: {nome}"), 404
        caminhos.append(alvo)

    copiado = _copiar_arquivos_clipboard(caminhos)
    url = _url_whatsapp_web(caminhos)
    webbrowser.open(url, new=2)
    return jsonify(ok=True, url=url, copiado=copiado, quantidade=len(caminhos))


@app.get("/api/versao")
def versao():
    info = atualizador.versao_atual()
    info["aviso"] = os.environ.get("ASSINADOR_UPDATE_MSG", "")
    return jsonify(info)


@app.post("/api/atualizar")
def checar_atualizacao():
    return jsonify(atualizador.atualizar().como_dict())


@app.get("/api/baixar/<nome>")
def baixar(nome):
    return send_file(SAIDA / Path(nome).name, as_attachment=True)


HTML = r"""<!doctype html><html lang="pt-br"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Assinar PDF</title>
<style>
:root{--bg:#f6f7f9;--fg:#1b1f24;--card:#fff;--ac:#1f5078;--mut:#6b7480;--bd:#dde1e6}
@media(prefers-color-scheme:dark){:root{--bg:#14171a;--fg:#e8eaed;--card:#1d2125;--ac:#6aa9d8;--mut:#9aa3ad;--bd:#2d333a}}
body{margin:0;background:var(--bg);color:var(--fg);font:15px system-ui,sans-serif}
main{max-width:860px;margin:0 auto;padding:20px 16px}
h1{font-size:20px;margin:0 0 16px}.card{background:var(--card);border:1px solid var(--bd);border-radius:10px;padding:16px;margin-bottom:14px}
button{background:var(--ac);color:#fff;border:0;border-radius:8px;padding:9px 16px;font:inherit;cursor:pointer}
button.sec{background:transparent;color:var(--ac);border:1px solid var(--ac)}button:disabled{opacity:.5}
button.wpp{background:#128c7e;color:#fff;padding:6px 12px;font-size:13px}
button.wpp:hover{background:#0f766a}
.res-item{display:flex;align-items:center;justify-content:space-between;gap:10px;padding:6px 0;border-bottom:1px solid var(--bd)}
.res-item:last-of-type{border-bottom:0}
.topo{display:flex;justify-content:space-between;align-items:center;gap:10px;flex-wrap:wrap;margin-bottom:14px}
.topo h1{margin:0}
.aviso-upd{background:rgba(29,138,75,.12);border:1px solid rgba(29,138,75,.35);color:var(--fg);border-radius:8px;padding:8px 12px;margin-bottom:12px;font-size:13px}
.selo-box{display:flex;gap:14px;align-items:center;flex-wrap:wrap;margin-top:12px;padding:12px;border:1px solid var(--bd);border-radius:10px;background:var(--bg)}
.selo-box.on{border-color:var(--ac);border-style:dashed}
.selo-prev{width:64px;height:64px;border:1px solid var(--bd);border-radius:8px;background:var(--card);display:flex;align-items:center;justify-content:center;overflow:hidden;flex-shrink:0}
.selo-prev img{max-width:100%;max-height:100%;object-fit:contain;transition:opacity .15s}
.selo-prev.off img{opacity:.25;filter:grayscale(1)}
.selo-ctrl{flex:1;min-width:220px;display:flex;flex-direction:column;gap:6px}
input[type=password],input[type=number]{padding:8px;border:1px solid var(--bd);border-radius:8px;background:var(--card);color:var(--fg);font:inherit}
.mut{color:var(--mut);font-size:13px}.row{display:flex;gap:10px;flex-wrap:wrap;align-items:center}
#drop{border:2px dashed var(--bd);border-radius:10px;padding:26px;text-align:center;cursor:pointer}
#drop.on{border-color:var(--ac)}
#wrap{position:relative;display:inline-block;margin-top:10px;line-height:0;cursor:crosshair;border:1px solid var(--bd)}
#wrap img{max-width:100%;max-height:70vh}
#selo{position:absolute;box-sizing:border-box;border:2px solid #1f5078;background:rgba(31,80,120,.15);cursor:move;touch-action:none;user-select:none}
#pct{position:absolute;left:10px;top:4px;font:11px/1.2 system-ui,sans-serif;color:#1f5078;white-space:nowrap}
.alca{position:absolute;width:12px;height:12px;margin:-7px;box-sizing:border-box;background:#fff;border:2px solid #1f5078;border-radius:50%;touch-action:none}
.alca::after{content:"";position:absolute;inset:-7px}
.ok{color:#1d8a4b}.err{color:#c0392b}
</style>
<main>
<div class="topo">
  <h1>Assinar PDF <span class="mut">— A1 local</span></h1>
  <div class="row"><span id="ver" class="mut"></span><button class="sec" id="upd" style="padding:5px 10px;font-size:13px">Verificar atualização</button></div>
</div>
<div id="updaviso" class="aviso-upd" hidden></div>
<div class="card" id="certcard"></div>
<div class="card" id="signcard" hidden>
  <div id="drop">Arraste PDFs aqui ou clique para escolher (um ou vários)</div>
  <input id="files" type="file" accept="application/pdf" multiple hidden>
  <div id="lista" class="mut" style="margin-top:8px"></div>
  <!-- Componente de imagem opcional do carimbo (upload + drag-and-drop + checkbox sem apagar arquivo) -->
  <div id="seloBox" class="selo-box">
    <div id="seloPrevWrap" class="selo-prev"><img id="seloPrevImg" alt="Prévia da imagem do carimbo"></div>
    <div class="selo-ctrl">
      <div class="row">
        <label style="font-weight:600;cursor:pointer"><input id="usarImg" type="checkbox" checked> Usar imagem no carimbo</label>
        <span id="seloBadge" class="mut"></span>
      </div>
      <div class="row">
        <button type="button" class="sec" id="btnImg" style="padding:6px 12px;font-size:13px">Trocar imagem…</button>
        <button type="button" class="sec" id="btnImgReset" style="padding:6px 12px;font-size:13px" hidden>Restaurar padrão</button>
        <span class="mut">PNG, JPG ou WebP até 5 MB (ou arraste aqui). Fica salva só neste PC.</span>
      </div>
      <input id="seloFile" type="file" accept="image/png,image/jpeg,image/webp" hidden>
      <div id="seloErr" class="err" style="font-size:13px"></div>
    </div>
  </div>
  <div id="prev" hidden>
    <div class="row" style="margin-top:10px">
      <label>Página <input id="pg" type="number" min="1" value="1" style="width:70px"></label>
      <label><input id="vis" type="checkbox" checked> Carimbo visível</label>
      <span class="mut">Arraste o carimbo (ou clique na página) para posicioná-lo perto do seu nome e arraste um dos cantos para mudar o tamanho (vale para todos os PDFs). Ao final de cada PDF é acrescentada a página de assinatura com o QR code do ITI.</span>
    </div>
    <div id="wrap"><img id="img"><div id="selo"><span id="pct"></span></div></div>
  </div>
  <div class="row" style="margin-top:12px"><button id="go" disabled>ASSINAR</button><button class="sec" id="pasta">Abrir pasta dos assinados</button><span id="st"></span></div>
  <div id="res" style="margin-top:10px"></div>
</div>
</main>
<script>
const $=id=>document.getElementById(id);const T='{{token}}';
const api=(u,o={})=>fetch(u,{...o,headers:{'X-Token':T}});let arquivos=[],pos={x:.55,y:.88,e:1},pagW=595,pagH=842;
try{pos={...pos,...JSON.parse(localStorage.pos)}}catch(e){}
async function cert(){
  const r=await (await api('/api/certificado')).json(),c=$('certcard');const E=t=>String(t).replace(/[&<>]/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[m]));
  if(r.ok){c.innerHTML=`<b>${E(r.nome)}</b> · ${E(r.documento)}<br><span class="mut">${E(r.emissor)} · validade ${E(r.validade)}</span>
   ${r.vencido?'<div class="err">Certificado vencido!</div>':''}<div style="margin-top:8px"><button class="sec" id="trocar">Trocar certificado</button></div>`;
   $('signcard').hidden=false;$('trocar').onclick=()=>form(c)}
  else{form(c);if(r.erro)$('cerr').textContent=r.erro;$('signcard').hidden=true}
}
function form(c){c.innerHTML=`<b>Certificado A1</b> <span class="mut">(só precisa fazer uma vez; fica salvo neste PC)</span>
 <div class="row" style="margin-top:8px"><input type="file" id="pfx" accept=".pfx,.p12"><input type="password" id="pw" placeholder="Senha do certificado"><button id="salvar">Salvar</button></div><div id="cerr" class="err"></div>`;
 $('salvar').onclick=async()=>{const f=new FormData();f.append('pfx',$('pfx').files[0]);f.append('senha',$('pw').value);
  const r=await api('/api/certificado',{method:'POST',body:f});if(r.ok)cert();else $('cerr').textContent=(await r.json()).erro}}
$('drop').onclick=()=>$('files').click();
$('drop').ondragover=e=>{e.preventDefault();$('drop').classList.add('on')};
$('drop').ondragleave=()=>$('drop').classList.remove('on');
$('drop').ondrop=e=>{e.preventDefault();$('drop').classList.remove('on');set([...e.dataTransfer.files].filter(f=>/pdf$/i.test(f.name)))};
$('files').onchange=e=>set([...e.target.files]);
function set(l){arquivos=l;$('lista').textContent=l.map(f=>f.name).join(', ');$('go').disabled=!l.length;$('prev').hidden=!l.length;$('res').innerHTML='';if(l.length)preview()}
async function preview(){const f=new FormData();f.append('pdf',arquivos[0]);f.append('pagina',$('pg').value-1);
  const r=await api('/api/preview',{method:'POST',body:f});$('pg').max=r.headers.get('X-Paginas');
  pagW=+r.headers.get('X-Largura')||595;pagH=+r.headers.get('X-Altura')||842;
  $('img').onload=selo;$('img').src=URL.createObjectURL(await r.blob())}
$('pg').onchange=preview;
// Mesmas regras dos apps Android e Windows (StampLayout): tamanho proporcional, sempre dentro da página.
const LARG=300,ALT=84,EMIN=.5,EMAX=1.8,lim=(v,a,b)=>Math.min(Math.max(v,a),Math.max(a,b));
function encaixar(x,y,e){ // x,y em fração da página -> retângulo em pontos
  e=Math.min(lim(e,EMIN,EMAX),pagW/LARG,pagH/ALT);const w=LARG*e,h=ALT*e;
  return {l:lim(x*pagW,0,pagW-w),t:lim(y*pagH,0,pagH-h),w,h,e}}
function redimensionar(c,esq,topo,px,py){ // c: retângulo no início do gesto; o lado oposto fica parado
  const ax=esq?c.l+c.w:c.l,ay=topo?c.t+c.h:c.t,dx=esq?ax-px:px-ax,dy=topo?ay-py:py-ay;
  const e=Math.min(lim((dx*LARG+dy*ALT)/(LARG*LARG+ALT*ALT),EMIN,EMAX),(esq?ax:pagW-ax)/LARG,pagH/ALT);
  const w=LARG*e,h=ALT*e;return {l:Math.max(esq?ax-w:ax,0),t:lim(topo?ay-h:ay,0,pagH-h),w,h,e}}
function selo(){const i=$('img'),s=$('selo').style,c=encaixar(pos.x,pos.y,pos.e),kx=i.width/pagW,ky=i.height/pagH;
  s.left=c.l*kx+'px';s.top=c.t*ky+'px';s.width=c.w*kx+'px';s.height=c.h*ky+'px';s.display=$('vis').checked?'block':'none';
  $('pct').textContent='Carimbo '+Math.round(c.e*100)+'%'}
function salvarPos(){try{localStorage.pos=JSON.stringify(pos)}catch(e){}}
$('vis').onchange=selo;
window.addEventListener('resize',selo);
$('img').onclick=e=>{const r=$('img').getBoundingClientRect(),c=encaixar((e.clientX-r.left)/r.width,(e.clientY-r.top)/r.height,pos.e);
  pos={x:c.l/pagW,y:c.t/pagH,e:pos.e};salvarPos();selo()};
function arrastar(el,mover){el.addEventListener('pointerdown',ev=>{
  if(ev.button)return;ev.preventDefault();ev.stopPropagation();el.setPointerCapture(ev.pointerId);
  const r=$('img').getBoundingClientRect(),c=encaixar(pos.x,pos.y,pos.e),e0=pos.e;
  el.onpointermove=m=>{mover(c,(m.clientX-ev.clientX)*pagW/r.width,(m.clientY-ev.clientY)*pagH/r.height,e0);selo()};
  el.onpointerup=el.onpointercancel=()=>{el.onpointermove=el.onpointerup=el.onpointercancel=null;salvarPos()}})}
arrastar($('selo'),(c,dx,dy,e0)=>{const n=encaixar((c.l+dx)/pagW,(c.t+dy)/pagH,e0);pos={x:n.l/pagW,y:n.t/pagH,e:e0}});
for(const esq of [1,0])for(const topo of [1,0]){const a=document.createElement('div');a.className='alca';
  a.style[esq?'left':'right']=0;a.style[topo?'top':'bottom']=0;a.style.cursor=esq===topo?'nwse-resize':'nesw-resize';$('selo').append(a);
  arrastar(a,(c,dx,dy)=>{const n=redimensionar(c,esq,topo,(esq?c.l:c.l+c.w)+dx,(topo?c.t:c.t+c.h)+dy);pos={x:n.l/pagW,y:n.t/pagH,e:n.e}})}
$('go').onclick=async()=>{$('go').disabled=true;$('st').textContent='Assinando…';
  const f=new FormData();arquivos.forEach(a=>f.append('pdf',a));f.append('x',pos.x);f.append('y',pos.y);f.append('escala',pos.e);f.append('pagina',$('pg').value-1);f.append('visivel',$('vis').checked?1:0);f.append('usar_imagem',$('usarImg').checked?1:0);
  const r=await (await api('/api/assinar',{method:'POST',body:f})).json();$('st').textContent='';$('go').disabled=false;
  if(r.erro){$('res').innerHTML=`<span class=err>${E(r.erro)}</span>`;return}
  const assinados=r.resultados.filter(x=>x.ok).map(x=>x.arquivo);
  const resEl=$('res');resEl.innerHTML='';
  r.resultados.forEach(x=>{
    const row=document.createElement('div');row.className='res-item';
    if(x.ok){
      const sp=document.createElement('span');sp.className='ok';sp.textContent='✔ '+x.arquivo;
      const btn=document.createElement('button');btn.className='wpp';btn.textContent='Compartilhar';
      btn.title='Abrir WhatsApp Web e copiar o PDF para colar com Ctrl+V';
      btn.onclick=()=>compartilharWhatsApp([x.arquivo],btn);
      row.append(sp,btn);
    }else{
      const sp=document.createElement('span');sp.className='err';sp.textContent='✘ '+x.arquivo+': '+x.erro;
      row.append(sp);
    }
    resEl.append(row);
  });
  if(assinados.length>1){
    const divAll=document.createElement('div');divAll.className='row';divAll.style.marginTop='10px';
    const btnAll=document.createElement('button');btnAll.className='wpp';btnAll.textContent=`Compartilhar todos (${assinados.length}) no WhatsApp`;
    btnAll.onclick=()=>compartilharWhatsApp(assinados,btnAll);
    divAll.append(btnAll);resEl.append(divAll);
  }
  const info=document.createElement('div');info.className='mut';info.style.marginTop='8px';info.textContent='Salvos em '+r.pasta;
  const wppSt=document.createElement('div');wppSt.id='wppst';wppSt.className='mut';wppSt.style.marginTop='4px';
  resEl.append(info,wppSt);
};
async function compartilharWhatsApp(lista,btn){
  btn.disabled=true;
  try{
    const r=await (await fetch('/api/compartilhar-whatsapp',{method:'POST',headers:{'X-Token':T,'Content-Type':'application/json'},body:JSON.stringify({arquivos:lista})})).json();
    const st=$('wppst');
    if(r.ok){
      if(st)st.textContent=r.copiado?'WhatsApp Web aberto! Escolha o contato e pressione Ctrl+V para anexar o PDF.':'WhatsApp Web aberto! Escolha o contato para enviar.';
    }else if(st){st.innerHTML=`<span class=err>${E(r.erro||'Falha ao compartilhar')}</span>`;}
  }finally{btn.disabled=false}
}
const E=t=>String(t).replace(/[&<>]/g,m=>({'&':'&amp;','<':'&lt;','>':'&gt;'}[m]));
async function carregarVersao(){
  try{
    const v=await (await api('/api/versao')).json();
    $('ver').textContent=v.branch?`${v.branch} @ ${v.commit}`:v.commit;
    if(v.aviso){$('updaviso').textContent=v.aviso;$('updaviso').hidden=false}
  }catch(e){}
}
$('upd').onclick=async()=>{
  $('upd').disabled=true;$('upd').textContent='Verificando…';
  try{
    const r=await (await api('/api/atualizar',{method:'POST'})).json();
    $('updaviso').textContent=r.status==='atualizado'?`${r.mensagem} Feche e abra o app para carregar a nova versão.`:r.mensagem;
    $('updaviso').hidden=false;
    carregarVersao();
  }finally{$('upd').disabled=false;$('upd').textContent='Verificar atualização'}
};
// --- Componente de imagem do carimbo (upload opcional + checkbox + restaurar padrão) ---
let seloEstado={personalizada:false,padrao:true,ativa:'padrao'};
try{const saved=localStorage.getItem('usarImg');if(saved!==null)$('usarImg').checked=saved==='1'}catch(e){}
function atualizarUISelo(){
  const ativo=$('usarImg').checked;
  $('seloPrevWrap').classList.toggle('off',!ativo);
  $('btnImgReset').hidden=!seloEstado.personalizada;
  if(!ativo){
    $('seloBadge').textContent='Desativada no carimbo (imagem mantida salva)';
  }else if(seloEstado.personalizada){
    $('seloBadge').textContent='Imagem personalizada ativa';
  }else if(seloEstado.padrao){
    $('seloBadge').textContent='Imagem padrão';
  }else{
    $('seloBadge').textContent='Nenhuma imagem selecionada';
  }
}
async function carregarSelo(){
  try{
    seloEstado=await (await api('/api/selo/status')).json();
    const img=$('seloPrevImg');
    if(seloEstado.ativa!=='nenhuma'){
      const resp=await api('/api/selo/imagem?t='+Date.now());
      if(resp.ok){
        if(img.dataset.url)URL.revokeObjectURL(img.dataset.url);
        const u=URL.createObjectURL(await resp.blob());
        img.dataset.url=u;img.src=u;img.hidden=false;
      }
    }else{img.hidden=true}
    atualizarUISelo();
  }catch(e){}
}
async function enviarImagemSelo(file){
  $('seloErr').textContent='';
  if(!file)return;
  const tipos=['image/png','image/jpeg','image/webp'];
  if(!tipos.includes(file.type)&&!/\.(png|jpe?g|webp)$/i.test(file.name)){
    $('seloErr').textContent='Formato inválido. Escolha PNG, JPG ou WebP.';return;
  }
  if(file.size>5*1024*1024){
    $('seloErr').textContent='Imagem muito grande (máximo 5 MB).';return;
  }
  const f=new FormData();f.append('imagem',file);
  const r=await api('/api/selo/imagem',{method:'POST',body:f});
  const d=await r.json();
  if(!r.ok){$('seloErr').textContent=d.erro||'Erro ao enviar imagem.';return}
  await carregarSelo();
}
$('usarImg').onchange=()=>{try{localStorage.setItem('usarImg',$('usarImg').checked?'1':'0')}catch(e){}atualizarUISelo()};
$('btnImg').onclick=()=>$('seloFile').click();
$('seloFile').onchange=e=>{enviarImagemSelo(e.target.files[0]);e.target.value=''};
$('btnImgReset').onclick=async()=>{
  $('seloErr').textContent='';
  await api('/api/selo/imagem',{method:'DELETE'});
  await carregarSelo();
};
$('seloBox').ondragover=e=>{e.preventDefault();$('seloBox').classList.add('on')};
$('seloBox').ondragleave=()=>$('seloBox').classList.remove('on');
$('seloBox').ondrop=e=>{e.preventDefault();$('seloBox').classList.remove('on');if(e.dataTransfer.files[0])enviarImagemSelo(e.dataTransfer.files[0])};
$('pasta').onclick=()=>api('/api/abrir-pasta',{method:'POST'});
carregarVersao();
carregarSelo();
cert();
</script></html>"""

if __name__ == "__main__":
    print("Assinador rodando em http://127.0.0.1:5055  (Ctrl+C para fechar)")
    app.run(host="127.0.0.1", port=5055)
