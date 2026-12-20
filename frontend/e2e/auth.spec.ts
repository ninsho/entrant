import {expect, test} from '@playwright/test';
import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';

const createdLogins: string[] = [];
const password = 'test-password-123';

test.afterAll(() => {
  if (createdLogins.length === 0) {
    return;
  }
  // この実行で作成したユーザーと履歴だけを削除する。
  execFileSync('docker', ['compose', 'exec', '-T', 'inner-pj', 'python', '-c', [
    'import json, sys',
    'from app.config import Settings',
    'from pymongo import MongoClient',
    'settings = Settings()',
    'client = MongoClient(settings.mongo_url)',
    'db = client[settings.mongo_database]',
    'names = json.loads(sys.argv[1])',
    'ids = [user["_id"] for user in db.users.find({"login": {"$in": names}})]',
    'db.auth_events.delete_many({"user_id": {"$in": ids}})',
    'db.users.delete_many({"_id": {"$in": ids}})',
    'client.close()',
  ].join('\n'), JSON.stringify(createdLogins)], {cwd: resolve(__dirname, '../..')});
});

test('登録・ログイン・再読み込み・履歴・ログアウトとJWT再利用の拒否', {tag: '@password'}, async ({page, context, playwright}) => {
  const login = `e2e-${Date.now()}`;
  createdLogins.push(login);
  await page.goto('/home');
  await expect(page).toHaveURL(/\/login$/);
  await page.getByRole('link', {name: 'アカウントを登録する'}).click();
  await expect(page.getByRole('heading', {name: 'ユーザー登録', exact: true})).toBeVisible();
  await page.getByLabel('ログイン名', {exact: true}).fill(login);
  await page.getByLabel('パスワード', {exact: true}).fill(password);
  await page.getByRole('button', {name: '登録する', exact: true}).click();
  await expect(page.getByRole('status')).toHaveText('登録しました。ログインしてください。');

  await page.getByLabel('ログイン名', {exact: true}).fill(login);
  await page.getByLabel('パスワード', {exact: true}).fill('wrong-password');
  await page.getByRole('button', {name: 'ログインする', exact: true}).click();
  await expect(page.getByRole('alert')).toHaveText('ログイン名またはパスワードが違います。');
  await page.getByLabel('パスワード', {exact: true}).fill(password);
  await page.getByRole('button', {name: 'ログインする', exact: true}).click();
  await expect(page.getByRole('heading', {name: 'ホーム', exact: true})).toBeVisible();
  const tokenCookie = (await context.cookies()).find(cookie => cookie.name === 'inner_session')!;
  expect(tokenCookie.httpOnly).toBe(true);
  expect(tokenCookie.path).toBe('/api');
  expect(await page.evaluate(() => document.cookie.includes('inner_session'))).toBe(false);
  await page.reload();
  await expect(page.getByText(`${login} としてログインしています。`)).toBeVisible();
  await page.getByRole('button', {name: '認証状態を確認'}).click();
  await expect(page.getByRole('status')).toHaveText('認証は有効です。');
  await page.getByRole('link', {name: 'ログイン履歴を見る'}).click();
  await expect(page.getByRole('cell', {name: 'ログイン成功', exact: true})).toBeVisible();
  await expect(page.getByRole('cell', {name: 'ログイン失敗', exact: true})).toBeVisible();
  await page.getByRole('link', {name: 'ホームへ戻る'}).click();
  await expect(page.getByRole('heading', {name: 'ホーム', exact: true})).toBeVisible();
  await page.getByRole('button', {name: 'ログアウト', exact: true}).click();
  await expect(page).toHaveURL(/\/login$/);
  expect((await context.cookies()).some(cookie => cookie.name === 'inner_session')).toBe(false);
  const replay = await playwright.request.newContext({
    baseURL: 'http://localhost:4200', extraHTTPHeaders: {Cookie: `inner_session=${tokenCookie.value}`}
  });
  expect((await replay.get('/api/auth/me')).status()).toBe(401);
  await replay.dispose();
  await page.goto('/history');
  await expect(page).toHaveURL(/\/login$/);

  await page.getByLabel('ログイン名', {exact: true}).fill(login);
  await page.getByLabel('パスワード', {exact: true}).fill(password);
  await page.getByRole('button', {name: 'ログインする', exact: true}).click();
  await page.getByRole('link', {name: 'ログイン履歴を見る'}).click();
  await expect(page.getByRole('cell', {name: 'ログアウト', exact: true})).toBeVisible();
});

test('登録の重複・モバイル表示・認証切れ時の画面遷移', {tag: '@password'}, async ({page, context}) => {
  const login = `e2e-mobile-${Date.now()}`;
  createdLogins.push(login);
  const registration = await context.request.post('/api/auth/register', {
    data: {login, password}, headers: {Origin: 'http://localhost:4200'}
  });
  expect(registration.status()).toBe(201);
  await page.setViewportSize({width: 390, height: 844});
  await page.goto('/register');
  await page.getByLabel('ログイン名', {exact: true}).fill(login);
  await page.getByLabel('パスワード', {exact: true}).fill(password);
  await page.getByRole('button', {name: '登録する', exact: true}).click();
  await expect(page.getByRole('alert')).toHaveText('このログイン名は登録済みです。');
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  await page.getByRole('link', {name: 'ログイン画面へ', exact: true}).click();
  await expect(page.getByRole('heading', {name: 'ログイン', exact: true})).toBeVisible();
  await page.getByLabel('ログイン名', {exact: true}).fill(login);
  await page.getByLabel('パスワード', {exact: true}).fill(password);
  await page.getByRole('button', {name: 'ログインする', exact: true}).click();
  await expect(page.getByRole('heading', {name: 'ホーム', exact: true})).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth <= window.innerWidth)).toBe(true);
  // 別タブ相当のログアウト後、表示中の画面も401でログインへ戻る。
  expect((await context.request.post('/api/auth/logout', {headers: {Origin: 'http://localhost:4200'}})).status()).toBe(204);
  await page.getByRole('button', {name: '認証状態を確認'}).click();
  await expect(page).toHaveURL(/\/login$/);
});

test('SSOモードではMicrosoftログインだけを出し、パスワードフォームを出さない', async ({page}) => {
  await page.route('**/api/auth/config', route => route.fulfill({json: {mode: 'sso'}}));
  // 画面の出し分けだけを確かめる。Entraの設定には依存させず、外へも出ていかせない。
  await page.route('**/api/auth/sso/config', route => route.fulfill({json: {
    tenant_id: '00000000-0000-0000-0000-000000000001',
    client_id: '00000000-0000-0000-0000-000000000002',
    api_scope: 'api://00000000-0000-0000-0000-000000000003/access_as_user',
    redirect_uri: 'http://localhost:4200/'
  }}));
  await page.route('**login.microsoftonline.com/**', route => route.abort());
  await page.goto('/login');
  await expect(page.getByRole('button', {name: 'Microsoft でログイン'})).toBeVisible();
  await expect(page.getByLabel('パスワード')).toHaveCount(0);
  await expect(page.getByRole('link', {name: '登録', exact: true})).toHaveCount(0);
  await page.goto('/register');
  await expect(page.getByRole('button', {name: 'Microsoft でログイン'})).toBeVisible();
  await expect(page.getByRole('button', {name: '登録する'})).toHaveCount(0);
});
