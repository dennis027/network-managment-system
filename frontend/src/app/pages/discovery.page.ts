import { DatePipe } from '@angular/common';
import { Component, OnDestroy, OnInit, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { ApiService, errorText } from '../core/api.service';
import { IconComponent } from '../shared/icon';
import { ToastService } from '../shared/toast';
import { EmptyComponent, PageHeaderComponent, StatusComponent } from '../shared/ui';

@Component({
  selector: 'nms-discovery',
  imports: [DatePipe, FormsModule, RouterLink, PageHeaderComponent, StatusComponent, EmptyComponent, IconComponent],
  template: `
    <nms-page-header title="Network discovery" subtitle="ICMP sweep plus SNMP fingerprinting of a range inside your authorised networks (max 1024 addresses). Only one sweep runs at a time." />
    <div class="grid gap-4 xl:grid-cols-3">
      <div class="space-y-4">
        <form class="card space-y-3" (ngSubmit)="start()">
          <div><label class="label">Range (CIDR)</label><input class="input mono" name="cidr" [(ngModel)]="cidr" placeholder="10.20.0.0/24" required /></div>
          <div><label class="label">SNMP credential (optional)</label>
            <select class="input" name="cred" [(ngModel)]="cred"><option [ngValue]="null">None — ICMP only</option>@for (c of snmpCreds(); track c.id) { <option [ngValue]="c.id">{{ c.name }}</option> }</select></div>
          <button class="btn-primary w-full"><nms-icon name="radar" [size]="15" />Start discovery</button>
        </form>
        <div class="card !p-2">
          @for (j of jobs(); track j.id) {
            <button class="block w-full rounded-lg px-3 py-2 text-left text-sm hover:bg-ink-800" [class.bg-ink-800]="job()?.id === j.id" (click)="openJob(j)">
              <div class="flex items-center justify-between"><span class="mono">{{ j.cidr }}</span><nms-status [value]="j.status" /></div>
              <div class="text-xs text-slate-500">{{ j.created_at | date: 'MMM d HH:mm' }} · {{ j.hosts_alive }}/{{ j.hosts_total }} alive · {{ j.hosts_snmp }} SNMP</div>
              @if (j.error) { <div class="text-xs text-rose-300">{{ j.error }}</div> }
            </button>
          } @empty { <nms-empty text="No discovery runs yet." icon="radar" /> }
        </div>
      </div>
      <div class="card overflow-x-auto !p-0 xl:col-span-2">
        <table class="table">
          <thead><tr><th>IP</th><th>RTT</th><th>Name</th><th>Vendor / model</th><th>Description</th><th></th></tr></thead>
          <tbody>
            @for (h of hosts(); track h.id) {
              <tr><td class="mono">{{ h.ip_address }}</td><td>{{ h.rtt_ms?.toFixed(1) }} ms</td><td>{{ h.sys_name || '—' }}</td>
                <td>{{ h.vendor || '—' }} {{ h.model }}</td><td class="max-w-xs truncate text-xs text-slate-400">{{ h.sys_description }}</td>
                <td class="text-right">@if (h.device) { <a class="link text-sm" [routerLink]="['/devices', h.device]">Monitored →</a> }
                  @else { <button class="btn-ghost btn-sm" (click)="adopt(h)"><nms-icon name="plus" [size]="13" />Adopt</button> }</td></tr>
            } @empty { <tr><td colspan="6"><nms-empty [text]="job() ? 'No responding hosts in this run.' : 'Select a run to see discovered hosts.'" /></td></tr> }
          </tbody>
        </table>
      </div>
    </div>`,
})
export class DiscoveryPage implements OnInit, OnDestroy {
  private api = inject(ApiService);
  private toast = inject(ToastService);
  jobs = signal<any[]>([]);
  job = signal<any | null>(null);
  hosts = signal<any[]>([]);
  snmpCreds = signal<any[]>([]);
  cidr = '';
  cred: number | null = null;
  private timer: any;

  ngOnInit() {
    this.load();
    this.api.get<any>('credentials/', { limit: 500 }).subscribe((r) => this.snmpCreds.set(r.results.filter((c: any) => c.kind.startsWith('snmp'))));
    this.timer = setInterval(() => { if (this.jobs().some((j) => j.status === 'queued' || j.status === 'running')) this.load(); }, 3000);
  }
  ngOnDestroy() { clearInterval(this.timer); }

  load() {
    this.api.get<any>('discovery/jobs/', { limit: 30 }).subscribe((r) => {
      this.jobs.set(r.results);
      const cur = this.job();
      if (cur) { const fresh = r.results.find((j: any) => j.id === cur.id); if (fresh && fresh.status !== cur.status) this.openJob(fresh); }
    });
  }
  openJob(j: any) { this.job.set(j); this.api.get<any[]>(`discovery/jobs/${j.id}/hosts/`).subscribe((h) => this.hosts.set(h)); }

  start() {
    this.api.post<any>('discovery/jobs/', { cidr: this.cidr, snmp_credential: this.cred }).subscribe({
      next: (j) => { this.toast.ok('Discovery started'); this.load(); this.openJob(j); },
      error: (e) => this.toast.error(errorText(e)),
    });
  }

  adopt(h: any) {
    this.api.post<any>(`discovery/hosts/${h.id}/adopt/`, {}).subscribe({
      next: (d) => { this.toast.ok(`${d.name} is now monitored`); h.device = d.id; this.hosts.set([...this.hosts()]); },
      error: (e) => this.toast.error(errorText(e)),
    });
  }
}
