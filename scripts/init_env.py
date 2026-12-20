"""ローカル開発用の設定を作る。既存設定は上書きしない。"""

from pathlib import Path
import os
import secrets


root = Path(__file__).resolve().parents[1]
target = root / ".env"
try:
    descriptor = os.open(target, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
except FileExistsError:
    print(".env は作成済みです。")
else:
    template = (root / ".env.example").read_text()
    with os.fdopen(descriptor, "w") as file:
        configured = template.replace("JWT_SECRET=\n", f"JWT_SECRET={secrets.token_hex(32)}\n", 1)
        configured = configured.replace("SSO_ISSUER_SECRET=\n", f"SSO_ISSUER_SECRET={secrets.token_hex(32)}\n", 1)
        file.write(configured)
    print(".env を作成しました。")
