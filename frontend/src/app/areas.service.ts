import {inject, Injectable} from '@angular/core';
import {HttpClient} from '@angular/common/http';
import {firstValueFrom} from 'rxjs';

export interface Pin {
  id: string;
  tenant_id: string;
  area_id: string;
  user_id: string;
  text: string;
  created_at: string;
}

export interface Area {
  id: string;
  tenant_id: string;
  user_id: string;
  user_login: string;
  name: string;
  created_at: string;
}

export interface AreaWithPins extends Area {
  pins: Pin[];
}

export interface AreaPage {
  items: AreaWithPins[];
  has_more: boolean;
}

/** 領域とpinのAPI呼び出し口。 */
@Injectable({providedIn: 'root'})
export class AreasService {
  /** APIの呼び出しに使うHTTPクライアント。 */
  private readonly http = inject(HttpClient);

  /**
   * 領域とpinをまとめて20件ずつ取得する。
   *
   * 問い合わせ先はouter.pjだけで、領域の取得はouter.pjが内部でinner.pjへ回す。
   * 画面からinner.pjとouter.pjの両方を呼び、結果を突き合わせる手間を持たせない。
   */
  list(offset: number): Promise<AreaPage> {
    return firstValueFrom(this.http.get<AreaPage>('/api/areas-with-pins', {params: {limit: 20, offset}}));
  }

  /** 領域を作成する。テナントと作成者はサーバーが実行者から決めるため送らない。 */
  create(name: string): Promise<Area> {
    return firstValueFrom(this.http.post<Area>('/api/areas', {name}));
  }

  /** 領域にpinを刺す。領域の実在と可視性はouter.pjがinner.pjへ確認する。 */
  addPin(areaId: string, text: string): Promise<Pin> {
    return firstValueFrom(this.http.post<Pin>(`/api/areas/${encodeURIComponent(areaId)}/pins`, {text}));
  }
}
