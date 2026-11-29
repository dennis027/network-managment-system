import { ChangeDetectionStrategy, Component, computed, input, output } from '@angular/core';
import { IconComponent } from './icon';

const STATUS: Record<string, string> = {
  up: 'bg-emerald-500/15 text-emerald-300 ring-emerald-500/30',
  warning: 'bg-amber-500/15 text-amber-300 ring-amber-500/30',
  down: 'bg-rose-500/15 text-rose-300 ring-rose-500/30',
  unknown: 'bg-slate-500/15 text-slate-400 ring-slate-500/30',
  paused: 'bg-sky-500/15 text-sky-300 ring-sky-500/30',
  open: 'bg-rose-500/15 text-rose-300 ring-rose-500/30',
  acknowledged: 'bg-amber-500/15 text-amber-300 ring-amber-500/30',
  resolved: 'bg-emerald-500/15 text-emerald-300 ring-emerald-500/30',
  done: 'bg-emerald-500/15 text-emerald-300 ring-emerald-500/30',
  completed: 'bg-emerald-500/15 text-emerald-300 ring-emerald-500/30',
  running: 'bg-sky-500/15 text-sky-300 ring-sky-500/30',
  queued: 'bg-slate-500/15 text-slate-400 ring-slate-500/30',
  failed: 'bg-rose-500/15 text-rose-300 ring-rose-500/30',
  sent: 'bg-emerald-500/15 text-emerald-300 ring-emerald-500/30',
};
const DOT: Record<string, string> = { up: 'bg-emerald-400', warning: 'bg-amber-400', down: 'bg-rose-500', unknown: 'bg-slate-500', paused: 'bg-sky-400' };
const SEV: Record<string, string> = {
  critical: 'bg-rose-500/15 text-rose-300 ring-rose-500/30', warning: 'bg-amber-500/15 text-amber-300 ring-amber-500/30',
  info: 'bg-sky-500/15 text-sky-300 ring-sky-500/30',
};

@Component({
  selector: 'nms-status',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<span class="chip ring-1 ring-inset" [class]="cls()">@if (dot()) {<span class="h-1.5 w-1.5 rounded-full" [class]="dotCls()"></span>}{{ value() }}</span>`,
})
export class StatusComponent {
  value = input.required<string>();
  dot = computed(() => this.value() in DOT);
  cls = computed(() => STATUS[this.value()] ?? STATUS['unknown']);
  dotCls = computed(() => DOT[this.value()] + (this.value() === 'down' ? ' animate-pulse' : ''));
}

@Component({
  selector: 'nms-sev',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `<span class="chip ring-1 ring-inset capitalize" [class]="cls()">{{ value() }}</span>`,
})
export class SeverityComponent {
  value = input.required<string>();
  cls = computed(() => SEV[this.value()] ?? SEV['info']);
}

@Component({
  selector: 'nms-kpi',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [IconComponent],
  template: `
    <div class="card flex items-start gap-3 !p-4">
      <div class="rounded-xl p-2" [class]="tone()"><nms-icon [name]="icon()" [size]="18" /></div>
      <div class="min-w-0">
        <div class="truncate text-xs font-medium uppercase tracking-wide text-slate-400">{{ label() }}</div>
        <div class="mt-0.5 text-2xl font-semibold tabular-nums text-slate-100">{{ value() }}</div>
        @if (sub()) { <div class="mt-0.5 truncate text-xs text-slate-400">{{ sub() }}</div> }
      </div>
    </div>`,
})
export class KpiComponent {
  label = input.required<string>();
  value = input.required<string | number>();
  sub = input<string>('');
  icon = input('activity');
  color = input<'brand' | 'rose' | 'amber' | 'emerald' | 'sky' | 'violet'>('brand');
  tone = computed(() => ({
    brand: 'bg-brand-500/15 text-brand-300', rose: 'bg-rose-500/15 text-rose-300', amber: 'bg-amber-500/15 text-amber-300',
    emerald: 'bg-emerald-500/15 text-emerald-300', sky: 'bg-sky-500/15 text-sky-300', violet: 'bg-violet-500/15 text-violet-300',
  })[this.color()]);
}

@Component({
  selector: 'nms-empty',
  changeDetection: ChangeDetectionStrategy.OnPush,
  imports: [IconComponent],
  template: `<div class="flex flex-col items-center justify-center gap-2 py-10 text-center text-sm text-slate-400">
    <nms-icon [name]="icon()" [size]="28" /><div>{{ text() }}</div><ng-content /></div>`,
})
export class EmptyComponent {
  text = input('Nothing here yet.');
  icon = input('layers');
}

@Component({
  selector: 'nms-modal',
  imports: [IconComponent],
  template: `
    <div class="fixed inset-0 z-50 flex items-start justify-center overflow-y-auto bg-black/60 p-4 pt-16 backdrop-blur-sm" (click)="closed.emit()">
      <div class="card w-full" [class]="wide() ? 'max-w-4xl' : 'max-w-xl'" (click)="$event.stopPropagation()" role="dialog" aria-modal="true">
        <div class="mb-4 flex items-center justify-between">
          <h2 class="text-base font-semibold text-slate-100">{{ title() }}</h2>
          <button class="btn-ghost btn-sm" (click)="closed.emit()" aria-label="Close"><nms-icon name="x" [size]="14" /></button>
        </div>
        <ng-content />
      </div>
    </div>`,
})
export class ModalComponent {
  title = input('');
  wide = input(false);
  closed = output<void>();
}

@Component({
  selector: 'nms-page-header',
  changeDetection: ChangeDetectionStrategy.OnPush,
  template: `
    <div class="mb-6 flex flex-wrap items-end justify-between gap-4">
      <div class="min-w-0">
        <h1 class="text-2xl font-semibold text-slate-100">{{ title() }}</h1>
        @if (subtitle()) { <p class="mt-1 max-w-3xl text-sm text-slate-400">{{ subtitle() }}</p> }
      </div>
      <div class="flex flex-wrap items-center gap-2"><ng-content /></div>
    </div>`,
})
export class PageHeaderComponent {
  title = input.required<string>();
  subtitle = input('');
}
