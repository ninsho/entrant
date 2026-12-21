"""指定したコマンドを、パスワード認証のモードで実行する。

画面テストのうちパスワード系は、inner.pjに登録・ログインAPIが生えていないと成立しない。
AUTH_MODEはコンテナ作成時に固定されるため、.envを書き換えたらコンテナを作り直す必要がある。
途中で失敗しても、終了時に必ず元のモードへ戻す。
"""

import re
import subprocess
import sys
from pathlib import Path


#: プロジェクトの直下。.env と compose.yaml の置き場所。
ROOT = Path(__file__).resolve().parent.parent
#: 認証方式を読み書きする設定ファイル。
ENV_FILE = ROOT / ".env"
#: 認証方式を反映するために作り直すサービス。
SERVICES = ("inner-pj", "outer-pj")
#: 作り直しでIPが変わるため、解決結果を捨てさせるために再起動するサービス。
RESOLVER_DEPENDENTS = ("guard-pj",)
#: AUTH_MODE の行を拾う正規表現。
MODE_LINE = re.compile(r"^AUTH_MODE=(.*)$", re.MULTILINE)


def read_mode() -> str:
    """.env に書かれている現在の認証方式を取り出す。"""
    found = MODE_LINE.search(ENV_FILE.read_text())
    if found is None:
        raise SystemExit(".env に AUTH_MODE がありません。")
    return found.group(1).strip()


def write_mode(mode: str) -> None:
    """.env の AUTH_MODE だけを書き換える。他の行には触らない。"""
    text = ENV_FILE.read_text()
    ENV_FILE.write_text(MODE_LINE.sub(f"AUTH_MODE={mode}", text, count=1))


def recreate() -> None:
    """認証方式を反映するため、コンテナを作り直して健全になるまで待つ。"""
    subprocess.run(
        ["docker", "compose", "up", "-d", "--build", "--wait", *SERVICES],
        cwd=ROOT, check=True,
    )
    # 作り直しでouter.pjとinner.pjのIPが変わる。ガードは名前解決を数秒保持するため、
    # 直後の要求が古いIPへ飛んで502になりうる。ここで捨てさせる。
    # ガードが起動していない場合もあるため、ここの失敗では止めない。
    subprocess.run(["docker", "compose", "restart", *RESOLVER_DEPENDENTS], cwd=ROOT)


def main() -> int:
    """元のモードを控えてからパスワードモードへ移し、コマンドを実行して必ず戻す。"""
    command = sys.argv[1:]
    if not command:
        raise SystemExit("実行するコマンドを指定してください。")
    if not ENV_FILE.exists():
        raise SystemExit(".env がありません。先に npm run env を実行してください。")

    original = read_mode()
    if original == "password":
        # 既にパスワードモードなら、作り直さずそのまま実行する。
        return subprocess.run(command, cwd=ROOT).returncode

    print(f"AUTH_MODE を password へ切り替えます（元: {original}）。")
    write_mode("password")
    try:
        recreate()
        return subprocess.run(command, cwd=ROOT).returncode
    finally:
        # コマンドの成否にかかわらず戻す。失敗を握り潰さないよう、ここでは例外を投げない。
        print(f"AUTH_MODE を {original} へ戻します。")
        write_mode(original)
        try:
            recreate()
        except subprocess.CalledProcessError:
            print(
                "コンテナの作り直しに失敗しました。"
                "npm run inner-pj と npm run backend で戻してください。",
                file=sys.stderr,
            )


if __name__ == "__main__":
    sys.exit(main())
