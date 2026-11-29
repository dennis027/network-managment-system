import { AfterViewInit, Component, ElementRef, HostListener, OnDestroy, computed, effect, inject, signal, viewChild } from '@angular/core';
import { FormsModule } from '@angular/forms';
import cytoscape from 'cytoscape';
import { ApiService, errorText } from '../core/api.service';
import { AuthService } from '../core/auth.service';
import { ThemeService } from '../core/theme.service';
import { PALETTE, cssRgb } from '../shared/chart';
import { IconComponent } from '../shared/icon';
import { ToastService } from '../shared/toast';
import { EmptyComponent, ModalComponent } from '../shared/ui';
import { BRIDGES, CATALOG, DLink, DNode, Design, DevType, FORWARDERS, HOSTS, Iface, cablePorts, icon, newNode, usedPorts } from './designer-model';

interface Flow { id: string; src: string; dst: string; dstLabel: string; proto: string; port: number | null; color: string; sent: number; ok: number; }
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
        <label class="mt-3 flex items-center gap-2 text-sm text-slate-300"><input type="checkbox" [ngModel]="showPorts()" (ngModelChange)="showPorts.set($event); render()" /> Port labels</label>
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
        <div class="card !p-4">
          <div class="segmented mb-3 w-full">
            <button class="tab flex-1" [class.tab-active]="mode() === 'single'" (click)="mode.set('single')">Single test</button>
            <button class="tab flex-1" [class.tab-active]="mode() === 'live'" (click)="mode.set('live')">Live traffic @if (running()) {<span class="ml-1 inline-block h-2 w-2 animate-pulse rounded-full bg-emerald-500"></span>}</button>
          </div>
          <div class="grid grid-cols-2 gap-2">
            <select class="input" [(ngModel)]="t.src" aria-label="Source"><option value="">From…</option>@for (n of ipNodes(); track n.id) { <option [value]="n.id">{{ n.name }}</option> }</select>
            <input class="input" [(ngModel)]="t.dst" list="dst-list" placeholder="To device or IP" aria-label="Destination" />
            <datalist id="dst-list">@for (n of ipNodes(); track n.id) { <option [value]="n.name"></option> }</datalist>
            <select class="input" [(ngModel)]="t.proto" aria-label="Protocol"><option value="icmp">Ping (ICMP)</option><option value="tcp">TCP</option><option value="udp">UDP</option></select>
            <input class="input" type="number" [(ngModel)]="t.port" placeholder="Port" [disabled]="t.proto === 'icmp'" aria-label="Port" />
          </div>
          @if (mode() === 'single') {
            <button class="btn-primary mt-3 w-full" (click)="runSim()" [disabled]="!t.src || !t.dst"><nms-icon name="play" [size]="14" />Send one packet</button>
            @if (sim(); as s) {
              <div class="mt-3 max-h-64 overflow-y-auto text-xs">
                @for (leg of [['Request', s.forward], ['Reply', s.reply]]; track leg[0]) {
                  @if (leg[1]) {
                    <div class="mb-1 mt-2 font-semibold text-slate-400">{{ leg[0] }} {{ $any(leg[1]).ok ? '✓' : '✗' }}</div>
                    <ol class="space-y-1 border-l-2 border-ink-700 pl-3">
                      @for (st of $any(leg[1]).steps; track $index) {
                        <li [class]="st.action === 'drop' || (st.action === 'filter' && st.detail.startsWith('blocked')) ? 'text-rose-300' : st.action === 'deliver' ? 'text-emerald-300' : 'text-slate-300'">
                          <span class="mr-1 rounded bg-ink-800 px-1.5 py-px text-[10px] font-medium uppercase text-slate-400">{{ st.action }}</span>{{ st.detail }}</li>
                      }
                    </ol>
                  }
                }
              </div>
            }
          } @else {
            <button class="btn-ghost mt-3 w-full" (click)="addFlow()" [disabled]="!t.src || !t.dst"><nms-icon name="plus" [size]="14" />Add this as a traffic flow</button>
            <div class="mt-3 space-y-1.5">
              @for (f of flows(); track f.id) {
                <div class="flex items-center gap-2 rounded-lg border border-ink-700 px-2.5 py-1.5 text-xs">
                  <span class="h-2.5 w-2.5 shrink-0 rounded-full" [style.background]="f.color"></span>
                  <span class="min-w-0 flex-1 truncate text-slate-200">{{ nodeName(f.src) }} → {{ f.dstLabel }} <span class="uppercase text-slate-400">{{ f.proto }}{{ f.port ? ' :' + f.port : '' }}</span></span>
                  <span class="tabular-nums" [class]="f.sent && f.ok === f.sent ? 'text-emerald-300' : f.sent ? 'text-rose-300' : 'text-slate-400'">{{ f.ok }}/{{ f.sent }}</span>
                  <button class="text-slate-400 hover:text-rose-300" (click)="removeFlow(f.id)" aria-label="Remove flow">✕</button>
                </div>
              } @empty { <p class="text-xs text-slate-400">No flows yet — the test above will run on its own. Add several flows to watch a busy network.</p> }
            </div>
            <div class="mt-3 flex gap-2">
              <select class="input !w-28" [(ngModel)]="interval" aria-label="Interval"><option [ngValue]="1000">every 1 s</option><option [ngValue]="2000">every 2 s</option><option [ngValue]="5000">every 5 s</option></select>
              @if (!running()) { <button class="btn-primary flex-1" (click)="startLive()" [disabled]="!flows().length && (!t.src || !t.dst)"><nms-icon name="play" [size]="14" />Start traffic</button> }
              @else { <button class="btn-danger flex-1" (click)="stopLive()">Stop</button> }
            </div>
            @if (totals().sent) {
              <div class="mt-3 grid grid-cols-3 gap-2 text-center text-xs">
                <div class="rounded-lg bg-ink-850 py-1.5"><div class="text-base font-semibold text-slate-100">{{ totals().sent }}</div>sent</div>
                <div class="rounded-lg bg-ink-850 py-1.5"><div class="text-base font-semibold text-emerald-300">{{ totals().ok }}</div>replies</div>
                <div class="rounded-lg bg-ink-850 py-1.5"><div class="text-base font-semibold" [class]="totals().loss ? 'text-rose-300' : 'text-slate-100'">{{ totals().loss }}%</div>loss</div>
              </div>
            }
            <div class="mt-3 h-44 overflow-y-auto rounded-lg bg-ink-850 p-2 font-mono text-[11px] leading-5">
              @for (l of log(); track $index) { <div [class]="l.ok ? 'text-slate-300' : 'text-rose-300'"><span class="text-slate-500">{{ l.time }}</span> {{ l.text }}</div> }
              @empty { <div class="text-slate-500">Press Start — then try cutting a cable or changing a rule while it runs.</div> }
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
                        <td class="pr-1"><select class="input !w-[84px] !px-1.5 !py-0.5" [(ngModel)]="i.mode" (ngModelChange)="touch()"><option value="access">access</option><option value="trunk">trunk</option></select></td>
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
  private theme = inject(ThemeService);
  mode = signal<'single' | 'live'>('single');
  showPorts = signal(true);
  flows = signal<Flow[]>([]);
  running = signal(false);
  interval = 2000;
  log = signal<{ time: string; text: string; ok: boolean }[]>([]);
  private liveTimer: any = null;
  private liveGen = 0;
  totals = computed(() => {
    const sent = this.flows().reduce((a, f) => a + f.sent, 0) + this.adhoc().sent;
    const ok = this.flows().reduce((a, f) => a + f.ok, 0) + this.adhoc().ok;
    return { sent, ok, loss: sent ? Math.round(((sent - ok) / sent) * 100) : 0 };
  });
  private adhoc = signal({ sent: 0, ok: 0 });

  canEdit = computed(() => this.auth.can('operator'));
  selNode = computed(() => { this.rev(); return this.selKind() === 'node' ? this.design.nodes.find((n) => n.id === this.selId()) ?? null : null; });
  selLink = computed(() => { this.rev(); return this.selKind() === 'link' ? this.design.links.find((l) => l.id === this.selId()) ?? null : null; });
  ipNodes = computed(() => { this.rev(); return this.design.nodes.filter((n) => n.interfaces.some((i) => i.ip) || (n.svis ?? []).some((s) => s.ip) || n.type === 'cloud'); });

  constructor() {
    effect(() => { this.theme.dark(); setTimeout(() => this.cy?.style(this.styles())); });
  }

  ngAfterViewInit() {
    this.initCy();
    this.loadList(true);
  }
  ngOnDestroy() { this.stopLive(); this.cy?.destroy(); }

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
  private styles(): any[] {
    const text = cssRgb('--slate-300'), halo = cssRgb('--ink-900'), wire = cssRgb('--ink-600'), muted = cssRgb('--slate-400');
    return [
      { selector: 'node', style: { 'background-opacity': 0, 'background-image': 'data(icon)', 'background-fit': 'contain', shape: 'round-rectangle',
        width: 46, height: 46, label: 'data(label)', color: text, 'font-family': 'Outfit, sans-serif', 'font-size': 13, 'font-weight': 600,
        'text-valign': 'bottom', 'text-margin-y': 7, 'text-background-color': halo, 'text-background-opacity': 0.92,
        'text-background-padding': 3, 'text-background-shape': 'roundrectangle' } },
      { selector: 'node:selected', style: { 'overlay-color': '#465fff', 'overlay-opacity': 0.18, 'overlay-padding': 7 } },
      { selector: 'node.cable-from', style: { 'overlay-color': '#f79009', 'overlay-opacity': 0.3, 'overlay-padding': 7 } },
      { selector: 'node.path', style: { 'overlay-color': '#12b76a', 'overlay-opacity': 0.25, 'overlay-padding': 8 } },
      { selector: 'node.fail', style: { 'overlay-color': '#f04438', 'overlay-opacity': 0.4, 'overlay-padding': 9 } },
      { selector: 'node.packet', style: { 'background-image': 'none', 'background-opacity': 1, 'background-color': 'data(color)', shape: 'round-rectangle',
        width: 16, height: 11, 'border-width': 2, 'border-color': halo, label: '', 'z-index': 999, events: 'no', 'overlay-opacity': 0 } },
      { selector: 'node.packet-dead', style: { 'background-color': '#f04438', width: 20, height: 20, shape: 'ellipse' } },
      // Port names sit at each end of the cable, next to the device that owns the port, upright on a pill.
      { selector: 'edge', style: { width: 2.5, 'line-color': wire, 'curve-style': 'bezier',
        'source-label': 'data(sl)', 'target-label': 'data(tl)', 'source-text-offset': 46, 'target-text-offset': 46,
        'font-family': 'ui-monospace, SFMono-Regular, Menlo, monospace', 'font-size': 10, 'font-weight': 600, color: muted,
        'text-background-color': halo, 'text-background-opacity': 1, 'text-background-padding': 3, 'text-background-shape': 'roundrectangle',
        'text-border-color': wire, 'text-border-width': 1, 'text-border-opacity': 1 } },
      { selector: 'edge.no-ports', style: { 'source-label': '', 'target-label': '' } },
      { selector: 'edge[!up]', style: { 'line-color': '#f04438', 'line-style': 'dashed' } },
      { selector: 'edge:selected', style: { 'line-color': '#465fff', width: 4 } },
      { selector: 'edge.path', style: { 'line-color': '#12b76a', width: 5 } },
      { selector: 'edge.reply', style: { 'line-color': '#0ba5ec', width: 5, 'line-style': 'dashed' } },
      { selector: 'edge.busy', style: { 'line-color': '#465fff', width: 4 } },
    ];
  }

  private initCy() {
    this.cy = cytoscape({
      container: this.el().nativeElement, maxZoom: 2, minZoom: 0.2, wheelSensitivity: 0.25, boxSelectionEnabled: false,
      style: this.styles(),
    });
    this.cy.on('tap', 'node', (ev) => this.tapNode(ev.target.id()));
    this.cy.on('tap', 'edge', (ev) => { this.selId.set(ev.target.id()); this.selKind.set('link'); });
    this.cy.on('tap', (ev) => { if (ev.target === this.cy) { this.selId.set(null); this.selKind.set(null); } });
    this.cy.on('dragfree', 'node', (ev) => {
      const n = this.design.nodes.find((x) => x.id === ev.target.id());
      if (n && this.canEdit()) { const p = ev.target.position(); n.x = Math.round(p.x); n.y = Math.round(p.y); this.dirty.set(true); }
    });
  }

  render(fit = false) {
    if (!this.cy) return;
    const sel = this.selId();
    this.cy.elements().remove();
    this.cy.add([
      ...this.design.nodes.map((n) => ({ group: 'nodes' as const, data: { id: n.id, label: n.name, icon: icon(n.type) }, position: { x: n.x, y: n.y } })),
      ...this.design.links.map((l) => ({ group: 'edges' as const, data: { id: l.id, source: l.a.node, target: l.b.node, up: l.up !== false, sl: l.a.iface, tl: l.b.iface }, classes: this.showPorts() ? '' : 'no-ports' })),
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
    this.stopLive();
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

  // ---------------------------------------------------------------- live traffic (continuous, like ping -t)
  private dstOf(v: string) { return this.design.nodes.find((n) => n.name === v || n.id === v)?.id ?? v.trim(); }

  addFlow() {
    const f: Flow = { id: Math.random().toString(36).slice(2, 8), src: this.t.src, dst: this.dstOf(this.t.dst), dstLabel: this.t.dst,
      proto: this.t.proto, port: this.t.proto === 'icmp' ? null : this.t.port, color: PALETTE[this.flows().length % PALETTE.length], sent: 0, ok: 0 };
    this.flows.update((l) => [...l, f]);
  }
  removeFlow(id: string) { this.flows.update((l) => l.filter((f) => f.id !== id)); }

  startLive() {
    this.clearPath();
    this.flows.update((l) => l.map((f) => ({ ...f, sent: 0, ok: 0 })));
    this.adhoc.set({ sent: 0, ok: 0 });
    this.log.set([]);
    this.running.set(true);
    const gen = ++this.liveGen;
    this.tick(gen);
  }

  stopLive() {
    this.running.set(false);
    this.liveGen++;
    clearTimeout(this.liveTimer);
    this.cy?.nodes('.packet').remove();
  }

  private tick(gen: number) {
    const id = this.designId();
    if (!id || gen !== this.liveGen) return;
    const flows: Flow[] = this.flows().length ? this.flows()
      : [{ id: '_', src: this.t.src, dst: this.dstOf(this.t.dst), dstLabel: this.t.dst, proto: this.t.proto, port: this.t.proto === 'icmp' ? null : this.t.port, color: PALETTE[0], sent: 0, ok: 0 }];
    for (const f of flows) {
      // every cycle simulates the CURRENT (possibly unsaved) design, so edits show up immediately
      this.api.post<SimResult>(`designs/${id}/simulate/`, { src: f.src, dst: f.dst, proto: f.proto, port: f.port, data: this.design }).subscribe({
        next: (r) => { if (gen === this.liveGen) this.recordFlow(f, r); },
        error: (e) => { if (gen === this.liveGen) this.pushLog(`${this.nodeName(f.src)} → ${f.dstLabel}: ${errorText(e)}`, false); },
      });
    }
    this.liveTimer = setTimeout(() => this.tick(gen), this.interval);
  }

  private recordFlow(f: Flow, r: SimResult) {
    const bump = <T extends { sent: number; ok: number }>(x: T): T => ({ ...x, sent: x.sent + 1, ok: x.ok + (r.ok ? 1 : 0) });
    if (f.id === '_') this.adhoc.update(bump); else this.flows.update((l) => l.map((x) => (x.id === f.id ? bump(x) : x)));
    const label = f.proto === 'icmp' ? 'ping' : `${f.proto.toUpperCase()} :${f.port}`;
    if (r.ok) {
      const cloud = r.forward.nodes.some((n: string) => this.design.nodes.find((d) => d.id === n)?.type === 'cloud');
      const ms = Math.round((r.forward.hops + (r.reply?.hops ?? 0)) * (0.4 + Math.random() * 0.5) + (cloud ? 18 + Math.random() * 8 : 0));
      this.pushLog(`Reply from ${r.dst.ip}: ${label} ${this.nodeName(f.src)} → ${this.nodeName(r.dst.node ?? '') || r.dst.ip}, ${r.forward.hops} hop${r.forward.hops === 1 ? '' : 's'}, time≈${ms} ms`, true);
    } else {
      this.pushLog(`${this.nodeName(f.src)} → ${f.dstLabel} ${label}: ${r.summary.replace(/^Failed: /, 'failed — ')}`, false);
    }
    void this.fly(r, f.color);
  }

  private pushLog(text: string, ok: boolean) {
    const time = new Date().toLocaleTimeString([], { hour12: false });
    this.log.update((l) => [{ time, text, ok }, ...l].slice(0, 80));
  }

  /** Animate one packet along the request path and, if it arrived, back along the reply path. */
  private async fly(r: SimResult, color: string) {
    const cy = this.cy;
    if (!cy) return;
    const hop = Math.min(420, Math.max(160, this.interval / Math.max(4, (r.forward.nodes.length + (r.reply?.nodes.length ?? 0)) * 1.3)));
    const travel = async (nodes: string[], links: string[], dead: boolean) => {
      const first = cy.getElementById(nodes[0]);
      if (!nodes.length || first.empty()) return;
      const pkt = cy.add({ group: 'nodes', data: { id: `pkt-${Math.random().toString(36).slice(2, 9)}`, color }, position: { ...first.position() }, classes: 'packet' } as any);
      pkt.ungrabify(); pkt.unselectify();
      for (let i = 1; i < nodes.length; i++) {
        const target = cy.getElementById(nodes[i]);
        if (target.empty() || pkt.removed()) return;
        const edge = links[i - 1] ? cy.getElementById(links[i - 1]) : null;
        edge?.addClass('busy');
        await Promise.race([pkt.animation({ position: { ...target.position() }, duration: hop, easing: 'ease-in-out-sine' } as any).play().promise(), sleep(hop + 300)]);
        edge?.removeClass('busy');
      }
      if (dead && !pkt.removed()) { pkt.addClass('packet-dead'); await sleep(500); }
      if (!pkt.removed()) pkt.remove();
    };
    await travel(r.forward.nodes, r.forward.links, !r.forward.ok);
    if (r.forward.ok && r.reply) await travel(r.reply.nodes, r.reply.links, !r.reply.ok);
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

const sleep = (ms: number) => new Promise<void>((res) => setTimeout(res, ms));
