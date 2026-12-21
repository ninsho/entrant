# SSOログイン（Entra ID）のシーケンス

`AUTH_MODE=sso` のときの流れ。画面（Angular＋MSAL）が Microsoft Entra ID でサインインし、受け取ったアクセストークンを `outer.pj` が検証して、`inner.pj` に短命セッションを発行させる。パスワード方式のログインは[01_seq_inner.pj.md](01_seq_inner.pj.md)、ログイン中継と pin は[02_seq_outer.pj.md](02_seq_outer.pj.md)、領域は[03_seq_areas.md](03_seq_areas.md)のとおり。

- 画面は4200番、APIの公開先は7000番のガードだけ。ガードは `/api/auth/sso` と `/api/auth/sso/config` を `outer.pj` へ、`/api/auth/config` を含むその他を `inner.pj` へ転送する。ガードは素通しのため図では省略する。
- **Entra のアクセストークンを使うのは画面から `outer.pj` までの1区間だけ。** `inner.pj` には渡さない。セッションが出たあとのAPIは、パスワード方式と同じ `inner_session` Cookie で進む。
- JWTを発行するのは `inner.pj` だけ。`outer.pj` は Entra のトークンを検証するが、`inner_session` の中身は読まない。
- `inner.pj` の発行口 `POST /api/auth/sso/issue` は、共有シークレット `SSO_ISSUER_SECRET` を知る相手（＝`outer.pj`）だけが呼べる。OpenAPIにも出さない。**ガードが転送しないため、外からは到達できない。**
- SSOで発行するセッションは短命にする（既定900秒）。Entra 側の失効をこちらから知る手段がないため、セッションの寿命を短くして取り直させる。
- `AUTH_MODE` が `sso` でない間、`outer.pj` の `/api/auth/sso` と `/api/auth/sso/config` は404を返す。経路だけ生きていて中身が無効、という状態を作らない。

## 起動時：認証方式の確定とMSALの用意

```mermaid
sequenceDiagram
    autonumber
    actor U as 利用者
    participant V as 画面（Angular）
    participant O as outer.pj
    participant A as inner.pj

    U->>V: 画面を開く
    V->>A: GET /api/auth/config（8010番へ転送される）
    A-->>V: 200 {"mode":"sso"}

    V->>O: GET /api/auth/sso/config（7010番へ転送される）
    O-->>V: 200 テナントID・画面アプリのID・APIのスコープ・戻り先URL
    V->>V: MSAL を組み立てて初期化<br/>（トークンの置き場は sessionStorage）

    V->>V: Entra からの戻りかどうかを確認（handleRedirectPromise）
    alt 戻りではない
        V->>V: 保存済みのアカウントが1件なら、それを現在のアカウントにする
        V-->>U: ログイン画面（Microsoft でログイン ボタン）を表示
    else Entra からの戻り
        Note over V: 「セッション交換」のとおりに続ける
    end
```

- 設定の取得先が2つに分かれる。**方式そのもの（`password` か `sso` か）は `inner.pj` の設定**で、**Entra のアプリ登録値は `outer.pj` の環境変数**だからで、画面はそれぞれの持ち主に聞く。
- `/api/auth/sso/config` が返すのは、画面に出して差し支えない4項目だけ（テナントID・画面アプリのクライアントID・APIのスコープ・戻り先URL）。`SSO_ISSUER_SECRET` のような秘密は返さない。
- `/api/auth/config` の取得に失敗した場合、画面は方式を `null` のままにし、「認証設定を取得できません。」と出す。方式が分からないまま、どちらかの入力欄を出すことはしない。
- MSALのトークンは `sessionStorage` に置く。タブを閉じれば消えるため、共用端末で次の利用者に引き継がれない。

## サインイン（Entraへ移動して戻る）

```mermaid
sequenceDiagram
    autonumber
    actor U as 利用者
    participant V as 画面（Angular）
    participant E as Entra ID

    U->>V: 「Microsoft でログイン」を押す
    Note over V: busy=true にして二重押しを防ぐ
    V->>E: 認可コードを要求（loginRedirect）<br/>スコープは API と User.Read の2つ
    E-->>U: サインイン画面（必要なら同意画面）を表示
    U->>E: サインインして同意

    E-->>V: 戻り先URLへ認可コードを付けて戻す
    V->>E: 認可コードをトークンへ交換（MSALが行う）
    E-->>V: APIあてのアクセストークン（＋Graph用のトークン）
    V->>V: 取得したアカウントを現在のアカウントにする
    Note over V: 続けて「セッション交換」へ
```

