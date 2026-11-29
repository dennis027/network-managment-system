import { Component, ElementRef, HostListener, computed, inject, output, signal, viewChild, AfterViewInit } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router } from '@angular/router';
import { Subject, debounceTime, switchMap } from 'rxjs';
import { ApiService } from '../core/api.service';
import { IconComponent } from './icon';

interface Hit { label: string; sub: string; icon: string; go: () => void; }
const PAGES: [string, string, string][] = [
  ['Dashboard', '/dashboard', 'dashboard'], ['Devices', '/devices', 'server'], ['Topology', '/topology', 'topology'],
  ['Network designer', '/designer', 'layers'], ['Traffic analytics', '/traffic', 'chart'], ['Service checks', '/checks', 'globe'],
  ['Incidents', '/incidents', 'alert'], ['Alerting setup', '/alerting', 'bell'], ['Reports & SLA', '/reports', 'report'],
  ['Security visibility', '/security', 'shield'], ['Discovery', '/discovery', 'radar'], ['Settings', '/settings', 'settings'],
];

/** Ctrl/⌘-K search: jump to any page or device. */
@Component({
  selector: 'nms-palette',
  imports: [FormsModule, IconComponent],
  template: `
    <div class="fixed inset-0 z-[60] flex items-start justify-center bg-slate-900/40 p-4 pt-[12vh] backdrop-blur-sm" (click)="closed.emit()">
      <div class="w-full max-w-xl overflow-hidden rounded-2xl border border-ink-700 bg-ink-900 shadow-pop" (click)="$event.stopPropagation()" role="dialog" aria-label="Search">
        <div class="flex items-center gap-3 border-b border-ink-700 px-4">
          <nms-icon name="search" [size]="18" class="text-slate-400" />
          <input #q class="h-14 w-full bg-transparent text-base text-slate-100 outline-none placeholder:text-slate-500" placeholder="Search devices, IPs, pages…"
                 [ngModel]="query()" (ngModelChange)="onQuery($event)" />
          <span class="kbd">Esc</span>
        </div>
        <div class="max-h-96 overflow-y-auto p-2">
          @for (h of hits(); track $index) {
            <button class="flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-left" [class.bg-brand-50]="$index === active()" (mouseenter)="active.set($index)" (click)="h.go(); closed.emit()">
              <span class="rounded-lg bg-ink-800 p-2 text-slate-400"><nms-icon [name]="h.icon" [size]="15" /></span>
              <span class="min-w-0"><span class="block truncate font-medium text-slate-100">{{ h.label }}</span><span class="block truncate text-xs text-slate-400">{{ h.sub }}</span></span>
            </button>
          } @empty { <div class="px-3 py-8 text-center text-sm text-slate-400">No matches</div> }
        </div>
      </div>
    </div>`,
})
export class PaletteComponent implements AfterViewInit {
  closed = output<void>();
  private api = inject(ApiService);
  private router = inject(Router);
  private input = viewChild.required<ElementRef<HTMLInputElement>>('q');
  query = signal('');
  devices = signal<any[]>([]);
  active = signal(0);
  private search$ = new Subject<string>();
  hits = computed<Hit[]>(() => {
    const q = this.query().toLowerCase().trim();
    const pages = PAGES.filter(([l]) => !q || l.toLowerCase().includes(q)).map(([l, path, icon]) => ({ label: l, sub: 'Page', icon, go: () => this.router.navigateByUrl(path) }));
    const devs = this.devices().map((d) => ({ label: d.name, sub: `${d.management_ip} · ${d.status}${d.model ? ' · ' + d.model : ''}`, icon: 'server', go: () => this.router.navigate(['/devices', d.id]) }));
    return [...devs, ...pages].slice(0, 12);
  });

  constructor() {
    this.search$.pipe(debounceTime(200), switchMap((q) => this.api.get<any>('devices/', { search: q, limit: 6 }))).subscribe((r) => this.devices.set(q2(r)));
    const q2 = (r: any) => (this.query().trim() ? r.results : []);
  }
  ngAfterViewInit() { setTimeout(() => this.input().nativeElement.focus()); }
  onQuery(v: string) { this.query.set(v); this.active.set(0); this.search$.next(v); }

  @HostListener('window:keydown', ['$event'])
  key(e: KeyboardEvent) {
    if (e.key === 'Escape') this.closed.emit();
    if (e.key === 'ArrowDown') { this.active.set(Math.min(this.active() + 1, this.hits().length - 1)); e.preventDefault(); }
    if (e.key === 'ArrowUp') { this.active.set(Math.max(this.active() - 1, 0)); e.preventDefault(); }
    if (e.key === 'Enter') { const h = this.hits()[this.active()]; if (h) { h.go(); this.closed.emit(); } }
  }
}
