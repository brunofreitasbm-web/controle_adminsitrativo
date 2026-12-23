package br.app.assinador

import androidx.test.core.app.ApplicationProvider
import br.app.assinador.cert.SignerKey
import br.app.assinador.sign.PadesSigner
import br.app.assinador.sign.StampSpec
import br.app.assinador.verify.SigStatus
import br.app.assinador.verify.SignatureVerifier
import com.tom_roush.pdfbox.android.PDFBoxResourceLoader
import com.tom_roush.pdfbox.pdmodel.PDDocument
import com.tom_roush.pdfbox.pdmodel.PDPage
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Before
import org.junit.Rule
import org.junit.Test
import org.junit.rules.TemporaryFolder
import org.junit.runner.RunWith
import org.robolectric.RobolectricTestRunner
import org.spongycastle.asn1.x500.X500Name
import org.spongycastle.cert.jcajce.JcaX509CertificateConverter
import org.spongycastle.cert.jcajce.JcaX509v3CertificateBuilder
import org.spongycastle.jce.provider.BouncyCastleProvider
import org.spongycastle.operator.jcajce.JcaContentSignerBuilder
import java.io.File
import java.math.BigInteger
import java.security.KeyPairGenerator
import java.util.Date

@RunWith(RobolectricTestRunner::class)
class SigningTest {
    @get:Rule val tmp = TemporaryFolder()

    @Before fun init() { PDFBoxResourceLoader.init(ApplicationProvider.getApplicationContext()) }

    private fun testSigner(): SignerKey {
        val kp = KeyPairGenerator.getInstance("RSA").apply { initialize(2048) }.generateKeyPair()
        val name = X500Name("CN=JOAO DA SILVA:12345678901,O=ICP-Brasil,C=BR")
        val holder = JcaX509v3CertificateBuilder(name, BigInteger.ONE, Date(0), Date(System.currentTimeMillis() + 86_400_000L), name, kp.public)
            .build(JcaContentSignerBuilder("SHA256withRSA").build(kp.private))
        val cert = JcaX509CertificateConverter().setProvider(BouncyCastleProvider()).getCertificate(holder)
        return SignerKey(kp.private, listOf(cert))
    }

    private fun blankPdf(pages: Int): File {
        val f = tmp.newFile()
        PDDocument().use { d -> repeat(pages) { d.addPage(PDPage()) }; d.save(f) }
        return f
    }

    @Test fun signsAndAppendsSignaturePage() {
        val out = tmp.newFile()
        PadesSigner.sign(testSigner(), blankPdf(2), out, StampSpec(-1, 0.1f, 0.8f), "contrato.pdf")
        System.getenv("SIGNED_COPY")?.let { out.copyTo(File(it), true) }
        val r = SignatureVerifier.verify(out)
        assertEquals(1, r.size)
        assertEquals(SigStatus.VALID, r[0].status)
        assertEquals("JOAO DA SILVA", r[0].signer)
        PDDocument.load(out).use { doc ->
            assertEquals(3, doc.numberOfPages)
            val text = com.tom_roush.pdfbox.text.PDFTextStripper().apply { startPage = 3; endPage = 3 }.getText(doc)
            assertTrue(text.contains("PÁGINA DE ASSINATURA DIGITAL"))
            assertTrue(text.contains("contrato.pdf"))
            assertTrue(text.contains("validar.iti.gov.br"))
            assertTrue(text.contains("JOAO DA SILVA"))
            assertTrue(text.contains("carimbo de assinatura da página 2"))
            // O carimbo (campo de assinatura) fica na última página original, perto do nome; a página nova não tem campo.
            assertTrue(doc.getPage(2).annotations.isEmpty())
            assertTrue(doc.getPage(0).annotations.isEmpty())
            val widget = doc.getPage(1).annotations.single()
            assertEquals("Sig", widget.cosObject.getNameAsString(com.tom_roush.pdfbox.cos.COSName.FT))
            assertTrue(widget.rectangle.width > 200f)
        }
    }

