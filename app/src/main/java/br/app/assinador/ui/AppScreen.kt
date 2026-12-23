package br.app.assinador.ui

import android.content.Intent
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.Image
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.gestures.detectDragGestures
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.layout.onSizeChanged
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.IntOffset
import androidx.compose.ui.unit.IntSize
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import br.app.assinador.MainViewModel
import br.app.assinador.sign.FileResult
import br.app.assinador.sign.StampLayout
import br.app.assinador.verify.SigStatus
import java.text.SimpleDateFormat
import java.util.Date
import java.util.Locale
import kotlin.math.roundToInt
import br.app.assinador.sign.ITI_VALIDATOR_URL

private val Blue = Color(0xFF1F4E79)

@Composable
fun AppScreen(vm: MainViewModel) {
    MaterialTheme(colorScheme = lightColorScheme(primary = Blue)) {
        Surface(Modifier.fillMaxSize()) {
            Column(
                Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding()
                    .verticalScroll(rememberScrollState()).padding(16.dp),
                verticalArrangement = Arrangement.spacedBy(14.dp),
            ) {
                Text("Assinar PDF", fontSize = 26.sp, fontWeight = FontWeight.Bold, color = Blue)
                when {
                    vm.cert == null -> ImportCert(vm)
                    vm.results != null -> Results(vm)
                    else -> SignScreen(vm)
                }
                if (vm.busy) {
                    LinearProgressIndicator(Modifier.fillMaxWidth())
                    if (vm.progress.second > 0) Text("Assinando ${vm.progress.first} de ${vm.progress.second}…")
                }
            }
        }
    }
    vm.error?.let { msg ->
        AlertDialog(onDismissRequest = { vm.error = null }, confirmButton = { TextButton({ vm.error = null }) { Text("OK") } }, text = { Text(msg) })
    }
    vm.verification?.let { VerifyDialog(vm) }
}

@Composable
private fun ImportCert(vm: MainViewModel) {
    var picked by remember { mutableStateOf<Uri?>(null) }
    var password by remember { mutableStateOf("") }
    val picker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { picked = it }

    Text("Primeiro uso: importe o certificado A1 (arquivo .pfx ou .p12). Isso é feito uma única vez.")
    Button({ picker.launch(arrayOf("*/*")) }, Modifier.fillMaxWidth().height(56.dp)) { Text("Escolher certificado A1") }

    picked?.let { uri ->
        AlertDialog(
            onDismissRequest = { picked = null; password = "" },
            title = { Text("Senha do certificado") },
            text = {
                OutlinedTextField(
                    password, { password = it }, singleLine = true, label = { Text("Senha") },
                    visualTransformation = androidx.compose.ui.text.input.PasswordVisualTransformation(),
                )
            },
            confirmButton = {
                TextButton({
                    vm.importCertificate(uri, password.toCharArray()); picked = null; password = ""
                }) { Text("Importar") }
            },
            dismissButton = { TextButton({ picked = null; password = "" }) { Text("Cancelar") } },
        )
    }
}

@Composable
private fun SignScreen(vm: MainViewModel) {
    val ctx = LocalContext.current
    val cert = vm.cert!!
    val pdfPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenMultipleDocuments()) { if (it.isNotEmpty()) vm.pickFiles(it) }
    val verifyPicker = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { it?.let(vm::verify) }
    var confirmRemove by remember { mutableStateOf(false) }

    CertCard(vm)

    Button({ pdfPicker.launch(arrayOf("application/pdf")) }, Modifier.fillMaxWidth().height(56.dp), enabled = !vm.busy) {
        Text(if (vm.files.isEmpty()) "Escolher PDFs" else "Trocar PDFs")
    }
    if (vm.files.isEmpty()) {
        Text("Dica: em qualquer app (WhatsApp, e-mail, Arquivos) use Compartilhar → Assinar PDF.", color = Color.Gray)
    } else {
        vm.names.forEach { Text("• $it", maxLines = 1) }

        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            FilterChip(vm.lastPage, { vm.chooseLastPage(true) }, { Text("Última página") })
            FilterChip(!vm.lastPage, { vm.chooseLastPage(false) }, { Text("Primeira página") })
        }
        Text("Arraste o carimbo para perto do seu nome e arraste um dos cantos para mudar o tamanho (fica salvo).", color = Color.Gray, fontSize = 13.sp)
        StampPreview(vm)
        Text(
            "Também será acrescentada ao final do PDF uma página de assinatura com seus dados, " +
                "a impressão digital do documento e um QR code para conferir a autenticidade no ITI.",
            color = Color.Gray, fontSize = 13.sp,
        )
        Button(
            { vm.sign() }, Modifier.fillMaxWidth().height(64.dp), enabled = !vm.busy && cert.notAfter.after(Date()),
        ) { Text(if (vm.files.size == 1) "ASSINAR" else "ASSINAR ${vm.files.size} PDFs", fontSize = 18.sp) }
    }

    Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
        OutlinedButton({ verifyPicker.launch(arrayOf("application/pdf")) }) { Text("Verificar assinaturas") }
        OutlinedButton({ confirmRemove = true }) { Text("Remover certificado") }
    }
    if (confirmRemove) {
        AlertDialog(
            onDismissRequest = { confirmRemove = false },
            text = { Text("Remover o certificado deste celular? Para assinar de novo será preciso importar o .pfx outra vez.") },
            confirmButton = { TextButton({ vm.removeCertificate(); confirmRemove = false }) { Text("Remover") } },
            dismissButton = { TextButton({ confirmRemove = false }) { Text("Cancelar") } },
        )
    }
}

