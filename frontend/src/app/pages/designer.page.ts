import { AfterViewInit, Component, ElementRef, HostListener, OnDestroy, computed, inject, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import cytoscape from 'cytoscape';
import { ApiService, errorText } from '../core/api.service';
import { AuthService } from '../core/auth.service';
import { IconComponent } from '../shared/icon';
import { ToastService } from '../shared/toast';
import { EmptyComponent, ModalComponent } from '../shared/ui';
import { BRIDGES, CATALOG, DLink, DNode, Design, DevType, FORWARDERS, HOSTS, Iface, cablePorts, icon, newNode, usedPorts } from './designer-model';

interface SimResult { ok: boolean; summary: string; forward: any; reply: any | null; src: any; dst: any; }

@Component({
  selector: 'nms-designer',
  imports: [FormsModule, IconComponent, ModalComponent, EmptyComponent],
  template: `
    <div class="mb-3 flex flex-wrap items-center gap-2">
      <h1 class="mr-2 text-xl font-semibold text-slate-100">Network designer</h1>
      <select class="input !w-56" [ngModel]="designId()" (ngModelChange)="open($event)" aria-label="Design">
        <option [ngValue]="null">— choose a design —</option>
        @for (d of designs(); track d.id) { <option [ngValue]="d.id">{{ d.name }} ({{ d.node_count }})</option> }
      </select>
      @if (canEdit()) {
        <button class="btn-ghost btn-sm" (click)="newOpen.set(true)"><nms-icon name="plus" [size]="13" />New</button>
      }
      @if (designId()) {
        <span class="chip" [class]="dirty() ? 'bg-amber-500/15 text-amber-300' : 'bg-ink-800 text-slate-400'">{{ dirty() ? 'unsaved changes' : 'saved' }}</span>
        <div class="ml-auto flex flex-wrap gap-2">
          <button class="btn-ghost btn-sm" (click)="runCheck()"><nms-icon name="check" [size]="13" />Check config</button>
          <button class="btn-ghost btn-sm" (click)="runMatrix()"><nms-icon name="layers" [size]="13" />Reachability matrix</button>
          @if (canEdit()) {
            <button class="btn-ghost btn-sm !text-rose-300" (click)="deleteDesign()"><nms-icon name="trash" [size]="13" /></button>
            <button class="btn-primary btn-sm" (click)="save()" [disabled]="!dirty()">Save</button>
          }
        </div>
      }
    </div>

    @if (!designId()) {
      <div class="card"><nms-empty icon="topology" text="Create a design to draw a network — routers, switches, firewalls, APs, servers, PCs and the internet — then test whether traffic gets through.">
        @if (canEdit()) { <div class="mt-3 flex gap-2"><button class="btn-primary" (click)="create('sample')">Start from the sample campus</button><button class="btn-ghost" (click)="newOpen.set(true)">Other options…</button></div> }
      </nms-empty></div>
    }

    <div class="grid gap-3 xl:grid-cols-[180px_minmax(0,1fr)_380px]" [class.hidden]="!designId()">
      <!-- palette -->
      <div class="card !p-3">
        <div class="mb-2 text-xs font-semibold uppercase tracking-wide text-slate-400">Devices</div>
        <div class="grid grid-cols-2 gap-2 xl:grid-cols-1">
          @for (c of catalog; track c.type) {
            <button class="flex items-center gap-2 rounded-xl border border-ink-700 bg-ink-850 px-2 py-1.5 text-left text-sm hover:border-brand-400 disabled:opacity-50"
                    [disabled]="!canEdit()" (click)="add(c.type)"><img [src]="iconOf(c.type)" class="h-7 w-7" alt="" />{{ c.label }}</button>
          }
        </div>
        <div class="mt-4 mb-2 text-xs font-semibold uppercase tracking-wide text-slate-400">Tools</div>
        <button class="btn-ghost btn-sm w-full" [class.!border-brand-400]="cableMode()" [class.!text-brand-300]="cableMode()" [disabled]="!canEdit()" (click)="toggleCable()">
          <nms-icon name="activity" [size]="13" />{{ cableMode() ? 'Cabling… (Esc)' : 'Connect cable' }}</button>
        @if (cableMode()) { <p class="mt-2 text-xs text-slate-400">{{ cableFrom() ? 'Now click the second device.' : 'Click the first device.' }}</p> }
        <button class="btn-ghost btn-sm mt-2 w-full" (click)="clearPath()">Clear highlight</button>
        <p class="mt-4 text-[11px] leading-relaxed text-slate-500">Drag devices to arrange. Click a device or cable to edit it. Del removes the selection.
          Not modelled: NAT, OSPF/BGP, STP, DHCP.</p>
      </div>

      <!-- canvas -->
      <div class="card relative !p-0">
        <div #cy class="h-[74vh] w-full" [class.cursor-crosshair]="cableMode()"></div>
        @if (sim(); as s) {
          <div class="absolute left-3 top-3 max-w-[70%] rounded-xl border px-3 py-2 text-sm shadow-soft"
               [class]="s.ok ? 'border-emerald-500/40 bg-emerald-950/90 text-emerald-100' : 'border-rose-500/40 bg-rose-950/90 text-rose-100'">{{ s.summary }}</div>
        }
      </div>

      <!-- side panel -->
      <div class="flex flex-col gap-3">
        <div class="card !p-3">
          <div class="mb-2 text-sm font-semibold text-slate-200">Test traffic</div>
          <div class="grid grid-cols-2 gap-2">
            <select class="input" [(ngModel)]="t.src" aria-label="Source"><option value="">From…</option>@for (n of ipNodes(); track n.id) { <option [value]="n.id">{{ n.name }}</option> }</select>
            <input class="input" [(ngModel)]="t.dst" list="dst-list" placeholder="To device or IP" aria-label="Destination" />
            <datalist id="dst-list">@for (n of ipNodes(); track n.id) { <option [value]="n.name"></option> }</datalist>
            <select class="input" [(ngModel)]="t.proto" aria-label="Protocol"><option value="icmp">Ping (ICMP)</option><option value="tcp">TCP</option><option value="udp">UDP</option></select>
            <input class="input" type="number" [(ngModel)]="t.port" placeholder="Port" [disabled]="t.proto === 'icmp'" aria-label="Port" />
          </div>
          <button class="btn-primary mt-2 w-full" (click)="runSim()" [disabled]="!t.src || !t.dst"><nms-icon name="play" [size]="13" />Simulate</button>
          @if (sim(); as s) {
            <div class="mt-3 max-h-64 overflow-y-auto text-xs">
              @for (leg of [['Request', s.forward], ['Reply', s.reply]]; track leg[0]) {
                @if (leg[1]) {
                  <div class="mb-1 mt-2 font-semibold uppercase text-slate-400">{{ leg[0] }} {{ $any(leg[1]).ok ? '✓' : '✗' }}</div>
                  <ol class="space-y-1 border-l border-ink-700 pl-3">
                    @for (st of $any(leg[1]).steps; track $index) {
                      <li [class]="st.action === 'drop' || (st.action === 'filter' && st.detail.startsWith('blocked')) ? 'text-rose-300' : st.action === 'deliver' ? 'text-emerald-300' : 'text-slate-300'">
                        <span class="mr-1 rounded bg-ink-800 px-1 text-[10px] uppercase text-slate-400">{{ st.action }}</span>{{ st.detail }}</li>
                    }
                  </ol>
                }
              }
            </div>
          }
        </div>

        <div class="card max-h-[52vh] overflow-y-auto !p-3">
          @if (selNode(); as n) {
            <div class="mb-2 flex items-center gap-2"><img [src]="iconOf(n.type)" class="h-7 w-7" alt="" />
              <input class="input !py-1 font-semibold" [(ngModel)]="n.name" (ngModelChange)="touch(true)" [disabled]="!canEdit()" aria-label="Name" />
              @if (canEdit()) { <button class="btn-ghost btn-sm !text-rose-300" (click)="removeSelected()" title="Delete device"><nms-icon name="trash" [size]="13" /></button> }
            </div>
            <fieldset [disabled]="!canEdit()" class="space-y-3 text-sm">
              <div>
                <div class="mb-1 flex items-center justify-between text-xs font-semibold uppercase text-slate-400">Interfaces
                  <span class="flex gap-1">
                    <button class="btn-ghost btn-sm !px-1.5 !py-0.5" (click)="addIface(n)">+ port</button>
                    @if (n.type === 'router' || n.type === 'firewall') { <button class="btn-ghost btn-sm !px-1.5 !py-0.5" (click)="addSub(n)">+ sub-if (VLAN)</button> }
                  </span></div>
                <table class="w-full text-xs">
                  @for (i of n.interfaces; track $index) {
                    <tr class="border-b border-ink-800">
                      <td class="py-1 pr-1"><input class="input !px-1.5 !py-0.5 mono !w-20" [(ngModel)]="i.name" (ngModelChange)="touch()" /></td>
                      @if (isBridge(n)) {
                        <td class="pr-1"><select class="input !px-1 !py-0.5" [(ngModel)]="i.mode" (ngModelChange)="touch()"><option value="access">access</option><option value="trunk">trunk</option></select></td>
                        @if (i.mode === 'trunk') {
                          <td class="pr-1"><input class="input !px-1.5 !py-0.5" [ngModel]="vlanList(i)" (ngModelChange)="setVlans(i, $event)" placeholder="all" title="Allowed VLANs" /></td>
                        } @else {
                          <td class="pr-1"><input class="input !px-1.5 !py-0.5 !w-16" type="number" [(ngModel)]="i.vlan" (ngModelChange)="touch()" title="Access VLAN" /></td>
                        }
                      } @else {
                        <td class="pr-1" [attr.colspan]="2"><input class="input !px-1.5 !py-0.5 mono" [(ngModel)]="i.ip" (ngModelChange)="touch()" placeholder="10.0.0.1/24" />
                          @if (i.parent) { <span class="text-[10px] text-slate-500">on {{ i.parent }} · VLAN <input class="input !inline !w-14 !px-1 !py-0" type="number" [(ngModel)]="i.vlan" (ngModelChange)="touch()" /></span> }</td>
                      }
                      <td class="text-center"><input type="checkbox" [ngModel]="i.enabled !== false" (ngModelChange)="i.enabled = $event; touch(true)" title="Enabled (no shutdown)" /></td>
                      <td class="text-right text-[10px] text-slate-500">{{ portPeer(n, i) }}</td>
                      <td><button class="text-slate-500 hover:text-rose-300" (click)="removeIface(n, i)" title="Remove">✕</button></td>
                    </tr>
                  }
                </table>
              </div>
              @if (n.type === 'l3switch') {
                <div>
                  <div class="mb-1 flex justify-between text-xs font-semibold uppercase text-slate-400">VLAN interfaces (SVI)<button class="btn-ghost btn-sm !px-1.5 !py-0.5" (click)="n.svis!.push({ vlan: 10, ip: '' }); touch()">+ SVI</button></div>
                  @for (s of n.svis; track $index) {
                    <div class="mb-1 flex gap-1"><input class="input !w-20 !px-1.5 !py-0.5" type="number" [(ngModel)]="s.vlan" (ngModelChange)="touch()" title="VLAN" />
                      <input class="input !px-1.5 !py-0.5 mono" [(ngModel)]="s.ip" (ngModelChange)="touch()" placeholder="10.10.10.1/24" />
                      <button class="text-slate-500 hover:text-rose-300" (click)="n.svis!.splice($index, 1); touch()">✕</button></div>
                  }
                </div>
              }
              @if (isHost(n)) {
                <div><label class="label">Default gateway</label><input class="input mono" [(ngModel)]="n.gateway" (ngModelChange)="touch()" placeholder="10.0.0.1" /></div>
              }
              @if (n.type === 'server') {
                <div><label class="label">Listening ports</label><input class="input mono" [ngModel]="(n.services ?? []).join(', ')" (ngModelChange)="n.services = nums($event); touch()" placeholder="22, 80, 443" /></div>
              }
              @if (n.type === 'cloud') {
                <div><label class="label">Represents addresses</label><input class="input mono" [ngModel]="(n.networks ?? []).join(', ')" (ngModelChange)="n.networks = strs($event); touch()" placeholder="8.8.8.8/32, 0.0.0.0/0" /></div>
              }
              @if (isForwarder(n)) {
                <div>
                  <div class="mb-1 flex justify-between text-xs font-semibold uppercase text-slate-400">Static routes<button class="btn-ghost btn-sm !px-1.5 !py-0.5" (click)="n.routes!.push({ prefix: '0.0.0.0/0', next_hop: '' }); touch()">+ route</button></div>
                  @for (r of n.routes; track $index) {
                    <div class="mb-1 flex gap-1"><input class="input !px-1.5 !py-0.5 mono" [(ngModel)]="r.prefix" (ngModelChange)="touch()" placeholder="0.0.0.0/0" />
                      <span class="self-center text-slate-500">via</span><input class="input !px-1.5 !py-0.5 mono" [(ngModel)]="r.next_hop" (ngModelChange)="touch()" placeholder="next hop" />
                      <button class="text-slate-500 hover:text-rose-300" (click)="n.routes!.splice($index, 1); touch()">✕</button></div>
                  }
                </div>
                <div>
                  <div class="mb-1 flex justify-between text-xs font-semibold uppercase text-slate-400">
                    {{ n.type === 'firewall' ? 'Firewall rules (default deny, stateful)' : 'ACL (default allow, stateless)' }}
                    <button class="btn-ghost btn-sm !px-1.5 !py-0.5" (click)="n.rules!.push({ action: 'allow', src: 'any', dst: 'any', proto: 'any', port: null }); touch()">+ rule</button></div>
                  @for (r of n.rules; track $index) {
                    <div class="mb-1 grid grid-cols-[64px_1fr_1fr] gap-1">
                      <select class="input !px-1 !py-0.5" [(ngModel)]="r.action" (ngModelChange)="touch()"><option value="allow">allow</option><option value="deny">deny</option></select>
                      <input class="input !px-1.5 !py-0.5 mono" [(ngModel)]="r.src" (ngModelChange)="touch()" placeholder="src any/CIDR" />
                      <input class="input !px-1.5 !py-0.5 mono" [(ngModel)]="r.dst" (ngModelChange)="touch()" placeholder="dst any/CIDR" />
                      <span class="text-[10px] text-slate-500 self-center">#{{ $index + 1 }}</span>
                      <select class="input !px-1 !py-0.5" [(ngModel)]="r.proto" (ngModelChange)="touch()"><option value="any">any</option><option value="icmp">icmp</option><option value="tcp">tcp</option><option value="udp">udp</option></select>
                      <div class="flex gap-1"><input class="input !px-1.5 !py-0.5" type="number" [(ngModel)]="r.port" (ngModelChange)="touch()" placeholder="port" [disabled]="r.proto !== 'tcp' && r.proto !== 'udp'" />
                        <button class="text-slate-500 hover:text-slate-200" (click)="move(n.rules!, $index, -1)" title="Up">↑</button>
                        <button class="text-slate-500 hover:text-rose-300" (click)="n.rules!.splice($index, 1); touch()">✕</button></div>
                    </div>
                  }
                </div>
              }
            </fieldset>
          } @else {
          @if (selLink(); as l) {
            <div class="mb-2 text-sm font-semibold text-slate-200">Cable</div>
            <p class="text-sm text-slate-300">{{ nodeName(l.a.node) }} <span class="mono text-slate-400">{{ l.a.iface }}</span> ↔ {{ nodeName(l.b.node) }} <span class="mono text-slate-400">{{ l.b.iface }}</span></p>
            @if (canEdit()) {
              <div class="mt-3 flex gap-2">
                <button class="btn-ghost btn-sm" (click)="l.up = !l.up; touch(true)">{{ l.up ? 'Cut cable (simulate failure)' : 'Reconnect cable' }}</button>
                <button class="btn-ghost btn-sm !text-rose-300" (click)="removeSelected()">Remove</button>
              </div>
            }
          } @else {
            <p class="text-sm text-slate-400">Select a device to configure interfaces, VLANs, routes and rules — or a cable to cut it.</p>
          }
          }
        </div>
      </div>
    </div>

    @if (newOpen()) {
      <nms-modal title="New network design" (closed)="newOpen.set(false)">
        <div class="space-y-3">
          <div><label class="label">Name</label><input class="input" [(ngModel)]="newName" placeholder="HQ redesign" /></div>
          <div class="grid gap-2 sm:grid-cols-3">
            <button class="btn-ghost" (click)="create('blank')">Blank canvas</button>
            <button class="btn-ghost" (click)="create('sample')">Sample campus</button>
            <button class="btn-ghost" (click)="create('live')">From live topology</button>
          </div>
          <p class="text-xs text-slate-500">"From live topology" copies your monitored devices and discovered links; add addressing to simulate.</p>
        </div>
      </nms-modal>
    }

    @if (cablePick(); as cp) {
      <nms-modal title="Connect cable" (closed)="cablePick.set(null)">
        <div class="grid grid-cols-2 gap-3">
          <div><label class="label">{{ cp.a.name }}</label><select class="input" [(ngModel)]="cp.ai">@for (p of freePorts(cp.a); track p) { <option [value]="p">{{ p }}</option> }</select></div>
          <div><label class="label">{{ cp.b.name }}</label><select class="input" [(ngModel)]="cp.bi">@for (p of freePorts(cp.b); track p) { <option [value]="p">{{ p }}</option> }</select></div>
        </div>
        @if (!freePorts(cp.a).length || !freePorts(cp.b).length) { <p class="mt-2 text-sm text-amber-300">A device has no free port — add one in its interface list.</p> }
        <div class="mt-4 flex justify-end gap-2"><button class="btn-ghost" (click)="cablePick.set(null)">Cancel</button>
          <button class="btn-primary" [disabled]="!cp.ai || !cp.bi" (click)="connect(cp)">Connect</button></div>
      </nms-modal>
    }

    @if (matrix(); as m) {
      <nms-modal title="Reachability matrix (ping, both directions)" [wide]="true" (closed)="matrix.set(null)">
        <p class="mb-3 text-sm text-slate-400">{{ m.reachable }} of {{ m.pairs }} pairs succeed. Rows send, columns receive. Hover a red cell for the reason; click to trace it.</p>
        <div class="overflow-x-auto"><table class="text-xs">
          <tr><th></th>@for (e of m.endpoints; track e.id) { <th class="px-1 pb-1 font-medium text-slate-400 [writing-mode:vertical-rl]">{{ e.name }}</th> }</tr>
          @for (row of m.rows; track $index; let r = $index) {
            <tr><th class="pr-2 text-right font-medium text-slate-300">{{ m.endpoints[r].name }} <span class="mono text-slate-500">{{ m.endpoints[r].ip }}</span></th>
              @for (c of row; track $index; let col = $index) {
                <td class="p-0.5">@if (c) {
                  <button class="h-6 w-6 rounded" [class]="c.ok ? 'bg-emerald-500/70' : 'bg-rose-500/70'" [title]="c.summary"
                          (click)="t.src = m.endpoints[r].id; t.dst = m.endpoints[col].name; t.proto = 'icmp'; matrix.set(null); runSim()"></button>
                } @else { <span class="block h-6 w-6 rounded bg-ink-800"></span> }</td>
              }
            </tr>
          }
        </table></div>
      </nms-modal>
    }

    @if (issues(); as list) {
      <nms-modal title="Configuration check" (closed)="issues.set(null)">
        @for (i of list; track $index) {
          <button class="flex w-full items-start gap-2 border-b border-ink-800 py-2 text-left text-sm hover:bg-ink-850" (click)="selectNode(i.node); issues.set(null)">
            <span class="chip uppercase" [class]="i.level === 'error' ? 'bg-rose-500/15 text-rose-300' : i.level === 'warning' ? 'bg-amber-500/15 text-amber-300' : 'bg-sky-500/15 text-sky-300'">{{ i.level }}</span>
            <span class="text-slate-200">{{ i.message }}</span></button>
        } @empty { <p class="text-sm text-emerald-300">No problems found.</p> }
      </nms-modal>
    }`,
})
export class DesignerPage implements AfterViewInit, OnDestroy {
  private api = inject(ApiService);
  private toast = inject(ToastService);
  auth = inject(AuthService);
  private el = viewChild.required<ElementRef<HTMLDivElement>>('cy');
  private cy: cytoscape.Core | null = null;
  catalog = CATALOG;
  designs = signal<any[]>([]);
  designId = signal<number | null>(null);
  designName = '';
  design: Design = { nodes: [], links: [] };
  rev = signal(0);
  dirty = signal(false);
  selId = signal<string | null>(null);
  selKind = signal<'node' | 'link' | null>(null);
  cableMode = signal(false);
  cableFrom = signal<string | null>(null);
  cablePick = signal<{ a: DNode; b: DNode; ai: string; bi: string } | null>(null);
  newOpen = signal(false);
  newName = '';
  sim = signal<SimResult | null>(null);
  matrix = signal<any | null>(null);
  issues = signal<any[] | null>(null);
  t = { src: '', dst: '', proto: 'icmp', port: null as number | null };

  canEdit = computed(() => this.auth.can('operator'));
  selNode = computed(() => { this.rev(); return this.selKind() === 'node' ? this.design.nodes.find((n) => n.id === this.selId()) ?? null : null; });
  selLink = computed(() => { this.rev(); return this.selKind() === 'link' ? this.design.links.find((l) => l.id === this.selId()) ?? null : null; });
  ipNodes = computed(() => { this.rev(); return this.design.nodes.filter((n) => n.interfaces.some((i) => i.ip) || (n.svis ?? []).some((s) => s.ip) || n.type === 'cloud'); });

  ngAfterViewInit() {
    this.initCy();
    this.loadList(true);
  }
  ngOnDestroy() { this.cy?.destroy(); }

  @HostListener('window:keydown', ['$event'])
  onKey(e: KeyboardEvent) {
    const tag = (e.target as HTMLElement)?.tagName;
    if (e.key === 'Escape') { this.cableMode.set(false); this.cableFrom.set(null); }
    if ((e.key === 'Delete' || e.key === 'Backspace') && !['INPUT', 'SELECT', 'TEXTAREA'].includes(tag) && this.canEdit() && this.selId()) this.removeSelected();
  }
  @HostListener('window:beforeunload', ['$event'])
  beforeUnload(e: BeforeUnloadEvent) { if (this.dirty()) e.preventDefault(); }

  // ---------------------------------------------------------------- helpers for the template
  iconOf(t: DevType) { return icon(t); }
  isBridge(n: DNode) { return BRIDGES.includes(n.type); }
  isHost(n: DNode) { return HOSTS.includes(n.type); }
  isForwarder(n: DNode) { return FORWARDERS.includes(n.type); }
  nodeName(id: string) { return this.design.nodes.find((n) => n.id === id)?.name ?? id; }
  vlanList(i: Iface) { return i.allowed_vlans === 'all' || !i.allowed_vlans ? 'all' : i.allowed_vlans.join(','); }
  setVlans(i: Iface, v: string) { i.allowed_vlans = v.trim() === '' || v.trim() === 'all' ? 'all' : this.nums(v); this.touch(); }
  nums(v: string) { return String(v).split(/[ ,]+/).map((x) => parseInt(x, 10)).filter((x) => !isNaN(x)); }
  strs(v: string) { return String(v).split(/[ ,]+/).map((x) => x.trim()).filter(Boolean); }
  freePorts(n: DNode) { const used = usedPorts(this.design, n.id); return cablePorts(n).map((i) => i.name).filter((p) => !used.has(p)); }
  portPeer(n: DNode, i: Iface) {
    const l = this.design.links.find((x) => (x.a.node === n.id && x.a.iface === i.name) || (x.b.node === n.id && x.b.iface === i.name));
    if (!l) return '';
    const o = l.a.node === n.id ? l.b : l.a;
    return `→ ${this.nodeName(o.node)}${l.up ? '' : ' (cut)'}`;
  }
  move(list: any[], i: number, d: number) { if (i + d < 0) return; [list[i], list[i + d]] = [list[i + d], list[i]]; this.touch(); }

  touch(redraw = false) { this.dirty.set(true); this.rev.update((r) => r + 1); if (redraw) this.render(); this.sim.set(null); }

  // ---------------------------------------------------------------- canvas
  private initCy() {
    this.cy = cytoscape({
      container: this.el().nativeElement, maxZoom: 2, minZoom: 0.2, wheelSensitivity: 0.25, boxSelectionEnabled: false,
      style: [
        { selector: 'node', style: { 'background-opacity': 0, 'background-image': 'data(icon)', 'background-fit': 'contain', shape: 'round-rectangle',
          width: 46, height: 46, label: 'data(label)', color: '#cbd5e1', 'font-size': 11, 'text-valign': 'bottom', 'text-margin-y': 5,
          'text-outline-color': '#0b1220', 'text-outline-width': 2 } as any },
        { selector: 'node:selected', style: { 'overlay-color': '#2dd4bf', 'overlay-opacity': 0.25, 'overlay-padding': 6 } as any },
        { selector: 'node.cable-from', style: { 'overlay-color': '#fbbf24', 'overlay-opacity': 0.35, 'overlay-padding': 6 } as any },
        { selector: 'node.path', style: { 'overlay-color': '#34d399', 'overlay-opacity': 0.3, 'overlay-padding': 7 } as any },
        { selector: 'node.fail', style: { 'overlay-color': '#f43f5e', 'overlay-opacity': 0.45, 'overlay-padding': 8 } as any },
        { selector: 'edge', style: { width: 2.5, 'line-color': '#475569', 'curve-style': 'bezier', label: 'data(label)', 'font-size': 8, color: '#94a3b8',
          'text-rotation': 'autorotate', 'text-outline-color': '#0b1220', 'text-outline-width': 2 } as any },
        { selector: 'edge[!up]', style: { 'line-color': '#f43f5e', 'line-style': 'dashed', 'target-arrow-shape': 'none' } as any },
        { selector: 'edge:selected', style: { 'line-color': '#2dd4bf', width: 4 } as any },
        { selector: 'edge.path', style: { 'line-color': '#34d399', width: 5 } as any },
        { selector: 'edge.reply', style: { 'line-color': '#38bdf8', width: 5, 'line-style': 'dashed' } as any },
      ],
    });
    this.cy.on('tap', 'node', (ev) => this.tapNode(ev.target.id()));
    this.cy.on('tap', 'edge', (ev) => { this.selId.set(ev.target.id()); this.selKind.set('link'); });
    this.cy.on('tap', (ev) => { if (ev.target === this.cy) { this.selId.set(null); this.selKind.set(null); } });
    this.cy.on('dragfree', 'node', (ev) => {
      const n = this.design.nodes.find((x) => x.id === ev.target.id());
      if (n && this.canEdit()) { const p = ev.target.position(); n.x = Math.round(p.x); n.y = Math.round(p.y); this.dirty.set(true); }
    });
  }

  private render(fit = false) {
    if (!this.cy) return;
    const sel = this.selId();
    this.cy.elements().remove();
    this.cy.add([
      ...this.design.nodes.map((n) => ({ group: 'nodes' as const, data: { id: n.id, label: n.name, icon: icon(n.type) }, position: { x: n.x, y: n.y } })),
      ...this.design.links.map((l) => ({ group: 'edges' as const, data: { id: l.id, source: l.a.node, target: l.b.node, up: l.up !== false, label: `${l.a.iface} – ${l.b.iface}` } })),
    ]);
    this.cy.nodes().forEach((n) => { n.grabify(); if (!this.canEdit()) n.ungrabify(); });
    if (sel) this.cy.getElementById(sel).select();
    if (fit) this.cy.fit(undefined, 60);
  }

  private tapNode(id: string) {
    if (!this.cableMode()) { this.selId.set(id); this.selKind.set('node'); return; }
    const from = this.cableFrom();
    if (!from) { this.cableFrom.set(id); this.cy?.getElementById(id).addClass('cable-from'); return; }
    this.cy?.nodes().removeClass('cable-from');
    this.cableFrom.set(null);
    if (from === id) return;
    const a = this.design.nodes.find((n) => n.id === from)!, b = this.design.nodes.find((n) => n.id === id)!;
    this.cablePick.set({ a, b, ai: this.freePorts(a)[0] ?? '', bi: this.freePorts(b)[0] ?? '' });
  }

  toggleCable() { this.cableMode.set(!this.cableMode()); this.cableFrom.set(null); this.cy?.nodes().removeClass('cable-from'); }

  connect(cp: { a: DNode; b: DNode; ai: string; bi: string }) {
    this.design.links.push({ id: `l-${Math.random().toString(36).slice(2, 8)}`, a: { node: cp.a.id, iface: cp.ai }, b: { node: cp.b.id, iface: cp.bi }, up: true });
    this.cablePick.set(null);
    this.touch(true);
  }

  selectNode(id: string | null) {
    if (!id) return;
    this.selId.set(id); this.selKind.set('node');
    this.cy?.elements().unselect();
    this.cy?.getElementById(id).select();
  }

  // ---------------------------------------------------------------- editing
  add(type: DevType) {
    const ext = this.cy?.extent();
    const x = ext ? (ext.x1 + ext.x2) / 2 + (Math.random() - 0.5) * 120 : 300, y = ext ? (ext.y1 + ext.y2) / 2 + (Math.random() - 0.5) * 120 : 200;
    const n = newNode(type, this.design.nodes, Math.round(x), Math.round(y));
    this.design.nodes.push(n);
    this.touch(true);
    this.selectNode(n.id);
  }

  addIface(n: DNode) {
    const base = this.isBridge(n) ? { mode: 'access' as const, vlan: 1 } : { ip: '' };
    n.interfaces.push({ name: `port${n.interfaces.length + 1}`, ...base });
    this.touch();
  }

  addSub(n: DNode) {
    const parent = cablePorts(n)[0]?.name ?? 'Gi0/0';
    const vlan = 10 * (n.interfaces.filter((i) => i.parent).length + 1);
    n.interfaces.push({ name: `${parent}.${vlan}`, parent, vlan, ip: '' });
    this.touch();
  }

  removeIface(n: DNode, i: Iface) {
    n.interfaces = n.interfaces.filter((x) => x !== i && x.parent !== i.name);
    this.design.links = this.design.links.filter((l) => !((l.a.node === n.id && l.a.iface === i.name) || (l.b.node === n.id && l.b.iface === i.name)));
    this.touch(true);
  }

  removeSelected() {
    const id = this.selId();
    if (!id) return;
    if (this.selKind() === 'node') {
      this.design.nodes = this.design.nodes.filter((n) => n.id !== id);
      this.design.links = this.design.links.filter((l) => l.a.node !== id && l.b.node !== id);
    } else this.design.links = this.design.links.filter((l) => l.id !== id);
    this.selId.set(null); this.selKind.set(null);
    this.touch(true);
  }

  // ---------------------------------------------------------------- persistence
  loadList(openFirst = false) {
    this.api.get<any>('designs/', { limit: 200 }).subscribe((r) => {
      this.designs.set(r.results);
      if (openFirst && r.results.length && !this.designId()) this.open(r.results[0].id);
    });
  }

  open(id: number | null) {
    if (this.dirty() && !confirm('Discard unsaved changes?')) return;
    this.designId.set(id);
    this.clearPath();
    if (id == null) return;
    this.api.get<any>(`designs/${id}/`).subscribe((d) => {
      this.designName = d.name;
      this.design = { nodes: d.data.nodes ?? [], links: (d.data.links ?? []).map((l: DLink) => ({ ...l, up: l.up !== false })) };
      this.selId.set(null); this.selKind.set(null); this.dirty.set(false); this.rev.update((r) => r + 1);
      setTimeout(() => { this.cy?.resize(); this.render(true); });
    });
  }

  save() {
    const id = this.designId();
    if (!id) return;
    this.api.patch(`designs/${id}/`, { data: this.design }).subscribe({
      next: () => { this.dirty.set(false); this.toast.ok('Design saved'); this.loadList(); },
      error: (e) => this.toast.error(errorText(e)),
    });
  }

  create(kind: 'blank' | 'sample' | 'live') {
    const name = this.newName.trim() || (kind === 'sample' ? 'Sample campus' : kind === 'live' ? 'Live network copy' : 'New design');
    const post = (data: Design) => this.api.post<any>('designs/', { name, data, template: kind === 'sample' ? 'sample' : undefined }).subscribe({
      next: (d) => { this.newOpen.set(false); this.newName = ''; this.dirty.set(false); this.loadList(); this.open(d.id); },
      error: (e) => this.toast.error(errorText(e)),
    });
    if (kind !== 'live') { post({ nodes: [], links: [] }); return; }
    this.api.get<any>('topology/').subscribe((g) => post(this.fromTopology(g)));
  }

  private fromTopology(g: any): Design {
    const typeMap: Record<string, DevType> = { router: 'router', switch: 'switch', firewall: 'firewall', access_point: 'ap', server: 'server', vpn_gateway: 'router', other: 'router' };
    const nodes: DNode[] = g.nodes.map((n: any, i: number) => {
      const t = typeMap[n.device_type] ?? 'router';
      const pos = g.positions?.[n.id] ?? { x: 150 + (i % 6) * 160, y: 120 + Math.floor(i / 6) * 150 };
      return { ...newNode(t, [], pos.x, pos.y), id: n.id, name: n.name, interfaces: [] as Iface[] };
    });
    const byId = new Map(nodes.map((n) => [n.id, n]));
    const ensure = (nid: string, name: string) => {
      const n = byId.get(nid)!;
      const pname = name || `port${n.interfaces.length + 1}`;
      if (!n.interfaces.some((i) => i.name === pname)) n.interfaces.push(this.isBridge(n) ? { name: pname, mode: 'access', vlan: 1 } : { name: pname, ip: '' });
      return pname;
    };
    const links: DLink[] = g.edges.map((e: any) => ({ id: e.id, a: { node: e.source, iface: ensure(e.source, e.a_interface) }, b: { node: e.target, iface: ensure(e.target, e.b_interface) }, up: e.status !== 'down' }));
    nodes.forEach((n) => { if (!n.interfaces.length) n.interfaces = this.isBridge(n) ? [{ name: 'port1', mode: 'access', vlan: 1 }] : [{ name: 'eth0', ip: '' }]; });
    return { nodes, links };
  }

  deleteDesign() {
    const id = this.designId();
    if (!id || !confirm(`Delete design "${this.designName}"?`)) return;
    this.api.delete(`designs/${id}/`).subscribe(() => { this.dirty.set(false); this.designId.set(null); this.design = { nodes: [], links: [] }; this.render(); this.loadList(); });
  }

  // ---------------------------------------------------------------- simulation
  clearPath() { this.cy?.elements().removeClass('path reply fail'); this.sim.set(null); }

  runSim() {
    const id = this.designId();
    if (!id) return;
    const dstNode = this.design.nodes.find((n) => n.name === this.t.dst || n.id === this.t.dst);
    const body = { src: this.t.src, dst: dstNode?.id ?? this.t.dst.trim(), proto: this.t.proto, port: this.t.proto === 'icmp' ? null : this.t.port, data: this.design };
    this.api.post<SimResult>(`designs/${id}/simulate/`, body).subscribe({
      next: (r) => { this.sim.set(r); this.animate(r); },
      error: (e) => this.toast.error(errorText(e)),
    });
  }

  private animate(r: SimResult) {
    const cy = this.cy;
    if (!cy) return;
    cy.elements().removeClass('path reply fail');
    const fwd = r.forward;
    const order: { id: string; cls: string }[] = [];
    fwd.nodes.forEach((n: string, i: number) => { order.push({ id: n, cls: 'path' }); if (fwd.links[i]) order.push({ id: fwd.links[i], cls: 'path' }); });
    if (r.reply) r.reply.links.forEach((l: string) => order.push({ id: l, cls: 'reply' }));
    const failAt = !fwd.ok ? fwd.steps[fwd.steps.length - 1]?.node : r.reply && !r.reply.ok ? r.reply.steps[r.reply.steps.length - 1]?.node : null;
    order.forEach((o, i) => setTimeout(() => cy.getElementById(o.id).addClass(o.cls), i * 160));
    if (failAt) setTimeout(() => cy.getElementById(failAt).addClass('fail'), order.length * 160);
  }

  runMatrix() {
    const id = this.designId();
    if (id) this.api.post<any>(`designs/${id}/matrix/`, { data: this.design }).subscribe({ next: (m) => this.matrix.set(m), error: (e) => this.toast.error(errorText(e)) });
  }

  runCheck() {
    const id = this.designId();
    if (id) this.api.post<any>(`designs/${id}/check/`, { data: this.design }).subscribe({ next: (r) => this.issues.set(r.issues), error: (e) => this.toast.error(errorText(e)) });
  }
}
