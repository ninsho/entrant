# entrant

ログイン名・パスワードによる認証を学ぶプロジェクト。

- `frontend/`：Angular 20.3.36。モノクロの画面とシンプルなSCSS。
- `backend/`：outer.pj。自身のバージョンを返し、ログイン要求をinner.pjへ中継するFastAPI。
- `backend/inner.pj/`：認証APIの inner.pj。Python 3.12系・FastAPI 0.143.0。
- MongoDB 8.0.15：ユーザー・認証履歴。Redis 8.2.3：失効済みJWT。

## 起動

Docker ComposeとNode.js 22.12以降の22系を使用する。

```bash
npm run app
```

`.env` の生成、MongoDB・Redis、inner.pj、outer.pj、フロントの依存導入、開発サーバーの起動をまとめて行う。
依存の導入は `frontend/package-lock.json` を更新したときだけ走る。停止はフロントでCtrl+C、コンテナは `npm run down`。

個別に起動する場合、`npm run inner-pj` でinner.pjと必要なDB、`npm run backend` でouter.pjを起動する。outer.pjはinner.pjとは独立して起動できるが、ログインの中継にはinner.pjの起動が必要。

- 画面：http://localhost:4200
- outer.pj：http://localhost:7010/docs（バージョン取得・ログインの中継）
- inner.pj：http://localhost:8010/docs（認証API）
- 初期ユーザーは作らない。画面の「登録」からアカウントを作成する。

フロントは `/api/auth/login` と `/api/version` を7010番のouter.pjへ、その他の `/api` を8010番のinner.pjへ転送する。`GET /api/version` はouter.pj自身のバージョンを `{"version":"0.1.0"}` の形式で返し、inner.pjには問い合わせない。画面の共通フッターに取得したバージョンを表示する。inner.pjの公開ポートを変える場合は `.env` と `frontend/proxy.config.json` の両方を変更する。
別のホスト名でアクセスする場合は、そのOriginを `.env` の `ALLOWED_ORIGINS` に追加してinner.pjを再作成する。既存の `.env` から7010番のouter.pjのAPI仕様画面を利用する場合も、そのOriginを追加する。

## 認証

認証方式は `.env` の `AUTH_MODE` で選ぶ。現在は `password`。`sso` にするとログイン・登録画面に「SSO認証は準備中です。」と表示し、inner.pj のパスワード登録・ログインAPIも無効になる。設定変更後は `npm run inner-pj` でinner.pjを再作成し、画面を再読み込みする。SSOログイン自体は今後実装する。

パスワードはArgon2idでハッシュ化する。ログイン成功時に1時間有効なHS256のJWTをHttpOnly Cookieへ設定する。
ログアウト時はRedisのSorted SetにセッションIDと有効期限を記録し、同じJWTの再利用を拒否する。
ユーザー情報・認証状態・自分のログイン履歴を画面から確認できる。

`.env` は生成した共通鍵を含み、Gitの対象外。HTTPS環境では `COOKIE_SECURE=true` にする。
JWTや共通鍵をフロントへ公開するAPIは用意していない。更新系APIには許可した `Origin` ヘッダーが必要。

## 確認・停止

outer.pjとinner.pjのテスト、本番用ビルド、画面テストをまとめて実行する。両方の起動が必要。
初回は必要に応じて `npx playwright install chromium` を実行する。

```bash
npm run test
```

APIの統合テストは一時DB・専用のRedisキーだけを作成・削除する。
画面テストは作成したテスト用ユーザー・履歴を終了時に削除する。

outer.pj変更後は `npm run backend`、inner.pj変更後は `npm run inner-pj` で反映する。
フロントはCtrl+C、コンテナは `npm run down` で停止する。DBと失効情報は専用ボリュームに残る。
