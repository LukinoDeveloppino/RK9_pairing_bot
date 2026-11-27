"""
Dove il bot salva lo stato (iscrizioni, ultimo round visto, ...).

  FileStore       JSON in chiaro su disco: per farlo girare su un PC / Raspberry.
  GitBranchStore  JSON CIFRATO in un branch dedicato del repo (default "bot-state"), riscritto
                  a ogni salvataggio con un unico commit senza storia. Serve su GitHub Actions,
                  dove il disco sparisce a fine job. Il repo è pubblico: senza la chiave
                  (secret STATE_KEY) il file è illeggibile, quindi chat id e nomi restano privati.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import subprocess
from pathlib import Path

EMPTY: dict = {}


class FileStore:
    def __init__(self, path: str | Path):
        self.path = Path(path)

    def load(self) -> dict:
        if not self.path.exists():
            return dict(EMPTY)
        return json.loads(self.path.read_text())

    def save(self, data: dict) -> None:
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1))
        tmp.replace(self.path)


class GitBranchStore:
    FILE = "state.enc"

    def __init__(self, key: str, branch: str = "bot-state", remote: str = "origin", repo_dir: str = "."):
        if not key.strip():
            raise SystemExit("ERRORE: secret STATE_KEY mancante o vuoto (serve per cifrare lo stato nel repo pubblico)")
        from cryptography.fernet import Fernet

        # STATE_KEY può essere una stringa casuale qualsiasi: ne ricaviamo una chiave Fernet
        self.fernet = Fernet(base64.urlsafe_b64encode(hashlib.sha256(key.strip().encode()).digest()))
        self.branch, self.remote, self.repo_dir = branch, remote, repo_dir

    def _git(self, *args: str, input: bytes | None = None, check: bool = True) -> subprocess.CompletedProcess:
        env = {
            **os.environ,
            "GIT_AUTHOR_NAME": "pairings-bot",
            "GIT_AUTHOR_EMAIL": "41898282+github-actions[bot]@users.noreply.github.com",
            "GIT_COMMITTER_NAME": "pairings-bot",
            "GIT_COMMITTER_EMAIL": "41898282+github-actions[bot]@users.noreply.github.com",
        }
        return subprocess.run(
            ["git", *args], cwd=self.repo_dir, input=input, capture_output=True, check=check, env=env
        )

    def load(self) -> dict:
        # ls-remote esce con 2 se il branch non c'è (non dipende dalla lingua di git)
        exists = self._git("ls-remote", "--exit-code", "--heads", self.remote, self.branch, check=False)
        if exists.returncode == 2:
            return dict(EMPTY)  # primo avvio: il branch non esiste ancora
        fetched = self._git("fetch", "--depth=1", self.remote, self.branch, check=False)
        if exists.returncode != 0 or fetched.returncode != 0:
            err = (exists.stderr or fetched.stderr).decode().strip()
            raise SystemExit(f"ERRORE: lettura del branch {self.branch} fallita: {err}")
        blob = self._git("show", f"FETCH_HEAD:{self.FILE}").stdout
        from cryptography.fernet import InvalidToken

        try:
            return json.loads(self.fernet.decrypt(blob.strip()))
        except InvalidToken:
            # NON ripartire da zero: sovrascriveremmo le iscrizioni di tutti
            raise SystemExit(
                f"ERRORE: impossibile decifrare lo stato nel branch {self.branch}: STATE_KEY è cambiata? "
                f"Rimettila com'era, oppure cancella il branch {self.branch} per ripartire da zero."
            ) from None

    def save(self, data: dict) -> None:
        token = self.fernet.encrypt(json.dumps(data, ensure_ascii=False).encode())
        blob = self._git("hash-object", "-w", "--stdin", input=token).stdout.decode().strip()
        tree = self._git("mktree", input=f"100644 blob {blob}\t{self.FILE}\n".encode()).stdout.decode().strip()
        commit = self._git("commit-tree", tree, "-m", "bot state").stdout.decode().strip()
        self._git("push", "--force", "--quiet", self.remote, f"{commit}:refs/heads/{self.branch}")


def from_env() -> FileStore | GitBranchStore:
    if os.getenv("STATE_BACKEND", "file").strip().lower() == "git":
        return GitBranchStore(os.getenv("STATE_KEY", ""), branch=os.getenv("STATE_BRANCH", "bot-state"))
    return FileStore(os.getenv("STATE_FILE") or Path(__file__).with_name("state.local.json"))
