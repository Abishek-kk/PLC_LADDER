/**
 * Compiler adapter architecture.
 *
 * Each adapter declares what it supports. Only adapters with status
 * 'implemented' can compile; the others document the target's conventions
 * for future work and refuse to produce output, so no fake vendor files exist.
 */
import type { DataType, PlcProject, Tag } from '../ir/schema';
import { generateStructuredText } from '../codegen/st';

export type AdapterStatus = 'implemented' | 'not-implemented';

export interface ExportFile {
  filename: string;
  mime: string;
  content: string;
}

export interface CompilerAdapter {
  id: PlcProject['target'];
  name: string;
  vendor: string;
  status: AdapterStatus;
  supportedInstructions: string[];
  dataTypes: Partial<Record<DataType, string>>;
  addressing: { description: string; example: string };
  timerSemantics: string;
  counterSemantics: string;
  limitations: string[];
  exportFormat: string;
  /** Returns an error message, or null if the address is valid for this tag. */
  validateAddress(tag: Tag): string | null;
  compile(ir: PlcProject): ExportFile[];
}

const IEC_ADDR = /^%([IQM])([XBWDL]?)(\d+)(?:\.(\d+))?$/;

export const IecCompiler: CompilerAdapter = {
  id: 'IEC_61131_3',
  name: 'Generic IEC 61131-3',
  vendor: 'IEC',
  status: 'implemented',
  supportedInstructions: ['NO', 'NC', 'P', 'N', 'COIL', 'NCOIL', 'SET', 'RESET', 'TON', 'TOF', 'TP', 'CTU', 'CTD', 'EQ', 'NE', 'GT', 'GE', 'LT', 'LE', 'ADD', 'SUB', 'MUL', 'DIV', 'MOD', 'MOVE'],
  dataTypes: { BOOL: 'BOOL', INT: 'INT', DINT: 'DINT', REAL: 'REAL', TIME: 'TIME', WORD: 'WORD', TON: 'TON', TOF: 'TOF', TP: 'TP', CTU: 'CTU', CTD: 'CTD', CTUD: 'CTUD', R_TRIG: 'R_TRIG', F_TRIG: 'F_TRIG' },
  addressing: { description: 'IEC direct representation: %I (input), %Q (output), %M (memory); size X (bit), B, W, D, L.', example: '%IX0.0, %QX0.1, %IW2, %MD10' },
  timerSemantics: 'Standard IEC TON/TOF/TP function blocks; PT as TIME literal; ET elapsed time.',
  counterSemantics: 'Standard IEC CTU/CTD with PV (INT); CTU counts rising edges of CU; R resets CV to 0.',
  limitations: [
    'Addresses are emitted as comments and in the I/O mapping block, not as AT declarations, because AT placement differs between IEC tools.',
    'Retentive timers (TONR) are not part of IEC 61131-3 and are not generated.',
    'Output is Structured Text (.st) and PLCopen-neutral JSON; no vendor project archive.',
  ],
  exportFormat: 'Structured Text (.st)',
  validateAddress(tag) {
    if (!tag.address) return null;
    const m = tag.address.toUpperCase().match(IEC_ADDR);
    if (!m) return `"${tag.address}" is not an IEC direct address (expected e.g. %IX0.0, %QX0.1, %IW2).`;
    const [, area, sizeRaw, , bit] = m;
    const size = sizeRaw || 'X';
    if (tag.direction === 'INPUT' && area !== 'I') return `Input ${tag.name} must use an %I address.`;
    if (tag.direction === 'OUTPUT' && area !== 'Q') return `Output ${tag.name} must use a %Q address.`;
    if (tag.direction === 'INTERNAL' && area !== 'M') return `Internal ${tag.name} must use an %M address.`;
    if (tag.dataType === 'BOOL' && size !== 'X') return `BOOL ${tag.name} needs a bit address (%${area}X…).`;
    if (tag.dataType === 'BOOL' && bit !== undefined && parseInt(bit, 10) > 7 && size === 'X') return `Bit number ${bit} exceeds 7 in ${tag.address}.`;
    if (size === 'X' && tag.dataType === 'BOOL' && bit === undefined) return `Bit address ${tag.address} needs a bit number (e.g. %${area}X0.0).`;
    if ((tag.dataType === 'INT' || tag.dataType === 'WORD') && size !== 'W') return `${tag.dataType} ${tag.name} needs a word address (%${area}W…).`;
    if ((tag.dataType === 'DINT' || tag.dataType === 'REAL') && size !== 'D') return `${tag.dataType} ${tag.name} needs a double-word address (%${area}D…).`;
    if (['TON', 'TOF', 'TP', 'CTU', 'CTD', 'CTUD', 'R_TRIG', 'F_TRIG'].includes(tag.dataType)) return `Function block instance ${tag.name} cannot have a direct address.`;
    return null;
  },
  compile(ir) {
    const { code } = generateStructuredText(ir);
    const base = ir.projectName.replace(/[^A-Za-z0-9_-]+/g, '_').slice(0, 60) || 'project';
    return [{ filename: `${base}.st`, mime: 'text/plain', content: code }];
  },
};

