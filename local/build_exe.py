"""Gera o executável leve `AssinarPDF.exe` (Windows) com auto-atualização via Git.

O executável compilado tem ~6 KB, usa o ícone `assinador.ico` e não abre janela de console.
Ao ser aberto, ele aciona `abrir.pyw`, que:
  1. Atualiza o repositório automaticamente via `git pull --ff-only` (sem perder alterações locais);
  2. Atualiza dependências se `local/requirements.txt` tiver mudado;
  3. Inicia o Assinador local (Flask + pyHanko) com botão Compartilhar via WhatsApp Web.

Não requer PyInstaller nem ferramentas externas: usa o `csc.exe` nativo do Windows (.NET).
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

AQUI = Path(__file__).resolve().parent
SAIDA_EXE = AQUI / "AssinarPDF.exe"
ICONE = AQUI / "assinador.ico"
CSC_CANDIDATOS = [
    Path(r"C:\Windows\Microsoft.NET\Framework64\v4.0.30319\csc.exe"),
    Path(r"C:\Windows\Microsoft.NET\Framework\v4.0.30319\csc.exe"),
]

CODIGO_CS = r"""using System;
using System.Diagnostics;
using System.IO;
using System.Windows.Forms;

static class Program {
    [STAThread]
    static void Main() {
        string baseDir = AppDomain.CurrentDomain.BaseDirectory;
        string script = Path.Combine(baseDir, "abrir.pyw");
        if (!File.Exists(script)) {
            MessageBox.Show("Arquivo abrir.pyw não encontrado em:\n" + baseDir,
                "Assinar PDF", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return;
        }

        string pythonw = FindPythonw();
        if (pythonw == null) {
            MessageBox.Show("Python (pythonw.exe) não encontrado no PATH.\nInstale o Python 3.10+ e tente novamente.",
                "Assinar PDF", MessageBoxButtons.OK, MessageBoxIcon.Error);
            return;
        }

        var psi = new ProcessStartInfo {
            FileName = pythonw,
            Arguments = "\"" + script + "\"",
            WorkingDirectory = baseDir,
            UseShellExecute = false,
            CreateNoWindow = true
        };
        Process.Start(psi);
    }

    static string FindPythonw() {
        string embedded = @"__PYTHONW__";
        if (!string.IsNullOrEmpty(embedded) && File.Exists(embedded)) return embedded;

        string pathEnv = Environment.GetEnvironmentVariable("PATH") ?? "";
        foreach (string dir in pathEnv.Split(';')) {
            if (string.IsNullOrWhiteSpace(dir)) continue;
            try {
                string cand = Path.Combine(dir.Trim(), "pythonw.exe");
                if (File.Exists(cand) && !cand.ToLowerInvariant().Contains("windowsapps")) return cand;
            } catch { }
        }
        return null;
    }
}
"""


def build() -> Path:
    csc = next((p for p in CSC_CANDIDATOS if p.exists()), None)
    if not csc:
        raise RuntimeError("Compilador csc.exe (.NET Framework) não encontrado neste Windows.")

    pythonw = Path(sys.executable).with_name("pythonw.exe")
    pythonw_str = str(pythonw) if pythonw.exists() else ""
    fonte = CODIGO_CS.replace("__PYTHONW__", pythonw_str.replace('"', '""'))

    with tempfile.TemporaryDirectory() as tmp:
        cs = Path(tmp) / "Launcher.cs"
        cs.write_text(fonte, encoding="utf-8")
        cmd = [
            str(csc),
            "/nologo",
            "/optimize+",
            "/target:winexe",
            "/r:System.Windows.Forms.dll",
            f"/out:{SAIDA_EXE}",
        ]
        if ICONE.exists():
            cmd.append(f"/win32icon:{ICONE}")
        cmd.append(str(cs))
        r = subprocess.run(cmd, capture_output=True, text=True)
        if r.returncode != 0:
            raise RuntimeError(f"Falha ao compilar AssinarPDF.exe:\n{r.stdout}\n{r.stderr}")

    print(f"Executável gerado: {SAIDA_EXE}")
    return SAIDA_EXE


if __name__ == "__main__":
    build()
