# Assinador local (Python)

Versão para o seu PC com **auto-atualização via Git** e **compartilhamento rápido via WhatsApp Web**.
Roda em `http://127.0.0.1:5055` (só esta máquina enxerga).

## Uso rápido
1. Abra pelo atalho **Assinar PDF** na Área de Trabalho (ou gere/abra `AssinarPDF.exe` com `python build_exe.py`, ou dê dois cliques em `iniciar.bat`).
2. Primeira vez: escolha o `.pfx` e digite a senha → **Salvar**. Fica guardado em `local/dados/`
   (a senha é cifrada com o Windows DPAPI: só abre na sua conta deste PC).
3. Arraste um ou vários PDFs, arraste o carimbo para perto do seu nome (um dos cantos muda o tamanho, de 50% a 180%), **ASSINAR**.
   - **Imagem/distintivo no carimbo (opcional):** marque ou desmarque **Usar imagem no carimbo** sem perder a imagem carregada. Clique em **Trocar imagem…** (ou arraste uma imagem PNG, JPG ou WebP até 5 MB) para substituir a imagem a qualquer momento — a imagem fica salva apenas neste PC (`local/dados/selo_custom.png`) — ou use **Restaurar padrão** para voltar à imagem padrão (capacete e machados).
   Ao final de cada PDF é acrescentada a página de assinatura (dados do documento e do signatário, QR code do ITI).
4. Saída: `Downloads\Assinados\<nome>_assinado.pdf`.
5. Clique em **Compartilhar** ao lado do arquivo assinado (ou **Compartilhar todos no WhatsApp**):
   - O PDF recém-assinado é copiado automaticamente para a Área de Transferência do Windows;
   - O navegador padrão abre direto no **WhatsApp Web** (`https://web.whatsapp.com/send?text=...`);
   - Escolha o contato e pressione **Ctrl+V** para anexar e enviar o PDF.

## Auto-atualização (sem download manual)
Ao abrir pelo atalho, `AssinarPDF.exe`, `abrir.pyw` ou `iniciar.bat` (ou clicando em **Verificar atualização** na tela):
- Executa `atualizador.py`: consulta `origin/<branch>` (por padrão `origin/main`) usando a autenticação já configurada no Git/Windows (nunca grava credenciais em texto plano).
- Só atualiza via `git pull --ff-only` quando a árvore de trabalho está limpa — **nunca** sobrescreve alterações locais nem quebra o fluxo de `git push`.
- Se `local/requirements.txt` mudar na atualização, instala as novas dependências automaticamente.
- Logs de atualização ficam em `local/dados/atualizacao.log` (ignorado pelo Git).

## Gerar o executável (`AssinarPDF.exe`)
```powershell
cd local
python build_exe.py
```
Gera `local/AssinarPDF.exe` (~6 KB, nativo Windows, sem janela de console, com ícone próprio) que aciona `abrir.pyw` com auto-atualização.

## Testes
Teste sem certificado real (assinatura + cofre + auto-atualizador + endpoint de compartilhamento):
```powershell
python local/teste_local.py
```

Mesmo padrão do app Android: PAdES AD-RB v1.3 (ICP-Brasil), SHA-256, sem carimbo de tempo.
Páginas com rotação (/Rotate) não têm o posicionamento tratado.