@Composable
private fun CertCard(vm: MainViewModel) {
    val c = vm.cert!!
    val days = ((c.notAfter.time - System.currentTimeMillis()) / 86_400_000L).toInt()
    val fmt = SimpleDateFormat("dd/MM/yyyy", Locale("pt", "BR"))
    val (msg, color) = when {
        days < 0 -> "VENCIDO em ${fmt.format(c.notAfter)} — não é possível assinar" to Color(0xFFB00020)
        days <= 30 -> "Vence em $days dia(s) (${fmt.format(c.notAfter)})" to Color(0xFFB26A00)
        else -> "Válido até ${fmt.format(c.notAfter)}" to Color(0xFF2E7D32)
    }
    Card(Modifier.fillMaxWidth()) {
        Column(Modifier.padding(14.dp)) {
            Text(c.name, fontWeight = FontWeight.Bold)
            if (c.document.isNotEmpty()) Text("${c.documentLabel}: ${c.formattedDocument}")
            Text(msg, color = color)
        }
    }
}

@Composable
private fun StampPreview(vm: MainViewModel) {
    val p = vm.preview ?: return
    var size by remember { mutableStateOf(IntSize.Zero) }
    val aspect = p.bitmap.width.toFloat() / p.bitmap.height
    Box(
        Modifier.fillMaxWidth().aspectRatio(aspect).border(1.dp, Color.LightGray).onSizeChanged { size = it },
    ) {
        Image(p.bitmap.asImageBitmap(), null, Modifier.fillMaxSize())
        if (size.width > 0) {
            val density = LocalDensity.current
            val pxPerPt = size.width / p.widthPt
            val box = StampLayout.place(vm.stampX, vm.stampY, vm.stampScale, p.widthPt, p.heightPt)
            val current by rememberUpdatedState(box)
            Box(
                Modifier
                    .offset { IntOffset((box.left * pxPerPt).roundToInt(), (box.top * pxPerPt).roundToInt()) }
                    .size(with(density) { (box.width * pxPerPt).toDp() }, with(density) { (box.height * pxPerPt).toDp() })
                    .clip(RoundedCornerShape(2.dp))
                    .background(Blue.copy(alpha = 0.25f))
                    .border(1.5.dp, Blue)
                    .pointerInput(p, size) {
                        detectDragGestures(onDragEnd = { vm.commitStamp() }, onDragCancel = { vm.commitStamp() }) { change, drag: Offset ->
                            change.consume()
                            val b = current
                            val moved = StampLayout.place(
                                (b.left + drag.x / pxPerPt) / p.widthPt, (b.top + drag.y / pxPerPt) / p.heightPt,
                                vm.stampScale, p.widthPt, p.heightPt,
                            )
                            vm.moveStamp(moved.left / p.widthPt, moved.top / p.heightPt)
                        }
                    },
                contentAlignment = Alignment.Center,
            ) { Text("Carimbo ${(box.scale * 100).roundToInt()}%", color = Blue, fontSize = 11.sp, maxLines = 1) }

            // Alças nos quatro cantos: área de toque maior que o ponto desenhado.
            val touch = 32.dp
            val touchPx = with(density) { touch.toPx() }
            for (left in listOf(true, false)) for (top in listOf(true, false)) key(left, top) {
                Box(
                    Modifier
                        .offset {
                            val cx = (if (left) box.left else box.left + box.width) * pxPerPt
                            val cy = (if (top) box.top else box.top + box.height) * pxPerPt
                            IntOffset((cx - touchPx / 2).roundToInt(), (cy - touchPx / 2).roundToInt())
                        }
                        .size(touch)
                        .pointerInput(p, size) {
                            var start = current
                            var total = Offset.Zero
                            detectDragGestures(
                                onDragStart = { start = current; total = Offset.Zero },
                                onDragEnd = { vm.commitStamp() },
                                onDragCancel = { vm.commitStamp() },
                            ) { change, drag ->
                                change.consume()
                                total += drag
                                val cx = (if (left) start.left else start.left + start.width) + total.x / pxPerPt
                                val cy = (if (top) start.top else start.top + start.height) + total.y / pxPerPt
                                val r = StampLayout.resize(start, left, top, cx, cy, p.widthPt, p.heightPt)
                                vm.moveStamp(r.left / p.widthPt, r.top / p.heightPt, r.scale)
                            }
                        },
                    contentAlignment = Alignment.Center,
                ) { Box(Modifier.size(12.dp).clip(CircleShape).background(Color.White).border(2.dp, Blue, CircleShape)) }
            }
        }
    }
}

