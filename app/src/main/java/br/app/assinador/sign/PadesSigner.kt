package br.app.assinador.sign

import br.app.assinador.cert.CertificateStore
import br.app.assinador.cert.CertInfo
import br.app.assinador.cert.SignerKey
import com.google.zxing.BarcodeFormat
import com.google.zxing.EncodeHintType
import com.google.zxing.common.BitMatrix
import com.google.zxing.qrcode.QRCodeWriter
import com.google.zxing.qrcode.decoder.ErrorCorrectionLevel
import com.tom_roush.pdfbox.cos.COSArray
import com.tom_roush.pdfbox.cos.COSBase
import com.tom_roush.pdfbox.cos.COSDictionary
import com.tom_roush.pdfbox.cos.COSName
import com.tom_roush.pdfbox.cos.COSObject
import com.tom_roush.pdfbox.cos.COSUpdateInfo
import com.tom_roush.pdfbox.pdmodel.PDDocument
import com.tom_roush.pdfbox.pdmodel.PDPage
import com.tom_roush.pdfbox.pdmodel.PDPageContentStream
import com.tom_roush.pdfbox.pdmodel.PDResources
import com.tom_roush.pdfbox.pdmodel.common.PDRectangle
import com.tom_roush.pdfbox.pdmodel.font.PDType1Font
import com.tom_roush.pdfbox.pdmodel.graphics.color.PDDeviceGray
import com.tom_roush.pdfbox.pdmodel.graphics.image.PDImageXObject
import com.tom_roush.pdfbox.util.Matrix
import com.tom_roush.pdfbox.pdmodel.interactive.annotation.PDAppearanceDictionary
import com.tom_roush.pdfbox.pdmodel.interactive.annotation.PDAppearanceStream
import com.tom_roush.pdfbox.pdmodel.interactive.digitalsignature.PDSignature
import com.tom_roush.pdfbox.pdmodel.interactive.digitalsignature.SignatureOptions
import com.tom_roush.pdfbox.pdmodel.interactive.form.PDAcroForm
import com.tom_roush.pdfbox.pdmodel.interactive.form.PDField
import com.tom_roush.pdfbox.pdmodel.interactive.form.PDSignatureField
import org.spongycastle.asn1.cms.Attribute
import org.spongycastle.asn1.cms.AttributeTable
import org.spongycastle.asn1.cms.CMSAttributes
import org.spongycastle.asn1.ASN1EncodableVector
import org.spongycastle.asn1.ASN1ObjectIdentifier
import org.spongycastle.asn1.DERIA5String
import org.spongycastle.asn1.DEROctetString
import org.spongycastle.asn1.DERSet
import org.spongycastle.asn1.esf.OtherHashAlgAndValue
import org.spongycastle.asn1.esf.SigPolicyQualifierInfo
import org.spongycastle.asn1.esf.SigPolicyQualifiers
import org.spongycastle.asn1.esf.SignaturePolicyId
import org.spongycastle.asn1.ess.ESSCertIDv2
import org.spongycastle.asn1.ess.SigningCertificateV2
import org.spongycastle.asn1.nist.NISTObjectIdentifiers
import org.spongycastle.asn1.pkcs.PKCSObjectIdentifiers
import org.spongycastle.asn1.x509.AlgorithmIdentifier
import org.spongycastle.cms.CMSAttributeTableGenerator
import org.spongycastle.cms.CMSProcessableByteArray
import org.spongycastle.cms.CMSSignedDataGenerator
import org.spongycastle.cms.jcajce.JcaSignerInfoGeneratorBuilder
import org.spongycastle.cert.jcajce.JcaCertStore
import org.spongycastle.jce.provider.BouncyCastleProvider
import org.spongycastle.operator.ContentSigner
import org.spongycastle.operator.DefaultSignatureAlgorithmIdentifierFinder
import org.spongycastle.operator.jcajce.JcaDigestCalculatorProviderBuilder
import java.io.ByteArrayInputStream
import java.io.ByteArrayOutputStream
import java.io.File
import java.io.FileOutputStream
import java.io.OutputStream
import java.security.MessageDigest
import java.security.Signature
import java.text.Normalizer
import java.time.ZonedDateTime
import java.time.format.DateTimeFormatter
import java.util.Calendar
import java.util.GregorianCalendar

