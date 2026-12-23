/**
 * Export of engineering files. Every file is produced from the project's actual IR,
 * code and validation results; nothing is a placeholder.
 */
import PDFDocument from 'pdfkit';
import SVGtoPDF from 'svg-to-pdfkit';
import { Resvg } from '@resvg/resvg-js';
import {
  renderLadderSvg,
  generateStructuredText,
  validateProject,
  irHash,
  getAdapter,
  INSTRUCTION_REGISTRY,
  type PlcProject,
  type ValidationResult,
} from '@plc/core';
import { APP_VERSION } from '../config';
import type { ProjectDto } from './project.service';
import { MANUAL_CODE_BANNER } from './project.service';

export interface ExportContext {
  ir: PlcProject;
  project: Partial<ProjectDto> | null;
  stCode: string;
  stManual: boolean;
  validation: ValidationResult;
  generatedAt: Date;
}

const PLATFORM_LABEL = (ctx: ExportContext) => {
  const a = getAdapter(ctx.ir.target);
  const vendor = [ctx.project?.plcManufacturer, ctx.project?.plcModel].filter(Boolean).join(' ');
  return `${a.name}${vendor && vendor !== 'Generic' ? ` · configured hardware: ${vendor}` : ''}`;
};

const STATUS_LABEL: Record<ValidationResult['status'], string> = { valid: 'Valid', warning: 'Valid with warnings', error: 'Errors present' };

export function buildContext(ir: PlcProject, project: Partial<ProjectDto> | null): ExportContext {
  const stManual = !!project?.stManual && !!project?.stCode;
  const stCode = stManual ? project!.stCode! : generateStructuredText(ir).code;
  return {
    ir,
    project,
    stCode,
    stManual,
    validation: validateProject(ir, { stCode, stManual }),
    generatedAt: new Date(),
  };
}

function subtitle(ctx: ExportContext): string {
  const program = ctx.ir.programs[0]?.name ?? 'MAIN';
  return `${PLATFORM_LABEL(ctx)} · Program ${program} · Generated ${ctx.generatedAt.toISOString().slice(0, 19).replace('T', ' ')} UTC · Validation: ${STATUS_LABEL[ctx.validation.status]} (${ctx.validation.counts.error} errors, ${ctx.validation.counts.warning} warnings) · IR ${irHash(ctx.ir)}`;
}

// ---------------------------------------------------------------- text formats
export function exportSt(ctx: ExportContext): string {
  if (!ctx.stManual) return ctx.stCode;
  const code = ctx.stCode.startsWith(MANUAL_CODE_BANNER) ? ctx.stCode : `${MANUAL_CODE_BANNER}\n${ctx.stCode}`;
  return `(* Exported ${ctx.generatedAt.toISOString()} – project ${ctx.ir.projectName} – validation: ${STATUS_LABEL[ctx.validation.status]} *)\n${code}`;
}

export function exportSvg(ctx: ExportContext): string {
  return renderLadderSvg(ctx.ir, { title: `${ctx.ir.projectName} – Ladder Logic`, subtitle: subtitle(ctx), comments: true }).svg;
}

export function exportPng(ctx: ExportContext): Buffer {
  const { svg, layout } = renderLadderSvg(ctx.ir, { title: `${ctx.ir.projectName} – Ladder Logic`, subtitle: subtitle(ctx), comments: true });
  const zoom = Math.max(0.5, Math.min(2, 4000 / layout.width, 16000 / layout.height));
  const resvg = new Resvg(svg, {
    fitTo: { mode: 'zoom', value: zoom },
    background: '#ffffff',
    font: { loadSystemFonts: true, defaultFontFamily: 'Arial' },
  });
  return resvg.render().asPng();
}

export function exportJson(ctx: ExportContext): string {
  return JSON.stringify(
    {
      format: 'plc-voicelogic-ir',
      formatVersion: ctx.ir.schemaVersion,
      exportedAt: ctx.generatedAt.toISOString(),
      application: `PLC VoiceLogic ${APP_VERSION}`,
      project: {
        name: ctx.ir.projectName,
        machine: ctx.ir.machineName ?? null,
        platform: PLATFORM_LABEL(ctx),
        standard: ctx.ir.standard,
        originalInstruction: ctx.project?.originalInstruction ?? null,
      },
      irHash: irHash(ctx.ir),
      validation: { status: ctx.validation.status, counts: ctx.validation.counts, messages: ctx.validation.messages },
      structuredTextManuallyModified: ctx.stManual,
      ir: ctx.ir,
    },
    null,
    2,
  );
}

