import { Component, OnInit, computed, inject, input, output, signal } from '@angular/core';
import { FormsModule } from '@angular/forms';
import { RouterLink } from '@angular/router';
import { forkJoin } from 'rxjs';
import { ApiService, Page, Params, errorText } from '../core/api.service';
import { AuthService, Role } from '../core/auth.service';
import { IconComponent } from './icon';
import { ToastService } from './toast';
import { EmptyComponent, ModalComponent, PageHeaderComponent, StatusComponent } from './ui';

export interface Option { value: any; label: string; }
export interface Field {
  key: string; // dotted path, e.g. "options.port" or "secret.password"
  label: string;
  type?: 'text' | 'number' | 'bool' | 'select' | 'multi' | 'textarea' | 'secret' | 'list' | 'datetime' | 'json';
  options?: Option[];
  source?: { endpoint: string; value?: string; label?: string | ((r: any) => string); params?: Params; filter?: (r: any) => boolean };
  help?: string;
  placeholder?: string;
  showIf?: (v: any) => boolean;
  default?: any;
  createOnly?: boolean;
  wide?: boolean;
}
export interface Column { key: string; label: string; fmt?: (row: any) => string; status?: boolean; mono?: boolean; link?: (row: any) => any[]; }
export interface RowAction { label: string; icon?: string; role?: Role; danger?: boolean; run: (row: any, ctx: CrudComponent) => void; }
export interface CrudConfig {
  title: string;
  subtitle?: string;
  endpoint: string;
  columns: Column[];
  fields?: Field[];
  writeRole?: Role;
  readonly?: boolean;
  noDelete?: boolean;
  noEdit?: boolean;
  params?: Params;
  search?: boolean;
  rowActions?: RowAction[];
  empty?: string;
  transform?: (body: any, editing: any | null) => any;
}

export function getPath(obj: any, path: string) { return path.split('.').reduce((o, k) => (o == null ? undefined : o[k]), obj); }
function setPath(obj: any, path: string, value: any) {
  const keys = path.split('.');
  let o = obj;
  for (const k of keys.slice(0, -1)) o = o[k] ??= {};
  o[keys[keys.length - 1]] = value;
}

/** Create/edit form for one entity, driven by a field schema. */
@Component({
  selector: 'nms-entity-form',
  imports: [FormsModule],
  template: `
    <form class="grid grid-cols-1 gap-4 sm:grid-cols-2" (ngSubmit)="save()">
      @for (f of visible(); track f.key) {
        <div [class.sm:col-span-2]="f.wide || f.type === 'textarea' || f.type === 'json' || f.type === 'multi'">
          @if (f.type === 'bool') {
            <label class="flex items-center gap-2 text-sm text-slate-300"><input type="checkbox" [(ngModel)]="model[f.key]" [name]="f.key" /> {{ f.label }}</label>
          } @else {
            <label class="label" [for]="'f-' + f.key">{{ f.label }}</label>
            @switch (f.type) {
              @case ('select') {
                <select class="input" [id]="'f-' + f.key" [(ngModel)]="model[f.key]" [name]="f.key">
                  <option [ngValue]="null">—</option>
                  @for (o of opts(f); track o.value) { <option [ngValue]="o.value">{{ o.label }}</option> }
                </select>
              }
              @case ('multi') {
                <div class="flex max-h-40 flex-wrap gap-2 overflow-y-auto rounded-xl border border-ink-700 bg-ink-850 p-2">
                  @for (o of opts(f); track o.value) {
                    <label class="chip cursor-pointer border border-ink-600" [class.!border-brand-400]="isIn(f.key, o.value)" [class.text-brand-300]="isIn(f.key, o.value)">
                      <input type="checkbox" class="hidden" [checked]="isIn(f.key, o.value)" (change)="toggle(f.key, o.value)" />{{ o.label }}
                    </label>
                  } @empty { <span class="text-xs text-slate-500">No options</span> }
                </div>
              }
              @case ('textarea') { <textarea class="input font-mono" rows="5" [id]="'f-' + f.key" [(ngModel)]="model[f.key]" [name]="f.key" [placeholder]="f.placeholder ?? ''"></textarea> }
              @case ('json') { <textarea class="input font-mono" rows="4" [id]="'f-' + f.key" [(ngModel)]="model[f.key]" [name]="f.key" placeholder="{}"></textarea> }
              @case ('secret') {
                <input class="input" type="password" autocomplete="new-password" [id]="'f-' + f.key" [(ngModel)]="model[f.key]" [name]="f.key"
                       [placeholder]="row() ? '•••••• unchanged — type to replace' : (f.placeholder ?? '')" />
              }
              @case ('number') { <input class="input" type="number" [id]="'f-' + f.key" [(ngModel)]="model[f.key]" [name]="f.key" [placeholder]="f.placeholder ?? ''" /> }
              @case ('datetime') { <input class="input" type="datetime-local" [id]="'f-' + f.key" [(ngModel)]="model[f.key]" [name]="f.key" /> }
              @default {
                <input class="input" [id]="'f-' + f.key" [(ngModel)]="model[f.key]" [name]="f.key" [placeholder]="f.placeholder ?? (f.type === 'list' ? 'comma, separated' : '')"
                       [disabled]="!!(f.createOnly && row())" />
              }
            }
          }
          @if (f.help) { <p class="mt-1 text-xs text-slate-500">{{ f.help }}</p> }
        </div>
      }
      @if (error()) { <div class="rounded-xl border border-rose-500/30 bg-rose-500/10 p-3 text-sm text-rose-300 sm:col-span-2">{{ error() }}</div> }
      <div class="flex justify-end gap-2 sm:col-span-2">
        <button type="button" class="btn-ghost" (click)="cancelled.emit()">Cancel</button>
        <button class="btn-primary" [disabled]="saving()">{{ saving() ? 'Saving…' : 'Save' }}</button>
      </div>
    </form>`,
})
export class EntityFormComponent implements OnInit {
  fields = input.required<Field[]>();
  endpoint = input.required<string>();
  row = input<any | null>(null);
  transform = input<((body: any, editing: any | null) => any) | undefined>(undefined);
  saved = output<any>();
  cancelled = output<void>();
  private api = inject(ApiService);
  saving = signal(false);
  error = signal('');
  options = signal<Record<string, Option[]>>({});
  model: Record<string, any> = {};
  visible = () => this.fields().filter((f) => !f.showIf || f.showIf(this.model));

