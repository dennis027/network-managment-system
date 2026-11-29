import { Injectable, inject, signal } from '@angular/core';
import { Subject } from 'rxjs';
import { ApiService } from './api.service';
import { AuthService } from './auth.service';

export interface LiveMessage { event: string; data: any; }

/** One WebSocket per tab: obtains a single-use ticket, reconnects with backoff, re-subscribes on org switch. */
@Injectable({ providedIn: 'root' })
export class LiveService {
  private api = inject(ApiService);
  private auth = inject(AuthService);
  private ws: WebSocket | null = null;
  private retry = 0;
  private timer: any = null;
  private org: string | null = null;
  messages = new Subject<LiveMessage>();
  connected = signal(false);

  start() {
    const org = this.auth.orgId();
    if (this.auth.restricted()) { this.stop(); return; } // customer-portal members don't get the org-wide feed
    if (this.ws && this.org === org) return;
    this.stop();
    this.org = org;
    this.api.post<{ path: string }>('realtime/ticket/').subscribe({
      next: ({ path }) => {
        const proto = location.protocol === 'https:' ? 'wss' : 'ws';
        const ws = new WebSocket(`${proto}://${location.host}${path}`);
        this.ws = ws;
        ws.onopen = () => { this.connected.set(true); this.retry = 0; };
        ws.onmessage = (m) => { try { this.messages.next(JSON.parse(m.data)); } catch { /* ignore */ } };
        ws.onclose = () => { this.connected.set(false); if (this.ws === ws) { this.ws = null; this.schedule(); } };
      },
      error: () => this.schedule(),
    });
  }

  private schedule() {
    clearTimeout(this.timer);
    this.timer = setTimeout(() => { this.org = null; this.start(); }, Math.min(30000, 1000 * 2 ** this.retry++));
  }

  stop() {
    clearTimeout(this.timer);
    const ws = this.ws;
    this.ws = null;
    ws?.close();
    this.connected.set(false);
  }
}
