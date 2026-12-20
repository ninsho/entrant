# outer.pj のシーケンス（ログイン中継と pin）

`outer.pj`（FastAPI）は前段のAPI。自身のバージョンを返し、ログイン要求を `inner.pj` へ中継し、さらに自分のデータとして pin を持つ。登録・認証状態の確認・ログアウト・履歴は中継せず、画面から直接 `inner.pj` を呼ぶ。登録・ログアウトそのものの流れは[01_seq_inner.pj.md](01_seq_inner.pj.md)のとおり。

pin は `inner.pj` の領域に対する付随情報で、本体は `inner.pj`、付随情報は `outer.pj` のPostgreSQLに置く。領域そのものの流れは[03_seq_areas.md](03_seq_areas.md)のとおり。

- 画面は4200番、`outer.pj` は7010番、`inner.pj` は8010番。開発サーバーが `/api/auth/login` と `/api/version` を7010番へ、その他の `/api/**` を8010番へ転送する。ブラウザからはどちらも同一オリジンになる。
- コンテナ間では `outer.pj` が `INNER_PJ_URL`（既定は `http://inner-pj:8000`）へ接続する。`inner.pj` の8010番はホストにも公開されているが、中継はコンテナ名で行う。
- `outer.pj` はJWTを発行も検証もしない。`inner.pj` が返した `Set-Cookie` をそのまま転送するだけで、Cookieの中身は読まない。実行者を知る必要があるときは、利用者のCookieを `GET /api/auth/me` へ転送して `inner.pj` に判断させる。
- Origin の検証は両方で行う。中継だけなら中継先の判断で足りるが、`outer.pj` は自分のデータ（pin）への書き込みを持つため、更新系の `/api/` を自分でも検査して許可一覧になければ403を返す。許可一覧は `inner.pj` と同じ `ALLOWED_ORIGINS` を使う。
- `inner.pj` への要求に付けるCookieは、呼び出しごとに明示して渡す。HTTPクライアントは応答の `Set-Cookie` を溜めて以降の要求へ自動で付けるため、全利用者で共有している `outer.pj` では、溜まった値を使わせない（ログインで受け取ったセッションが他の利用者の要求に付いてしまう）。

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
    A-->>V: 200 ユーザーID・ログイン名・テナントID・有効期限
    V-->>U: ホーム画面を表示
```

- Cookieは `Path=/api` で発行する。ブラウザからは画面と同一オリジンに見えるため、7010番で受け取ったCookieをそのまま8010番宛ての `/api` 要求に送れる。
- 応答ヘッダーは上記の3つと `Set-Cookie` だけを写す。`Set-Cookie` は複数あっても取りこぼさないよう1件ずつ追加する。
- 要求で転送しないものにCookieが含まれる。ログインにCookieは不要なため、`outer.pj` が既存のJWTを中継先へ渡すことはない。

## pin を刺す

```mermaid
sequenceDiagram
    autonumber
    actor U as 利用者
    participant V as 画面（Angular）
    participant O as outer.pj
    participant A as inner.pj
    participant P as PostgreSQL

    U->>V: 領域に目印を付ける
    V->>O: POST /api/areas/{area_id}/pins（Cookieを送信）
    O->>O: Origin を検証（許可一覧になければ403）
    O->>O: 本文を検証（1〜200文字）

    O->>A: GET /api/auth/me（Cookieだけを転送）
    alt 未認証・期限切れ・失効済み
        A-->>O: 401
        O-->>V: 401（inner.pj の文言をそのまま返す）
    else 認証済み
        A-->>O: 200 ユーザーID・ログイン名・テナントID
        O->>A: GET /api/areas/{area_id}（Cookieだけを転送）
        alt 領域が無い、または別テナント
            A-->>O: 404
            O-->>V: 404 領域が見つかりません。
        else 見える領域
            A-->>O: 200
            O->>P: app_users へ実行者を記録（UPSERT）
            O->>P: pins へ挿入（テナントID・領域ID・ユーザーID・本文）
            O-->>V: 201 作成したpin
            V-->>U: 目印を表示
        end
    end