function csvCell(v: unknown): string {
  const s = v === undefined || v === null ? '' : String(v);
  // Neutralise spreadsheet formula injection and quote per RFC 4180.
  const safe = /^[=+\-@\t\r]/.test(s) ? `'${s}` : s;
  return /[",\n\r]/.test(safe) ? `"${safe.replace(/"/g, '""')}"` : safe;
}

export function exportCsv(ctx: ExportContext): string {
  const rows: unknown[][] = [
    ['# PLC VoiceLogic I/O list'],
    ['# Project', ctx.ir.projectName],
    ['# Platform', PLATFORM_LABEL(ctx)],
    ['# Program', ctx.ir.programs[0]?.name ?? 'MAIN'],
    ['# Generated', ctx.generatedAt.toISOString()],
    ['# Validation', `${STATUS_LABEL[ctx.validation.status]} (${ctx.validation.counts.error} errors, ${ctx.validation.counts.warning} warnings)`],
    [],
    ['Tag', 'Direction', 'Signal class', 'Data type', 'Address', 'Hardware module', 'Channel', 'Device type', 'Description', 'Safety related'],
  ];
  const order = { INPUT: 0, OUTPUT: 1, INTERNAL: 2 } as const;
  for (const t of [...ctx.ir.tags].sort((a, b) => order[a.direction] - order[b.direction] || a.name.localeCompare(b.name))) {
    rows.push([t.name, t.direction, t.ioKind ?? '', t.dataType, t.address ?? '', t.hardwareModule ?? '', t.channel ?? '', t.deviceType ?? '', t.description ?? '', t.safetyRelated ? 'yes' : '']);
  }
  return rows.map((r) => r.map(csvCell).join(',')).join('\r\n') + '\r\n';
}

// ---------------------------------------------------------------- PDF helpers
function collect(doc: PDFKit.PDFDocument): Promise<Buffer> {
  return new Promise((resolve, reject) => {
    const chunks: Buffer[] = [];
    doc.on('data', (c: Buffer) => chunks.push(c));
    doc.on('end', () => resolve(Buffer.concat(chunks)));
    doc.on('error', reject);
  });
}

const C = { text: '#202124', muted: '#6B7280', border: '#E5E7EB', blue: '#2563EB', error: '#DC2626', warning: '#D97706', ok: '#16A34A', bg: '#F8F9FA' };

/** Draw the ladder SVG across as many pages as needed, breaking between rungs. */
function drawLadderPages(doc: PDFKit.PDFDocument, ctx: ExportContext, opts: { firstOnCurrentPage: boolean; heading?: string }) {
  const { svg, layout } = renderLadderSvg(ctx.ir, { comments: true });
  const pageOpts = { size: 'A4', layout: 'landscape' as const, margin: 36 };
  if (!opts.firstOnCurrentPage) doc.addPage(pageOpts);
  const left = doc.page.margins.left;
  const contentW = doc.page.width - doc.page.margins.left - doc.page.margins.right;
  const scale = Math.min(1, contentW / layout.width);
  let start = 0;
  let first = true;
  while (start < layout.height - 1) {
    if (!first) doc.addPage(pageOpts);
    let top = doc.page.margins.top;
    if (first && opts.heading) {
      doc.font('Helvetica-Bold').fontSize(13).fillColor(C.text).text(opts.heading, left, top);
      doc.font('Helvetica').fontSize(8).fillColor(C.muted).text(subtitle(ctx), left, top + 18, { width: contentW });
      top += 44;
    }
    const availH = doc.page.height - top - doc.page.margins.bottom - 14;
    const svgH = availH / scale;
    // Break on the last rung boundary that fits on the page.
    let end = start + svgH;
    const fitting = layout.rungs.filter((r) => r.y + r.height <= start + svgH && r.y + r.height > start).map((r) => r.y + r.height + 9);
    if (end < layout.height && fitting.length) end = Math.max(...fitting);
    end = Math.min(end, layout.height);
    doc.save();
    doc.rect(left, top, contentW, (end - start) * scale).clip();
    SVGtoPDF(doc, svg, left, top - start * scale, { width: layout.width * scale, height: layout.height * scale, assumePt: true, preserveAspectRatio: 'xMinYMin meet' });
    doc.restore();
    start = end;
    first = false;
  }
}

function footer(doc: PDFKit.PDFDocument, ctx: ExportContext) {
  const range = doc.bufferedPageRange();
  for (let i = range.start; i < range.start + range.count; i++) {
    doc.switchToPage(i);
    const y = doc.page.height - 26;
    const bottom = doc.page.margins.bottom;
    doc.page.margins.bottom = 0;
    doc.font('Helvetica').fontSize(7.5).fillColor(C.muted);
    doc.text(`${ctx.ir.projectName} · PLC VoiceLogic ${APP_VERSION} · generated offline · not safety-rated`, doc.page.margins.left, y, { lineBreak: false });
    doc.text(`Page ${i + 1} of ${range.count}`, doc.page.width - doc.page.margins.right - 80, y, { width: 80, align: 'right', lineBreak: false });
    doc.page.margins.bottom = bottom;
  }
}

export async function exportLadderPdf(ctx: ExportContext): Promise<Buffer> {
  const doc = new PDFDocument({ size: 'A4', layout: 'landscape', margin: 36, bufferPages: true, info: { Title: `${ctx.ir.projectName} – Ladder Logic`, Creator: `PLC VoiceLogic ${APP_VERSION}` } });
  const out = collect(doc);
  drawLadderPages(doc, ctx, { firstOnCurrentPage: true, heading: `${ctx.ir.projectName} – Ladder Logic` });
  footer(doc, ctx);
  doc.end();
  return out;
}

// ---------------------------------------------------------------- engineering report
export async function exportReportPdf(ctx: ExportContext, extras: { decisions?: Array<{ rule: string; detail: string; sentenceIndex?: number }> } = {}): Promise<Buffer> {
  const doc = new PDFDocument({ size: 'A4', margin: 50, bufferPages: true, info: { Title: `${ctx.ir.projectName} – Engineering Report`, Creator: `PLC VoiceLogic ${APP_VERSION}` } });
  const out = collect(doc);
  const L = 50;
  const W = doc.page.width - 100;
  const ensure = (h: number) => {
    if (doc.y + h > doc.page.height - doc.page.margins.bottom - 10) doc.addPage({ size: 'A4', margin: 50 });
  };
  const h1 = (t: string) => {
    ensure(40);
    doc.moveDown(0.6).font('Helvetica-Bold').fontSize(14).fillColor(C.text).text(t, L);
    doc.moveTo(L, doc.y + 3).lineTo(L + W, doc.y + 3).strokeColor(C.border).lineWidth(1).stroke();
    doc.moveDown(0.7);
  };
  const para = (t: string, o: { color?: string; size?: number; font?: string } = {}) => {
    doc.font(o.font ?? 'Helvetica').fontSize(o.size ?? 9.5).fillColor(o.color ?? C.text).text(t, L, doc.y, { width: W });
  };
  const kv = (rows: Array<[string, string]>) => {
    for (const [k, v] of rows) {
      ensure(16);
      const y = doc.y;
      doc.font('Helvetica').fontSize(9).fillColor(C.muted).text(k, L, y, { width: 130 });
      doc.font('Helvetica').fontSize(9).fillColor(C.text).text(v || '—', L + 135, y, { width: W - 135 });
      doc.moveDown(0.25);
    }
  };
  const table = (headers: string[], widths: number[], rows: string[][], colorCol?: (r: string[]) => string | null) => {
    const drawHeader = () => {
      const y = doc.y;
      doc.rect(L, y, W, 16).fill(C.bg);
      let x = L;
      doc.font('Helvetica-Bold').fontSize(8).fillColor(C.text);
      headers.forEach((h, i) => {
        doc.text(h, x + 4, y + 4, { width: widths[i] - 8, lineBreak: false });
        x += widths[i];
      });
      doc.y = y + 18;
    };
    drawHeader();
    for (const r of rows) {
      doc.font('Helvetica').fontSize(8);
      const hgt = Math.max(...r.map((c, i) => doc.heightOfString(c || '—', { width: widths[i] - 8 }))) + 6;
      if (doc.y + hgt > doc.page.height - doc.page.margins.bottom - 10) {
        doc.addPage({ size: 'A4', margin: 50 });
        drawHeader();
      }
      const y = doc.y;
      let x = L;
      r.forEach((c, i) => {
        const col = i === 0 && colorCol ? colorCol(r) : null;
        doc.font(i === 0 ? 'Helvetica-Bold' : 'Helvetica').fontSize(8).fillColor(col ?? C.text).text(c || '—', x + 4, y + 3, { width: widths[i] - 8 });
        x += widths[i];
      });
      doc.moveTo(L, y + hgt).lineTo(L + W, y + hgt).strokeColor(C.border).lineWidth(0.5).stroke();
      doc.y = y + hgt + 1;
    }
    doc.moveDown(0.5);
  };

  // Title page block.
  doc.font('Helvetica-Bold').fontSize(20).fillColor(C.text).text(ctx.ir.projectName, L, 70, { width: W });
  doc.font('Helvetica').fontSize(11).fillColor(C.muted).text('PLC Engineering Report – generated Ladder Logic and Structured Text', L, doc.y + 4);
  doc.moveDown(1.2);
  const vs = ctx.validation;
  const statusColor = vs.status === 'valid' ? C.ok : vs.status === 'warning' ? C.warning : C.error;
  kv([
    ['Machine', ctx.ir.machineName ?? ctx.project?.machineName ?? ''],
    ['Description', ctx.project?.description ?? ''],
    ['PLC platform', PLATFORM_LABEL(ctx)],
    ['Programming standard', 'IEC 61131-3 (Ladder Diagram / Structured Text)'],
    ['Program', `${ctx.ir.programs[0]?.name ?? 'MAIN'} (task ${ctx.ir.programs[0]?.task.name ?? ''}, ${ctx.ir.programs[0]?.task.type ?? ''}${ctx.ir.programs[0]?.task.intervalMs ? ` ${ctx.ir.programs[0].task.intervalMs} ms` : ''})`],
    ['Generated', `${ctx.generatedAt.toISOString().slice(0, 19).replace('T', ' ')} UTC`],
    ['IR hash', irHash(ctx.ir)],
    ['Structured Text', ctx.stManual ? 'MANUALLY MODIFIED – not regenerated from the diagram' : 'Generated from the validated intermediate representation'],
  ]);
  ensure(20);
  const y0 = doc.y + 4;
  doc.font('Helvetica').fontSize(9).fillColor(C.muted).text('Validation status', L, y0, { width: 130 });
  doc.font('Helvetica-Bold').fontSize(9).fillColor(statusColor).text(`${STATUS_LABEL[vs.status]} – ${vs.counts.error} errors, ${vs.counts.warning} warnings, ${vs.counts.info} notes`, L + 135, y0);
  doc.moveDown(1);
  para(
    'Important: this report documents logic generated by deterministic rules from a confirmed instruction. Static validation and simulation do not prove that a machine is safe or behaves correctly in every physical condition. Safety functions (emergency stop, guarding) must be implemented with certified safety-rated hardware and validated by a qualified engineer.',
    { color: C.muted, size: 8.5 },
  );

  h1('1. Machine instruction');
  if (ctx.project?.originalInstruction) {
    para('Confirmed instruction:', { font: 'Helvetica-Bold', size: 9 });
    para(ctx.project.originalInstruction);
    doc.moveDown(0.4);
  }
  if (ctx.project?.transcription && ctx.project.transcription !== ctx.project.originalInstruction) {
    para('Original speech transcription (before review):', { font: 'Helvetica-Bold', size: 9 });
    para(ctx.project.transcription, { color: C.muted });
  }
  if (!ctx.project?.originalInstruction && !ctx.project?.transcription) para('No instruction recorded (logic created in the editor).', { color: C.muted });

  h1('2. I/O list');
  const order = { INPUT: 0, OUTPUT: 1, INTERNAL: 2 } as const;
  table(
    ['Tag', 'Dir.', 'Type', 'Address', 'Module / Ch', 'Description'],
    [120, 52, 48, 60, 70, W - 350],
    [...ctx.ir.tags]
      .sort((a, b) => order[a.direction] - order[b.direction] || a.name.localeCompare(b.name))
      .map((t) => [t.name, t.direction.slice(0, 3), t.dataType, t.address ?? '', [t.hardwareModule, t.channel !== undefined ? `ch ${t.channel}` : ''].filter(Boolean).join(' / '), `${t.description ?? ''}${t.safetyRelated ? ' [safety-related signal]' : ''}`]),
  );

  h1('3. Rung summary');
  table(
    ['Rung', 'Comment', 'Outputs'],
    [40, W - 170, 130],
    (ctx.ir.programs[0]?.rungs ?? []).map((r, i) => [
      String(i + 1),
      r.comment ?? '',
      r.outputs.map((o) => (o.kind === 'coil' ? `${o.variant} ${o.tag}` : o.kind === 'timer' ? `${o.timerType} ${o.instance}` : o.kind === 'counter' ? `${o.counterType} ${o.instance}` : `${o.op} → ${o.out}`)).join(', '),
    ]),
  );

  // Ladder diagram on landscape pages.
  drawLadderPages(doc, ctx, { firstOnCurrentPage: false, heading: '4. Ladder diagram' });

  doc.addPage({ size: 'A4', margin: 50 });
  doc.font('Helvetica-Bold').fontSize(14).fillColor(C.text).text('5. Structured Text', L, 50);
  doc.moveDown(0.5);
  doc.font('Courier').fontSize(7.5).fillColor(C.text);
  for (const line of exportSt(ctx).split('\n')) {
    ensure(10);
    doc.font('Courier').fontSize(7.5).fillColor(C.text).text(line.length ? line : ' ', L, doc.y, { width: W });
  }

  h1('6. Validation results');
  if (vs.messages.length === 0) para('No findings.', { color: C.ok });
  else
    table(
      ['Severity', 'ID / Code', 'Description', 'Rung / Tag', 'Recommended correction'],
      [52, 92, 150, 60, W - 354],
      vs.messages.map((m) => [m.severity.toUpperCase(), `${m.id} ${m.code}`, m.description, [m.rung ? `R${m.rung}` : '', m.tag ?? ''].filter(Boolean).join(' '), m.recommendation]),
      (r) => (r[0] === 'ERROR' ? C.error : r[0] === 'WARNING' ? C.warning : C.muted),
    );

  if (extras.decisions?.length) {
    h1('7. Interpretation decisions');
    para('Rules applied by the deterministic parser and logic engine:', { color: C.muted, size: 8.5 });
    doc.moveDown(0.3);
    table(['Rule', 'Decision'], [90, W - 90], extras.decisions.map((d) => [d.rule, `${d.sentenceIndex !== undefined ? `[sentence ${d.sentenceIndex + 1}] ` : ''}${d.detail}`]));
  }

  h1(`${extras.decisions?.length ? 8 : 7}. Instruction support`);
  const used = new Set<string>();
  for (const r of ctx.ir.programs.flatMap((p) => p.rungs)) {
    r.outputs.forEach((o) => used.add(o.kind === 'coil' ? (o.variant === 'OUT' ? 'COIL' : o.variant === 'NEG' ? 'NCOIL' : o.variant) : o.kind === 'timer' ? o.timerType : o.kind === 'counter' ? o.counterType : o.op));
  }
  para(`Instructions used: ${[...used].sort().join(', ') || 'none'}. All are implemented end to end for the Generic IEC 61131-3 target. Planned (not generated): ${INSTRUCTION_REGISTRY.filter((d) => d.status === 'planned').map((d) => d.id).join(', ')}.`, { size: 8.5 });

  footer(doc, ctx);
  doc.end();
  return out;
}