    @Test fun secondSignatureAddsItsOwnPageAndKeepsFirstValid() {
        val signer = testSigner()
        val a = tmp.newFile(); val b = tmp.newFile()
        PadesSigner.sign(signer, blankPdf(1), a, StampSpec(0, 0.1f, 0.8f), "a.pdf")
        PadesSigner.sign(signer, a, b, StampSpec(0, 0.5f, 0.8f), "a_assinado.pdf")
        val r = SignatureVerifier.verify(b)
        assertEquals(2, r.size)
        assertEquals(SigStatus.MODIFIED_AFTER, r[0].status) // revisão anterior: íntegra, com acréscimos depois
        assertEquals(SigStatus.VALID, r[1].status)
        PDDocument.load(b).use { assertEquals(3, it.numberOfPages) }
    }

    @Test fun stampScaleChangesFieldSizeProportionally() {
        val signer = testSigner()
        for (scale in listOf(0.5f, 1f, 1.8f)) {
            val out = tmp.newFile()
            PadesSigner.sign(signer, blankPdf(1), out, StampSpec(0, 0.02f, 0.3f, scale = scale))
            System.getenv("SIGNED_COPY")?.let { out.copyTo(File("$it-$scale.pdf"), true) }
            assertEquals(SigStatus.VALID, SignatureVerifier.verify(out).single().status)
            PDDocument.load(out).use { doc ->
                val widget = doc.getPage(0).annotations.single()
                assertEquals(300f * scale, widget.rectangle.width, 0.1f)
                assertEquals(84f * scale, widget.rectangle.height, 0.1f)
                assertEquals(300f, widget.normalAppearanceStream.bBox.width, 0.1f)
            }
        }
    }

    @Test fun tamperingIsDetected() {
        val out = tmp.newFile()
        PadesSigner.sign(testSigner(), blankPdf(1), out, StampSpec(0, 0.1f, 0.8f))
        val bytes = out.readBytes()
        val i = String(bytes, Charsets.ISO_8859_1).indexOf("/Type /Catalog").takeIf { it >= 0 } ?: 20
        bytes[i] = (bytes[i] + 1).toByte()
        out.writeBytes(bytes)
        assertTrue(SignatureVerifier.verify(out).any { it.status == SigStatus.INVALID })
    }

    @Test fun signatureCarriesAdRbPolicy() {
        val out = tmp.newFile()
        PadesSigner.sign(testSigner(), blankPdf(1), out, StampSpec(0, 0.1f, 0.8f))
        val bytes = out.readBytes()
        PDDocument.load(out).use { doc ->
            val sig = doc.signatureDictionaries.first()
            val cms = org.spongycastle.cms.CMSSignedData(
                org.spongycastle.cms.CMSProcessableByteArray(sig.getSignedContent(bytes)), sig.getContents(bytes))
            val attrs = cms.signerInfos.signers.first().signedAttributes
            val policy = attrs.get(org.spongycastle.asn1.pkcs.PKCSObjectIdentifiers.id_aa_ets_sigPolicyId)
            assertTrue(policy != null)
            val id = org.spongycastle.asn1.esf.SignaturePolicyId.getInstance(policy.attrValues.getObjectAt(0))
            assertEquals("2.16.76.1.7.1.11.1.3", id.sigPolicyId.id)
            assertTrue(attrs.get(org.spongycastle.asn1.cms.CMSAttributes.signingTime) == null)
        }
    }

    @Test fun qrCodePointsToItiValidator() {
        val m = PadesSigner.qrMatrix(br.app.assinador.sign.ITI_VALIDATOR_URL)
        assertTrue(m.width >= 21 && m.width == m.height)
        val pad = 4
        val side = m.width + 2 * pad
        val pixels = IntArray(side * side) { i ->
            val x = i % side - pad; val y = i / side - pad
            if (x in 0 until m.width && y in 0 until m.height && m.get(x, y)) 0xFF000000.toInt() else -1
        }
        val decoded = com.google.zxing.qrcode.QRCodeReader().decode(
            com.google.zxing.BinaryBitmap(com.google.zxing.common.HybridBinarizer(com.google.zxing.RGBLuminanceSource(side, side, pixels))),
            mapOf(com.google.zxing.DecodeHintType.PURE_BARCODE to true),
        )
        assertEquals("https://validar.iti.gov.br", decoded.text)
    }
}
