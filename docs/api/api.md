# API仕様（outer.pj / inner.pj）

2つのAPIをまとめて示す。`inner.pj` が認証・領域を持ち、`outer.pj` がバージョン・SSO・pin を持ち、ログインだけを中継する。流れの図は[../seq/](../seq/)にある。

- [登録・ログイン・ログアウト](../seq/01_seq_inner.pj.md)
- [ログイン中継と pin](../seq/02_seq_outer.pj.md)
- [領域](../seq/03_seq_areas.md)
- [SSOログイン](../seq/04_seq_sso.md)

## 共通事項

### 接続先と経路

| 役割 | 開発時のポート | コンテナ内 |
| --- | --- | --- |
| 画面（Angular） | 4200 | — |
| ガード（nginx） | 7000 | `guard-pj:8080` |
| `outer.pj` | 非公開 | `outer-pj:8000` |
| `inner.pj` | 非公開 | `inner-pj:8000` |

**APIの公開先はガードだけ。** `outer.pj` と `inner.pj` はホストにポートを持たず、ガードを通らずには届かない。
ブラウザは常に4200番へ要求し、開発サーバー（`frontend/proxy.config.json`）が `/api/**` をそのまま7000番のガードへ渡す。画面から見ればすべて同一オリジンになる。

ガードは許可したパスだけを転送する（`guard/nginx.conf`）。

| パス | 転送先 |
| --- | --- |
| `/api/auth/sso`、`/api/auth/sso/config` | `outer.pj` |
| `/api/auth/login` | `outer.pj`（そこから `inner.pj` へ中継） |
| `/api/version` | `outer.pj` |
| `/api/areas/{area_id}/pins`、`/api/pins/{pin_id}`、`/api/areas-with-pins` | `outer.pj` |
| `/api/auth/config`、`/api/auth/register`、`/api/auth/me`、`/api/auth/logout`、`/api/auth/history` | `inner.pj` |
| `/api/areas`、`/api/areas/{area_id}` | `inner.pj` |
| 上記以外 | ガードが `404 {"detail":"この入口では扱わないパスです。"}` |

`/api/areas` と `/api/areas/{area_id}` は `inner.pj`、`/api/areas/{area_id}/pins` は `outer.pj` と、同じ接頭辞でも担当が分かれる。
**口を増やしたときは `guard/nginx.conf` にも足す。** 足さなければ、APIが持っていてもガードが404で止める。

### 認証

- セッションは `inner_session` Cookie（HttpOnly・SameSite=Lax・`Path=/api`・`Max-Age` はトークンの寿命）。`Secure` は `COOKIE_SECURE=true` のときに付く。
- 中身はJWT（HS256、`iss=inner.pj`、`aud=inner-api`、`sub`・`tid`・`sid`・`iat`・`exp`）。**発行・検証を行うのは `inner.pj` だけ**で、画面も `outer.pj` も中身を読まない。
- `outer.pj` は実行者を知る必要があるとき、利用者のCookieを `GET /api/auth/me` へ転送して `inner.pj` に判断させる。
- 認証が必要な口で確認するのは、Cookieの有無・署名・発行元と宛先・必須クレーム・失効（Redis）・ユーザーの実在・トークンとユーザーのテナント一致の7点。

### 要求側の約束

- 本文は `application/json`。
- **更新系（GET・HEAD・OPTIONS以外）の `/api/` は `Origin` を検査する。** 許可一覧（`ALLOWED_ORIGINS`）になければ本処理の前に `403 {"detail":"許可されていないアクセス元です。"}` を返す。両APIが各々検査する。
  - 例外は `POST /api/auth/sso/issue`。ブラウザからではなく `outer.pj` から呼ばれるため、`Origin` ではなく共有シークレットで判断する。

### 応答側の約束

- `/api/` の応答には `Cache-Control: no-store`、すべての応答に `X-Content-Type-Options: nosniff` を付ける。
- 日時はISO 8601（UTC）。
- 失敗時の本文は `{"detail": "画面に出してよい文言"}`。
- 入力検証の422だけ `detail` が配列になる。`inner.pj` は `loc`・`msg`・`type` の3項目へ削ってから返す（**入力値にパスワードが含まれうるため、受け取った値は返さない**）。`outer.pj` 自身の入力検証（pinの本文）はFastAPIの既定の形で返す。

