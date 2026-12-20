package br.app.assinador

import android.app.Application
import android.net.Uri
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import br.app.assinador.cert.CertInfo
import br.app.assinador.cert.CertificateStore
import br.app.assinador.cert.WrongPasswordException
import br.app.assinador.sign.BatchSigner
import br.app.assinador.sign.FileResult
import br.app.assinador.verify.SigResult
import br.app.assinador.verify.SignatureVerifier
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext

class MainViewModel(app: Application) : AndroidViewModel(app) {
    var cert by mutableStateOf<CertInfo?>(null); private set
    var files by mutableStateOf<List<Uri>>(emptyList()); private set
    var names by mutableStateOf<List<String>>(emptyList()); private set
    var busy by mutableStateOf(false); private set
    var progress by mutableStateOf(0 to 0); private set
    var results by mutableStateOf<List<FileResult>?>(null); private set
    var error by mutableStateOf<String?>(null)
    var verification by mutableStateOf<List<SigResult>?>(null)

    init { refreshCert() }

    fun refreshCert() { cert = runCatching { CertificateStore.info() }.getOrNull() }

    fun importCertificate(uri: Uri, password: CharArray) = viewModelScope.launch {
        busy = true
        try {
            withContext(Dispatchers.IO) {
                getApplication<Application>().contentResolver.openInputStream(uri)!!.use { CertificateStore.import(it, password) }
            }
            refreshCert()
        } catch (e: WrongPasswordException) {
            error = "Senha incorreta."
        } catch (e: Exception) {
            error = "Não foi possível importar: ${e.message}"
        } finally { busy = false }
    }

    fun removeCertificate() { CertificateStore.remove(); refreshCert() }

    fun pickFiles(uris: List<Uri>) {
        results = null
        files = uris
        val ctx = getApplication<Application>()
        viewModelScope.launch {
            names = withContext(Dispatchers.IO) { uris.map { BatchSigner.displayName(ctx, it) } }
        }
    }

    fun reset() { files = emptyList(); names = emptyList(); results = null }

    fun sign() = viewModelScope.launch {
        val ctx = getApplication<Application>()
        val signer = CertificateStore.load() ?: run { error = "Certificado não encontrado. Importe novamente."; return@launch }
        busy = true
        progress = 0 to files.size
        try {
            results = withContext(Dispatchers.IO) {
                BatchSigner.run(ctx, signer, files) { i -> progress = i + 1 to files.size }
            }
        } finally { busy = false }
    }

    fun verify(uri: Uri) = viewModelScope.launch {
        val ctx = getApplication<Application>()
        busy = true
        try {
            verification = withContext(Dispatchers.IO) {
                val f = BatchSigner.cacheCopy(ctx, uri, "verify")
                try { SignatureVerifier.verify(f) } finally { f.delete() }
            }
        } catch (e: Exception) {
            error = "Não foi possível ler o PDF: ${e.message}"
        } finally { busy = false }
    }
}
