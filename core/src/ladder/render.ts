/**
 * Ladder Logic layout and SVG renderer.
 *
 * Draws IEC 61131-3 ladder notation: left and right power rails, rungs, contacts
 * (--| |--, --|/|--, --|P|--, --|N|--), coils (( ), (/), (S), (R)), parallel branches,
 * and function-block boxes (TON/TOF/TP, CTU/CTD, comparison, arithmetic).
 *
 * Every drawn instruction carries data-id = IR element id, so the editor maps
 * clicks back to the IR. The same SVG string is used on screen and in exports.
 */
import type { LogicNode, OutputElement, PlcProject, Rung } from '../ir/schema';
import { formatTime } from '../codegen/st';
import type { SimState } from '../simulator/simulator';

const ROW = 72; // row height
const MID = 38; // wire offset within a row
const CONTACT_W = 104;
const CMP_W = 128;
const CMP_H = 84;
const BOX_W = 150;
const BOX_H = 104;
const COIL_W = 112;
const PAD = 18;
const RAIL_X = 40;
const LOGIC_X = RAIL_X + 22;
const COMMENT_H = 26;
const RUNG_GAP = 18;
const CHAR_W = 6.9; // average glyph width of 10.5px labels

/** Cell widths grow with their labels so long tag names never overlap. */
const contactW = (tag: string) => Math.max(CONTACT_W, Math.ceil(tag.length * CHAR_W + 22));
const coilW = (tag: string) => Math.max(COIL_W, Math.ceil(tag.length * CHAR_W + 26));
const operandText = (o: { kind: 'tag'; tag: string } | { kind: 'const'; value: number }) => (o.kind === 'tag' ? o.tag : String(o.value));

export interface RenderOptions {
  sim?: SimState | null;
  selectedId?: string | null;
  highlightTags?: string[];
  /** Include rung comments. */
  comments?: boolean;
  /** Title block for exports. */
  title?: string;
  subtitle?: string;
  /** Interactive affordances (cursor, hover targets). */
  interactive?: boolean;
}

interface Ctx {
  o: RenderOptions;
  parts: string[];
  powered: (id: string) => boolean;
}

const COLORS = {
  wire: '#202124',
  live: '#16A34A',
  text: '#202124',
  muted: '#6B7280',
  select: '#2563EB',
  box: '#FFFFFF',
  hl: '#FEF3C7',
  rail: '#202124',
};

function esc(s: string): string {
  return s.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;').replace(/"/g, '&quot;');
}

function measure(n: LogicNode): { w: number; h: number } {
  switch (n.kind) {
    case 'contact':
      return { w: contactW(n.tag), h: ROW };
    case 'compare':
      return { w: Math.max(CMP_W, Math.ceil(Math.max(operandText(n.a).length, operandText(n.b).length) * 6.6 + 48)), h: Math.max(ROW, CMP_H + 8) };
    case 'series': {
      const m = n.items.map(measure);
      return { w: m.reduce((a, b) => a + b.w, 0), h: Math.max(...m.map((x) => x.h)) };
    }
    case 'parallel': {
      const m = n.branches.map(measure);
      return { w: Math.max(...m.map((x) => x.w)) + PAD * 2, h: m.reduce((a, b) => a + b.h, 0) };
    }
  }
}

function outSize(o: OutputElement): { w: number; h: number } {
  return o.kind === 'coil' ? { w: coilW(o.tag), h: ROW } : { w: BOX_W + 40, h: BOX_H + 30 };
}

function wire(ctx: Ctx, x1: number, y1: number, x2: number, y2: number, live: boolean) {
  if (x1 === x2 && y1 === y2) return;
  ctx.parts.push(`<line x1="${x1}" y1="${y1}" x2="${x2}" y2="${y2}" stroke="${live ? COLORS.live : COLORS.wire}" stroke-width="${live ? 2.5 : 1.5}"/>`);
}