/** Posição do carimbo: fração (0..1) do canto superior esquerdo em relação à página exibida. */
data class StampSpec(val pageIndex: Int, val x: Float, val y: Float) {
    companion object {
        const val WIDTH_PT = 300f
        const val HEIGHT_PT = 84f
    }
}

/** Validador oficial do ITI: quem recebe envia o PDF lá para conferir a assinatura ICP-Brasil. */
const val ITI_VALIDATOR_URL = "https://validar.iti.gov.br"

object PadesSigner {
    private val provider = BouncyCastleProvider()
    private val BLUE = floatArrayOf(0.12f, 0.31f, 0.47f)
    private val GRAY = floatArrayOf(0.35f, 0.35f, 0.35f)

    // Página de assinatura em A4; posições em pontos a partir do canto inferior esquerdo.
    private val A4 = PDRectangle.A4
    private const val MARGIN = 50f
    private const val BOX_TOP = 600f
    private const val BOX_HEIGHT = 130f

    /**
     * Assina com dois elementos visíveis, ambos dentro da revisão assinada:
     * - o carimbo (campo de assinatura) na página e posição escolhidas, perto do nome do signatário;
     * - uma página de assinatura acrescentada ao fim (dados do documento e do signatário, QR code do
     *   validador do ITI e instruções). Qualquer alteração depois invalida a assinatura. O original nunca é alterado.
     */
    fun sign(
        signer: SignerKey, input: File, output: File, stamp: StampSpec,
        documentName: String = input.name, now: ZonedDateTime = ZonedDateTime.now(),
    ) {
        val originalHash = MessageDigest.getInstance("SHA-256").digest(input.readBytes()).joinToString("") { "%02x".format(it) }
        PDDocument.load(input).use { doc ->
            val info = CertificateStore.infoOf(signer.certificate)
            val originalPages = doc.numberOfPages
            // pageIndex negativo = última página do documento original
            val stampPage = (if (stamp.pageIndex < 0) originalPages - 1 else stamp.pageIndex).coerceIn(0, originalPages - 1)
            val lines = signerLines(signer, info, now)

            val page = PDPage(A4)
            doc.addPage(page)
            drawSignaturePage(doc, page, documentName, originalPages, originalHash, lines, stampPage + 1)
            // Atualização incremental: só objetos marcados são gravados (preserva assinaturas anteriores).
            markNew(page.cosObject)
            doc.pages.cosObject.setNeedToBeUpdated(true)
            doc.documentCatalog.cosObject.setNeedToBeUpdated(true)

            val signature = PDSignature().apply {
                setFilter(PDSignature.FILTER_ADOBE_PPKLITE)
                setSubFilter(PDSignature.SUBFILTER_ETSI_CADES_DETACHED)
                setName(info.name)
                setReason("Assinatura digital ICP-Brasil")
                setSignDate(GregorianCalendar.from(now) as Calendar)
            }

            val options = SignatureOptions().apply { preferredSignatureSize = 24000 }
            val target = doc.getPage(stampPage)
            options.setVisualSignature(ByteArrayInputStream(stampTemplate(target, stamp, stampLines(info, now, originalPages + 1))))
            options.page = stampPage

            doc.addSignature(signature, options)
            FileOutputStream(output).use { out ->
                val external = doc.saveIncrementalForExternalSigning(out as OutputStream)
                val content = external.content.readBytes()
                external.setSignature(cms(signer, content))
            }
            options.close()
        }
    }

