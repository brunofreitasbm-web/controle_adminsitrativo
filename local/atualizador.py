"""Auto-atualização segura via Git para o Assinador local.

Regras de segurança:
- Nunca armazena ou solicita credenciais em texto plano (usa a configuração do Git/OS).
- Nunca sobrescreve alterações locais não commitadas nem força merge/rebase.
- Só aplica atualização via fast-forward (`git pull --ff-only`), preservando o fluxo de `git push`.
- Reinstala dependências automaticamente se `local/requirements.txt` mudar.
"""
from __future__ import annotations

import datetime
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

AQUI = Path(__file__).resolve().parent
REPO = AQUI.parent
DADOS = AQUI / "dados"
LOG_ARQUIVO = DADOS / "atualizacao.log"
REQUIREMENTS = AQUI / "requirements.txt"

_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0


@dataclass
class ResultadoAtualizacao:
    status: str  # atualizado | em_dia | offline | sujo | divergente | local_ahead | sem_git | erro
    mensagem: str
    versao_anterior: str = ""
    versao_atual: str = ""
    branch: str = ""
    atualizou_deps: bool = False

    def como_dict(self) -> dict:
        return {
            "status": self.status,
            "mensagem": self.mensagem,
            "versao_anterior": self.versao_anterior,
            "versao_atual": self.versao_atual,
            "branch": self.branch,
            "atualizou_deps": self.atualizou_deps,
        }


def _registrar_log(linha: str) -> None:
    try:
        DADOS.mkdir(parents=True, exist_ok=True)
        agora = datetime.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with LOG_ARQUIVO.open("a", encoding="utf-8") as f:
            f.write(f"[{agora}] {linha}\n")
    except OSError:
        pass


def _git(*args: str, timeout: int = 15) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", *args],
        cwd=REPO,
        capture_output=True,
        text=True,
        timeout=timeout,
        creationflags=_NO_WINDOW,
    )


def versao_atual() -> dict:
    """Retorna informações resumidas do commit e branch atuais."""
    try:
        branch = _git("rev-parse", "--abbrev-ref", "HEAD", timeout=5)
        commit = _git("rev-parse", "--short", "HEAD", timeout=5)
        data = _git("log", "-1", "--format=%ci", timeout=5)
        if branch.returncode != 0 or commit.returncode != 0:
            return {"branch": "", "commit": "desconhecido", "data": ""}
        return {
            "branch": branch.stdout.strip(),
            "commit": commit.stdout.strip(),
            "data": data.stdout.strip(),
        }
    except Exception:  # noqa: BLE001
        return {"branch": "", "commit": "desconhecido", "data": ""}


def _instalar_dependencias() -> bool:
    """Instala/atualiza pacotes de local/requirements.txt com o interpretador atual."""
    if not REQUIREMENTS.exists():
        return False
    py = Path(sys.executable)
    if py.name.lower() == "pythonw.exe":
        candidato = py.with_name("python.exe")
        if candidato.exists():
            py = candidato
    try:
        r = subprocess.run(
            [str(py), "-m", "pip", "install", "-q", "-r", str(REQUIREMENTS)],
            cwd=AQUI,
            capture_output=True,
            text=True,
            timeout=120,
            creationflags=_NO_WINDOW,
        )
        if r.returncode != 0:
            _registrar_log(f"AVISO pip install falhou: {r.stderr.strip()}")
            return False
        _registrar_log("Dependências atualizadas com sucesso.")
        return True
    except Exception as e:  # noqa: BLE001
        _registrar_log(f"AVISO erro ao instalar dependências: {e}")
        return False


