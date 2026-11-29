// Network designer: device catalogue, defaults and icons (original glyphs, white on a coloured tile).

export type DevType = 'router' | 'l3switch' | 'switch' | 'firewall' | 'ap' | 'server' | 'pc' | 'cloud';
export interface Iface { name: string; ip?: string; enabled?: boolean; mode?: 'access' | 'trunk'; vlan?: number; allowed_vlans?: number[] | 'all'; native_vlan?: number; parent?: string; }
export interface DNode {
  id: string; type: DevType; name: string; x: number; y: number; interfaces: Iface[];
  gateway?: string; routes?: { prefix: string; next_hop: string }[];
  rules?: { action: 'allow' | 'deny'; src: string; dst: string; proto: string; port?: number | null }[];
  services?: number[]; networks?: string[]; svis?: { vlan: number; ip: string; enabled?: boolean }[];
}
export interface DLink { id: string; a: { node: string; iface: string }; b: { node: string; iface: string }; up: boolean; }
export interface Design { nodes: DNode[]; links: DLink[]; }

export const BRIDGES: DevType[] = ['switch', 'ap', 'l3switch'];
export const FORWARDERS: DevType[] = ['router', 'l3switch', 'firewall'];
export const HOSTS: DevType[] = ['pc', 'server', 'cloud'];

export const CATALOG: { type: DevType; label: string; color: string; prefix: string }[] = [
  { type: 'router', label: 'Router', color: '#0d9488', prefix: 'Router' },
  { type: 'l3switch', label: 'L3 switch', color: '#7c3aed', prefix: 'Core' },
  { type: 'switch', label: 'Switch', color: '#2563eb', prefix: 'Switch' },
  { type: 'firewall', label: 'Firewall', color: '#dc2626', prefix: 'Firewall' },
  { type: 'ap', label: 'Access point', color: '#0891b2', prefix: 'AP' },
  { type: 'server', label: 'Server', color: '#475569', prefix: 'Server' },
  { type: 'pc', label: 'PC / laptop', color: '#64748b', prefix: 'PC' },
  { type: 'cloud', label: 'Internet', color: '#0369a1', prefix: 'Internet' },
];

const GLYPH: Record<DevType, string> = {
  router: '<circle cx="32" cy="32" r="17" fill="none" stroke="#fff" stroke-width="3"/><path d="M32 18v10m0 8v10M18 32h10m8 0h10" stroke="#fff" stroke-width="3"/><path d="m28 22 4-5 4 5M28 42l4 5 4-5M22 28l-5 4 5 4M42 28l5 4-5 4" fill="none" stroke="#fff" stroke-width="3"/>',
  l3switch: '<rect x="12" y="22" width="40" height="20" rx="3" fill="none" stroke="#fff" stroke-width="3"/><path d="M18 32h28M40 27l6 5-6 5M24 27l-6 5 6 5" fill="none" stroke="#fff" stroke-width="3"/><text x="32" y="56" font-size="10" font-family="sans-serif" font-weight="700" fill="#fff" text-anchor="middle">L3</text>',
  switch: '<rect x="12" y="22" width="40" height="20" rx="3" fill="none" stroke="#fff" stroke-width="3"/><path d="M18 28h24M38 24l5 4-5 4M46 36H22M26 32l-5 4 5 4" fill="none" stroke="#fff" stroke-width="3"/>',
  firewall: '<path d="M14 18h36v28H14z" fill="none" stroke="#fff" stroke-width="3"/><path d="M14 27h36M14 37h36M24 18v9M40 18v9M32 27v10M22 37v9M42 37v9" stroke="#fff" stroke-width="3"/>',
  ap: '<path d="M18 30a20 20 0 0 1 28 0M23 36a12 12 0 0 1 18 0" fill="none" stroke="#fff" stroke-width="3" stroke-linecap="round"/><circle cx="32" cy="42" r="3" fill="#fff"/><path d="M20 50h24" stroke="#fff" stroke-width="3"/>',
  server: '<rect x="18" y="14" width="28" height="36" rx="3" fill="none" stroke="#fff" stroke-width="3"/><path d="M18 26h28M18 38h28" stroke="#fff" stroke-width="3"/><circle cx="25" cy="20" r="2" fill="#fff"/><circle cx="25" cy="32" r="2" fill="#fff"/><circle cx="25" cy="44" r="2" fill="#fff"/>',
  pc: '<rect x="14" y="16" width="36" height="24" rx="2" fill="none" stroke="#fff" stroke-width="3"/><path d="M26 48h12M32 40v8" stroke="#fff" stroke-width="3"/>',
  cloud: '<path d="M22 44h22a9 9 0 0 0 0-18 13 13 0 0 0-25-2 10 10 0 0 0 3 20z" fill="none" stroke="#fff" stroke-width="3"/>',
};

export function icon(type: DevType): string {
  const color = CATALOG.find((c) => c.type === type)?.color ?? '#475569';
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="64" height="64" viewBox="0 0 64 64"><rect width="64" height="64" rx="14" fill="${color}"/>${GLYPH[type]}</svg>`;
  return 'data:image/svg+xml;utf8,' + encodeURIComponent(svg);
}

const range = (n: number, f: (i: number) => Iface) => Array.from({ length: n }, (_, i) => f(i + 1));

export function defaultInterfaces(type: DevType): Iface[] {
  switch (type) {
    case 'router': return range(4, (i) => ({ name: `Gi0/${i - 1}`, ip: '' }));
    case 'l3switch': return range(8, (i) => ({ name: `Gi1/0/${i}`, mode: 'access', vlan: 1 }));
    case 'switch': return [...range(8, (i) => ({ name: `Fa0/${i}`, mode: 'access' as const, vlan: 1 })), { name: 'Gi0/1', mode: 'access', vlan: 1 }];
    case 'firewall': return [{ name: 'outside', ip: '' }, { name: 'inside', ip: '' }, { name: 'dmz', ip: '' }];
    case 'ap': return [{ name: 'eth0', mode: 'access', vlan: 1 }, ...range(4, (i) => ({ name: `wlan${i}`, mode: 'access' as const, vlan: 1 }))];
    case 'cloud': return [{ name: 'uplink', ip: '' }];
    default: return [{ name: 'eth0', ip: '' }];
  }
}

export function newNode(type: DevType, existing: DNode[], x: number, y: number): DNode {
  const prefix = CATALOG.find((c) => c.type === type)!.prefix;
  let n = 1;
  while (existing.some((e) => e.name === `${prefix}${n}`)) n++;
  const node: DNode = { id: `${type}-${Math.random().toString(36).slice(2, 8)}`, type, name: type === 'cloud' && n === 1 ? 'Internet' : `${prefix}${n}`, x, y, interfaces: defaultInterfaces(type) };
  if (FORWARDERS.includes(type)) { node.routes = []; node.rules = []; }
  if (type === 'l3switch') node.svis = [];
  if (HOSTS.includes(type)) node.gateway = '';
  if (type === 'server') node.services = [22, 80, 443];
  if (type === 'cloud') node.networks = ['8.8.8.8/32', '1.1.1.1/32'];
  return node;
}

export function usedPorts(d: Design, nodeId: string): Set<string> {
  return new Set(d.links.flatMap((l) => [l.a, l.b]).filter((e) => e.node === nodeId).map((e) => e.iface));
}

/** Physical ports (sub-interfaces can't take cables). */
export function cablePorts(n: DNode) { return n.interfaces.filter((i) => !i.parent); }