    /** Marca a página nova e tudo o que ela contém (exceto /Parent, que é do documento) para a gravação incremental. */
    private fun markNew(obj: COSBase?, seen: MutableSet<COSBase> = mutableSetOf()) {
        val base = (obj as? COSObject)?.`object` ?: obj ?: return
        if (!seen.add(base)) return
        (base as? COSUpdateInfo)?.isNeedToBeUpdated = true
        when (base) {
            is COSDictionary -> base.entrySet().forEach { (k, v) -> if (k != COSName.PARENT) markNew(v, seen) }
            is COSArray -> base.forEach { markNew(it, seen) }
        }
    }

    /** Linhas do quadro do signatário (aspecto visível do campo de assinatura). */
    internal fun signerLines(signer: SignerKey, info: CertInfo, now: ZonedDateTime): List<String> {
        val cert = signer.certificate
        val date = now.format(DateTimeFormatter.ofPattern("dd/MM/yyyy 'às' HH:mm:ss (xxx)"))
        val fmt = DateTimeFormatter.ofPattern("dd/MM/yyyy")
        val zone = now.zone
        val from = cert.notBefore.toInstant().atZone(zone).format(fmt)
        val to = cert.notAfter.toInstant().atZone(zone).format(fmt)
        return listOfNotNull(
            "ASSINADO DIGITALMENTE POR",
            latin1(info.name),
            if (info.document.isNotEmpty()) "${info.documentLabel}: ${info.formattedDocument}" else null,
            "Data e hora: $date",
            if (info.issuer.isNotEmpty()) "Certificado ICP-Brasil emitido por: ${latin1(info.issuer)}" else null,
            "Nº de série do certificado: ${cert.serialNumber.toString(16).uppercase()} (válido de $from a $to)",
            "Padrão: PAdES AD-RB v1.3 (política ICP-Brasil 2.16.76.1.7.1.11.1.3), SHA-256",
        )
    }

    /** Linhas do carimbo perto do nome (o mesmo formato do selo antigo, mais a referência à página de assinatura). */
    internal fun stampLines(info: CertInfo, now: ZonedDateTime, signaturePage: Int): List<String> {
        val date = now.format(DateTimeFormatter.ofPattern("dd/MM/yyyy HH:mm:ss xxx"))
        return listOfNotNull(
            "Assinado digitalmente por:",
            latin1(info.name),
            if (info.document.isNotEmpty()) "${info.documentLabel}: ${info.formattedDocument}" else null,
            "Data: $date",
            "Detalhes na página de assinatura (p. $signaturePage)",
        )
    }

