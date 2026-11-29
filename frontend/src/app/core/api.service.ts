import { HttpClient, HttpParams } from '@angular/common/http';
import { Injectable, inject } from '@angular/core';

export interface Page<T> { count: number; next: string | null; previous: string | null; results: T[]; }
export type Params = Record<string, string | number | boolean | null | undefined>;

@Injectable({ providedIn: 'root' })
export class ApiService {
  private http = inject(HttpClient);

  private params(params?: Params) {
    let p = new HttpParams();
    for (const [k, v] of Object.entries(params ?? {})) if (v !== null && v !== undefined && v !== '') p = p.set(k, String(v));
    return p;
  }
  get<T>(path: string, params?: Params) { return this.http.get<T>(`/api/${path}`, { params: this.params(params) }); }
  post<T>(path: string, body: unknown = {}) { return this.http.post<T>(`/api/${path}`, body); }
  put<T>(path: string, body: unknown) { return this.http.put<T>(`/api/${path}`, body); }
  patch<T>(path: string, body: unknown) { return this.http.patch<T>(`/api/${path}`, body); }
  delete<T>(path: string) { return this.http.delete<T>(`/api/${path}`); }

  /** Authenticated file download through a blob URL (reports, config backups). */
  download(path: string, filename: string) {
    this.http.get(`/api/${path}`, { responseType: 'blob', observe: 'response' }).subscribe((resp) => {
      const disp = resp.headers.get('Content-Disposition') ?? '';
      const name = /filename="([^"]+)"/.exec(disp)?.[1] ?? filename;
      const url = URL.createObjectURL(resp.body as Blob);
      const a = document.createElement('a');
      a.href = url; a.download = name; a.click();
      setTimeout(() => URL.revokeObjectURL(url), 2000);
    });
  }
}

export function errorText(err: any): string {
  const e = err?.error;
  if (err?.status === 0) return 'Cannot reach the server. Check your connection and try again.';
  if (err?.status >= 502 && err?.status <= 504) return `The server is temporarily unavailable (HTTP ${err.status}).`;
  if (!e) return err?.message ?? 'Request failed';
  if (typeof e === 'string') return /<html|<!doctype/i.test(e) ? `Server error (HTTP ${err?.status ?? '?'}).` : e.slice(0, 300);
  if (e.detail) return e.detail;
  const flat = (v: any): string => Array.isArray(v) ? v.map(flat).join(' ') : typeof v === 'object' && v ? Object.entries(v).map(([k, x]) => `${k}: ${flat(x)}`).join('; ') : String(v);
  return Object.entries(e).map(([k, v]) => (k === 'non_field_errors' ? flat(v) : `${k}: ${flat(v)}`)).join('; ');
}