### 認証方式による口の有無

`AUTH_MODE`（`password` または `sso`）で、同じURLでも存在したりしなかったりする。両APIに同じ値を設定する。

| 口 | `password` | `sso` |
| --- | --- | --- |
| `POST /api/auth/register`（inner） | あり | **404** |
| `POST /api/auth/login`（inner） | あり | **404**（`outer.pj` の中継口は残るが、中継先が404を返す） |
| `POST /api/auth/sso/issue`（inner） | **404** | あり |
| `GET /api/auth/sso/config`、`POST /api/auth/sso`（outer） | **404** | あり |
| 上記以外（`/api/auth/config`・`/me`・`/logout`・`/history`・領域・pin） | あり | あり |

この表は各APIが口を持つかどうかを示す。`POST /api/auth/sso/issue` はガードが転送しないため、`sso` でも外からは到達できない（`outer.pj` からコンテナ名で呼ぶ経路だけが生きている）。

## エンドポイント一覧

| メソッド | パス | 担当 | 認証 | 概要 |
| --- | --- | --- | --- | --- |
| GET | `/api/auth/config` | inner | 不要 | 有効な認証方式を返す |
| POST | `/api/auth/register` | inner | 不要 | ユーザー登録（パスワード方式のみ） |
| POST | `/api/auth/login` | outer→inner | 不要 | ログイン（パスワード方式のみ） |
| GET | `/api/auth/sso/config` | outer | 不要 | 画面向けのEntra設定（SSOのみ） |
| POST | `/api/auth/sso` | outer→inner | Entraトークン | SSOのセッション交換（SSOのみ） |
| POST | `/api/auth/sso/issue` | inner | 共有シークレット | セッション発行の内部口（SSOのみ） |
| GET | `/api/auth/me` | inner | Cookie | 実行者と期限を返す |
| POST | `/api/auth/logout` | inner | Cookie | セッションを失効させる |
| GET | `/api/auth/history` | inner | Cookie | 本人の認証履歴 |
| POST | `/api/areas` | inner | Cookie | 領域を作成 |
| GET | `/api/areas` | inner | Cookie | 同一テナントの領域一覧 |
| GET | `/api/areas/{area_id}` | inner | Cookie | 領域を1件取得 |
| DELETE | `/api/areas/{area_id}` | inner | Cookie | 自分が作成した領域を削除 |
| POST | `/api/areas/{area_id}/pins` | outer | Cookie | 領域にpinを刺す |
| DELETE | `/api/pins/{pin_id}` | outer | Cookie | 自分が刺したpinを削除 |
| GET | `/api/areas-with-pins` | outer | Cookie | 領域とpinを合わせて取得 |
| GET | `/api/version` | outer | 不要 | `outer.pj` のバージョン |
| GET | `/healthz` | 両方 | 不要 | 死活監視（OpenAPI非掲載） |

## 認証（inner.pj）

### GET /api/auth/config

有効な認証方式を返す。画面は起動時にこれを読み、ログイン画面の見た目を決める。

```json
{"mode": "password"}
```

`mode` は `password` か `sso`。

### POST /api/auth/register

パスワード方式のユーザー登録。登録だけでログイン状態にはならない。

要求:

```json
{"login": "alice", "password": "correct horse battery"}
```

| 項目 | 制約 |
| --- | --- |
| `login` | 1〜64字。前後の空白は検証前に除去 |
| `password` | 8〜128字 |

応答 `201`:

```json
{"id": "0f1f...", "login": "alice", "tenant_id": "default"}
```

| コード | 意味 |
| --- | --- |
| 409 | `このログイン名は登録済みです。` |
| 422 | 入力検証エラー（入力値は含めない） |
| 403 | `Origin` が許可一覧にない |
| 503 | MongoDBへ接続できない |

テナントは `DEFAULT_TENANT`（既定 `default`）を割り当てる。登録そのものは履歴に残さない。

### POST /api/auth/login

