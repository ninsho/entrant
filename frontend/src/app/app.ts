import {Component, inject, OnInit, signal} from '@angular/core';
import {HttpClient} from '@angular/common/http';
import {RouterLink, RouterLinkActive, RouterOutlet} from '@angular/router';
import {firstValueFrom} from 'rxjs';
import {AuthService} from './auth.service';
import {AuthModeService} from './auth-mode';

/** 画面の外枠。ナビゲーションとバージョン表示を受け持つ。 */
@Component({
  selector: 'app-root',
  imports: [RouterOutlet, RouterLink, RouterLinkActive],
  templateUrl: './app.html'
})
export class App implements OnInit {
  /** 認証状態の参照元。テンプレートからも参照する。 */
  readonly auth = inject(AuthService);
  /** 認証方式（パスワード／SSO）の参照元。 */
  readonly authMode = inject(AuthModeService);
  /** バージョン取得に使うHTTPクライアント。 */
  private readonly http = inject(HttpClient);
  /** 表示中のバージョン。未取得・取得失敗時はnull。 */
  readonly version = signal<string | null>(null);

  /** 初期表示時にバージョンの取得を開始する。 */
  ngOnInit(): void {
    void this.loadVersion();
  }

  /** /api/version からバージョンを取得する。失敗時は表示しない。 */
  private async loadVersion(): Promise<void> {
    try {
      const response = await firstValueFrom(this.http.get<{version: string}>('/api/version'));
      this.version.set(response.version);
    } catch {
      this.version.set(null);
    }
  }
}
