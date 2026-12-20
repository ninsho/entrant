import {HttpClient} from '@angular/common/http';
import {inject, Injectable, signal} from '@angular/core';
import {firstValueFrom} from 'rxjs';

export type AuthMode = 'password' | 'sso';

/** サーバーが有効にしている認証方式を取得し、アプリ全体へ共有する。 */
@Injectable({providedIn: 'root'})
export class AuthModeService {
  /** 認証設定の取得に使うHTTPクライアント。 */
  private readonly http = inject(HttpClient);
  /** 現在の認証方式。未取得・取得失敗時はnull。 */
  readonly mode = signal<AuthMode | null>(null);
  /** 取得失敗時に画面へ出すメッセージ。 */
  readonly error = signal('');

  /** /api/auth/config を読み、認証方式を確定させる。起動時に一度呼ぶ。 */
  async load(): Promise<void> {
    try {
      const config = await firstValueFrom(this.http.get<{mode: AuthMode}>('/api/auth/config'));
      if (config.mode !== 'password' && config.mode !== 'sso') {
        throw new Error('Unknown authentication mode');
      }
      this.mode.set(config.mode);
      this.error.set('');
    } catch {
      this.mode.set(null);
      this.error.set('認証設定を取得できません。少し待って再度読み込んでください。');
    }
  }
}