  ngOnInit() {
    const row = this.row();
    for (const f of this.fields()) {
      let v = row ? getPath(row, f.key) : f.default !== undefined ? structuredClone(f.default) : undefined;
      if (row) {
        if (f.type === 'secret') v = '';
        else if (f.type === 'list') v = (v ?? []).join(', ');
        else if (f.type === 'json') v = v ? JSON.stringify(v, null, 2) : '';
        else if (f.type === 'datetime' && v) v = new Date(v).toISOString().slice(0, 16);
      } else if (f.type === 'list' && Array.isArray(v)) v = v.join(', ');
      this.model[f.key] = v ?? (f.type === 'multi' ? [] : f.type === 'bool' ? false : null);
    }
    const sources = this.fields().filter((f) => f.source);
    if (!sources.length) return;
    forkJoin(sources.map((f) => this.api.get<Page<any> | any[]>(f.source!.endpoint, { limit: 500, ...(f.source!.params ?? {}) }))).subscribe((res) => {
      const out: Record<string, Option[]> = {};
      sources.forEach((f, i) => {
        const r = res[i];
        let list = Array.isArray(r) ? r : r.results;
        if (f.source!.filter) list = list.filter(f.source!.filter);
        const lab = f.source!.label ?? 'name';
        out[f.key] = list.map((x: any) => ({ value: x[f.source!.value ?? 'id'], label: typeof lab === 'function' ? lab(x) : x[lab] }));
      });
      this.options.set(out);
    });
  }

  opts(f: Field) { return f.options ?? this.options()[f.key] ?? []; }
  isIn(key: string, v: any) { return (this.model[key] ?? []).includes(v); }
  toggle(key: string, v: any) {
    const cur: any[] = this.model[key] ?? [];
    this.model[key] = cur.includes(v) ? cur.filter((x) => x !== v) : [...cur, v];
  }

  save() {
    const body: any = {};
    const editing = this.row();
    try {
      for (const f of this.visible()) {
        let v = this.model[f.key];
        if (f.createOnly && editing) continue;
        if (f.type === 'secret' && !v) continue;
        if (f.type === 'list') v = String(v ?? '').split(',').map((s) => s.trim()).filter(Boolean);
        if (f.type === 'number') v = v === '' || v === null || v === undefined ? null : Number(v);
        if (f.type === 'json') v = v ? JSON.parse(v) : {};
        if (f.type === 'datetime') v = v ? new Date(v).toISOString() : null;
        if ((v === null || v === '' || v === undefined) && f.type !== 'select') continue;
        setPath(body, f.key, v);
      }
    } catch {
      this.error.set('Invalid JSON');
      return;
    }
    const t = this.transform();
    const payload = t ? t(body, editing) : body;
    this.saving.set(true);
    const req = editing ? this.api.patch(`${this.endpoint()}${editing.id}/`, payload) : this.api.post(this.endpoint(), payload);
    req.subscribe({
      next: (r) => { this.saving.set(false); this.saved.emit(r); },
      error: (e) => { this.saving.set(false); this.error.set(errorText(e)); },
    });
  }
}

