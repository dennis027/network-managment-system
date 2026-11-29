import { Component, OnInit, computed, inject, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { ApiService, errorText } from '../core/api.service';
import { bps, bytes } from '../core/format';
import { ChartComponent, ChartOptions, lineOptions } from '../shared/chart';
import { EmptyComponent, KpiComponent, PageHeaderComponent } from '../shared/ui';

@Component({
  selector: 'nms-traffic',
  imports: [FormsModule, PageHeaderComponent, ChartComponent, KpiComponent, EmptyComponent],
  template: `
    <nms-page-header title="Traffic analytics" subtitle="NetFlow v5/v9, IPFIX and sFlow from devices with flow export enabled (UDP 2055 / 4739 / 6343).">
      <select class="input !w-auto" [(ngModel)]="device" (change)="load()"><option value="">All exporters</option>@for (d of exporters(); track d.id) { <option [value]="d.id">{{ d.name }}</option> }</select>
      <select class="input !w-auto" [(ngModel)]="minutes" (change)="load()">
        <option [ngValue]="15">15 min</option><option [ngValue]="60">1 hour</option><option [ngValue]="360">6 hours</option><option [ngValue]="1440">24 hours</option><option [ngValue]="10080">7 days</option>
      </select>
    </nms-page-header>
    @if (error()) { <div class="card text-sm text-amber-300">{{ error() }}</div> } @else {
      <div class="grid grid-cols-1 gap-3 sm:grid-cols-3">
        <nms-kpi label="Volume" [value]="bytes(totals().bytes)" icon="download" />
        <nms-kpi label="Packets" [value]="(totals().packets ?? 0).toLocaleString()" icon="activity" color="sky" />
        <nms-kpi label="Flows" [value]="(totals().flows ?? 0).toLocaleString()" icon="layers" color="violet" />
      </div>
      <div class="card mt-4"><div class="card-title">Throughput (per minute)</div><nms-chart [options]="series()" /></div>
      <div class="mt-4 grid gap-4 xl:grid-cols-3">
        @for (k of kinds; track k[0]) {
          <div class="card">
            <div class="card-title">{{ k[1] }}</div>
            @for (t of top()[k[0]] ?? []; track t.key) {
              <div class="py-1.5 text-sm">
                <div class="flex justify-between"><span class="mono truncate">{{ t.key }}</span><span class="tabular-nums text-slate-300">{{ bytes(t.bytes) }}</span></div>
                <div class="mt-1 h-1.5 rounded bg-ink-800"><div class="h-1.5 rounded bg-brand-500" [style.width.%]="pct(k[0], t.bytes)"></div></div>
              </div>
            } @empty { <nms-empty text="No flow data in this window." icon="chart" /> }
          </div>
        }
      </div>
    }`,
})
export class TrafficPage implements OnInit {
  private api = inject(ApiService);
  kinds: [string, string][] = [['src', 'Top sources'], ['dst', 'Top destinations'], ['app', 'Top applications (proto/port)']];
  device = '';
  minutes = 60;
  exporters = signal<any[]>([]);
  top = signal<Partial<Record<string, any[]>>>({});
  totals = signal<any>({});
  series = signal<ChartOptions>(lineOptions([], bps));
  error = signal('');
  bytes = bytes;
  max = computed<Record<string, number>>(() => Object.fromEntries(Object.entries(this.top()).map(([k, v]) => [k, Math.max(1, ...(v ?? []).map((x) => x.bytes))])));

  ngOnInit() {
    this.api.get<any>('devices/', { limit: 500 }).subscribe((r) => this.exporters.set(r.results.filter((d: any) => d.flow_enabled)));
    this.load();
  }
  pct(kind: string, v: number) { return (v / (this.max()[kind] ?? 1)) * 100; }

  load() {
    this.error.set('');
    for (const [kind] of this.kinds) {
      this.api.get<any>('flows/top/', { kind, minutes: this.minutes, device: this.device, limit: 15 }).subscribe({
        next: (r) => {
          this.top.update((t) => ({ ...t, [kind]: r.top }));
          if (kind === 'src') { this.totals.set(r.totals ?? {}); this.series.set(lineOptions([{ name: 'Throughput', data: r.series, area: true }], bps)); }
        },
        error: (e) => this.error.set(errorText(e)),
      });
    }
  }
}
