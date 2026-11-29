import { Component, HostListener, OnDestroy, OnInit, computed, effect, inject, signal } from '@angular/core';
import { ActivatedRoute, NavigationEnd, Router, RouterLink, RouterLinkActive, RouterOutlet } from '@angular/router';
import { Subscription, filter } from 'rxjs';
import { DatePipe } from '@angular/common';
import { ApiService } from './core/api.service';
import { AuthService } from './core/auth.service';
import { LiveService } from './core/live.service';
import { ThemeService } from './core/theme.service';
import { GuideComponent } from './shared/guide';
import { IconComponent } from './shared/icon';
import { PaletteComponent } from './shared/palette';
import { ToastService } from './shared/toast';

interface NavItem { path: string; label: string; icon: string; customer?: boolean; minRole?: 'operator' | 'admin'; }
const NAV: { section: string; items: NavItem[] }[] = [
  { section: 'Overview', items: [
    { path: '/dashboard', label: 'Dashboard', icon: 'dashboard', customer: true },
    { path: '/devices', label: 'Devices', icon: 'server', customer: true },
    { path: '/topology', label: 'Topology', icon: 'topology', customer: true },
  ] },
  { section: 'Analyse', items: [
    { path: '/traffic', label: 'Traffic analytics', icon: 'chart' },
    { path: '/checks', label: 'Service checks', icon: 'globe' },
    { path: '/security', label: 'Security', icon: 'shield' },
    { path: '/designer', label: 'Network designer', icon: 'layers' },
  ] },
  { section: 'Respond', items: [
    { path: '/incidents', label: 'Incidents', icon: 'alert', customer: true },
    { path: '/alerting', label: 'Alerting', icon: 'bell', minRole: 'admin' },
    { path: '/reports', label: 'Reports & SLA', icon: 'report', customer: true },
  ] },
  { section: 'Manage', items: [
    { path: '/discovery', label: 'Discovery', icon: 'radar', minRole: 'admin' },
    { path: '/settings', label: 'Settings', icon: 'settings' },
  ] },
];

