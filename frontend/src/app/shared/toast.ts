import { Component, Injectable, inject, signal } from '@angular/core';

export interface Toast { id: number; kind: 'ok' | 'error' | 'info'; text: string; }

@Injectable({ providedIn: 'root' })
export class ToastService {
  toasts = signal<Toast[]>([]);
  private seq = 0;
  show(text: string, kind: Toast['kind'] = 'info', ms = 4500) {
    const t = { id: ++this.seq, kind, text };
    this.toasts.update((l) => [...l, t]);
    setTimeout(() => this.dismiss(t.id), ms);
  }
  ok(text: string) { this.show(text, 'ok'); }
  error(text: string) { this.show(text, 'error', 8000); }
  dismiss(id: number) { this.toasts.update((l) => l.filter((t) => t.id !== id)); }
}

@Component({
  selector: 'nms-toasts',
  template: `
    <div class="pointer-events-none fixed bottom-4 right-4 z-[100] flex w-96 max-w-[calc(100vw-2rem)] flex-col gap-2" aria-live="polite">
      @for (t of svc.toasts(); track t.id) {
        <div class="pointer-events-auto rounded-xl border px-4 py-3 text-sm shadow-soft"
             [class]="t.kind === 'error' ? 'border-rose-500/40 bg-rose-950/90 text-rose-100' : t.kind === 'ok' ? 'border-emerald-500/40 bg-emerald-950/90 text-emerald-100' : 'border-ink-600 bg-ink-800 text-slate-100'"
             (click)="svc.dismiss(t.id)">{{ t.text }}</div>
      }
    </div>`,
})
export class ToastHostComponent { svc = inject(ToastService); }
