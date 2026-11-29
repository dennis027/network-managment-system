import { AfterViewInit, Component, ElementRef, OnDestroy, effect, inject, signal, viewChild } from '@angular/core';
import { ThemeService } from '../core/theme.service';
import { cssRgb } from '../shared/chart';
import { Router } from '@angular/router';
import cytoscape from 'cytoscape';
import { Subscription } from 'rxjs';
import { ApiService, errorText } from '../core/api.service';
import { AuthService } from '../core/auth.service';
import { LiveService } from '../core/live.service';
import { EntityFormComponent } from '../shared/crud';
import { IconComponent } from '../shared/icon';
import { ToastService } from '../shared/toast';
import { ModalComponent, PageHeaderComponent, StatusComponent } from '../shared/ui';

const COLORS: Record<string, string> = { up: '#12b76a', warning: '#f79009', down: '#f04438', unknown: '#98a2b3', paused: '#0ba5ec' };
const SHAPES: Record<string, string> = { router: 'round-rectangle', switch: 'rectangle', firewall: 'diamond', access_point: 'ellipse', vpn_gateway: 'hexagon', server: 'barrel', other: 'ellipse' };

@Component({
  selector: 'nms-topology',
  imports: [PageHeaderComponent, IconComponent, StatusComponent, ModalComponent, EntityFormComponent],
  template: `
    <nms-page-header title="Topology" subtitle="Links from LLDP / CDP / MikroTik neighbour discovery plus manual links. Outage root causes are ringed in red.">
      @if (rootCauses().length) { <span class="chip bg-rose-500/15 text-rose-300">{{ rootCauses().length }} probable root cause(s)</span> }
      <button class="btn-ghost" (click)="relayout()">Auto layout</button>
      @if (auth.can('operator')) {
        <button class="btn-ghost" (click)="linkOpen.set(true)"><nms-icon name="plus" [size]="15" />Manual link</button>
        <button class="btn-primary" (click)="saveLayout()">Save layout</button>
      }
    </nms-page-header>
    <div class="grid gap-4 xl:grid-cols-4">
      <div class="card relative !p-0 xl:col-span-3">
        <div #cy class="h-[70vh] w-full"></div>
        <div class="absolute bottom-3 left-3 flex flex-wrap gap-2 text-xs text-slate-400">
          @for (s of legend; track s) { <span class="flex items-center gap-1"><span class="h-2.5 w-2.5 rounded-full" [style.background]="colors[s]"></span>{{ s }}</span> }
          <span class="flex items-center gap-1"><span class="h-2.5 w-4 border-t-2 border-dashed border-rose-500"></span>link down</span>
        </div>
      </div>
      <div class="card">
        @if (selected(); as n) {
          <div class="card-title">{{ n.name }} <nms-status [value]="n.status" /></div>
          <dl class="space-y-2 text-sm">
            <div><dt class="text-xs text-slate-400">IP</dt><dd class="mono">{{ n.management_ip }}</dd></div>
            <div><dt class="text-xs text-slate-400">Type / vendor</dt><dd>{{ n.device_type }} · {{ n.vendor }}</dd></div>
            <div><dt class="text-xs text-slate-400">Site</dt><dd>{{ n.site ?? '—' }}</dd></div>
            @if (n.root_cause) { <div class="rounded-xl bg-rose-500/10 p-2 text-rose-300">Probable root cause of the current outage.</div> }
            @if (n.impacted_by) { <div class="rounded-xl bg-amber-500/10 p-2 text-amber-300">Unreachable behind {{ nameOf(n.impacted_by) }}.</div> }
          </dl>
          <button class="btn-ghost mt-4 w-full" (click)="router.navigate(['/devices', n.id])">Open device</button>
        } @else {
          <div class="text-sm text-slate-400">Click a device for details. Drag devices to arrange the map, then save the layout.</div>
          <div class="mt-4 space-y-1 text-sm">
            <div>{{ stats().nodes }} devices · {{ stats().edges }} links</div>
            <div class="text-slate-500">{{ stats().isolated }} devices without known links</div>
          </div>
        }
      </div>
    </div>
    @if (linkOpen()) {
      <nms-modal title="Add manual link" (closed)="linkOpen.set(false)">
        <nms-entity-form [fields]="linkFields" endpoint="manual-links/" (saved)="linkOpen.set(false); load()" (cancelled)="linkOpen.set(false)" />
      </nms-modal>
    }`,
})
export class TopologyPage implements AfterViewInit, OnDestroy {
  private api = inject(ApiService);
  private toast = inject(ToastService);
  private live = inject(LiveService);
  auth = inject(AuthService);
  router = inject(Router);
  private el = viewChild.required<ElementRef<HTMLDivElement>>('cy');
  private cy: cytoscape.Core | null = null;
  private nodes: any[] = [];
  private sub?: Subscription;
  private reload: any;
  colors = COLORS;
  legend = ['up', 'warning', 'down', 'unknown'];
  selected = signal<any | null>(null);
  rootCauses = signal<string[]>([]);
  stats = signal({ nodes: 0, edges: 0, isolated: 0 });
  linkOpen = signal(false);
  linkFields = [
    { key: 'a_device', label: 'From device', type: 'select' as const, source: { endpoint: 'devices/' } },
    { key: 'a_interface', label: 'From interface' },
    { key: 'b_device', label: 'To device', type: 'select' as const, source: { endpoint: 'devices/' } },
    { key: 'b_interface', label: 'To interface' },
    { key: 'kind', label: 'Link type', type: 'select' as const, default: 'ethernet', options: ['ethernet', 'wireless', 'fibre', 'vpn', 'wan'].map((v) => ({ value: v, label: v })) },
    { key: 'label', label: 'Label' },
  ];

