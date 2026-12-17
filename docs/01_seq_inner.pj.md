# 登録・ログインのシーケンス

現在の実装の流れをまとめる。画面は Angular、API は `inner.pj`（FastAPI）。

- 画面は4200番、APIは8010番。開発中は開発サーバーが `/api/**` を8010番へ転送するため、ブラウザからは同一オリジンになる。
- JWTは `inner_session` Cookie（HttpOnly・SameSite=Lax・Path=/api）で受け渡す。画面側のコードはJWTを読まない。
- 更新系（GET・HEAD・OPTIONS以外）の `/api/` は、`Origin` が許可一覧になければ本処理の前に403を返す。

## 登録

```mermaid
sequenceDiagram
    autonumber
    actor U as 利用者
    participant V as 画面（Angular）
    participant A as inner.pj
    participant M as MongoDB

    U->>V: /register を開く
    V->>A: GET /api/auth/me（guestガード）
    A-->>V: 401
    V-->>U: 登録フォームを表示

    U->>V: ログイン名・パスワードを入力して送信
    Note over V: 送信中は busy=true にして二重送信を防ぐ<br/>ログイン名は前後の空白を除去する
    V->>A: POST /api/auth/register

    A->>A: Origin を検証
    A->>A: 入力を検証（ログイン名1〜64字、パスワード8〜128字）
    A->>A: パスワードを Argon2id でハッシュ化
    A->>M: users へ登録（UUID・ログイン名・ハッシュ・作成日時）

    alt ログイン名が重複
        M-->>A: 一意制約エラー
        A-->>V: 409 このログイン名は登録済みです。
        V-->>U: エラーを表示
    else 成功
        M-->>A: 登録完了
        A-->>V: 201 ユーザーID・ログイン名
        V->>V: 入力したパスワードを破棄
        V-->>U: ログイン画面へ移動し「登録しました」を表示
    end
```

- 登録そのものは履歴に残さない。履歴に残すのはログイン成功・ログイン失敗・ログアウトの3種別。
- 入力検証に失敗した場合は422を返す。応答には入力値を含めない。

## ログイン

```mermaid
sequenceDiagram
    autonumber
    actor U as 利用者
    participant V as 画面（Angular）
    participant A as inner.pj
    participant M as MongoDB
    participant R as Redis

    U->>V: ログイン名・パスワードを入力して送信
    V->>A: POST /api/auth/login
    A->>A: Origin と入力を検証
    A->>M: ログイン名でユーザーを検索

    alt ユーザーなし、またはパスワード不一致
        Note over A: ユーザーが無い場合もダミーのハッシュと照合し、<br/>失敗理由による処理時間の差を減らす
        A->>M: 履歴へ login_failure を記録
        A-->>V: 401 ログイン名またはパスワードが違います。
        Note over A,V: ユーザーの有無とパスワード不一致を区別しない文言を返す
        V-->>U: エラーを表示
    else 一致
        A->>R: ping（疎通確認のみ。失効一覧には登録しない）
        A->>A: JWTを発行<br/>セッションID・ユーザーID・発行日時・有効期限（1時間）・発行元・対象API
        A->>M: 履歴へ login_success を記録
        A-->>V: 200 ＋ Set-Cookie: inner_session
        V->>V: 認証状態を保持し、入力したパスワードを破棄
        V-->>U: ホーム画面へ移動
    end

    Note over V,A: ホーム画面は認証必須のため、ガードが認証状態を確認する
    V->>A: GET /api/auth/me（Cookieを送信）
    A->>A: 署名・有効期限・発行元・対象APIを検証
    A->>R: セッションIDが失効一覧にあるか確認
    R-->>A: なし
    A->>M: ユーザーIDの存在を確認
    M-->>A: あり
    A-->>V: 200 ユーザーID・ログイン名・有効期限
    V-->>U: ホーム画面を表示
```

- ログイン時にRedisへセッションを登録しない。Redisは失効済みJWTだけを持つ。
- 保存済みハッシュのパラメータが古い場合は、照合成功時に新しいハッシュへ更新する。

## 認証必須APIでの確認項目

`GET /api/auth/me` のほか、ログアウト・履歴でも呼び出しごとに次を確認する。いずれかを満たさなければ401を返す。

| 順 | 確認内容 |
| --- | --- |
| 1 | `inner_session` Cookieがあり、長さが8192文字以内 |
| 2 | HS256の署名、有効期限、発行元、対象APIが正しい |
| 3 | 必須項目が揃い、ユーザーIDとセッションIDがUUIDの形式 |
| 4 | セッションIDがRedisの失効一覧に無い |
| 5 | ユーザーIDがMongoDBに存在する |

MongoDB・Redisに接続できない場合は503を返し、認証を通さない。
