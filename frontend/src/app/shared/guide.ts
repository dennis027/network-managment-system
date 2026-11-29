import { Component, computed, inject, signal } from '@angular/core';
import { NavigationEnd, Router, RouterLink } from '@angular/router';
import { filter } from 'rxjs';
import { AuthService } from '../core/auth.service';
import { IconComponent } from './icon';

const DEFAULT_TAB: Record<string, string> = { '/settings': 'org', '/alerting': 'rules' };

interface Step { path: string; tab?: string; label: string; text: string; }
export const GUIDE: Step[] = [
  { path: '/settings', tab: 'networks', label: 'Authorised networks', text: 'Tell DEN NMS which IP ranges you manage. Nothing outside them is ever polled or scanned.' },
  { path: '/settings', tab: 'credentials', label: 'Credentials', text: 'Add the SNMP or MikroTik API logins the pollers use. They are encrypted and never shown again.' },
  { path: '/devices', label: 'Devices', text: 'Add your routers, switches and access points — or let Discovery find them for you.' },
  { path: '/alerting', tab: 'channels', label: 'Alert channels', text: 'Choose where alerts go: email, Telegram, SMS or a webhook.' },
  { path: '/alerting', tab: 'rules', label: 'Alert rules', text: 'Decide what deserves an alert — a device going down, high CPU, a new device on the network.' },
  { path: '/reports', label: 'Reports', text: 'Schedule the availability and bandwidth reports your customers or management expect each month.' },
];

/** KodiDesk-style "Step x of 6" setup banner shown on the page for each step. */
@Component({
  selector: 'nms-guide',
  imports: [RouterLink, IconComponent],
  template: `
    @if (current(); as c) {
      <div class="mb-5 flex flex-wrap items-center gap-3 rounded-xl border border-brand-100 bg-brand-25 px-4 py-3 text-sm">
        <nms-icon name="zap" [size]="16" class="text-brand-300" />
        <span class="font-semibold text-brand-300">Step {{ c.index + 1 }} of {{ steps.length }}</span>
        <span class="min-w-0 flex-1 text-slate-300">{{ c.step.text }}</span>
        @if (c.next; as n) {
          <a class="font-medium text-brand-300 hover:underline" [routerLink]="n.path" [queryParams]="n.tab ? { tab: n.tab } : {}">Next: {{ n.label }} →</a>
        } @else { <span class="font-medium text-emerald-300">You're all set</span> }
        <button class="text-slate-400 hover:text-slate-200" (click)="hide()" aria-label="Hide setup guide"><nms-icon name="x" [size]="15" /></button>
      </div>
    }`,
})
export class GuideComponent {
  private router = inject(Router);
  private auth = inject(AuthService);
  steps = GUIDE;
  private url = signal(this.router.url);
  hidden = signal(this.read());
  current = computed(() => {
    if (this.hidden() || this.auth.restricted() || !this.auth.can('admin')) return null;
    const u = new URL(this.url(), location.origin);
    const tab = u.searchParams.get('tab') ?? DEFAULT_TAB[u.pathname] ?? null;
    const index = GUIDE.findIndex((s) => s.path === u.pathname && (!s.tab || s.tab === tab));
    return index < 0 ? null : { index, step: GUIDE[index], next: GUIDE[index + 1] ?? null };
  });

  constructor() {
    this.router.events.pipe(filter((e) => e instanceof NavigationEnd)).subscribe((e) => this.url.set((e as NavigationEnd).urlAfterRedirects));
  }
  private read() { try { return localStorage.getItem('nms.guide.hidden') === '1'; } catch { return false; } }
  hide() { this.hidden.set(true); try { localStorage.setItem('nms.guide.hidden', '1'); } catch { /* ignore */ } }
}
