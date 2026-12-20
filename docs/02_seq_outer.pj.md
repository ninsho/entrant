# outer.pj でラップしたログインのシーケンス

`outer.pj`（FastAPI）は、自身のバージョンを返し、ログイン要求を `inner.pj` へ中継する前段のAPI。登録・認証状態の確認・ログアウト・履歴は中継せず、画面から直接 `inner.pj` を呼ぶ。登録・ログアウトそのものの流れは[01_seq_inner.pj.md](01_seq_inner.pj.md)のとおり。

- 画面は4200番、`outer.pj` は7010番、`inner.pj` は8010番。開発サーバーが `/api/auth/login` と `/api/version` を7010番へ、その他の `/api/**` を8010番へ転送する。ブラウザからはどちらも同一オリジンになる。
- コンテナ間では `outer.pj` が `INNER_PJ_URL`（既定は `http://inner-pj:8000`）へ接続する。`inner.pj` の8010番はホストにも公開されているが、中継はコンテナ名で行う。
- `outer.pj` はJWTを発行も検証もしない。`inner.pj` が返した `Set-Cookie` をそのまま転送するだけで、Cookieの中身は読まない。
- Origin の検証は中継先の `inner.pj` が行う。`outer.pj` は受け取った `Origin` をそのまま転送する。

## ログイン（outer.pj 経由）

```mermaid
sequenceDiagram
    autonumber
    actor U as 利用者
    participant V as 画面（Angular）
    participant O as outer.pj
    participant A as inner.pj
    participant M as MongoDB
    participant R as Redis

    U->>V: ログイン名・パスワードを入力して送信
    V->>O: POST /api/auth/login（7010番へ転送される）

    Note over O: 本文は読まずにそのまま中継する<br/>転送するヘッダーは Content-Type・Origin・Accept の3つだけ

    O->>A: POST /api/auth/login（本文と Origin を引き継ぐ）
    A->>A: Origin を検証（許可一覧になければ403）
    A->>A: 入力を検証
    A->>M: ログイン名でユーザーを検索

    alt ユーザーなし、またはパスワード不一致
        A->>M: 履歴へ login_failure を記録
        A-->>O: 401 ログイン名またはパスワードが違います。
        O-->>V: 401（本文と Content-Type をそのまま返す）
        V-->>U: エラーを表示
    else 一致
        A->>R: ping（疎通確認のみ）
        A->>A: JWTを発行
        A->>M: 履歴へ login_success を記録
        A-->>O: 200 ＋ Set-Cookie: inner_session
        O->>O: Content-Type・Cache-Control・X-Content-Type-Options と<br/>すべての Set-Cookie を応答へ写す
        O-->>V: 200 ＋ Set-Cookie: inner_session
        V->>V: 認証状態を保持し、入力したパスワードを破棄
        V-->>U: ホーム画面へ移動
    end

    Note over V,A: 以降のAPIは中継しないため、画面から inner.pj を直接呼ぶ
    V->>A: GET /api/auth/me（8010番へ転送される。Cookieを送信）
    A-->>V: 200 ユーザーID・ログイン名・有効期限
    V-->>U: ホーム画面を表示
```

- Cookieは `Path=/api` で発行する。ブラウザからは画面と同一オリジンに見えるため、7010番で受け取ったCookieをそのまま8010番宛ての `/api` 要求に送れる。
- 応答ヘッダーは上記の3つと `Set-Cookie` だけを写す。`Set-Cookie` は複数あっても取りこぼさないよう1件ずつ追加する。
- 要求で転送しないものにCookieが含まれる。ログインにCookieは不要なため、`outer.pj` が既存のJWTを中継先へ渡すことはない。

## inner.pj へ接続できない場合

```mermaid
sequenceDiagram
    autonumber
    actor U as 利用者
    participant V as 画面（Angular）
    participant O as outer.pj
    participant A as inner.pj

    U->>V: ログイン名・パスワードを入力して送信
    V->>O: POST /api/auth/login
    O-)A: POST /api/auth/login
    Note over O,A: 接続2秒・応答5秒で打ち切る
    A--xO: 接続不可、または時間切れ
    O-->>V: 503 認証サービスに接続できません。
    V-->>U: エラーを表示
```

- `outer.pj` は `inner.pj` とは独立して起動できる。中継先が落ちていても起動と `GET /healthz` は成功し、ログインだけが503になる。
- 中継先が応答した場合は、その状態コードをそのまま返す。503を `outer.pj` 自身が作るのは接続できなかったときだけ。

## 中継の対象

| 要求 | 経路 | 備考 |
| --- | --- | --- |
| `POST /api/auth/login` | 画面 → outer.pj → inner.pj | 中継するのはこれだけ |
| `GET /api/version` | 画面 → outer.pj | outer.pj自身のバージョンを返す |
| `POST /api/auth/register` | 画面 → inner.pj | outer.pj では404 |
| `GET /api/auth/me` | 画面 → inner.pj | outer.pj では404 |
| `POST /api/auth/logout` | 画面 → inner.pj | outer.pj では404 |
| 履歴の取得 | 画面 → inner.pj | outer.pj では404 |
| `GET /healthz` | 起動確認 | 中継先を呼ばず、自身の状態だけを返す |

`GET /api/version` は `{"version":"0.1.0"}` を返す。`inner.pj` には問い合わせない。経路の切り分けは開発サーバーの転送設定（`frontend/proxy.config.json`）で行う。

## 設定で合わせる箇所

| 項目 | 置き場所 | 内容 |
| --- | --- | --- |
| 中継先 | `compose.yaml` の `INNER_PJ_URL` | 既定は `http://inner-pj:8000` |
| 画面からの転送先 | `frontend/proxy.config.json` | ログインとバージョン取得は7010番、その他の `/api/**` は8010番 |
| 許可するOrigin | `.env` の `ALLOWED_ORIGINS` | 7010番のAPI仕様画面からログインを試す場合は、そのOriginも追加する |

`inner.pj` の公開ポートを変える場合は `.env` と `frontend/proxy.config.json` の両方を変更する。
