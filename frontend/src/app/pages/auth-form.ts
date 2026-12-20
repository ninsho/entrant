import {Component, inject, signal} from '@angular/core';
import {FormsModule} from '@angular/forms';
import {ActivatedRoute, Router, RouterLink} from '@angular/router';
import {AuthService, errorMessage} from '../auth.service';
import {AuthModeService} from '../auth-mode';
import {SsoService} from '../sso.service';

/** ログインと登録を兼ねる入力画面。ルートのdataでどちらかに切り替わる。 */
@Component({
  selector: 'app-auth-form',
  imports: [FormsModule, RouterLink],
  templateUrl: './auth-form.html'
})
export class AuthForm {
  /** 登録・ログインの呼び出しに使う認証サービス。 */
  private readonly auth = inject(AuthService);
  /** 成功後の画面遷移に使う。 */
  private readonly router = inject(Router);
  /** 表示モードとクエリパラメータの取得元。 */
  private readonly route = inject(ActivatedRoute);
  /** 登録画面として表示しているかどうか。 */
  readonly registering = this.route.snapshot.data['mode'] === 'register';
  /** 認証方式（パスワード／SSO）の参照元。 */
  readonly authMode = inject(AuthModeService);
  /** Entra のサインイン処理。 */
  readonly sso = inject(SsoService);
  /** 登録直後の遷移かどうか。完了メッセージの表示に使う。 */
  readonly registered = this.route.snapshot.queryParamMap.has('registered');
  /** 送信中かどうか。ボタンの二重押しを防ぐ。 */
  readonly busy = signal(false);
  /** 失敗時に表示するメッセージ。 */
  readonly error = signal('');
  /** 入力中のログイン名。 */
  login = '';
  /** 入力中のパスワード。 */
  password = '';

  /** Entra のサインイン画面へ進む。 */
  async signInWithEntra(): Promise<void> {
    if (this.busy()) return;
    this.busy.set(true);
    this.error.set('');
    try {
      await this.sso.signIn();
    } catch (error) {
      console.error('Entra loginRedirect failed', error);
      this.error.set('Entra のログイン画面を開けませんでした。');
      this.busy.set(false);
    }
  }

  /** 入力内容を送信する。登録なら登録後にログイン画面へ、ログインならホームへ移る。 */
  async submit(): Promise<void> {
    if (this.authMode.mode() !== 'password' || this.busy()) {
      return;
    }
    this.busy.set(true);
    this.error.set('');
    try {
      if (this.registering) {
        await this.auth.register(this.login.trim(), this.password);
        this.password = '';
        await this.router.navigate(['/login'], {queryParams: {registered: '1'}});
      } else {
        await this.auth.login(this.login.trim(), this.password);
        this.password = '';
        await this.router.navigateByUrl('/home');
      }
    } catch (error) {
      this.error.set(errorMessage(error));
    } finally {
      this.busy.set(false);
    }
  }
}