function notImplemented(id: CompilerAdapter['id'], name: string, vendor: string, addressing: CompilerAdapter['addressing'], notes: string[]): CompilerAdapter {
  return {
    id,
    name,
    vendor,
    status: 'not-implemented',
    supportedInstructions: [],
    dataTypes: {},
    addressing,
    timerSemantics: 'Not implemented – vendor semantics not yet mapped and verified.',
    counterSemantics: 'Not implemented – vendor semantics not yet mapped and verified.',
    limitations: ['This adapter is a placeholder in the architecture. It produces no output until its mappings are implemented and tested.', ...notes],
    exportFormat: 'None (not implemented)',
    validateAddress: () => null,
    compile() {
      throw new Error(`${name} compiler adapter is not implemented. Use the Generic IEC 61131-3 target.`);
    },
  };
}

export const ADAPTERS: CompilerAdapter[] = [
  IecCompiler,
  notImplemented('SIEMENS', 'Siemens (TIA Portal SCL / LAD)', 'Siemens', { description: 'I/Q/M byte.bit addressing', example: '%I0.0, %Q0.1, %MW10' }, ['Requires IEC timer instance DB semantics and SCL export (.scl) verification.']),
  notImplemented('ROCKWELL', 'Rockwell / Allen-Bradley (Studio 5000)', 'Rockwell Automation', { description: 'Tag-based; module I/O as Local:slot:I.Data.bit', example: 'Local:1:I.Data.0' }, ['Rockwell TON/RTO/CTU use TIMER/COUNTER structures with different semantics from IEC; L5X export requires verification.']),
  notImplemented('MITSUBISHI', 'Mitsubishi (GX Works)', 'Mitsubishi Electric', { description: 'X/Y/M devices, octal or hexadecimal numbering per series', example: 'X0, Y10, M100' }, []),
  notImplemented('SCHNEIDER', 'Schneider Electric (EcoStruxure Control Expert / Machine Expert)', 'Schneider Electric', { description: 'IEC addressing %I/%Q with module topology', example: '%I0.1.0, %Q0.2.3' }, []),
  notImplemented('OMRON', 'Omron (Sysmac Studio)', 'Omron', { description: 'Variable-based; physical I/O via device variables', example: 'J01_Ch1_In00' }, []),
];

export function getAdapter(id: string): CompilerAdapter {
  return ADAPTERS.find((a) => a.id === id) ?? IecCompiler;
}

/** Assign sequential IEC addresses to tags that have none, per signal class. */
export function autoAssignIecAddresses(tags: Tag[]): Tag[] {
  const used = new Set(tags.map((t) => t.address?.toUpperCase()).filter(Boolean));
  const counters = { IX: 0, QX: 0, IW: 0, ID: 0, QW: 0, QD: 0, MX: 0, MW: 0, MD: 0 };
  const next = (area: keyof typeof counters): string => {
    for (;;) {
      const n = counters[area]++;
      let addr: string;
      if (area.endsWith('X')) addr = `%${area}${Math.floor(n / 8)}.${n % 8}`;
      else if (area.endsWith('W')) addr = `%${area}${n * 2}`;
      else addr = `%${area}${n * 4}`;
      if (!used.has(addr)) {
        used.add(addr);
        return addr;
      }
    }
  };
  return tags.map((t) => {
    if (t.address) return t;
    const isFb = ['TON', 'TOF', 'TP', 'CTU', 'CTD', 'CTUD', 'R_TRIG', 'F_TRIG'].includes(t.dataType);
    if (isFb || t.dataType === 'TIME') return t;
    const p = t.direction === 'INPUT' ? 'I' : t.direction === 'OUTPUT' ? 'Q' : 'M';
    const s = t.dataType === 'BOOL' ? 'X' : t.dataType === 'INT' || t.dataType === 'WORD' ? 'W' : 'D';
    const key = `${p}${s}` as keyof typeof counters;
    if (!(key in counters)) return t;
    return { ...t, address: next(key) };
  });
}