@Component({
  selector: 'nms-shell',
  imports: [RouterOutlet, RouterLink, RouterLinkActive, IconComponent, DatePipe, GuideComponent, PaletteComponent],
  template: `
    <div class="flex h-screen overflow-hidden bg-ink-950">
      @if (mobileNav()) { <div class="fixed inset-0 z-30 bg-slate-900/40 lg:hidden" (click)="mobileNav.set(false)"></div> }
      <!-- Sidebar -->
      <aside class="fixed inset-y-0 left-0 z-40 flex flex-col border-r border-ink-700 bg-ink-900 transition-all duration-200 lg:static lg:translate-x-0"
             [class]="(collapsed() ? 'w-[90px] px-3' : 'w-[290px] px-5') + (mobileNav() ? ' translate-x-0' : ' -translate-x-full')">
        <a routerLink="/dashboard" class="flex items-center gap-3 px-1 pb-2 pt-7" [class.justify-center]="collapsed()">
          <img src="assets/favicon.svg" class="h-9 w-9" alt="" />
          @if (!collapsed()) { <span class="text-[22px] font-semibold text-slate-100">DEN NMS</span> }
        </a>
        <nav class="flex-1 overflow-y-auto pb-6">
          @for (s of nav(); track s.section) {
            <div class="mb-2 mt-5 px-3 text-xs uppercase tracking-wider text-slate-500" [class.text-center]="collapsed()">{{ collapsed() ? '···' : s.section }}</div>
            <ul class="flex flex-col gap-1">
              @for (i of s.items; track i.path) {
                <li><a [routerLink]="i.path" routerLinkActive="!bg-brand-50 !text-brand-300 [&_nms-icon]:!text-brand-300" (click)="mobileNav.set(false)" [title]="i.label"
                       class="flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium text-slate-300 transition hover:bg-ink-800 hover:text-slate-200"
                       [class.justify-center]="collapsed()">
                  <nms-icon [name]="i.icon" [size]="18" class="text-slate-400" />
                  @if (!collapsed()) {
                    <span class="flex-1">{{ i.label }}</span>
                    @if (i.path === '/incidents' && openIncidents()) { <span class="chip bg-rose-500/10 text-rose-300">{{ openIncidents() }}</span> }
                  }
                </a></li>
              }
            </ul>
          }
          @if (auth.user()?.is_staff) {
            <div class="mb-2 mt-5 px-3 text-xs uppercase tracking-wider text-slate-500">{{ collapsed() ? '···' : 'Platform' }}</div>
            <a routerLink="/platform" routerLinkActive="!bg-brand-50 !text-brand-300" class="flex items-center gap-3 rounded-lg px-3 py-2.5 text-sm font-medium text-slate-300 hover:bg-ink-800" [class.justify-center]="collapsed()">
              <nms-icon name="building" [size]="18" class="text-slate-400" />@if (!collapsed()) { Tenants & plans }</a>
          }
        </nav>
        <div class="flex items-center gap-2 border-t border-ink-700 py-4 text-xs text-slate-400" [class.justify-center]="collapsed()" [title]="liveText()">
          <span class="h-2 w-2 shrink-0 rounded-full" [class]="live.connected() ? 'bg-emerald-500' : 'bg-slate-500'"></span>
          @if (!collapsed()) { {{ liveText() }} }
        </div>
      </aside>

      <div class="flex min-w-0 flex-1 flex-col">
        <!-- Top bar -->
        <header class="flex h-[72px] shrink-0 items-center gap-3 border-b border-ink-700 bg-ink-900 px-4 sm:px-6">
          <button class="flex h-11 w-11 shrink-0 items-center justify-center rounded-lg border border-ink-700 text-slate-400 hover:bg-ink-800" (click)="toggleNav()" aria-label="Toggle sidebar">
            <span class="text-lg leading-none">{{ collapsed() && !isMobile() ? '»' : '«' }}</span>
          </button>
          <div class="hidden truncate text-lg font-semibold text-slate-200 sm:block">{{ title() }}</div>
          <button class="mx-auto hidden h-11 w-full max-w-md items-center gap-3 rounded-lg border border-ink-700 bg-ink-850 px-4 text-sm text-slate-500 hover:border-ink-600 md:flex" (click)="paletteOpen.set(true)">
            <nms-icon name="search" [size]="16" /><span class="flex-1 text-left">Search devices, IPs, pages…</span><span class="kbd">Ctrl K</span>
          </button>
          <div class="ml-auto flex items-center gap-2 md:ml-0">
            <button class="flex h-11 w-11 items-center justify-center rounded-lg border border-ink-700 text-slate-400 hover:bg-ink-800 md:hidden" (click)="paletteOpen.set(true)" aria-label="Search"><nms-icon name="search" [size]="17" /></button>
            <!-- Organisation switcher -->
            <div class="relative">
              <button class="flex h-11 max-w-[260px] items-center gap-2.5 rounded-lg border border-brand-100 bg-brand-25 px-3.5 text-sm font-medium text-slate-200 hover:bg-brand-50" (click)="menu.set(menu() === 'org' ? null : 'org')">
                <nms-icon name="building" [size]="16" class="text-brand-300" /><span class="hidden truncate sm:inline">{{ auth.currentOrg()?.name }}</span><span class="text-slate-400">▾</span>
              </button>
              @if (menu() === 'org') {
                <div class="absolute right-0 top-12 z-50 w-72 rounded-xl border border-ink-700 bg-ink-900 p-1.5 shadow-pop">
                  @for (o of auth.user()?.organizations ?? []; track o.id) {
                    <button class="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-left text-sm hover:bg-ink-800" [class.bg-brand-50]="o.id === auth.orgId()" (click)="switchOrg(o.id)">
                      <span class="min-w-0 flex-1"><span class="block truncate font-medium text-slate-200">{{ o.via_msp ? '↳ ' : '' }}{{ o.name }}</span>
                        <span class="block text-xs capitalize text-slate-400">{{ o.role }} · {{ o.plan }}{{ o.restricted ? ' · customer portal' : '' }}{{ o.via_msp ? ' · via ' + o.via_msp : '' }}</span></span>
                      @if (o.id === auth.orgId()) { <nms-icon name="check" [size]="15" class="text-brand-300" /> }
                    </button>
                  }
                </div>
              }
            </div>
            <button class="flex h-11 w-11 items-center justify-center rounded-lg border border-ink-700 text-slate-400 hover:bg-ink-800" (click)="theme.toggle()" aria-label="Toggle theme"><nms-icon [name]="theme.dark() ? 'sun' : 'moon'" [size]="17" /></button>
            <div class="relative">
              <button class="relative flex h-11 w-11 items-center justify-center rounded-lg border border-ink-700 text-slate-400 hover:bg-ink-800" (click)="toggleInbox()" aria-label="Notifications">
                <nms-icon name="bell" [size]="17" />
                @if (unread()) { <span class="absolute -right-1.5 -top-1.5 rounded-full bg-rose-500 px-1.5 text-[10px] font-semibold text-white">{{ unread() > 9 ? '9+' : unread() }}</span> }
              </button>
              @if (menu() === 'inbox') {
                <div class="absolute right-0 top-12 z-50 max-h-[420px] w-80 overflow-y-auto rounded-xl border border-ink-700 bg-ink-900 p-1.5 shadow-pop">
                  <div class="px-3 py-2 text-sm font-semibold text-slate-200">Notifications</div>
                  @for (n of inbox(); track n.id) {
                    <a class="block rounded-lg px-3 py-2 text-sm hover:bg-ink-800" [class.opacity-60]="n.read_at" [routerLink]="n.incident ? ['/incidents', n.incident] : '/incidents'" (click)="menu.set(null)">
                      <div class="text-slate-200">{{ n.title }}</div><div class="text-xs text-slate-400">{{ n.created_at | date: 'd MMM, HH:mm' }}</div></a>
                  } @empty { <div class="px-3 py-6 text-center text-sm text-slate-400">You're all caught up.</div> }
                </div>
              }
            </div>
            <div class="relative">
              <button class="flex h-11 items-center gap-2 rounded-full border border-ink-700 pl-1 pr-3 hover:bg-ink-800" (click)="menu.set(menu() === 'user' ? null : 'user')">
                <span class="flex h-8 w-8 items-center justify-center rounded-full bg-brand-500 text-sm font-semibold text-white">{{ initial() }}</span>
                <span class="hidden text-sm font-medium text-slate-200 sm:inline">{{ displayName() }}</span><span class="text-slate-400">▾</span>
              </button>
              @if (menu() === 'user') {
                <div class="absolute right-0 top-12 z-50 w-64 rounded-xl border border-ink-700 bg-ink-900 p-1.5 shadow-pop">
                  <div class="px-3 py-2"><div class="text-sm font-medium text-slate-200">{{ displayName() }}</div><div class="truncate text-xs text-slate-400">{{ auth.user()?.email }}</div></div>
                  <div class="my-1 border-t border-ink-700"></div>
                  <a class="flex items-center gap-2 rounded-lg px-3 py-2 text-sm text-slate-300 hover:bg-ink-800" routerLink="/settings" [queryParams]="{ tab: 'account' }" (click)="menu.set(null)"><nms-icon name="key" [size]="15" />My account & 2FA</a>
                  <a class="flex items-center gap-2 rounded-lg px-3 py-2 text-sm text-slate-300 hover:bg-ink-800" routerLink="/settings" (click)="menu.set(null)"><nms-icon name="settings" [size]="15" />Settings</a>
                  <button class="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-sm text-rose-300 hover:bg-ink-800" (click)="auth.logout()"><nms-icon name="logout" [size]="15" />Sign out</button>
                </div>
              }
            </div>
          </div>
        </header>
        <main class="flex-1 overflow-y-auto" (click)="menu.set(null)">
          <div class="mx-auto w-full max-w-[1600px] p-4 sm:p-6 lg:p-8">
            <nms-guide />
            @if (ready()) { <router-outlet /> }
          </div>
        </main>
      </div>
    </div>
    @if (paletteOpen()) { <nms-palette (closed)="paletteOpen.set(false)" /> }`,
})
export class ShellComponent implements OnInit, OnDestroy {
  auth = inject(AuthService);
  live = inject(LiveService);
  theme = inject(ThemeService);
  private api = inject(ApiService);
  private router = inject(Router);
  private route = inject(ActivatedRoute);
  private toast = inject(ToastService);
  collapsed = signal(this.readCollapsed());
  mobileNav = signal(false);
  menu = signal<'org' | 'inbox' | 'user' | null>(null);
  paletteOpen = signal(false);
  unread = signal(0);
  inbox = signal<any[]>([]);
  openIncidents = signal(0);
  ready = signal(true);
  title = signal('');
  private sub?: Subscription;
  private timer: any;