    /** Conteúdo fixo da página: título, dados do documento, quadro do signatário, QR code, instruções e base legal. */
    private fun drawSignaturePage(doc: PDDocument, page: PDPage, name: String, pages: Int, hash: String, signer: List<String>, stampPage: Int) {
        val width = A4.width - 2 * MARGIN
        PDPageContentStream(doc, page).use { cs ->
            var y = A4.height - 70f
            text(cs, PDType1Font.HELVETICA_BOLD, 17f, MARGIN, y, "PÁGINA DE ASSINATURA DIGITAL", BLUE)
            y -= 10f
            cs.setStrokingColor(BLUE[0], BLUE[1], BLUE[2]); cs.setLineWidth(1.2f)
            cs.moveTo(MARGIN, y); cs.lineTo(A4.width - MARGIN, y); cs.stroke()

            y -= 28f
            text(cs, PDType1Font.HELVETICA_BOLD, 11f, MARGIN, y, "Documento", BLUE)
            y -= 17f
            y = paragraph(cs, PDType1Font.HELVETICA, 10f, MARGIN, y, width, "Arquivo: ${latin1(name)}")
            y = paragraph(cs, PDType1Font.HELVETICA, 10f, MARGIN, y, width, "Páginas do documento assinado: $pages (esta página de assinatura é a ${pages + 1}ª)")
            y = paragraph(cs, PDType1Font.HELVETICA, 10f, MARGIN, y, width, "Impressão digital (SHA-256) do documento recebido para assinatura:")
            text(cs, PDType1Font.COURIER, 8.6f, MARGIN, y, hash)

            text(cs, PDType1Font.HELVETICA_BOLD, 11f, MARGIN, BOX_TOP + 14f, "Assinatura", BLUE)
            cs.saveGraphicsState()
            cs.transform(Matrix.getTranslateInstance(MARGIN, BOX_TOP - BOX_HEIGHT))
            drawSignerBox(cs, width, BOX_HEIGHT, signer)
            cs.restoreGraphicsState()

            var vy = BOX_TOP - BOX_HEIGHT - 34f
            text(cs, PDType1Font.HELVETICA_BOLD, 11f, MARGIN, vy, "Como verificar a autenticidade", BLUE)
            val qr = 118f
            val qrTop = vy - 12f
            cs.setNonStrokingColor(0f, 0f, 0f)
            drawQr(cs, ITI_VALIDATOR_URL, MARGIN, qrTop - qr, qr)
            text(cs, PDType1Font.HELVETICA, 7.5f, MARGIN + 6f, qrTop - qr - 11f, "validar.iti.gov.br", GRAY)

            val tx = MARGIN + qr + 18f
            val tw = A4.width - MARGIN - tx
            vy = qrTop - 10f
            val steps = listOf(
                "1. Leia o QR code ao lado ou acesse validar.iti.gov.br (Verificador oficial do ITI, gratuito).",
                "2. Envie este arquivo PDF. Use o arquivo digital original: uma cópia impressa, digitalizada ou \"printada\" não contém a assinatura.",
                "3. O verificador confere se o certificado pertence à ICP-Brasil, se estava válido na data, se o documento não foi alterado depois de assinado e se a política de assinatura foi seguida.",
                "No computador, o Adobe Acrobat Reader também mostra o painel de assinaturas ao clicar no carimbo de assinatura da página $stampPage.",
            )
            steps.forEach { vy = paragraph(cs, PDType1Font.HELVETICA, 9.5f, tx, vy, tw, it) - 4f }

            var fy = 120f
            cs.setStrokingColor(0.8f, 0.8f, 0.8f); cs.setLineWidth(0.6f)
            cs.moveTo(MARGIN, fy + 14f); cs.lineTo(A4.width - MARGIN, fy + 14f); cs.stroke()
            listOf(
                "Documento assinado digitalmente com certificado digital ICP-Brasil, nos termos da Medida Provisória nº 2.200-2/2001 " +
                    "(art. 10, § 1º), que lhe confere presunção de veracidade em relação ao signatário, e da Lei nº 14.063/2020 (assinatura eletrônica qualificada).",
                "A validade jurídica está na assinatura criptográfica embutida neste arquivo, não na aparência desta página. " +
                    "Qualquer alteração no documento, inclusive nesta página, é detectada pelo verificador.",
            ).forEach { fy = paragraph(cs, PDType1Font.HELVETICA, 8f, MARGIN, fy, width, it, GRAY) - 4f }
        }
    }

    private fun text(cs: PDPageContentStream, font: PDType1Font, size: Float, x: Float, y: Float, s: String, rgb: FloatArray? = null) {
        rgb?.let { cs.setNonStrokingColor(it[0], it[1], it[2]) } ?: cs.setNonStrokingColor(0f, 0f, 0f)
        cs.beginText(); cs.setFont(font, size); cs.newLineAtOffset(x, y); cs.showText(latin1(s)); cs.endText()
    }

    /** Escreve com quebra de linha por largura; devolve o y da próxima linha. */
    private fun paragraph(cs: PDPageContentStream, font: PDType1Font, size: Float, x: Float, y: Float, width: Float, s: String, rgb: FloatArray? = null): Float {
        var yy = y
        wrap(font, size, width, latin1(s)).forEach { text(cs, font, size, x, yy, it, rgb); yy -= size * 1.4f }
        return yy
    }