パスワードを照合し、成功ならCookieを設定する。画面からは `outer.pj` 経由で届く（[中継の詳細](../seq/02_seq_outer.pj.md#ログインouterpj-経由)）。

要求は登録と同じ形。応答 `200`:

```json
{"id": "0f1f...", "login": "alice", "tenant_id": "default", "expires_at": "2026-12-20T09:00:00Z"}
```

`Set-Cookie: inner_session=...; HttpOnly; SameSite=Lax; Path=/api; Max-Age=3600`

| コード | 意味 |
| --- | --- |
| 401 | `ログイン名またはパスワードが違います。`（ユーザー不在とパスワード不一致を区別しない） |
| 422 | 入力検証エラー |
| 403 | `Origin` が許可一覧にない |
| 503 | MongoDB／Redisへ接続できない |

- ユーザーが存在しない場合もダミーのハッシュと照合し、応答時間から存在を推測させない。
- 成功・失敗とも履歴（`login_success`／`login_failure`）に残す。
- ハッシュの計算強度が設定より古ければ、この時点で付け直す。

### GET /api/auth/me

現在のセッションの実行者を返す。ガードやセッション確認に使う。

応答 `200` は `POST /api/auth/login` と同じ形。

| コード | 意味 |
| --- | --- |
| 401 | `ログインしてください。`（Cookieが無い／ユーザーが消えている） |
| 401 | `認証情報が無効、または期限切れです。`（署名・期限・テナント不一致） |
| 401 | `ログアウト済みです。`（失効一覧に載っている） |
| 503 | MongoDB／Redisへ接続できない |

### POST /api/auth/logout

現在のトークンを失効させ、Cookieを削除する。認証必須。

- 応答 `204`（本文なし）。
- 失効一覧（Redis）へ `sid` を期限付きで追加し、同時に期限切れの記録を掃除する。
- 履歴へ `logout` を記録する。
- 未ログインでの呼び出しは401。

### GET /api/auth/history

本人の認証履歴を新しい順に返す。認証必須。

| クエリ | 既定 | 範囲 |
| --- | --- | --- |
| `limit` | 20 | 1〜100 |
| `offset` | 0 | 0以上 |

応答 `200`:

```json
{
  "items": [{"id": "9c2a...", "event": "login_success", "occurred_at": "2026-12-20T08:00:00Z"}],
  "has_more": false
}
```

`event` は `login_success`・`login_failure`・`logout` の3種別。`limit+1` 件読み、超えた分の有無で `has_more` を決める。範囲外の `limit`・`offset` は422。

### POST /api/auth/sso/issue（内部口）

`outer.pj` が検証した本人について、短命セッションを発行する。**OpenAPIには掲載しない。** ブラウザから呼ぶ口ではない。

要求ヘッダー `X-Sso-Issuer-Secret: <SSO_ISSUER_SECRET>`、本文:

```json
{"external_id": "8d1c...", "login": "alice@example.com", "tenant_id": "4b2e...", "lifetime_seconds": 900}
```

| 項目 | 制約 |
| --- | --- |
| `external_id` | UUID形式（EntraのオブジェクトID） |
| `login` | 3〜254字・メール形式（`@` を含み空白なし） |
| `tenant_id` | UUID形式 |
| `lifetime_seconds` | 60〜3600 |

応答 `200` は `GET /api/auth/me` と同じ形＋`Set-Cookie`。寿命は要求値と `TOKEN_LIFETIME_SECONDS` の小さいほうになる。

| コード | 意味 |
| --- | --- |
| 403 | `許可されていないアクセスです。`（シークレット未設定・不一致） |
| 422 | 識別子が不正、またはログイン名がメール形式でない |
| 409 | `このログイン名は既に使用されています。`（パスワード方式の同名ユーザーなど） |
| 503 | MongoDB／Redisへ接続できない |

- 利用者は `tenant_id` ＋ `external_id` で引き当てる。無ければ `auth_source=sso` で作る。
- シークレットの照合は本文の検証より前に行う。後に回すと、シークレットを知らない相手へ422で項目名を教えてしまう。
- 照合は `hmac.compare_digest` で行う。

## SSO（outer.pj）

### GET /api/auth/sso/config

画面へ出してよいEntraのアプリ設定だけを返す。`AUTH_MODE` が `sso` でなければ404。

```json
{
  "tenant_id": "4b2e...",
  "client_id": "1a7f...",
  "api_scope": "api://9e33.../access_as_user",
  "redirect_uri": "http://localhost:4200/"
}
```

### POST /api/auth/sso

Entraのアクセストークンを検証し、`inner.pj` にセッションを発行させる。[流れの詳細](../seq/04_seq_sso.md#セッション交換post-apiauthsso)。

- 要求ヘッダー `Authorization: Bearer <Entraのアクセストークン>`。本文は不要。
- 応答 `200` は `GET /api/auth/me` と同じ形＋`inner.pj` が発行した `Set-Cookie`。

| コード | 意味 |
| --- | --- |
| 404 | `AUTH_MODE` が `sso` でない |
| 401 | `Entra のアクセストークンが必要です。`（Bearer形式でない） |
| 401 | `認証情報が無効、または期限切れです。`（署名・期限・発行元・宛先・テナント） |
| 403 | `このアプリのアクセス権限がありません。`（`azp`・`scp` が想定外） |
| 409 | ログイン名をメール形式で取得できない／同名の利用者が既にいる／対応付けが一致しない |
| 500 | `SSO の発行設定が誤っています。`（共有シークレット不一致・寿命が範囲外） |
| 503 | Entraの公開鍵を取得できない／`inner.pj` へ到達できない／発行できない |
| 403 | `Origin` が許可一覧にない |

- 検証するのは**アクセストークンだけ**。IDトークンは宛先（`aud`）が合わず401になる。
- 成功時は `app_users`（`entra_oid` が一意）へ対応付けを記録し、`sso_events` へ `session_issued` を残す。ログイン名の衝突（409）は `login_conflict` として残す。
- **設定ミス（500）と障害（503）を分ける。** 待てば直るかどうかが違う。

## 領域（inner.pj）

すべて認証必須。テナントIDと作成者は実行者から決め、入力で受け取らない。**読みはテナント単位、書き換えは本人単位**（[詳細](../seq/03_seq_areas.md)）。

### POST /api/areas

要求:

```json
{"name": "第1フロア"}
```

`name` は1〜200字、前後の空白は除去。

応答 `201`:

```json
{
  "id": "7a55...", "tenant_id": "default", "user_id": "0f1f...",
  "user_login": "alice", "name": "第1フロア", "created_at": "2026-12-20T08:30:00.123Z"
}
```

`created_at` はMongoDBの保存精度に合わせてミリ秒へ丸める。丸めないと作成応答とあとの取得応答で時刻の見え方がずれる。

エラーは422（入力検証）・401（未認証）・403（Origin）・503。

### GET /api/areas

同じテナントの領域を新しい順に返す。`limit`（既定20・1〜100）と `offset`（0以上）。

```json
{"items": [{"id": "7a55...", "...": "AreaInfoと同じ"}], "has_more": false}
```

- 絞り込みは実行者のテナントだけ。**同じテナントなら他人が作った領域も見える。**
- 作成者のログイン名は、一覧に出てくるユーザーIDをまとめて1回で引く。
- 作成者が見つからない場合 `user_login` は `(不明)`。

### GET /api/areas/{area_id}

`area_id` は1〜64字。応答 `200` は `AreaInfo`。

| コード | 意味 |
| --- | --- |
| 404 | `領域が見つかりません。`（存在しない、または別テナント） |
| 401 | 未認証 |

別テナントの領域でも「無い」と返し、存在を伏せる。

### DELETE /api/areas/{area_id}

応答 `204`（本文なし）。

| コード | 意味 |
| --- | --- |
| 403 | `自分が作成した領域だけを削除できます。`（同一テナントの他人の領域） |
| 404 | `領域が見つかりません。`（存在しない、または別テナント） |

403と404を分ける。同じテナントなら存在は見えているので隠す意味がなく、別テナントのものは存在自体を伏せる。領域を消しても `outer.pj` のpinは残る（別DBで外部キーを張れないため、合成一覧に出てこなくなるだけ）。

## pin（outer.pj）

すべて認証必須。実行者は利用者のCookieを `GET /api/auth/me` へ転送して特定する。

### POST /api/areas/{area_id}/pins

領域にpinを刺す。`area_id` は1〜64字。

要求:

```json
{"text": "搬入口はここ"}
```

`text` は1〜200字、前後の空白は除去。

応答 `201`:

```json
{
  "id": "2e9b...", "tenant_id": "default", "area_id": "7a55...",
  "user_id": "0f1f...", "text": "搬入口はここ", "created_at": "2026-12-20T08:40:00+00:00"
}
```

| コード | 意味 |
| --- | --- |
| 404 | 領域が存在しない、または見えない（`inner.pj` の判断をそのまま返す） |
| 401 | 未認証 |
| 403 | `Origin` が許可一覧にない |
| 422 | 入力検証エラー（FastAPI既定の形） |
| 503 | PostgreSQL／`inner.pj` へ接続できない |

書き込みの前に `GET /api/areas/{area_id}` で領域の実在と可視性を `inner.pj` に確認する。確認せずに書くと、見えない領域に紐づくpinが残る。

### DELETE /api/pins/{pin_id}

`pin_id` はUUID。応答 `204`。

| コード | 意味 |
| --- | --- |
| 403 | `自分が刺したpinだけを削除できます。` |
| 404 | `pinが見つかりません。`（存在しない、または別テナント） |

### GET /api/areas-with-pins

`inner.pj` の領域一覧に、`outer.pj` のpinを合わせて返す。`limit`・`offset` はそのまま `inner.pj` へ渡す。

```json
{
  "items": [{
    "id": "7a55...", "tenant_id": "default", "user_id": "0f1f...", "user_login": "alice",
    "name": "第1フロア", "created_at": "2026-12-20T08:30:00.123Z",
    "pins": [{"id": "2e9b...", "text": "搬入口はここ", "...": "Pinと同じ"}]
  }],
  "has_more": false
}
```

- 領域の取得が200なら実行者の資格もそこで確認できているため、別途 `/api/auth/me` は呼ばない。
- pinは領域ごとにまとめ、新しい順に並べる。pinが無い領域は空配列。
- 領域の取得が失敗した場合は、その状態コード（401・403・404）か503へ読み替えて返す。

## その他

### GET /api/version

```json
{"version": "0.1.0"}
```

`outer.pj` 自身のバージョン。`inner.pj` には問い合わせない。

### GET /healthz

OpenAPIには掲載しない死活監視用。`{"status": "ok"}` を返す。確認する範囲は次のとおりで、どちらも相手のAPIへは問い合わせない。

| API | 確認する接続先 |
| --- | --- |
| `outer.pj` | PostgreSQL |
| `inner.pj` | MongoDB・Redis |

## 応答の型

| 型 | 項目 |
| --- | --- |
| `UserInfo` | `id`・`login`・`tenant_id` |
| `AuthInfo` | `UserInfo` ＋ `expires_at` |
| `AuthEvent` | `id`・`event`（`login_success`／`login_failure`／`logout`）・`occurred_at` |
| `HistoryPage` | `items`（`AuthEvent`の配列）・`has_more` |
| `AreaInfo` | `id`・`tenant_id`・`user_id`・`user_login`・`name`・`created_at` |
| `AreaPage` | `items`（`AreaInfo`の配列）・`has_more` |
| `Pin` | `id`・`tenant_id`・`area_id`・`user_id`・`text`・`created_at` |
| エラー | `detail`（文字列。入力検証の422だけ配列） |

## 状態コードの方針

| コード | 使い分け |
| --- | --- |
| 401 | 本人を確認できない。理由（不在・期限切れ・失効）は文言で分けるが、ログインの失敗だけは理由を伏せる |
| 403 | 本人は確認できたが権限がない。`Origin` 不許可もここ |
| 404 | 存在しない、または存在を伏せる（別テナント、無効な認証方式の口） |
| 409 | 一意性の衝突。再試行しても解消しない |
| 422 | 入力検証エラー。応答に入力値を含めない（`inner.pj`） |
| 500 | こちら側の設定ミス。待っても直らない |
| 503 | 依存先（MongoDB・Redis・PostgreSQL・`inner.pj`・Entra）へ到達できない。待てば直りうる |