  nav = computed(() => {
    const restricted = this.auth.restricted();
    return NAV.map((s) => ({ ...s, items: s.items.filter((i) => (restricted ? i.customer : !i.minRole || this.auth.can(i.minRole))) })).filter((s) => s.items.length);
  });
  displayName = computed(() => this.auth.user()?.full_name || (this.auth.user()?.email ?? '').split('@')[0]);
  initial = computed(() => (this.displayName()[0] ?? '?').toUpperCase());
  liveText = computed(() => (this.auth.restricted() ? 'Customer portal' : this.live.connected() ? 'Live updates on' : 'Reconnecting…'));

  constructor() {
    effect(() => { this.auth.orgId(); this.live.start(); });
    this.router.events.pipe(filter((e) => e instanceof NavigationEnd)).subscribe(() => this.updateTitle());
    this.updateTitle();
  }

  private updateTitle() {
    let r = this.route;
    while (r.firstChild) r = r.firstChild;
    this.title.set(r.snapshot?.data?.['title'] ?? ''); // snapshot is undefined while the shell itself is being constructed
  }

  @HostListener('window:keydown', ['$event'])
  hotkeys(e: KeyboardEvent) {
    if ((e.ctrlKey || e.metaKey) && e.key.toLowerCase() === 'k') { e.preventDefault(); this.paletteOpen.set(true); }
  }