@Composable
private fun Results(vm: MainViewModel) {
    val ctx = LocalContext.current
    val results = vm.results!!
    val ok = results.filter { it.outUri != null }
    Text("${ok.size} de ${results.size} assinado(s). Salvos em Download/Assinados.", fontWeight = FontWeight.Bold)
    results.forEach { r: FileResult ->
        Text(if (r.outUri != null) "✔ ${r.name}" else "✘ ${r.name}: ${r.error}", color = if (r.outUri != null) Color(0xFF2E7D32) else Color(0xFFB00020))
    }
    if (ok.isNotEmpty()) {
        Button({
            val send = Intent(if (ok.size == 1) Intent.ACTION_SEND else Intent.ACTION_SEND_MULTIPLE).apply {
                type = "application/pdf"
                if (ok.size == 1) putExtra(Intent.EXTRA_STREAM, ok[0].outUri)
                else putParcelableArrayListExtra(Intent.EXTRA_STREAM, ArrayList(ok.map { it.outUri }))
                addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
            }
            ctx.startActivity(Intent.createChooser(send, "Compartilhar PDF assinado"))
        }, Modifier.fillMaxWidth().height(56.dp)) { Text("Compartilhar") }
    }
    if (ok.isNotEmpty()) {
        OutlinedButton({ openItiValidator(ctx) }, Modifier.fillMaxWidth().height(48.dp)) { Text("Validar no ITI") }
        Text(
            "Visualizadores de PDF do celular mostram só o selo, sem conferir a assinatura. " +
                "Para comprovar que ela é válida (ICP-Brasil), envie o PDF assinado em validar.iti.gov.br. " +
                "Quem recebe pode fazer o mesmo pelo QR code do carimbo ou da página de assinatura.",
            fontSize = 12.sp, color = Color.Gray,
        )
    }
    OutlinedButton({ vm.reset() }, Modifier.fillMaxWidth().height(48.dp)) { Text("Assinar outros") }
}

/** Abre o validador oficial do ITI no navegador; lá o usuário escolhe o PDF assinado (o site não aceita o arquivo por link). */
private fun openItiValidator(ctx: android.content.Context) {
    runCatching { ctx.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(ITI_VALIDATOR_URL))) }
}

@Composable
private fun VerifyDialog(vm: MainViewModel) {
    val ctx = LocalContext.current
    val list = vm.verification!!
    AlertDialog(
        onDismissRequest = { vm.verification = null },
        confirmButton = { TextButton({ vm.verification = null }) { Text("OK") } },
        dismissButton = { TextButton({ openItiValidator(ctx) }) { Text("Validar no ITI") } },
        title = { Text("Assinaturas") },
        text = {
            Column(verticalArrangement = Arrangement.spacedBy(8.dp)) {
                if (list.isEmpty()) Text("Este PDF não possui assinatura digital.")
                list.forEach {
                    val s = when (it.status) {
                        SigStatus.VALID -> "✔ Íntegra"
                        SigStatus.MODIFIED_AFTER -> "⚠ Documento alterado após esta assinatura"
                        SigStatus.INVALID -> "✘ Inválida"
                    }
                    Text("${it.signer}\n${it.date}\n$s")
                }
                Text("Verifica integridade; não valida a cadeia ICP-Brasil. Para isso use \"Validar no ITI\" (validar.iti.gov.br).", fontSize = 12.sp, color = Color.Gray)
            }
        },
    )
}
