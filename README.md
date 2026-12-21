# entrant

ログイン名・パスワードによる認証を学ぶプロジェクト。

- `frontend/`：Angular 20.3.36。モノクロの画面とシンプルなSCSS。
- `guard/`：ガード。外部へ公開する唯一の入口で、許可したパスだけをouter.pj・inner.pjへ転送するnginx。
- `backend/`：outer.pj。自身のバージョンを返し、ログイン要求をinner.pjへ中継するFastAPI。
- `backend/inner.pj/`：認証APIの inner.pj。Python 3.12系・FastAPI 0.143.0。
- MongoDB 8.0.15：ユーザー・認証履歴。Redis 8.2.3：失効済みJWT。

## 起動

Docker ComposeとNode.js 22.12以降の22系を使用する。

```bash
npm run app
```

`.env` の生成、MongoDB・Redis、inner.pj、outer.pj、ガード、フロントの依存導入、開発サーバーの起動をまとめて行う。
依存の導入は `frontend/package-lock.json` を更新したときだけ走る。停止はフロントでCtrl+C、コンテナは `npm run down`。

個別に起動する場合、`npm run inner-pj` でinner.pjと必要なDB、`npm run backend` でouter.pjを起動する。outer.pjはinner.pjとは独立して起動できるが、ログインの中継にはinner.pjの起動が必要。`npm run guard` でガードを起動する。ガードは両方が健全になるまで待つため、これだけでも一式が立ち上がる。

- 画面：http://localhost:4200
- API：http://localhost:7000 のガード経由のみ。outer.pjとinner.pjは公開ポートを持たない。
- 初期ユーザーは作らない。画面の「登録」からアカウントを作成する。

フロントは `/api/**` をすべて7000番のガードへ転送し、ガードがパスごとにouter.pjとinner.pjへ振り分ける。`GET /api/version` はouter.pj自身のバージョンを `{"version":"0.1.0"}` の形式で返し、inner.pjには問い合わせない。画面の共通フッターに取得したバージョンを表示する。ガードの公開ポートを変える場合は `.env` の `GUARD_PORT` と `frontend/proxy.config.json` の両方を変更する。
別のホスト名でアクセスする場合は、そのOriginを `.env` の `ALLOWED_ORIGINS` に追加してinner.pjとouter.pjを再作成する。

## 入口（ガード）

外部へ公開するのはガードだけで、outer.pjとinner.pjは `ports` を持たない。
ガードは [`guard/nginx.conf`](guard/nginx.conf) に書いたパスだけを転送し、一覧に無いパスは `404 {"detail":"この入口では扱わないパスです。"}` を返す。
これにより、inner.pjの発行口 `POST /api/auth/sso/issue` は外からは到達できない。共有シークレットは二重目の壁になる。

**APIの口を増やしたら、`guard/nginx.conf` にも足す。** 足さないとガードが404で止める。
`/api/areas/{area_id}` はinner.pj、`/api/areas/{area_id}/pins` はouter.pjと、同じ接頭辞でも担当が分かれるため、前方一致で1本にまとめない。
ガードの設定を変えたら `docker compose restart guard-pj` で反映する。コンテナ定義は変わらないので `npm run guard` では読み直さない。
転送先の名前解決は5秒だけ保持する。`npm run backend` などでコンテナを作り直した直後は、その数秒間だけ502になりうる。

コンテナのネットワークも面ごとに分けてある。ガードはouter.pjとinner.pjにしか届かず、MongoDB・Redis・PostgreSQLへは届かない。
outer.pjはMongoDBとRedisの面に加えていない。「outerはinner.pj越しにしか触らない」という決まりを、設定ではなく経路で担保する。

API仕様画面（`/docs`）やガードを通さない切り分けが必要なときは、開発用の上書きでポートを開ける。

```bash
npm run expose   # outer.pjを7010番、inner.pjを8010番で直接公開する
```

- outer.pj：http://localhost:7010/docs、inner.pj：http://localhost:8010/docs
- 開けている間に更新系を試す場合は、その Origin（`http://localhost:7010` など）が `.env` の `ALLOWED_ORIGINS` に要る。既定の `.env` には入れてある。
- 閉じるときは `npm run backend` と `npm run inner-pj` で作り直す。上書きを使わずに作り直せばポートは消える。

## 認証

認証方式は `.env` の `AUTH_MODE` で選ぶ。既定は `password`。切り替えたら `npm run inner-pj` と `npm run backend` で両方を再作成し、画面を再読み込みする。

### パスワード認証（`AUTH_MODE=password`）


パスワードはArgon2idでハッシュ化する。ログイン成功時に1時間有効なHS256のJWTをHttpOnly Cookieへ設定する。
ログアウト時はRedisのSorted SetにセッションIDと有効期限を記録し、同じJWTの再利用を拒否する。
ユーザー情報・認証状態・自分のログイン履歴を画面から確認できる。