  private theme = inject(ThemeService);
  private themed = effect(() => { this.theme.dark(); if (this.cy) setTimeout(() => this.load()); });

  ngAfterViewInit() {
    this.load();
    this.sub = this.live.messages.subscribe((m) => {
      if (m.event === 'device.update' && this.cy) {
        const n = this.cy.getElementById(m.data.id);
        if (n.nonempty() && n.data('status') !== m.data.status) {
          clearTimeout(this.reload);
          this.reload = setTimeout(() => this.load(), 1500); // status change can move root causes: rebuild
        }
      }
    });
  }

  ngOnDestroy() { this.sub?.unsubscribe(); clearTimeout(this.reload); this.cy?.destroy(); }

  nameOf(id: string) { return this.nodes.find((n) => n.id === id)?.name ?? 'another device'; }

  load() {
    this.api.get<any>('topology/').subscribe((g) => {
      this.nodes = g.nodes;
      this.rootCauses.set(g.root_causes);
      const linked = new Set(g.edges.flatMap((e: any) => [e.source, e.target]));
      this.stats.set({ nodes: g.nodes.length, edges: g.edges.length, isolated: g.nodes.filter((n: any) => !linked.has(n.id)).length });
      const elements: cytoscape.ElementDefinition[] = [
        ...g.nodes.map((n: any) => ({ data: { ...n, label: n.name }, position: g.positions[n.id] })),
        ...g.edges.map((e: any) => ({ data: { ...e, sl: e.a_interface || '', tl: e.b_interface || '' } })),
      ];
      const hasPositions = Object.keys(g.positions ?? {}).length > 0;
      const text = cssRgb('--slate-300'), halo = cssRgb('--ink-900'), wire = cssRgb('--ink-600');
      this.cy?.destroy();
      this.cy = cytoscape({
        container: this.el().nativeElement,
        elements,
        layout: hasPositions ? { name: 'preset' } : { name: 'cose', animate: false, padding: 40, nodeRepulsion: () => 9000 } as any,
        wheelSensitivity: 0.25,
        maxZoom: 1.6, // small graphs would otherwise be fitted to giant nodes and labels
        minZoom: 0.1,
        style: [
          { selector: 'node', style: {
            'background-color': (n: any) => COLORS[n.data('status')] ?? COLORS['unknown'], shape: (n: any) => SHAPES[n.data('device_type')] ?? 'ellipse',
            label: 'data(label)', color: text, 'font-family': 'Outfit, sans-serif', 'font-size': 12, 'text-valign': 'bottom', 'text-margin-y': 6, width: 30, height: 30,
            'border-width': 3, 'border-color': halo, 'font-weight': 600, 'text-background-color': halo, 'text-background-opacity': 0.92, 'text-background-padding': 3, 'text-background-shape': 'roundrectangle' } as any },
          { selector: 'node[?root_cause]', style: { 'border-width': 5, 'border-color': '#f04438', width: 38, height: 38 } as any },
          { selector: 'node[impacted_by]', style: { opacity: 0.55 } as any },
          { selector: 'edge', style: { width: 2.5, 'line-color': wire, 'curve-style': 'bezier', 'source-label': 'data(sl)', 'target-label': 'data(tl)',
            'source-text-offset': 44, 'target-text-offset': 44, 'font-family': 'ui-monospace, SFMono-Regular, Menlo, monospace', 'font-size': 10, 'font-weight': 600,
            color: cssRgb('--slate-400'), 'text-background-color': halo, 'text-background-opacity': 1, 'text-background-padding': 3,
            'text-background-shape': 'roundrectangle', 'text-border-color': wire, 'text-border-width': 1, 'text-border-opacity': 1 } as any },
          { selector: 'edge[status = "down"]', style: { 'line-color': '#f04438', 'line-style': 'dashed' } as any },
          { selector: 'edge[kind = "wireless"]', style: { 'line-style': 'dotted' } as any },
          { selector: ':selected', style: { 'overlay-color': '#465fff', 'overlay-opacity': 0.15 } as any },
        ],
      });
      this.cy.on('tap', 'node', (ev) => this.selected.set(ev.target.data()));
      this.cy.on('tap', (ev) => { if (ev.target === this.cy) this.selected.set(null); });
    });
  }

  relayout() { this.cy?.layout({ name: 'cose', animate: true, padding: 40 } as any).run(); }

  saveLayout() {
    if (!this.cy) return;
    const positions: Record<string, { x: number; y: number }> = {};
    this.cy.nodes().forEach((n) => { positions[n.id()] = n.position(); });
    this.api.put('topology/', { positions }).subscribe({ next: () => this.toast.ok('Layout saved'), error: (e) => this.toast.error(errorText(e)) });
  }
}
