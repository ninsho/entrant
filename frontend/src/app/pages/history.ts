import {Component, inject, OnInit, signal} from '@angular/core';
import {DatePipe} from '@angular/common';
import {RouterLink} from '@angular/router';
import {AuthEvent, AuthService, errorMessage} from '../auth.service';

/** 認証イベントの履歴画面。続きを追加読み込みする。 */
@Component({
  selector: 'app-history',
  imports: [DatePipe, RouterLink],
  templateUrl: './history.html'
})
export class History implements OnInit {
  /** 履歴取得に使う認証サービス。 */
  private readonly auth = inject(AuthService);
  /** 読み込み済みの履歴。追加読み込みで末尾に足していく。 */
  readonly items = signal<AuthEvent[]>([]);
  /** まだ続きがあるかどうか。 */
  readonly hasMore = signal(false);
  /** 読み込み中かどうか。重複した読み込みを防ぐ。 */
  readonly busy = signal(false);
  /** 失敗時に表示するメッセージ。 */
  readonly error = signal('');
  /** イベント種別の日本語表示。 */
  readonly labels: Record<AuthEvent['event'], string> = {
    login_success: 'ログイン成功', login_failure: 'ログイン失敗', logout: 'ログアウト'
  };

  /** 初期表示時に1ページ目を読み込む。 */
  ngOnInit(): void {
    void this.load();
  }

  /** 読み込み済み件数を起点に次のページを取得し、末尾へ追加する。 */
  async load(): Promise<void> {
    if (this.busy()) {
      return;
    }
    this.busy.set(true);
    this.error.set('');
    try {
      const result = await this.auth.history(this.items().length);
      this.items.update(items => [...items, ...result.items]);
      this.hasMore.set(result.has_more);
    } catch (error) {
      this.error.set(errorMessage(error));
    } finally {
      this.busy.set(false);
    }
  }
}