    internal fun wrap(font: PDType1Font, size: Float, width: Float, s: String): List<String> {
        val out = mutableListOf<String>()
        var line = ""
        for (word in s.split(' ')) {
            val candidate = if (line.isEmpty()) word else "$line $word"
            if (line.isNotEmpty() && font.getStringWidth(candidate) / 1000f * size > width) { out += line; line = word } else line = candidate
        }
        if (line.isNotEmpty()) out += line
        return out
    }

    /** Fonte Helvetica (WinAnsi) não tem todos os caracteres; mantém só o que ela suporta. */
    private fun latin1(s: String): String =
        Normalizer.normalize(s, Normalizer.Form.NFC).filter { it.code in 32..255 }

    /** Quadro do signatário na página de assinatura (origem no canto inferior esquerdo do quadro). */
    private fun drawSignerBox(cs: PDPageContentStream, w: Float, h: Float, lines: List<String>) {
        cs.setNonStrokingColor(0.94f, 0.96f, 0.98f)
        cs.addRect(0f, 0f, w, h); cs.fill()
        cs.setLineWidth(1f)
        cs.setStrokingColor(BLUE[0], BLUE[1], BLUE[2])
        cs.addRect(0.5f, 0.5f, w - 1f, h - 1f); cs.stroke()
        cs.setNonStrokingColor(BLUE[0], BLUE[1], BLUE[2])
        cs.addRect(0f, 0f, 5f, h); cs.fill()

        val maxText = w - 30f
        var y = h - 20f
        lines.forEachIndexed { i, line ->
            val (font, base) = when (i) {
                0 -> PDType1Font.HELVETICA_BOLD to 8.5f
                1 -> PDType1Font.HELVETICA_BOLD to 14f
                else -> PDType1Font.HELVETICA to 9f
            }
            if (i == 0) cs.setNonStrokingColor(BLUE[0], BLUE[1], BLUE[2]) else cs.setNonStrokingColor(0f, 0f, 0f)
            cs.beginText(); cs.setFont(font, fit(font, base, maxText, line)); cs.newLineAtOffset(18f, y); cs.showText(line); cs.endText()
            y -= if (i == 1) 17f else 14f
        }
    }

    /** Linhas longas (nome, AC): reduz a fonte até caber na largura. */
    private fun fit(font: PDType1Font, base: Float, max: Float, line: String): Float {
        val natural = font.getStringWidth(line) / 1000f * base
        return if (natural > max) (base * max / natural).coerceAtLeast(5f) else base
    }