/** Generic list + create/edit/delete page driven by a field schema. */
@Component({
  selector: 'nms-crud',
  imports: [FormsModule, RouterLink, IconComponent, ModalComponent, EmptyComponent, PageHeaderComponent, StatusComponent, EntityFormComponent],
  template: `
    <nms-page-header [title]="cfg().title" [subtitle]="cfg().subtitle ?? ''">
      @if (canWrite() && cfg().fields?.length) { <button class="btn-primary" (click)="open(null)"><nms-icon name="plus" [size]="15" />{{ addLabel() }}</button> }
    </nms-page-header>
    <div class="card overflow-x-auto !p-0">
      <div class="flex flex-wrap items-center justify-between gap-3 border-b border-ink-700 px-5 py-4">
        <span class="text-sm text-slate-400">{{ count() }} {{ count() === 1 ? 'item' : 'items' }}</span>
        <div class="flex items-center gap-2">
          @if (cfg().search) {
            <div class="relative"><nms-icon name="search" [size]="16" class="pointer-events-none absolute left-3.5 top-3 text-slate-400" />
              <input class="input !w-72 !pl-10" placeholder="Search…" [(ngModel)]="q" (keyup.enter)="load()" (ngModelChange)="debounced()" /></div>
          }
          <button class="btn-ghost !px-3" (click)="load()" title="Refresh"><nms-icon name="refresh" [size]="15" /></button>
        </div>
      </div>
      @if (rows().length) {
        <table class="table">
          <thead><tr>@for (c of cfg().columns; track $index) {<th>{{ c.label }}</th>}<th></th></tr></thead>
          <tbody>
            @for (r of rows(); track r.id ?? $index) {
              <tr>
                @for (c of cfg().columns; track $index) {
                  <td [class.mono]="c.mono">
                    @if (c.status) { <nms-status [value]="cell(r, c)" /> }
                    @else if (c.link) { <a class="link font-medium" [routerLink]="c.link(r)">{{ cell(r, c) }}</a> }
                    @else { {{ cell(r, c) }} }
                  </td>
                }
                <td class="whitespace-nowrap text-right">
                  @for (a of cfg().rowActions ?? []; track a.label) {
                    @if (!a.role || auth.can(a.role)) { <button class="btn-ghost btn-sm mr-1" [class.!text-rose-300]="a.danger" (click)="a.run(r, this)">{{ a.label }}</button> }
                  }
                  @if (canWrite() && cfg().fields?.length && !cfg().noEdit) { <button class="btn-ghost btn-sm mr-1" (click)="open(r)" title="Edit"><nms-icon name="edit" [size]="13" /></button> }
                  @if (canWrite() && !cfg().noDelete) { <button class="btn-ghost btn-sm" (click)="remove(r)" title="Delete"><nms-icon name="trash" [size]="13" /></button> }
                </td>
              </tr>
            }
          </tbody>
        </table>
        @if (count() > rows().length) { <div class="px-4 py-2 text-xs text-slate-400">Showing {{ rows().length }} of {{ count() }}</div> }
      } @else {
        <nms-empty [text]="loading() ? 'Loading…' : (cfg().empty ?? 'Nothing here yet.')" />
      }
    </div>
    @if (formOpen()) {
      <nms-modal [title]="(editing() ? 'Edit · ' : 'Add · ') + cfg().title" [wide]="(cfg().fields?.length ?? 0) > 8" (closed)="formOpen.set(false)">
        <nms-entity-form [fields]="cfg().fields!" [endpoint]="cfg().endpoint" [row]="editing()" [transform]="cfg().transform"
                         (saved)="formOpen.set(false); toast.ok('Saved'); load()" (cancelled)="formOpen.set(false)" />
      </nms-modal>
    }`,
})
export class CrudComponent implements OnInit {
  cfg = input.required<CrudConfig>();
  api = inject(ApiService);
  auth = inject(AuthService);
  toast = inject(ToastService);
  rows = signal<any[]>([]);
  count = signal(0);
  loading = signal(false);
  formOpen = signal(false);
  editing = signal<any | null>(null);
  q = '';
  canWrite = computed(() => !this.cfg().readonly && this.auth.can(this.cfg().writeRole ?? 'admin'));
  addLabel = computed(() => 'New ' + this.cfg().title.toLowerCase().replace(/ies$/, 'y').replace(/s$/, ''));
  private searchTimer: any;
  debounced() { clearTimeout(this.searchTimer); this.searchTimer = setTimeout(() => this.load(), 300); }

  ngOnInit() { this.load(); }

  load() {
    this.loading.set(true);
    this.api.get<Page<any> | any[]>(this.cfg().endpoint, { limit: 500, search: this.q, ...(this.cfg().params ?? {}) }).subscribe({
      next: (r) => {
        const list = Array.isArray(r) ? r : r.results;
        this.rows.set(list);
        this.count.set(Array.isArray(r) ? r.length : r.count);
        this.loading.set(false);
      },
      error: (e) => { this.loading.set(false); this.toast.error(errorText(e)); },
    });
  }

  cell(r: any, c: Column) {
    if (c.fmt) return c.fmt(r);
    const v = getPath(r, c.key);
    if (v === true) return 'yes';
    if (v === false) return 'no';
    if (Array.isArray(v)) return v.join(', ') || '—';
    return v ?? '—';
  }

  open(row: any | null) { this.editing.set(row); this.formOpen.set(true); }

  remove(row: any) {
    if (!confirm(`Delete ${row.name ?? row.cidr ?? row.user_email ?? 'this item'}?`)) return;
    this.api.delete(`${this.cfg().endpoint}${row.id}/`).subscribe({
      next: () => { this.toast.ok('Deleted'); this.load(); },
      error: (e) => this.toast.error(errorText(e)),
    });
  }
}