- **APIのスコープと `User.Read` を最初のサインインでまとめて求める。** 分けると、ホーム画面で基本情報を出す段になって同意画面が改めて出てしまう。
- リダイレクト方式（ポップアップではない）を使う。戻ったあとは元のURLへ戻さず（`navigateToLoginRequestUrl: false`）、画面側のルーティングに任せる。
- 認可コードとトークンの交換はMSALが `outer.pj` を通さずEntraと直接行う。`outer.pj` はこの区間に関与しない。

## セッション交換（POST /api/auth/sso）

```mermaid
sequenceDiagram
    autonumber
    participant V as 画面（Angular）
    participant E as Entra ID
    participant O as outer.pj
    participant A as inner.pj
    participant M as MongoDB
    participant R as Redis
    participant P as PostgreSQL

    V->>V: 戻りの応答からアクセストークンを取り出す<br/>（無ければ acquireTokenSilent で取り直す）
    V->>O: POST /api/auth/sso（Authorization: Bearer アクセストークン）

    O->>O: Origin を検証（許可一覧になければ403）
    O->>O: AUTH_MODE が sso か（違えば404）
    O->>O: Authorization が Bearer 形式か（違えば401）
    O->>E: 公開鍵（JWKS）を取得（未取得・期限切れ・未知のkidのとき）
    E-->>O: 公開鍵
    O->>O: 署名・期限・発行元・宛先・呼び出し元・スコープを検査
    O->>O: 発行してよい利用者かを確認（may_issue_session）

    O->>A: POST /api/auth/sso/issue<br/>（X-Sso-Issuer-Secret ＋ Entraのoid・ログイン名・テナントID・寿命）
    A->>A: 共有シークレットを照合（不一致なら403）
    A->>A: 識別子とログイン名の形式を検査（不正なら422）
    A->>M: テナントID＋external_id でユーザーを検索

    alt 未登録
        A->>M: users へ登録（UUID・ログイン名・テナントID・external_id・auth_source=sso）
    else 登録済み
        M-->>A: ユーザー
        A->>A: auth_source が sso でなければ409
        opt Entra 側でログイン名が変わっている
            A->>M: ログイン名を更新（重複すれば409）
        end
    end

    A->>R: ping（疎通確認のみ）
    A->>A: JWTを発行（寿命は要求値と設定値の小さいほう）
    A->>M: 履歴へ login_success を記録
    A-->>O: 200 ユーザー情報 ＋ Set-Cookie: inner_session

    O->>P: app_users を登録、または last_seen_at を更新<br/>（ユーザーIDとテナントIDが一致する行だけ）
    O->>P: sso_events へ session_issued を記録
    O-->>V: 200 ユーザー情報 ＋ Set-Cookie: inner_session

    V->>V: 認証状態を保持
    Note over V: 続けて Microsoft Graph の基本情報を取得する
```

- `POST /api/auth/sso` は更新系なので、`outer.pj` 自身が `Origin` を検査する。検証を通ったトークンでも、許可していないアクセス元からは受け付けない。
- `inner.pj` へ渡すのは **Entra の `oid`・ログイン名・テナントID・寿命** の4つだけ。アクセストークンそのものは渡さない。`inner.pj` に Entra の検証を持たせないための切り分けで、`inner.pj` は「`outer.pj` が検証を終えた」ことを共有シークレットで判断する。
- 利用者の対応付けは **`tenant_id` ＋ `external_id`（Entra の `oid`）** で引く。ログイン名（メール）は変わりうるため鍵にしない。変わっていれば、こちらの `login` を上書きして追従する。
- `auth_source` が `sso` でないユーザーと同じログイン名が当たった場合は409で止める。パスワードで登録済みのアカウントをSSOで乗っ取れないようにする。
- `outer.pj` 側の `app_users` は `entra_oid` を一意にしたうえで、**ユーザーIDとテナントIDが一致する行だけ**を更新する。一致しなければ更新行が0件になるので409を返す。同じ `oid` に別のユーザーIDが結び付く状態を作らない。
- `inner.pj` が返す `Set-Cookie` は1件ずつ応答へ写す。Cookieの属性（HttpOnly・SameSite=Lax・Path=/api）は `inner.pj` が決め、`outer.pj` は触らない。
- `may_issue_session` は現状の003では常に通る。移植先で「管理者権限の利用者にはセッションを発行しない」といった判定を足すための一箇所として空けてある。

