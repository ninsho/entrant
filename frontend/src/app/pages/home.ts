import {Component, inject, signal} from '@angular/core';
import {DatePipe} from '@angular/common';
import {Router, RouterLink} from '@angular/router';
import {AuthService, errorMessage} from '../auth.service';

/** ログイン後のホーム画面。認証状態の確認とログアウトを行う。 */
@Component({
  selector: 'app-home',
  imports: [DatePipe, RouterLink],
  templateUrl: './home.html'
})
export class Home {
  /** 認証状態の参照元。テンプレートからも参照する。 */
  readonly auth = inject(AuthService);
  /** ログアウト後の画面遷移に使う。 */
  private readonly router = inject(Router);
  /** 処理中かどうか。ボタンの二重押しを防ぐ。 */
  readonly busy = signal(false);
  /** 成功時に表示するメッセージ。 */
  readonly message = signal('');
  /** 失敗時に表示するメッセージ。 */
  readonly error = signal('');

  /** セッションがまだ有効かをサーバーへ確認する。 */
  async verify(): Promise<void> {
    this.busy.set(true);
    this.message.set('');
    this.error.set('');
    try {
      await this.auth.verify();
      this.message.set('認証は有効です。');
    } catch (error) {
      this.error.set(errorMessage(error));
    } finally {
      this.busy.set(false);
    }
  }

  /** ログアウトしてログイン画面へ戻る。 */
  async logout(): Promise<void> {
    this.busy.set(true);
    this.message.set('');
    this.error.set('');
    try {
      await this.auth.logout();
      await this.router.navigateByUrl('/login');
    } catch (error) {
      this.error.set(errorMessage(error));
    } finally {
      this.busy.set(false);
    }
  }
}
