import { Component } from '@angular/core';
import { ago } from '../core/format';
import { CrudComponent, CrudConfig } from '../shared/crud';

@Component({
  selector: 'nms-checks',
  imports: [CrudComponent],
  template: `<nms-crud [cfg]="cfg" />`,
})
export class ChecksPage {
  cfg: CrudConfig = {
    title: 'Service checks',
    subtitle: 'TCP connect, HTTP(S) and DNS probes from the pollers. Targets must be in your authorised networks or on the public internet.',
    endpoint: 'service-checks/',
    search: true,
    columns: [
      { key: 'name', label: 'Name' },
      { key: 'kind', label: 'Kind', fmt: (r) => r.kind.toUpperCase() },
      { key: 'target', label: 'Target', mono: true, fmt: (r) => `${r.target}${r.port ? ':' + r.port : ''}${r.kind === 'http' ? r.url_path : ''}${r.kind === 'dns' ? ' → ' + r.dns_query : ''}` },
      { key: 'last_ok', label: 'Status', status: true, fmt: (r) => (r.last_ok === null ? 'unknown' : r.last_ok ? 'up' : 'down') },
      { key: 'last_latency_ms', label: 'Latency', fmt: (r) => (r.last_latency_ms != null ? `${r.last_latency_ms.toFixed(1)} ms` : '—') },
      { key: 'tls_days_left', label: 'TLS expiry', fmt: (r) => (r.tls_days_left != null ? `${r.tls_days_left} days` : '—') },
      { key: 'last_checked_at', label: 'Checked', fmt: (r) => ago(r.last_checked_at) },
      { key: 'last_error', label: 'Last error' },
    ],
    rowActions: [{ label: 'Run now', role: 'operator', run: (r, ctx) => ctx.api.post(`service-checks/${r.id}/run/`).subscribe(() => { ctx.toast.ok('Queued'); setTimeout(() => ctx.load(), 3000); }) }],
    fields: [
      { key: 'name', label: 'Name' },
      { key: 'kind', label: 'Kind', type: 'select', default: 'tcp', options: [{ value: 'tcp', label: 'TCP connect' }, { value: 'http', label: 'HTTP(S)' }, { value: 'dns', label: 'DNS resolution' }] },
      { key: 'target', label: 'Target host / IP', help: 'For DNS checks: the DNS server to query.' },
      { key: 'port', label: 'Port', type: 'number', showIf: (m) => m.kind !== 'dns' },
      { key: 'use_tls', label: 'HTTPS (verify certificate, track expiry)', type: 'bool', showIf: (m) => m.kind === 'http' },
      { key: 'url_path', label: 'Path', default: '/', showIf: (m) => m.kind === 'http' },
      { key: 'expected_status', label: 'Expected HTTP status (empty = any < 400)', type: 'number', showIf: (m) => m.kind === 'http' },
      { key: 'dns_query', label: 'Name to resolve', showIf: (m) => m.kind === 'dns' },
      { key: 'device', label: 'Attach to device (events appear on it)', type: 'select', source: { endpoint: 'devices/' } },
      { key: 'interval', label: 'Interval (s)', type: 'number', default: 60 },
      { key: 'timeout', label: 'Timeout (s)', type: 'number', default: 5 },
      { key: 'failures_before_alert', label: 'Failures before event', type: 'number', default: 2 },
      { key: 'enabled', label: 'Enabled', type: 'bool', default: true },
    ],
  };
}
