import {Component, inject, OnInit, signal} from '@angular/core';
import {DatePipe} from '@angular/common';
import {FormsModule} from '@angular/forms';
import {RouterLink} from '@angular/router';
import {AreaWithPins, AreasService} from '../areas.service';
import {errorMessage} from '../auth.service';

/** 領域とpinの一覧画面。続きを追加読み込みし、領域の作成とpinの追加も受け持つ。 */
@Component({
  selector: 'app-areas',
  imports: [DatePipe, FormsModule, RouterLink],
  templateUrl: './areas.html'
})
export class Areas implements OnInit {
  /** 領域とpinの取得・作成に使うサービス。 */
  private readonly areas = inject(AreasService);
  /** 読み込み済みの領域。追加読み込みで末尾に足していく。 */
  readonly items = signal<AreaWithPins[]>([]);
  /** まだ続きがあるかどうか。 */
  readonly hasMore = signal(false);
  /** 一覧を読み込み中かどうか。重複した読み込みを防ぐ。 */
  readonly busy = signal(false);
  /** 領域を作成中かどうか。ボタンの二重押しを防ぐ。 */
  readonly creating = signal(false);
  /** pinを送信中の領域ID。空なら送信していない。 */
  readonly pinning = signal('');
  /** pinの入力欄を開いている領域のID。空なら閉じている。 */
  readonly pinTarget = signal('');
  /** 一覧の読み込みに失敗したときのメッセージ。 */
  readonly error = signal('');
  /** 作成とpin追加に失敗したときのメッセージ。 */
  readonly formError = signal('');
  /** 入力中の領域名。 */
  name = '';
  /** 入力中のpinの本文。開いている入力欄は常に1つなので1つで足りる。 */
  pinText = '';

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
      const result = await this.areas.list(this.items().length);
      this.items.update(items => [...items, ...result.items]);
      this.hasMore.set(result.has_more);
    } catch (error) {
      this.error.set(errorMessage(error));
    } finally {
      this.busy.set(false);
    }
  }

  /** 領域を作成し、一覧の先頭へ加える。一覧は新しい順なので先頭で位置が合う。 */
  async create(): Promise<void> {
    const name = this.name.trim();
    if (!name || this.creating()) {
      return;
    }
    this.creating.set(true);
    this.formError.set('');
    try {
      const area = await this.areas.create(name);
      this.items.update(items => [{...area, pins: []}, ...items]);
      this.name = '';
    } catch (error) {
      this.formError.set(errorMessage(error, '領域の名前は1〜200文字で入力してください。'));
    } finally {
      this.creating.set(false);
    }
  }

  /** pinの入力欄を開閉する。別の領域を開くときは入力中の本文を捨てる。 */
  togglePinForm(areaId: string): void {
    this.pinTarget.set(this.pinTarget() === areaId ? '' : areaId);
    this.pinText = '';
    this.formError.set('');
  }

  /** 領域にpinを刺し、その領域のpinの先頭へ加える。 */
  async addPin(areaId: string): Promise<void> {
    const text = this.pinText.trim();
    if (!text || this.pinning()) {
      return;
    }
    this.pinning.set(areaId);
    this.formError.set('');
    try {
      const pin = await this.areas.addPin(areaId, text);
      this.items.update(items => items.map(
        item => item.id === areaId ? {...item, pins: [pin, ...item.pins]} : item
      ));
      this.pinText = '';
      this.pinTarget.set('');
    } catch (error) {
      this.formError.set(errorMessage(error, 'pinの本文は1〜200文字で入力してください。'));
    } finally {
      this.pinning.set('');
    }
  }
}