### SSO認証（`AUTH_MODE=sso`）

Microsoft Entra ID でサインインする。パスワードの登録・ログインAPIは生えなくなるため、SSOを迂回できない。
画面はMSALでEntraのアクセストークンを取得し、`Authorization: Bearer` でouter.pjへ渡す。IDトークンは使わない。
outer.pjはJWKSの公開鍵で署名を検証し、`aud`・`iss`・`tid`・`ver`・`azp`・`scp` まで確認したうえで、
inner.pjの発行専用の口から短命セッションを受け取り、そのSet-Cookieをそのまま画面へ返す。
利用者の照合にはEntraの `oid` を使い、表示とログイン名にはメール相当の値を使う。
既存の利用者とログイン名が衝突した場合は自動で紐付けず409で止め、衝突の事実をouter.pjの `sso_events` に残す。

Entra側には画面用（SPA）とAPI用でアプリ登録を分けて用意する。同じ登録を使い回さない。
API用の登録はマニフェストの `requestedAccessTokenVersion` を `2` にする。1のままだと `ver` と `aud` が食い違い401になる。
画面用の登録にはリダイレクトURI（既定は `http://localhost:4200/`）をSPA種別で登録し、API用が公開するスコープの委任許可を与える。
Graphの `User.Read` もログイン時にまとめて要求するため、同じ登録に委任許可が要る。

`.env` に設定する項目は次のとおり。`SSO_ISSUER_SECRET` は `npm run env` が生成する。

| 変数 | 内容 |
| --- | --- |
| `SSO_ISSUER_SECRET` | inner.pjの発行口をouter.pjだけに限るための共有シークレット |
| `SSO_SESSION_LIFETIME_SECONDS` | SSOで発行するセッションの寿命（秒）。60〜3600。既定は900 |
| `ENTRA_TENANT_ID` | ディレクトリ（テナント）ID |
| `ENTRA_API_CLIENT_ID` | API用アプリ登録のクライアントID。トークンの `aud` に相当 |
| `ENTRA_SPA_CLIENT_ID` | 画面用アプリ登録のクライアントID。トークンの `azp` に相当 |
| `ENTRA_SCOPE` | API用が公開する委任スコープ名。既定は `access_as_user` |
| `ENTRA_REDIRECT_URI` | Entraから戻る先。既定は `http://localhost:4200/` |

画面は `http://localhost:4200` で開く。LANのIPアドレスで開くとブラウザが `crypto.subtle` を使わせず、MSALがPKCEを作れない。
別端末から試す場合は、その端末に `localhost:4200` として見せる（SSHのポート転送やVS Codeのポート転送）。

Entraでユーザーを無効化しても、発行済みのセッションは寿命が尽きるまで有効。outer.pjはログイン時にしかEntraを見ない。
ログアウトはinner.pjのセッションを失効させるだけで、Entraのサインアウトまでは飛ばさない。

### 共通

`.env` は生成した共通鍵を含み、Gitの対象外。HTTPS環境では `COOKIE_SECURE=true` にする。
JWTや共通鍵をフロントへ公開するAPIは用意していない。更新系APIには許可した `Origin` ヘッダーが必要。
inner.pjの署名鍵 `JWT_SECRET` はouter.pjへ渡さない。HS256は署名鍵と検証鍵が同じで、渡すとouter.pjが任意の利用者のトークンを偽造できるため、
`compose.yaml` ではouter.pjに `.env` を丸ごと渡さず、読む変数だけを名指ししている。

## 確認・停止

outer.pjとinner.pjのテスト、本番用ビルド、画面テストをまとめて実行する。画面テストはガードを通るため、一式の起動が必要（`npm run guard`）。
初回は必要に応じて `npx playwright install chromium` を実行する。

```bash
npm run test          # 認証方式に依存しない分。どちらのモードでも通る
npm run test:password # パスワード系の画面テスト。一時的にpasswordへ切り替えて実行する
npm run test:all      # 上の2つを順に実行する
```

画面テストのうち、登録・ログインを操作するものは `@password` の印を付けてある。
inner.pjにパスワードAPIが生えていないと成立しないため、`npm run test` からは外してある。
`npm run test:password` は `.env` を `password` へ書き換えてコンテナを作り直し、終了時に元のモードへ戻す。
途中で失敗しても戻すが、戻しに失敗した場合は `npm run inner-pj` と `npm run backend` で手動で戻す。
既に `password` のときは切り替えずそのまま実行する。

APIの統合テストは一時DB・専用のRedisキーだけを作成・削除する。
画面テストは作成したテスト用ユーザー・履歴を終了時に削除する。

outer.pj変更後は `npm run backend`、inner.pj変更後は `npm run inner-pj`、ガードの設定変更後は `docker compose restart guard-pj` で反映する。
フロントはCtrl+C、コンテナは `npm run down` で停止する。DBと失効情報は専用ボリュームに残る。