function label(ctx: Ctx, x: number, y: number, text: string, opts: { size?: number; anchor?: string; color?: string; weight?: number; hl?: boolean } = {}) {
  const size = opts.size ?? 11;
  if (opts.hl) {
    const w = text.length * size * 0.62 + 6;
    const x0 = opts.anchor === 'middle' ? x - w / 2 : opts.anchor === 'end' ? x - w : x - 3;
    ctx.parts.push(`<rect x="${x0}" y="${y - size}" width="${w}" height="${size + 5}" fill="${COLORS.hl}" rx="2"/>`);
  }
  ctx.parts.push(
    `<text x="${x}" y="${y}" font-family="Inter, Arial, Helvetica, sans-serif" font-size="${size}" fill="${opts.color ?? COLORS.text}" text-anchor="${opts.anchor ?? 'start'}"${opts.weight ? ` font-weight="${opts.weight}"` : ''}>${esc(text)}</text>`,
  );
}

function isHl(ctx: Ctx, tag: string | undefined): boolean {
  if (!tag || !ctx.o.highlightTags?.length) return false;
  const base = tag.split('.')[0].toUpperCase();
  return ctx.o.highlightTags.some((h) => h && base.includes(h.toUpperCase()));
}

function hit(ctx: Ctx, id: string, x: number, y: number, w: number, h: number) {
  const sel = ctx.o.selectedId === id;
  ctx.parts.push(
    `<rect data-id="${esc(id)}" x="${x + 2}" y="${y + 2}" width="${w - 4}" height="${h - 4}" rx="4" fill="${sel ? 'rgba(37,99,235,0.08)' : 'transparent'}" stroke="${sel ? COLORS.select : 'none'}" stroke-width="1.5"${ctx.o.interactive ? ' style="cursor:pointer" class="lv-hit"' : ''}/>`,
  );
}

/** Draws node at (x, y). `inLive` = power present at its left side. Returns power at its right side. */
function drawLogic(ctx: Ctx, n: LogicNode, x: number, y: number, inLive: boolean): boolean {
  const wy = y + MID;
  switch (n.kind) {
    case 'contact': {
      const live = ctx.powered(n.id);
      const cw = contactW(n.tag);
      const cx = x + cw / 2;
      wire(ctx, x, wy, cx - 9, wy, inLive);
      wire(ctx, cx + 9, wy, x + cw, wy, live);
      const conducts = ctx.o.sim ? ctx.o.sim.elements[n.id]?.conducts : false;
      const col = ctx.o.sim && conducts ? COLORS.live : COLORS.wire;
      ctx.parts.push(`<line x1="${cx - 9}" y1="${wy - 13}" x2="${cx - 9}" y2="${wy + 13}" stroke="${col}" stroke-width="2.2"/>`);
      ctx.parts.push(`<line x1="${cx + 9}" y1="${wy - 13}" x2="${cx + 9}" y2="${wy + 13}" stroke="${col}" stroke-width="2.2"/>`);
      if (n.variant === 'NC') ctx.parts.push(`<line x1="${cx - 12}" y1="${wy + 12}" x2="${cx + 12}" y2="${wy - 12}" stroke="${col}" stroke-width="1.6"/>`);
      if (n.variant === 'P' || n.variant === 'N') label(ctx, cx, wy + 4, n.variant, { size: 11, anchor: 'middle', weight: 600, color: col });
      label(ctx, cx, y + 16, n.tag, { anchor: 'middle', size: 10.5, weight: 500, hl: isHl(ctx, n.tag) });
      hit(ctx, n.id, x, y, cw, ROW);
      return live;
    }
    case 'compare': {
      const live = ctx.powered(n.id);
      const bx = x + 14;
      const cmpW = measure(n).w;
      const bw = cmpW - 28;
      const by = y + 8;
      wire(ctx, x, wy, bx, wy, inLive);
      wire(ctx, bx + bw, wy, x + cmpW, wy, live);
      const sym = { EQ: '=', NE: '<>', GT: '>', GE: '>=', LT: '<', LE: '<=' }[n.op];
      ctx.parts.push(`<rect x="${bx}" y="${by}" width="${bw}" height="${CMP_H - 8}" fill="${COLORS.box}" stroke="${live ? COLORS.live : COLORS.wire}" stroke-width="1.5"/>`);
      label(ctx, bx + bw / 2, by + 15, n.op === 'EQ' ? 'EQ' : n.op, { anchor: 'middle', weight: 600, size: 11 });
      const opText = (o: typeof n.a) => (o.kind === 'tag' ? o.tag : String(o.value));
      label(ctx, bx + bw / 2, by + 36, opText(n.a), { anchor: 'middle', size: 10, hl: n.a.kind === 'tag' && isHl(ctx, n.a.tag) });
      label(ctx, bx + bw / 2, by + 52, sym, { anchor: 'middle', size: 12, weight: 600 });
      label(ctx, bx + bw / 2, by + 68, opText(n.b), { anchor: 'middle', size: 10, hl: n.b.kind === 'tag' && isHl(ctx, n.b.tag) });
      hit(ctx, n.id, x, y, cmpW, CMP_H + 8);
      return live;
    }
    case 'series': {
      let cx = x;
      let live = inLive;
      const h = measure(n).h;
      for (const item of n.items) {
        live = drawLogic(ctx, item, cx, y, live);
        cx += measure(item).w;
      }
      void h;
      return live;
    }
    case 'parallel': {
      const size = measure(n);
      const innerW = size.w - PAD * 2;
      const live = ctx.powered(n.id);
      let by = y;
      const ys: number[] = [];
      for (const b of n.branches) {
        const bm = measure(b);
        const bwy = by + MID;
        ys.push(bwy);
        wire(ctx, x, bwy, x + PAD, bwy, inLive);
        const out = drawLogic(ctx, b, x + PAD, by, inLive);
        wire(ctx, x + PAD + bm.w, bwy, x + PAD + innerW, bwy, out);
        wire(ctx, x + PAD + innerW, bwy, x + size.w, bwy, out);
        by += bm.h;
      }
      wire(ctx, x, ys[0], x, ys[ys.length - 1], inLive);
      wire(ctx, x + size.w, ys[0], x + size.w, ys[ys.length - 1], live);
      return live;
    }
  }
}

