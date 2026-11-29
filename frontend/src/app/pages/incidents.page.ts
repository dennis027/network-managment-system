import { DatePipe } from '@angular/common';
import { Component, OnDestroy, OnInit, effect, inject, input, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { Router, RouterLink } from '@angular/router';
import { Subscription } from 'rxjs';
import { ApiService, errorText } from '../core/api.service';
import { AuthService } from '../core/auth.service';
import { duration } from '../core/format';
import { LiveService } from '../core/live.service';
import { IconComponent } from '../shared/icon';
import { ToastService } from '../shared/toast';
import { EmptyComponent, PageHeaderComponent, SeverityComponent, StatusComponent } from '../shared/ui';

@Component({
  selector: 'nms-incidents',
  imports: [DatePipe, FormsModule, RouterLink, PageHeaderComponent, SeverityComponent, StatusComponent, EmptyComponent, IconComponent],
  template: `
    <nms-page-header title="Incidents" subtitle="Alerts raised by your rules. Downstream outages are grouped under their root cause.">
      @for (s of statuses; track s) {
        <button class="btn-ghost btn-sm capitalize" [class.!text-brand-300]="status() === s" [class.!border-brand-400]="status() === s" (click)="status.set(s); load()">{{ s || 'all' }}</button>
      }
    </nms-page-header>
    <div class="grid gap-4 xl:grid-cols-5">
      <div class="card overflow-x-auto !p-0 xl:col-span-3">
        <table class="table">
          <thead><tr><th>Severity</th><th>Incident</th><th>Device</th><th>Opened</th><th>Duration</th><th>Status</th></tr></thead>
          <tbody>
            @for (i of rows(); track i.id) {
              <tr class="cursor-pointer" [class.!bg-ink-800]="detail()?.id === i.id" (click)="router.navigate(['/incidents', i.id])">
                <td><nms-sev [value]="i.severity" /></td>
                <td><div class="font-medium text-slate-100">{{ i.title }}</div>
                  <div class="text-xs text-slate-500">{{ i.rule_name }}@if (i.children_count) { · {{ i.children_count }} grouped }@if (i.parent) { · grouped }@if (i.suppressed) { · maintenance }@if (i.occurrences > 1) { · ×{{ i.occurrences }} }</div></td>
                <td>{{ i.device_name ?? '—' }}</td>
                <td class="whitespace-nowrap">{{ i.first_seen | date: 'MMM d HH:mm' }}</td>
                <td class="whitespace-nowrap">{{ duration(i.duration_seconds) }}</td>
                <td><nms-status [value]="i.status" /></td>
              </tr>
            } @empty { <tr><td colspan="6"><nms-empty text="No incidents. Configure alert rules under Alerting setup." icon="bell" /></td></tr> }
          </tbody>
        </table>
      </div>
      <div class="card xl:col-span-2">
        @if (detail(); as d) {
          <div class="mb-3 flex items-start justify-between gap-2">
            <div><div class="flex items-center gap-2"><nms-sev [value]="d.severity" /><nms-status [value]="d.status" /></div>
              <h2 class="mt-2 text-base font-semibold text-slate-100">{{ d.title }}</h2></div>
            <a routerLink="/incidents" class="btn-ghost btn-sm"><nms-icon name="x" [size]="13" /></a>
          </div>
          <p class="whitespace-pre-line text-sm text-slate-300">{{ d.detail }}</p>
          <dl class="mt-3 grid grid-cols-2 gap-2 text-sm">
            <div><dt class="text-xs text-slate-400">Device</dt><dd>@if (d.device) { <a class="link" [routerLink]="['/devices', d.device]">{{ d.device_name }}</a> } @else { — }</dd></div>
            <div><dt class="text-xs text-slate-400">Rule</dt><dd>{{ d.rule_name ?? '—' }}</dd></div>
            <div><dt class="text-xs text-slate-400">First / last seen</dt><dd>{{ d.first_seen | date: 'MMM d HH:mm' }} / {{ d.last_seen | date: 'HH:mm' }}</dd></div>
            <div><dt class="text-xs text-slate-400">Acknowledged</dt><dd>{{ d.acknowledged_by_email ?? '—' }}</dd></div>
          </dl>
          @if (d.parent) { <a class="mt-3 block rounded-xl bg-amber-500/10 p-2 text-sm text-amber-300" [routerLink]="['/incidents', d.parent]">Part of outage #{{ d.parent }} →</a> }
          @if (children().length) {
            <div class="mt-3 text-xs font-semibold uppercase text-slate-400">Grouped downstream incidents</div>
            @for (c of children(); track c.id) { <a class="block py-1 text-sm link" [routerLink]="['/incidents', c.id]">{{ c.title }}</a> }
          }
          @if (auth.can('operator') && d.status !== 'resolved') {
            <div class="mt-4 flex gap-2">
              @if (d.status === 'open') { <button class="btn-primary" (click)="act('acknowledge')">Acknowledge</button> }
              <button class="btn-ghost" (click)="act('resolve')">Resolve</button>
            </div>
          }
          <div class="mt-5 text-xs font-semibold uppercase text-slate-400">Timeline</div>
          <ol class="mt-2 space-y-2 border-l border-ink-700 pl-4">
            @for (a of d.activity; track $index) {
              <li class="text-sm"><div class="text-xs text-slate-500">{{ a.created_at | date: 'MMM d HH:mm:ss' }} · {{ a.actor_email ?? 'system' }}</div>
                <div><span class="font-medium capitalize text-slate-200">{{ a.action }}</span> <span class="text-slate-400">{{ a.message }}</span></div></li>
            }
          </ol>
          @if (auth.can('operator')) {
            <form class="mt-3 flex gap-2" (ngSubmit)="note()"><input class="input" name="note" [(ngModel)]="noteText" placeholder="Add a note…" /><button class="btn-ghost">Add</button></form>
          }
        } @else { <nms-empty text="Select an incident to see its timeline." icon="alert" /> }
      </div>
    </div>`,
})
export class IncidentsPage implements OnInit, OnDestroy {
  id = input<string>();
  private api = inject(ApiService);
  private toast = inject(ToastService);
  private live = inject(LiveService);
  auth = inject(AuthService);
  router = inject(Router);
  statuses = ['open', 'acknowledged', 'resolved', ''];
  status = signal('open');
  rows = signal<any[]>([]);
  detail = signal<any | null>(null);
  children = signal<any[]>([]);
  noteText = '';
  duration = duration;
  private sub?: Subscription;

  constructor() {
    effect(() => { const id = this.id(); if (id) this.open(id); else this.detail.set(null); });
  }

  ngOnInit() {
    this.load();
    this.sub = this.live.messages.subscribe((m) => {
      if (m.event.startsWith('incident.')) { this.load(); if (this.detail()?.id === m.data.id) this.open(String(m.data.id)); }
    });
  }
  ngOnDestroy() { this.sub?.unsubscribe(); }

  load() { this.api.get<any>('incidents/', { status: this.status(), limit: 200, ordering: '-first_seen' }).subscribe((r) => this.rows.set(r.results)); }

  open(id: string) {
    this.api.get<any>(`incidents/${id}/`).subscribe((d) => this.detail.set(d));
    this.api.get<any>('incidents/', { parent: id, limit: 100 }).subscribe((r) => this.children.set(r.results));
  }

  act(action: 'acknowledge' | 'resolve') {
    const d = this.detail();
    if (!d) return;
    this.api.post(`incidents/${d.id}/${action}/`, {}).subscribe({
      next: () => { this.toast.ok(action === 'resolve' ? 'Resolved' : 'Acknowledged'); this.open(String(d.id)); this.load(); },
      error: (e) => this.toast.error(errorText(e)),
    });
  }

  note() {
    const d = this.detail();
    if (!d || !this.noteText.trim()) return;
    this.api.post(`incidents/${d.id}/note/`, { message: this.noteText }).subscribe(() => { this.noteText = ''; this.open(String(d.id)); });
  }
}