def atualizar(remote: str = "origin", timeout: int = 12) -> ResultadoAtualizacao:
    """Verifica e aplica atualizações fast-forward da branch rastreada sem perder trabalho local."""
    if not (REPO / ".git").exists():
        return ResultadoAtualizacao("sem_git", "Repositório Git não encontrado.")

    try:
        br = _git("rev-parse", "--abbrev-ref", "HEAD", timeout=5)
        if br.returncode != 0:
            return ResultadoAtualizacao("erro", "Não foi possível identificar a branch atual.")
        branch = br.stdout.strip()
        if branch == "HEAD":
            return ResultadoAtualizacao("sujo", "Repositório em detached HEAD; atualização automática ignorada.")

        head_antes = _git("rev-parse", "--short", "HEAD", timeout=5).stdout.strip()

        # Busca atualizações remotas sem modificar a árvore de trabalho.
        try:
            fetch = _git("fetch", remote, branch, timeout=timeout)
        except subprocess.TimeoutExpired:
            _registrar_log(f"OFFLINE/TIMEOUT ao buscar {remote}/{branch}")
            return ResultadoAtualizacao("offline", "Sem resposta do GitHub (tempo esgotado).", head_antes, head_antes, branch)

        if fetch.returncode != 0:
            erro = (fetch.stderr or fetch.stdout).strip()
            _registrar_log(f"OFFLINE/ERRO fetch {remote}/{branch}: {erro}")
            return ResultadoAtualizacao("offline", f"Não foi possível consultar {remote}/{branch}.", head_antes, head_antes, branch)

        remoto_ref = f"{remote}/{branch}"
        contagem = _git("rev-list", "--left-right", "--count", f"HEAD...{remoto_ref}", timeout=5)
        if contagem.returncode != 0:
            return ResultadoAtualizacao("erro", f"Referência remota {remoto_ref} indisponível.", head_antes, head_antes, branch)

        partes = contagem.stdout.strip().split()
        ahead, behind = int(partes[0]), int(partes[1])

        if behind == 0:
            if ahead > 0:
                msg = f"Há {ahead} commit(s) local(is) aguardando git push."
                _registrar_log(f"LOCAL_AHEAD ({branch} {head_antes}): {msg}")
                return ResultadoAtualizacao("local_ahead", msg, head_antes, head_antes, branch)
            return ResultadoAtualizacao("em_dia", f"Já está na última versão ({head_antes}).", head_antes, head_antes, branch)

        if ahead > 0:
            msg = (
                f"Branch {branch} divergiu ({ahead} commit(s) local(is), {behind} remoto(s)). "
                "Sincronize manualmente com git pull --rebase para preservar seu push."
            )
            _registrar_log(f"DIVERGENTE ({branch}): {msg}")
            return ResultadoAtualizacao("divergente", msg, head_antes, head_antes, branch)

        # Verifica se há arquivos rastreados modificados antes de fazer pull.
        diff_work = _git("diff", "--quiet", timeout=5).returncode != 0
        diff_idx = _git("diff", "--cached", "--quiet", timeout=5).returncode != 0
        if diff_work or diff_idx:
            msg = "Há alterações locais não salvas; atualização automática adiada para não sobrescrevê-las."
            _registrar_log(f"SUJO ({branch}): {msg}")
            return ResultadoAtualizacao("sujo", msg, head_antes, head_antes, branch)

        # Confere se requirements.txt vai mudar.
        mudados = _git("diff", "--name-only", f"HEAD..{remoto_ref}", timeout=5).stdout.splitlines()
        req_mudou = any(p.replace("\\", "/") == "local/requirements.txt" for p in mudados)

        pull = _git("pull", "--ff-only", remote, branch, timeout=timeout)
        if pull.returncode != 0:
            erro = (pull.stderr or pull.stdout).strip()
            _registrar_log(f"ERRO pull --ff-only ({branch}): {erro}")
            return ResultadoAtualizacao("erro", f"Falha ao atualizar: {erro}", head_antes, head_antes, branch)

        head_depois = _git("rev-parse", "--short", "HEAD", timeout=5).stdout.strip()
        atualizou_deps = _instalar_dependencias() if req_mudou else False
        msg = f"Atualizado automaticamente de {head_antes} para {head_depois}."
        _registrar_log(f"ATUALIZADO ({branch}): {msg}")
        return ResultadoAtualizacao("atualizado", msg, head_antes, head_depois, branch, atualizou_deps)

    except FileNotFoundError:
        return ResultadoAtualizacao("sem_git", "Git não está instalado no PATH.")
    except Exception as e:  # noqa: BLE001
        _registrar_log(f"ERRO inesperado: {e}")
        return ResultadoAtualizacao("erro", f"Erro ao verificar atualizações: {e}")


if __name__ == "__main__":
    res = atualizar()
    print(f"[{res.status}] {res.mensagem}")