    /** PDF de uma página com o campo de assinatura cujo aspecto é o carimbo; é mesclado pelo PDFBox. */
    private fun stampTemplate(srcPage: PDPage, stamp: StampSpec, lines: List<String>): ByteArray {
        val media = srcPage.mediaBox
        val w = minOf(StampSpec.WIDTH_PT, media.width)
        val h = minOf(StampSpec.HEIGHT_PT, media.height)
        val left = media.lowerLeftX + (stamp.x * media.width).coerceIn(0f, media.width - w)
        val top = media.upperRightY - (stamp.y * media.height).coerceIn(0f, media.height - h)
        val rect = PDRectangle(left, top - h, w, h)

        PDDocument().use { tpl ->
            val page = PDPage(media)
            tpl.addPage(page)
            val acroForm = PDAcroForm(tpl)
            tpl.documentCatalog.acroForm = acroForm
            val field = PDSignatureField(acroForm)
            val widget = field.widgets[0]
            acroForm.fields = mutableListOf<PDField>(field)
            acroForm.isSignaturesExist = true
            acroForm.isAppendOnly = true

            widget.rectangle = rect
            widget.isPrinted = true
            widget.page = page
            page.annotations.add(widget)

            val ap = PDAppearanceStream(tpl).apply {
                resources = PDResources()
                bBox = PDRectangle(w, h)
            }
            widget.appearance = PDAppearanceDictionary().apply { setNormalAppearance(ap) }

            PDPageContentStream(tpl, ap).use { cs ->
                cs.setLineWidth(1f)
                cs.setStrokingColor(0f, 0f, 0f)
                cs.addRect(0.5f, 0.5f, w - 1f, h - 1f)
                cs.stroke()

                // Distintivo da ABM em preto e branco à esquerda (imagem original, só convertida para cinza).
                val badgeH = h - 10f
                val badgeW = badgeH * BADGE_W / BADGE_H
                var textLeft = 6f
                if (w > 200f) {
                    cs.drawImage(badge(tpl), 5f, (h - badgeH) / 2f, badgeW, badgeH)
                    textLeft = 5f + badgeW + 8f
                }
                // QR code do validador do ITI à direita.
                val qrSize = minOf(h - 22f, 62f)
                var textRight = w - 5f
                if (w - textLeft > 150f + qrSize) {
                    cs.setNonStrokingColor(0f, 0f, 0f)
                    drawQr(cs, ITI_VALIDATOR_URL, w - 6f - qrSize, (h - qrSize) / 2f, qrSize)
                    textRight = w - 6f - qrSize - 6f
                }

                cs.setNonStrokingColor(0f, 0f, 0f)
                val maxText = textRight - textLeft
                var y = h - 18f
                lines.forEachIndexed { i, line ->
                    val font = if (i == 1) PDType1Font.HELVETICA_BOLD else PDType1Font.HELVETICA
                    val base = when (i) { 1 -> 9.5f; lines.lastIndex -> 7f; else -> 8f }
                    cs.beginText()
                    cs.setFont(font, fit(font, base, maxText, line))
                    cs.newLineAtOffset(textLeft, y)
                    cs.showText(line)
                    cs.endText()
                    y -= if (i == 1) 12.5f else 11.5f
                }
            }
            val out = ByteArrayOutputStream()
            tpl.save(out)
            return out.toByteArray()
        }
    }

    /** Distintivo da ABM em tons de cinza: pixels de 8 bits (240x290) comprimidos com deflate, em resources/selo. */
    private const val BADGE_W = 240f
    private const val BADGE_H = 290f
    private val badgeData: ByteArray by lazy {
        (PadesSigner::class.java.getResourceAsStream("/selo/abm_pb.gray.z") ?: error("Distintivo não encontrado")).use { it.readBytes() }
    }

    private fun badge(doc: PDDocument): PDImageXObject =
        PDImageXObject(doc, ByteArrayInputStream(badgeData), COSName.FLATE_DECODE, BADGE_W.toInt(), BADGE_H.toInt(), 8, PDDeviceGray.INSTANCE)

    /** Desenha o QR code como retângulos vetoriais (nítido em qualquer zoom ou impressão). */
    private fun drawQr(cs: PDPageContentStream, text: String, x: Float, y: Float, size: Float) {
        val m = qrMatrix(text)
        val cell = size / m.width
        for (row in 0 until m.height) for (col in 0 until m.width) {
            // Linha 0 da matriz é o topo; no PDF o eixo y cresce para cima.
            if (m.get(col, row)) cs.addRect(x + col * cell, y + size - (row + 1) * cell, cell, cell)
        }
        cs.fill()
    }

    internal fun qrMatrix(text: String): BitMatrix =
        QRCodeWriter().encode(
            text, BarcodeFormat.QR_CODE, 0, 0,
            mapOf(EncodeHintType.MARGIN to 0, EncodeHintType.ERROR_CORRECTION to ErrorCorrectionLevel.M),
        )

