# Assinar PDF (Android, certificado A1)

App pessoal para assinar PDFs com certificado A1 (.pfx/.p12) direto no celular.

## Uso
1. **Primeira vez:** abra o app → *Escolher certificado A1* → senha. (Uma vez só; a senha não é guardada.)
2. Em qualquer app (WhatsApp, e-mail, Arquivos): **Compartilhar → Assinar PDF** (um ou vários PDFs).
3. **ASSINAR**. O app acrescenta ao final do PDF uma **página de assinatura digital** (veja abaixo) e assina.
4. Saída: `Download/Assinados/<nome>_assinado.pdf` + botões **Compartilhar** e **Validar no ITI**.

Extras: aviso de vencimento do certificado, assinatura em lote, *Verificar assinaturas* de um PDF recebido.

## Página de assinatura
Não há mais selo sobre o documento. Cada assinatura acrescenta uma página A4 no final com:
- nome do arquivo, número de páginas e SHA-256 do documento recebido para assinatura;
- quadro do signatário (é o campo de assinatura: no Adobe, clicar nele abre o painel de assinaturas): nome, CPF/CNPJ,
  data e hora, AC emissora, nº de série e validade do certificado, padrão PAdES AD-RB;
- QR code para `https://validar.iti.gov.br` e instruções para quem recebe conferir a autenticidade;
- base legal (MP 2.200-2/2001, art. 10 § 1º; Lei 14.063/2020).

A página faz parte da revisão assinada: alterar qualquer coisa nela (ou no documento) invalida a assinatura.
Uma segunda assinatura (outra pessoa ou você de novo) acrescenta a sua própria página, sem invalidar a primeira.

**Por que o celular "não valida":** visualizadores de PDF do Android (Google, Samsung, Drive) não leem assinaturas
digitais e mostram só a aparência. Quem prova a validade é o Verificador do ITI (QR code / botão *Validar no ITI*) ou o
Adobe Acrobat Reader no computador. O QR não carrega o arquivo: a pessoa envia o PDF digital no site do ITI.

## Instalar
O APK é gerado pelo GitHub Actions (aba **Actions → Build APK → artefato `assinador-apk`**). O APK usa uma
chave fixa (`app/debug.keystore`), então novas versões instalam por cima sem apagar o certificado importado.
Ative "instalar apps desconhecidos" para o navegador/Arquivos.

## Limites conhecidos
- Gera **PAdES AD-RB v1.3** (CAdES-detached, SHA-256, cadeia embutida, `signingCertificateV2` e `sigPolicyId`
  `2.16.76.1.7.1.11.1.3`, com o hash do arquivo oficial da LPA do ITI). Não há carimbo de tempo (isso seria AD-RT).
  A conformidade com o Verificador do ITI ainda precisa ser confirmada com um A1 real: o teste automático só prova que
  o atributo da política está presente e que o PDF valida no `pdfsig`.
- Não há trava por biometria/PIN: quem desbloquear o celular pode assinar. Mantenha o bloqueio de tela.
- A chave importada não pode ser exportada: guarde o .pfx original.

## Desenvolvimento
`./gradlew :app:testDebugUnitTest :app:assembleDebug` (precisa de Android SDK 34 e JDK 17+).