  isMobile() { return window.innerWidth < 1024; }
  toggleNav() {
    if (this.isMobile()) { this.mobileNav.set(!this.mobileNav()); return; }
    this.collapsed.set(!this.collapsed());
    try { localStorage.setItem('nms.sidebar', this.collapsed() ? 'collapsed' : 'open'); } catch { /* ignore */ }
  }
  private readCollapsed() { try { return localStorage.getItem('nms.sidebar') === 'collapsed'; } catch { return false; } }

  ngOnInit() {
    this.refreshCounts();
    this.timer = setInterval(() => this.refreshCounts(), 60000);
    this.sub = this.live.messages.subscribe((m) => {
      if (m.event === 'incident.opened') {
        this.toast.show(`${m.data.severity === 'critical' ? 'Critical' : 'New'} incident: ${m.data.title}`, m.data.severity === 'critical' ? 'error' : 'info');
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
    this.menu.set(this.menu() === 'inbox' ? null : 'inbox');
    if (this.menu() === 'inbox') {
      this.api.get<any>('inbox/', { limit: 30 }).subscribe((r) => this.inbox.set(r.results));
      this.api.post('inbox/mark-read/', {}).subscribe(() => this.unread.set(0));
    }
  }

  switchOrg(id: string) {
    this.menu.set(null);
    this.auth.switchOrg(id);
    this.ready.set(false); // re-create the routed page so every view reloads for the new tenant
    setTimeout(() => { this.ready.set(true); this.refreshCounts(); this.router.navigateByUrl(this.auth.restricted() ? '/dashboard' : this.router.url); });
  }
}