    /** CMS CAdES-detached AD-RB: SHA-256, cadeia embutida, ESS signing-certificate-v2 e política ICP-Brasil. */
    internal fun cms(signer: SignerKey, content: ByteArray): ByteArray {
        val cert = signer.certificate
        val certHash = MessageDigest.getInstance("SHA-256").digest(cert.encoded)
        val ess = SigningCertificateV2(ESSCertIDv2(AlgorithmIdentifier(NISTObjectIdentifiers.id_sha256), certHash))

        // Atributos assinados exigidos pela política AD-RB: contentType, messageDigest,
        // signingCertificateV2 e sigPolicyId. Sem signingTime nem CMSAlgorithmProtection
        // (em PAdES a data vai no /M do dicionário da assinatura).
        val attrs = object : CMSAttributeTableGenerator {
            override fun getAttributes(parameters: MutableMap<Any?, Any?>): AttributeTable {
                val v = ASN1EncodableVector()
                v.add(Attribute(CMSAttributes.contentType, DERSet(parameters[CMSAttributeTableGenerator.CONTENT_TYPE] as ASN1ObjectIdentifier)))
                v.add(Attribute(CMSAttributes.messageDigest, DERSet(DEROctetString(parameters[CMSAttributeTableGenerator.DIGEST] as ByteArray))))
                v.add(Attribute(PKCSObjectIdentifiers.id_aa_signingCertificateV2, DERSet(ess)))
                v.add(Attribute(PKCSObjectIdentifiers.id_aa_ets_sigPolicyId, DERSet(policyId())))
                return AttributeTable(DERSet(v))
            }
        }

        val contentSigner = KeystoreContentSigner(signer)
        val digestProvider = JcaDigestCalculatorProviderBuilder().setProvider(provider).build()
        val signerInfo = JcaSignerInfoGeneratorBuilder(digestProvider)
            .setSignedAttributeGenerator(attrs)
            .build(contentSigner, cert)

        val gen = CMSSignedDataGenerator()
        gen.addSignerInfoGenerator(signerInfo)
        gen.addCertificates(JcaCertStore(signer.chain))
        return gen.generate(CMSProcessableByteArray(content), false).encoded
    }

    /** Política AD-RB v1.3 (PAdES) da LPA da ICP-Brasil: OID e SHA-256 do arquivo PA_PAdES_AD_RB_v1_3.der. */
    private const val POLICY_OID = "2.16.76.1.7.1.11.1.3"
    private const val POLICY_URI = "http://politicas.icpbrasil.gov.br/PA_PAdES_AD_RB_v1_3.der"
    private const val POLICY_SHA256 = "23da544aef71f7a75dc85fa6e17a83875741e4baef41ec178258a5c86ace54dd"

    internal fun policyId(): SignaturePolicyId {
        val hash = POLICY_SHA256.chunked(2).map { it.toInt(16).toByte() }.toByteArray()
        return SignaturePolicyId(
            ASN1ObjectIdentifier(POLICY_OID),
            OtherHashAlgAndValue(AlgorithmIdentifier(NISTObjectIdentifiers.id_sha256), DEROctetString(hash)),
            SigPolicyQualifiers(arrayOf(SigPolicyQualifierInfo(PKCSObjectIdentifiers.id_spq_ets_uri, DERIA5String(POLICY_URI)))),
        )
    }

    /** Delega a assinatura bruta ao Keystore; a chave privada nunca sai dele. */
    private class KeystoreContentSigner(private val signer: SignerKey) : ContentSigner {
        private val buffer = ByteArrayOutputStream()
        private val algId = DefaultSignatureAlgorithmIdentifierFinder().find(signer.signatureAlgorithm.uppercase())
        override fun getAlgorithmIdentifier() = algId
        override fun getOutputStream(): OutputStream = buffer
        override fun getSignature(): ByteArray =
            Signature.getInstance(signer.signatureAlgorithm).run {
                initSign(signer.key)
                update(buffer.toByteArray())
                sign()
            }
    }
}