function drawOutput(ctx: Ctx, o: OutputElement, x: number, y: number, w: number, live: boolean) {
  const wy = y + MID;
  if (o.kind === 'coil') {
    const ow = coilW(o.tag);
    const cx = x + w - ow / 2;
    wire(ctx, x, wy, cx - 13, wy, live);
    const on = ctx.o.sim ? Boolean(ctx.o.sim.values[o.tag]) : false;
    const col = on ? COLORS.live : COLORS.wire;
    ctx.parts.push(`<path d="M ${cx - 7} ${wy - 14} A 16 16 0 0 0 ${cx - 7} ${wy + 14}" fill="none" stroke="${col}" stroke-width="2.2"/>`);
    ctx.parts.push(`<path d="M ${cx + 7} ${wy - 14} A 16 16 0 0 1 ${cx + 7} ${wy + 14}" fill="none" stroke="${col}" stroke-width="2.2"/>`);
    const letter = { OUT: '', NEG: '/', SET: 'S', RESET: 'R' }[o.variant];
    if (letter === '/') ctx.parts.push(`<line x1="${cx - 6}" y1="${wy + 10}" x2="${cx + 6}" y2="${wy - 10}" stroke="${col}" stroke-width="1.6"/>`);
    else if (letter) label(ctx, cx, wy + 4, letter, { anchor: 'middle', weight: 600, color: col });
    wire(ctx, cx + 13, wy, x + w, wy, false);
    label(ctx, cx, y + 16, o.tag, { anchor: 'middle', size: 10.5, weight: 500, hl: isHl(ctx, o.tag) });
    hit(ctx, o.id, x + w - ow, y, ow, ROW);
    return;
  }
  // Function block box.
  const bx = x + w - BOX_W - 20;
  const by = y + 22;
  const done = ctx.o.sim
    ? o.kind === 'timer'
      ? ctx.o.sim.timers[o.instance]?.Q
      : o.kind === 'counter'
        ? ctx.o.sim.counters[o.instance]?.Q
        : live
    : false;
  wire(ctx, x, wy, bx, wy, live);
  wire(ctx, bx + BOX_W, wy, x + w, wy, false);
  ctx.parts.push(`<rect x="${bx}" y="${by}" width="${BOX_W}" height="${BOX_H}" fill="${COLORS.box}" stroke="${done ? COLORS.live : COLORS.wire}" stroke-width="1.6"/>`);
  const title = o.kind === 'timer' ? o.timerType : o.kind === 'counter' ? o.counterType : o.op;
  const instance = o.kind === 'timer' || o.kind === 'counter' ? o.instance : o.out;
  label(ctx, bx + BOX_W / 2, by - 6, instance, { anchor: 'middle', size: 10.5, weight: 500, hl: isHl(ctx, instance) });
  label(ctx, bx + BOX_W / 2, by + 15, title, { anchor: 'middle', weight: 700, size: 11.5 });
  const pinL = (yy: number, t: string) => label(ctx, bx + 6, yy, t, { size: 9.5, color: COLORS.muted });
  const pinR = (yy: number, t: string) => label(ctx, bx + BOX_W - 6, yy, t, { size: 9.5, color: COLORS.muted, anchor: 'end' });
  if (o.kind === 'timer') {
    const st = ctx.o.sim?.timers[o.instance];
    pinL(wy, 'IN');
    pinR(wy, 'Q');
    pinL(by + 62, `PT ${formatTime(o.presetMs)}`);
    pinR(by + 84, st ? `ET ${formatTime(Math.round(st.ET))}` : 'ET');
  } else if (o.kind === 'counter') {
    const st = ctx.o.sim?.counters[o.instance];
    pinL(wy, o.counterType === 'CTU' ? 'CU' : 'CD');
    pinR(wy, 'Q');
    pinL(by + 62, `${o.counterType === 'CTU' ? 'R' : 'LD'}  ${o.resetTag ?? 'FALSE'}`);
    pinL(by + 84, `PV ${o.preset}`);
    pinR(by + 84, st ? `CV ${st.CV}` : 'CV');
  } else {
    const opd = (x2: typeof o.in1 | undefined) => (!x2 ? '' : x2.kind === 'tag' ? x2.tag : String(x2.value));
    pinL(wy, 'EN');
    pinL(by + 58, `IN1 ${opd(o.in1)}`);
    if (o.op !== 'MOVE') pinL(by + 74, `IN2 ${opd(o.in2)}`);
    pinR(by + 92, `OUT ${o.out}`);
  }
  hit(ctx, o.id, bx - 4, by - 18, BOX_W + 8, BOX_H + 22);
}