## アクセストークンの検証（outer.pj）

```mermaid
sequenceDiagram
    autonumber
    participant O as outer.pj
    participant E as Entra ID

    Note over O: トークンのヘッダーから kid を読む（alg は RS256 のみ）

    alt 鍵が手元にある、かつ期限内
        O->>O: キャッシュした公開鍵を使う
    else 未知のkid、または期限切れ
        alt 前回の取得から60秒未満
            O->>O: 取りに行かず、そのまま検証不可として扱う
        else
            O->>E: GET /.well-known/openid-configuration
            E-->>O: 発行元と jwks_uri
            O->>O: 発行元と jwks_uri の宛先が想定どおりかを確認
            O->>E: GET jwks_uri
            E-->>O: 公開鍵の一覧（RS256の署名用だけ残す）
            O->>O: 1時間の期限付きでキャッシュ
        end
    end
```

検査する項目は次のとおりで、ひとつでも外れれば先へ進まない。

| 項目 | 期待する値 | 外れたとき |
| --- | --- | --- |
| 長さ | 16384字以内 | 401 |
| `alg`・`kid` | RS256、`kid` は文字列 | 401 |
| 署名 | テナントの公開鍵で検証できる | 401 |
| `iss` | `https://login.microsoftonline.com/{テナントID}/v2.0` | 401 |
| `aud` | APIのクライアントID（完全一致） | 401 |
| `exp`・`iat`・`nbf` | 期限内 | 401 |
| `ver`・`tid` | `2.0`、信頼するテナントID | 401 |
| `azp` | 画面アプリのクライアントID | 403 |
| `scp` | 要求するスコープを含む（既定 `access_as_user`） | 403 |
| `preferred_username`／`upn` | メール形式・254字以内 | 409 |

- **アクセストークンだけを受け付ける。** IDトークンは宛先（`aud`）が画面アプリになるため、APIのクライアントIDとの完全一致で弾かれる。
- 公開鍵の取得は、未知の `kid` でも60秒に1回までにする。偽の `kid` を並べた要求でEntraへの取得を連打させないため、成否にかかわらず次回まで間を置く。
- 鍵が1本も無い状態は利用者の問題ではなくこちら側の障害なので、401ではなく503を返す。
- `azp` と `scp` の不一致は401ではなく403にする。本人であることは確かめられており、足りないのはこのアプリへの権限だから。

## Microsoft Graph の基本情報

```mermaid
sequenceDiagram
    autonumber
    actor U as 利用者
    participant V as 画面（Angular）
    participant E as Entra ID
    participant G as Microsoft Graph

    V->>E: User.Read のトークンを取得（acquireTokenSilent）

    alt 取得できた
        E-->>V: Graph用アクセストークン
        V->>G: GET /v1.0/me?$select=id,displayName,mail,userPrincipalName
        G-->>V: 本人の基本情報
        V-->>U: ホーム画面に表示名とメールを表示
    else 対話が必要、または失敗
        V-->>U: 「基本情報を取得できません」と再試行ボタンを表示
        U->>V: 「基本情報を取得し直す」を押す
        V->>E: ポップアップで取得（acquireTokenPopup）
        E-->>V: Graph用アクセストークン
        V->>G: GET /v1.0/me
        G-->>V: 本人の基本情報
        V-->>U: 表示名とメールを表示
    end
```

- Graph へは画面から直接呼ぶ。`outer.pj` も `inner.pj` も経由しない。表示用の情報であり、こちらのDBには保存しない。
- Graph用のトークンはAPI用とは別に取る。宛先が違うトークンを使い回さない。
- ポップアップを開くのは**利用者がボタンを押したときだけ**。ログイン直後の自動取得で開くと、ポップアップブロックに当たって失敗する。
- 取得に失敗してもログイン自体は成立している。基本情報の欄だけをエラー表示にし、画面からは追い出さない。

