import { SlicePipe } from '@angular/common';
import { Component, OnDestroy, OnInit, computed, effect, inject, signal } from '@angular/core';
import { Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { Subscription } from 'rxjs';
import { ApiService } from './core/api.service';
import { AuthService } from './core/auth.service';
import { LiveService } from './core/live.service';
import { ThemeService } from './core/theme.service';
import { IconComponent } from './shared/icon';
import { ToastService } from './shared/toast';

interface NavItem { path: string; label: string; icon: string; customer?: boolean; minRole?: 'operator' | 'admin'; }
const NAV: { section: string; items: NavItem[] }[] = [
  { section: 'Monitor', items: [
    { path: '/dashboard', label: 'NOC dashboard', icon: 'dashboard', customer: true },
    { path: '/devices', label: 'Devices', icon: 'server', customer: true },
    { path: '/topology', label: 'Topology', icon: 'topology', customer: true },
    { path: '/designer', label: 'Network designer', icon: 'layers' },
    { path: '/traffic', label: 'Traffic analytics', icon: 'chart' },
    { path: '/checks', label: 'Service checks', icon: 'globe' },
  ] },
  { section: 'Respond', items: [
    { path: '/incidents', label: 'Incidents', icon: 'alert', customer: true },
    { path: '/alerting', label: 'Alerting setup', icon: 'bell', minRole: 'admin' },
  ] },
  { section: 'Insight', items: [
    { path: '/reports', label: 'Reports & SLA', icon: 'report', customer: true },
    { path: '/security', label: 'Security visibility', icon: 'shield' },
  ] },
  { section: 'Manage', items: [
    { path: '/discovery', label: 'Discovery', icon: 'radar', minRole: 'admin' },
    { path: '/settings', label: 'Settings', icon: 'settings' },
  ] },
];

@Component({
  selector: 'nms-shell',
  imports: [RouterOutlet, RouterLink, RouterLinkActive, IconComponent, SlicePipe],
  template: `
    <div class="flex min-h-screen">
      <aside class="fixed inset-y-0 left-0 z-30 flex w-60 flex-col border-r border-ink-700 bg-ink-900 transition-transform lg:translate-x-0"
             [class.-translate-x-full]="!navOpen()">
        <a routerLink="/dashboard" class="flex items-center gap-2.5 px-5 py-5">
          <img src="assets/favicon.svg" class="h-8 w-8" alt="" />
          <div><div class="text-sm font-bold tracking-wide text-slate-100">DEN NMS</div><div class="text-[11px] text-slate-400">Network operations</div></div>
        </a>
        <nav class="flex-1 overflow-y-auto px-3 pb-4">
          @for (s of nav(); track s.section) {
            <div class="mb-1 mt-4 px-2 text-[11px] font-semibold uppercase tracking-wider text-slate-500">{{ s.section }}</div>
            @for (i of s.items; track i.path) {
              <a [routerLink]="i.path" routerLinkActive="!bg-brand-500/10 !text-brand-300" (click)="navOpen.set(false)"
                 class="flex items-center gap-2.5 rounded-xl px-3 py-2 text-sm text-slate-300 hover:bg-ink-800 hover:text-slate-100">
                <nms-icon [name]="i.icon" [size]="16" />{{ i.label }}
                @if (i.path === '/incidents' && openIncidents()) { <span class="ml-auto chip bg-rose-500/20 text-rose-300">{{ openIncidents() }}</span> }
              </a>
            }
          }
          @if (auth.user()?.is_staff) {
            <div class="mb-1 mt-4 px-2 text-[11px] font-semibold uppercase tracking-wider text-slate-500">Platform</div>
            <a routerLink="/platform" routerLinkActive="!bg-brand-500/10 !text-brand-300" class="flex items-center gap-2.5 rounded-xl px-3 py-2 text-sm text-slate-300 hover:bg-ink-800">
              <nms-icon name="building" [size]="16" />Tenants & plans</a>
          }
        </nav>
        <div class="border-t border-ink-700 p-3 text-xs text-slate-400">
          <div class="flex items-center gap-2"><span class="h-2 w-2 rounded-full" [class]="live.connected() ? 'bg-emerald-400' : 'bg-slate-500'"></span>
            {{ auth.restricted() ? 'Customer portal' : live.connected() ? 'Live updates on' : 'Live updates off' }}</div>
        </div>
      </aside>

      <div class="flex min-w-0 flex-1 flex-col lg:pl-60">
        <header class="sticky top-0 z-20 flex items-center gap-3 border-b border-ink-700 bg-ink-950/85 px-4 py-2.5 backdrop-blur">
          <button class="btn-ghost btn-sm lg:hidden" (click)="navOpen.set(!navOpen())" aria-label="Menu"><nms-icon name="layers" [size]="16" /></button>
          <select class="input !w-auto max-w-xs !py-1.5" [value]="auth.orgId()" (change)="switchOrg($any($event.target).value)" aria-label="Organisation">
            @for (o of auth.user()?.organizations ?? []; track o.id) {
              <option [value]="o.id">{{ o.via_msp ? '↳ ' : '' }}{{ o.name }}{{ o.restricted ? ' (portal)' : '' }}</option>
            }
          </select>
          <span class="chip hidden bg-ink-800 capitalize text-slate-400 sm:inline-flex">{{ auth.role() }} · {{ auth.currentOrg()?.plan }}</span>
          <div class="ml-auto flex items-center gap-2">
            <div class="relative">
              <button class="btn-ghost btn-sm relative" (click)="toggleInbox()" aria-label="Notifications">
                <nms-icon name="bell" [size]="16" />
                @if (unread()) { <span class="absolute -right-1 -top-1 rounded-full bg-rose-500 px-1.5 text-[10px] font-bold text-white">{{ unread() }}</span> }
              </button>
              @if (inboxOpen()) {
                <div class="card absolute right-0 top-10 z-40 max-h-96 w-80 overflow-y-auto !p-2">
                  @for (n of inbox(); track n.id) {
                    <a class="block rounded-lg px-2 py-2 text-sm hover:bg-ink-800" [class.opacity-60]="n.read_at" [routerLink]="n.incident ? ['/incidents', n.incident] : '/incidents'" (click)="inboxOpen.set(false)">
                      <div class="text-slate-200">{{ n.title }}</div><div class="text-xs text-slate-500">{{ n.created_at | slice: 0 : 16 }}</div>
                    </a>
                  } @empty { <div class="p-4 text-center text-sm text-slate-400">No notifications</div> }
                </div>
              }
            </div>
            <button class="btn-ghost btn-sm" (click)="theme.toggle()" aria-label="Toggle theme"><nms-icon [name]="theme.dark() ? 'sun' : 'moon'" [size]="16" /></button>
            <span class="hidden text-sm text-slate-400 md:inline">{{ auth.user()?.email }}</span>
            <button class="btn-ghost btn-sm" (click)="auth.logout()" title="Sign out"><nms-icon name="logout" [size]="16" /></button>
          </div>
        </header>
        <main class="mx-auto w-full max-w-[1600px] flex-1 p-4 sm:p-6">
          @if (ready()) { <router-outlet /> }
        </main>
      </div>
    </div>`,
  styles: [':host { display: block; }'],
})
export class ShellComponent implements OnInit, OnDestroy {
  auth = inject(AuthService);
  live = inject(LiveService);
  theme = inject(ThemeService);
  private api = inject(ApiService);
  private router = inject(Router);
  private toast = inject(ToastService);
  navOpen = signal(false);
  inboxOpen = signal(false);
  unread = signal(0);
  inbox = signal<any[]>([]);
  openIncidents = signal(0);
  ready = signal(true);
  private sub?: Subscription;
  private timer: any;

  nav = computed(() => {
    const restricted = this.auth.restricted();
    return NAV.map((s) => ({ ...s, items: s.items.filter((i) => (restricted ? i.customer : !i.minRole || this.auth.can(i.minRole))) })).filter((s) => s.items.length);
  });

  constructor() {
    effect(() => { this.auth.orgId(); this.live.start(); });
  }

  ngOnInit() {
    this.refreshCounts();
    this.timer = setInterval(() => this.refreshCounts(), 60000);
    this.sub = this.live.messages.subscribe((m) => {
      if (m.event === 'incident.opened') {
        this.toast.show(`${m.data.severity.toUpperCase()}: ${m.data.title}`, m.data.severity === 'critical' ? 'error' : 'info');
        this.refreshCounts();
      } else if (m.event.startsWith('incident.') || m.event === 'notification') this.refreshCounts();
    });
  }

  ngOnDestroy() { this.sub?.unsubscribe(); clearInterval(this.timer); this.live.stop(); }

  refreshCounts() {
    this.api.get<{ unread: number }>('inbox/unread-count/').subscribe({ next: (r) => this.unread.set(r.unread), error: () => {} });
    this.api.get<any>('incidents/', { status: 'open', limit: 1 }).subscribe({ next: (r) => this.openIncidents.set(r.count), error: () => {} });
  }

  toggleInbox() {
    this.inboxOpen.set(!this.inboxOpen());
    if (this.inboxOpen()) {
      this.api.get<any>('inbox/', { limit: 30 }).subscribe((r) => this.inbox.set(r.results));
      this.api.post('inbox/mark-read/', {}).subscribe(() => this.unread.set(0));
    }
  }

  switchOrg(id: string) {
    this.auth.switchOrg(id);
    // Re-create the routed page so every view reloads for the new tenant.
    this.ready.set(false);
    setTimeout(() => { this.ready.set(true); this.refreshCounts(); this.router.navigateByUrl(this.auth.restricted() ? '/dashboard' : this.router.url); });
  }
}