export interface LadderLayoutInfo {
  width: number;
  height: number;
  rungs: Array<{ id: string; y: number; height: number }>;
}

function rungMetrics(r: Rung) {
  const lm = r.logic ? measure(r.logic) : { w: 0, h: ROW };
  const outs = r.outputs.map(outSize);
  const outW = outs.length ? Math.max(...outs.map((o) => o.w)) : COIL_W;
  const outH = outs.length ? outs.reduce((a, b) => a + b.h, 0) : ROW;
  return { lm, outW, outH, height: Math.max(lm.h, outH) };
}

/** Render a whole project (first program) as a standalone SVG document. */
export function renderLadderSvg(ir: PlcProject, opts: RenderOptions = {}, programIndex = 0): { svg: string; layout: LadderLayoutInfo } {
  const program = ir.programs[programIndex];
  const rungs = program?.rungs ?? [];
  const metrics = rungs.map(rungMetrics);
  const maxLogic = Math.max(240, ...metrics.map((m) => m.lm.w));
  const maxOut = Math.max(COIL_W, ...metrics.map((m) => m.outW));
  const outX = LOGIC_X + maxLogic + 36;
  const rightRail = outX + maxOut + 14;
  const width = rightRail + 40;
  const titleH = opts.title ? 54 : 12;

  const sim = opts.sim ?? null;
  const ctx: Ctx = { o: opts, parts: [], powered: (id) => (sim ? Boolean(sim.elements[id]?.powered) : false) };
  const info: LadderLayoutInfo = { width, height: 0, rungs: [] };

  let y = titleH;
  if (opts.title) {
    label(ctx, 20, 26, opts.title, { size: 15, weight: 600 });
    if (opts.subtitle) label(ctx, 20, 44, opts.subtitle, { size: 10.5, color: COLORS.muted });
  }
  const railTop = y;
  rungs.forEach((r, i) => {
    const m = metrics[i];
    const showComment = opts.comments !== false && !!r.comment;
    const top = y;
    if (showComment) {
      const maxChars = Math.max(40, Math.floor((rightRail - LOGIC_X - 16) / 6.4));
      const c = r.comment!.length > maxChars ? r.comment!.slice(0, maxChars - 1) + '…' : r.comment!;
      label(ctx, LOGIC_X, y + 16, c, { size: 10.5, color: COLORS.muted });
      y += COMMENT_H;
    }
    const live = sim ? Boolean(sim.rungPower[r.id]) : false;
    // Rung number.
    label(ctx, RAIL_X - 10, y + MID + 4, String(i + 1).padStart(3, '0'), { size: 10, anchor: 'end', color: COLORS.muted });
    const wy = y + MID;
    wire(ctx, RAIL_X, wy, LOGIC_X, wy, !!sim);
    let endLive: boolean;
    if (r.logic) {
      endLive = drawLogic(ctx, r.logic, LOGIC_X, y, !!sim);
      wire(ctx, LOGIC_X + m.lm.w, wy, outX, wy, live);
    } else {
      endLive = !!sim;
      wire(ctx, LOGIC_X, wy, outX, wy, endLive);
    }
    void endLive;
    // Outputs in parallel at the right rail.
    let oy = y;
    const outYs: number[] = [];
    r.outputs.forEach((o) => {
      const sz = outSize(o);
      outYs.push(oy + MID);
      if (oy !== y) wire(ctx, outX, oy + MID, outX, oy + MID, live);
      drawOutput(ctx, o, outX, oy, rightRail - outX, live);
      oy += sz.h;
    });
    if (outYs.length > 1) wire(ctx, outX, outYs[0], outX, outYs[outYs.length - 1], live);
    if (r.outputs.length === 0) {
      label(ctx, outX + 10, wy - 6, 'no output', { size: 10, color: '#DC2626' });
      wire(ctx, outX, wy, rightRail, wy, false);
    }
    // Rung selection target (whole rung background).
    ctx.parts.push(
      `<rect data-rung="${esc(r.id)}" x="${RAIL_X - 34}" y="${top}" width="30" height="${y - top + m.height}" fill="${opts.selectedId === r.id ? 'rgba(37,99,235,0.10)' : 'transparent'}"${opts.interactive ? ' style="cursor:pointer"' : ''}/>`,
    );
    info.rungs.push({ id: r.id, y: top, height: y - top + m.height });
    y += m.height + RUNG_GAP;
  });
  // END rung.
  label(ctx, (RAIL_X + rightRail) / 2, y + 22, 'END', { anchor: 'middle', size: 10.5, color: COLORS.muted, weight: 600 });
  wire(ctx, RAIL_X, y + 18, (RAIL_X + rightRail) / 2 - 20, y + 18, false);
  wire(ctx, (RAIL_X + rightRail) / 2 + 20, y + 18, rightRail, y + 18, false);
  y += 36;
  const railCol = sim ? COLORS.live : COLORS.rail;
  ctx.parts.unshift(
    `<line x1="${RAIL_X}" y1="${railTop}" x2="${RAIL_X}" y2="${y}" stroke="${railCol}" stroke-width="3"/>`,
    `<line x1="${rightRail}" y1="${railTop}" x2="${rightRail}" y2="${y}" stroke="${COLORS.rail}" stroke-width="3"/>`,
  );
  const height = y + 10;
  info.height = height;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="${width}" height="${height}" viewBox="0 0 ${width} ${height}"><rect width="100%" height="100%" fill="#FFFFFF"/>${ctx.parts.join('')}</svg>`;
  return { svg, layout: info };
}