## 失敗時の応答

| 状況 | 返す値 | 画面の扱い |
| --- | --- | --- |
| `AUTH_MODE` が `sso` でない | 404 | SSOの口は存在しないものとして扱う |
| `Authorization` が Bearer 形式でない | 401 | 再ログインを促す |
| トークンが無効・期限切れ | 401 | 同上 |
| 呼び出し元アプリ・スコープが想定外 | 403 「このアプリのアクセス権限がありません。」 | そのまま表示する |
| ログイン名をメール形式で取得できない | 409 | そのまま表示する |
| 同じログイン名の利用者が既にいる | 409 ＋ `sso_events` に `login_conflict` | 再試行しても通らない旨を表示する |
| 利用者の対応付けが一致しない | 409 | そのまま表示する |
| 共有シークレット不一致・寿命が範囲外（403／422） | 500 「SSO の発行設定が誤っています。」 | 障害ではなく設定ミスとして区別する |
| Entra の公開鍵を取得できない | 503 | 時間をおいて再試行 |
| `inner.pj` へ到達できない・発行できない | 503 | 同上 |

- **設定ミス（500）と障害（503）を混ぜない。** 共有シークレットの不一致や寿命の範囲外は、待っても直らない `outer.pj` 側の設定の問題で、`inner.pj` のログにも実際の状態コードを残す。
- 409は再試行で解消しないため、画面はそのまま文言を出す。`sso_events` にも残し、管理者が後から追える状態にする。

## ログアウトと以降のAPI

- ログアウトは方式を問わず `POST /api/auth/logout`（[01_seq_inner.pj.md](01_seq_inner.pj.md#ログアウト)）で、画面はあわせて表示用のGraph情報を破棄する。
- **Entra からはサインアウトしない。** こちらのセッションだけを閉じるため、再ログインはボタン1回で済み、Entra 側に有効なセッションがあれば画面の表示なしで戻ってくる。
- セッションが短命である分、作業中に期限切れで401になりうる。その場合は共通の処理でログイン画面へ戻し、改めてサインインさせる。

## 設定で合わせる箇所

| 変数 | 置き場所 | 内容 |
| --- | --- | --- |
| `AUTH_MODE` | `outer.pj`・`inner.pj` の両方 | `sso` のときだけSSOの口が有効になる。片方だけ変えると画面と口が食い違う |
| `ENTRA_TENANT_ID` | `outer.pj` | 信頼するテナント。発行元の組み立てにも使う |
| `ENTRA_API_CLIENT_ID` | `outer.pj` | トークンの宛先（`aud`）として一致を求めるAPIのID |
| `ENTRA_SPA_CLIENT_ID` | `outer.pj` | 呼び出しを許す画面アプリのID（`azp`） |
| `ENTRA_SCOPE` | `outer.pj` | 要求する委任スコープ。既定は `access_as_user` |
| `ENTRA_REDIRECT_URI` | `outer.pj` | Entra からの戻り先。既定は `http://localhost:4200/` |
| `SSO_ISSUER_SECRET` | `outer.pj`・`inner.pj` の両方 | 発行口の共有シークレット。同じ値を入れる |
| `SSO_SESSION_LIFETIME_SECONDS` | `outer.pj` | 発行を求めるセッションの寿命（既定900秒、60〜3600秒） |
| `TOKEN_LIFETIME_SECONDS` | `inner.pj` | 上限。実際の寿命は要求値とこの値の小さいほう |
| `ALLOWED_ORIGINS` | `outer.pj`・`inner.pj` の両方 | 更新系で受け入れるアクセス元 |

- `.env` を `outer.pj` へ丸ごと渡さない。渡すと `inner.pj` の署名鍵（`JWT_SECRET`）まで届き、`outer.pj` が任意の利用者のトークンを偽造できてしまうため、読む変数だけを名指しする。
- `AUTH_MODE=sso` で `ENTRA_*` が欠けている場合、`outer.pj` は起動時にどの変数が未設定かを名指しして止まる。UUIDの解釈で落ちると原因が分からないため。