```

- テナントIDと作成者は実行者から決め、入力では受け取らない。入力に混ぜても無視する。
- 作成だけは `inner.pj` へ2往復する。実行者の特定に `GET /api/auth/me`、領域の可視性の確認に `GET /api/areas/{area_id}` を使うため。
- 削除（`DELETE /api/pins/{pin_id}`）は実行者の特定だけなので1往復。同じテナントの他人のpinは403、別テナントのpinは存在を伏せて404。

## 領域とpinを合わせて返す

```mermaid
sequenceDiagram
    autonumber
    actor U as 利用者
    participant V as 画面（Angular）
    participant O as outer.pj
    participant A as inner.pj
    participant P as PostgreSQL

    U->>V: 一覧を開く
    V->>O: GET /api/areas-with-pins（Cookieを送信）
    O->>A: GET /api/areas（Cookieだけを転送。利用者自身の権限で読む）

    alt 認証できない
        A-->>O: 401
        O-->>V: 401（outer.pj 側のデータだけを返さない）
    else 取得できた
        A-->>O: 200 同じテナントの領域
        Note over O,A: 取得が200なら資格の確認も済んでいるため、GET /api/auth/me は呼ばない
        O->>P: 領域IDとテナントIDでpinを取得
        P-->>O: pin の一覧
        O->>O: 領域にpinを束ねる
        O-->>V: 200 領域＋pin
        V-->>U: 領域と目印を表示
    end
```

- `inner.pj` は**利用者自身の権限で**読む。特権の資格情報は使わない。使うと `inner.pj` 側の認可を素通りし、本来見えない領域まで返しうる。
- pinの絞り込みに使うテナントIDは、`inner.pj` が返した領域の値を使う。`outer.pj` が独自に認可を判断しない。
- `inner.pj` が落ちているときは部分的な結果を返さず503にする。PostgreSQLに接続できない場合も503。401（認証の失敗）とは必ず分ける。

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
| `POST /api/areas/{area_id}/pins` | 画面 → outer.pj →（inner.pj で確認）→ PostgreSQL | 実行者の特定と領域の確認の後に書き込む |
| `DELETE /api/pins/{pin_id}` | 画面 → outer.pj →（inner.pj で確認）→ PostgreSQL | 本人のみ204、同一テナントの他人は403 |
| `GET /api/areas-with-pins` | 画面 → outer.pj → inner.pj ＋ PostgreSQL | 領域は inner.pj、pin は PostgreSQL から取って合成する |
| 領域の作成・取得・削除 | 画面 → inner.pj | pin の本体側。outer.pj は中継しない |
| `GET /healthz` | 起動確認 | 中継先を呼ばず、PostgreSQLへの到達だけを確認する |

`GET /api/version` は `{"version":"0.1.0"}` を返す。`inner.pj` には問い合わせない。経路の切り分けは開発サーバーの転送設定（`frontend/proxy.config.json`）で行う。

## 設定で合わせる箇所

| 項目 | 置き場所 | 内容 |
| --- | --- | --- |
| 中継先 | `compose.yaml` の `INNER_PJ_URL` | 既定は `http://inner-pj:8000` |
| pinの保存先 | `compose.yaml` の `DATABASE_URL` | 既定は `postgresql://outer:outer@postgres:5432/outer`。起動時にテーブルと索引を用意する |
| 画面からの転送先 | `frontend/proxy.config.json` | ログイン・バージョン取得・pin・合成一覧は7010番、その他の `/api/**` は8010番。**outer.pj の経路を `/api/**` より前に置く** |
| 許可するOrigin | `.env` の `ALLOWED_ORIGINS` | 7010番のAPI仕様画面からログインを試す場合は、そのOriginも追加する |

`inner.pj` の公開ポートを変える場合は `.env` と `frontend/proxy.config.json` の両方を変更する。
