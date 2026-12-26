import { useCallback, useRef, useState } from 'react';
import { ZoomIn, ZoomOut, RotateCcw, Download, MoveHorizontal, ShieldCheck, TriangleAlert } from 'lucide-react';

interface Cell {
  x: number;
  y: number;
  width: number;
  height: number;
  lineY: number;
  name: string;
  address: string;
  description: string;
}

interface Pin {
  name: string;
  side: 'left' | 'right';
  y: number;
  wired: boolean;
  value: string;
}

interface Block extends Omit<Cell, 'lineY'> {
  boxX: number;
  boxY: number;
  boxWidth: number;
  boxHeight: number;
  pins: Pin[];
}

type TextRole = 'warning' | 'heading' | 'title' | 'expression' | 'instruction' | 'note';

export type DiagramElement =
  | { type: 'rail'; side: 'left' | 'right'; x: number; y1: number; y2: number }
  | { type: 'wire'; x1: number; y1: number; x2: number; y2: number }
  | { type: 'node'; x: number; y: number }
  | { type: 'rung_label'; x: number; y: number; width: number; height: number; text: string }
  | { type: 'text'; role: TextRole; x: number; y: number; text: string; size: number }
  | ({ type: 'contact'; contactType: 'NO' | 'NC' } & Cell)
  | ({ type: 'coil'; coilType: 'NORMAL' | 'SET' | 'RESET' } & Cell)
  | ({ type: 'timer'; timerType: string } & Block)
  | ({ type: 'counter'; counterType: string } & Block);

export interface DiagramData {
  elements: DiagramElement[];
  rungs: { id: string; number: number; y: number; height: number }[];
  width: number;
  height: number;
  railX: number;
  rightRailX: number;
  /** Something was not understood or withheld. The drawing says so itself, so that an exported picture does as well. */
  incomplete?: boolean;
}

interface Props {
  diagram: DiagramData;
  /** Number of rungs that the server compared with their Boolean equations; all rungs in the diagram passed. */
  checkedRungs?: number;
}

const MIN_ZOOM = 0.2;
const MAX_ZOOM = 3;
const MAX_CANVAS = 16000; // longest side of an image that browsers can still draw

// Shown with every diagram, and part of the picture, so that an exported file carries it as well.
const NOTICE = ['Draft only. A qualified PLC engineer must check and test this before use.', 'Emergency stops need separate safety-rated hardware.'];
const NOTICE_LINE = 16;
const NOTICE_HEIGHT = NOTICE.length * NOTICE_LINE + 16;

// Font sizes and the width of the cells come from the server, which reserves room for a monospace font.
const STYLE = `
  .rail { stroke: #0F172A; stroke-width: 4; }
  .wire { stroke: #334155; stroke-width: 2; }
  .node { fill: #334155; }
  .contact { stroke: #2563EB; stroke-width: 2.5; fill: none; }
  .slash { stroke: #DC2626; stroke-width: 2.5; }
  .coil { stroke: #16A34A; stroke-width: 2.5; fill: none; }
  .box { stroke: #7C3AED; stroke-width: 2; fill: #F5F3FF; }
  text { font-family: 'JetBrains Mono', Consolas, monospace; font-size: 11px; fill: #0F172A; }
  .mid { text-anchor: middle; }
  .end { text-anchor: end; }
  .name { font-weight: 500; }
  .small { font-size: 10px; fill: #64748B; }
  .letter { font-weight: 700; fill: #15803D; }
  .kind { font-weight: 700; fill: #5B21B6; }
  .number { font-size: 12px; font-weight: 700; fill: #475569; }
  .warning { font-family: Inter, Arial, sans-serif; font-weight: 700; fill: #DC2626; }
  .frame { stroke: #DC2626; stroke-width: 4; fill: none; }
  .heading, .title { font-family: Inter, Arial, sans-serif; font-weight: 600; }
  .heading { fill: #64748B; }
  .expression { fill: #1D4ED8; }
  .instruction, .note { font-family: Inter, Arial, sans-serif; fill: #64748B; }
  .instruction { font-style: italic; }
  .notice { font-family: Inter, Arial, sans-serif; font-weight: 600; fill: #B45309; }
`;

function download(blob: Blob, extension: string) {
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = `ladder-diagram-${Date.now()}.${extension}`;
  a.click();
  URL.revokeObjectURL(url);
}

export default function LadderDiagram({ diagram, checkedRungs }: Props) {
  const svgRef = useRef<SVGSVGElement>(null);
  const viewRef = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState(1);
  const height = diagram.height + NOTICE_HEIGHT;

  const zoomBy = useCallback((step: number) => {
    setZoom((z) => Math.min(MAX_ZOOM, Math.max(MIN_ZOOM, z + step)));
  }, []);

  const fitWidth = useCallback(() => {
    const view = viewRef.current;
    if (!view) return;
    const { paddingLeft, paddingRight } = getComputedStyle(view);
    const room = view.clientWidth - parseFloat(paddingLeft) - parseFloat(paddingRight);
    setZoom(Math.min(1, Math.max(MIN_ZOOM, room / diagram.width)));
  }, [diagram]);

  const serialize = useCallback((scale: number) => {
    const clone = svgRef.current!.cloneNode(true) as SVGSVGElement;
    clone.removeAttribute('style');
    clone.setAttribute('width', String(diagram.width * scale));
    clone.setAttribute('height', String(height * scale));
    return new XMLSerializer().serializeToString(clone);
  }, [diagram, height]);

  const exportSVG = useCallback(() => {
    if (svgRef.current) download(new Blob([serialize(1)], { type: 'image/svg+xml' }), 'svg');
  }, [serialize]);

  const exportPNG = useCallback(() => {
    if (!svgRef.current) return;
    const scale = Math.min(2, MAX_CANVAS / diagram.width, MAX_CANVAS / height);
    const img = new Image();
    img.onload = () => {
      const canvas = document.createElement('canvas');
      canvas.width = Math.round(diagram.width * scale);
      canvas.height = Math.round(height * scale);
      canvas.getContext('2d')!.drawImage(img, 0, 0);
      canvas.toBlob((blob) => blob && download(blob, 'png'));
    };
    img.src = 'data:image/svg+xml;base64,' + btoa(unescape(encodeURIComponent(serialize(scale))));
  }, [diagram, height, serialize]);

  if (!diagram.rungs.length) return null;

  const iconButton = 'rounded-lg p-2 text-muted transition hover:bg-bg hover:text-ink';
  const textButton = 'rounded-lg px-2.5 py-1.5 text-xs text-muted transition hover:bg-bg hover:text-ink';
  return (
    <div className="card">
      <div className="flex flex-wrap items-center justify-between gap-2 border-b border-border px-5 py-3">
        <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
          <h2 className="text-sm font-semibold text-ink">Ladder Logic Diagram</h2>
          {diagram.incomplete ? (
            <span className="inline-flex items-center gap-1 rounded-full bg-error/10 px-2 py-0.5 text-xs font-semibold text-error" role="alert">
              <TriangleAlert className="h-3.5 w-3.5" />
              INCOMPLETE: do not use this ladder
            </span>
          ) : checkedRungs !== undefined && checkedRungs > 0 && (
            <span className="inline-flex items-center gap-1 text-xs text-success"
              title="Contacts, branches, coils and blocks were read back from this drawing and compared with the Boolean equations.">
              <ShieldCheck className="h-3.5 w-3.5" />
              {checkedRungs === 1 ? 'The rung matches its Boolean equation' : `All ${checkedRungs} rungs match their Boolean equations`}
            </span>
          )}
        </div>
        <div className="flex items-center gap-1">
          <button onClick={() => zoomBy(-0.2)} className={iconButton} title="Zoom out">
            <ZoomOut className="h-4 w-4" />
          </button>
          <span className="text-xs text-muted tabular-nums w-12 text-center">{Math.round(zoom * 100)}%</span>
          <button onClick={() => zoomBy(0.2)} className={iconButton} title="Zoom in">
            <ZoomIn className="h-4 w-4" />
          </button>
          <button onClick={() => setZoom(1)} className={iconButton} title="Reset zoom">
            <RotateCcw className="h-4 w-4" />
          </button>
          <button onClick={fitWidth} className={iconButton} title="Fit to width">
            <MoveHorizontal className="h-4 w-4" />
          </button>
          <div className="w-px h-5 bg-border mx-1" />
          <button onClick={exportSVG} className={textButton} title="Download SVG">SVG</button>
          <button onClick={exportPNG} className={textButton} title="Download PNG">PNG</button>
          <button onClick={exportPNG} className={iconButton} title="Download">
            <Download className="h-4 w-4" />
          </button>
        </div>
      </div>

      <p className="border-b border-border bg-warning/10 px-5 py-2 text-xs font-medium text-ink">{NOTICE.join(' ')}</p>

      <div ref={viewRef} className="overflow-auto p-4 bg-white" style={{ maxHeight: '75vh' }}>
        <svg
          ref={svgRef}
          viewBox={`0 0 ${diagram.width} ${height}`}
          style={{ display: 'block', margin: '0 auto', width: diagram.width * zoom, height: height * zoom, maxWidth: 'none' }}
          role="img"
          aria-label={`${diagram.incomplete ? 'Incomplete ladder' : 'Ladder'} diagram with ${diagram.rungs.length} rungs`}
          xmlns="http://www.w3.org/2000/svg"
        >
          <defs><style>{STYLE}</style></defs>
          <rect width={diagram.width} height={height} fill="#ffffff" />
          {diagram.incomplete && <rect className="frame" x={2} y={2} width={diagram.width - 4} height={height - 4} />}
          {diagram.elements.map((el, i) => <Shape key={i} el={el} />)}
          {NOTICE.map((line, i) => (
            <text key={line} className="notice" x={diagram.railX} y={diagram.height + (i + 1) * NOTICE_LINE}>{line}</text>
          ))}
        </svg>
      </div>
    </div>
  );
}

/** Draws one element where the server placed it. The logic is already in the elements; nothing is derived here. */
function Shape({ el }: { el: DiagramElement }) {
  switch (el.type) {
    case 'rail':
      return <line className="rail" x1={el.x} y1={el.y1} x2={el.x} y2={el.y2} />;
    case 'wire':
      return <line className="wire" x1={el.x1} y1={el.y1} x2={el.x2} y2={el.y2} />;
    case 'node':
      return <circle className="node" cx={el.x} cy={el.y} r={3} />;
    case 'rung_label':
      return <text className="number mid" x={el.x + el.width / 2} y={el.y + 12}>{el.text}</text>;
    case 'text':
      return <text className={el.role} x={el.x} y={el.y + 12} style={{ fontSize: el.size }}>{el.text}</text>;
    case 'contact':
      return <Contact el={el} />;
    case 'coil':
      return <Coil el={el} />;
    case 'timer':
      return <FunctionBlock el={el} kind={el.timerType} />;
    case 'counter':
      return <FunctionBlock el={el} kind={el.counterType} />;
  }
}

/** The wires inside a cell, from its edges to the symbol. They leave the symbol itself open. */
function Leads({ el, half }: { el: Cell; half: number }) {
  const cx = el.x + el.width / 2;
  return (
    <>
      <line className="wire" x1={el.x} y1={el.lineY} x2={cx - half} y2={el.lineY} />
      <line className="wire" x1={cx + half} y1={el.lineY} x2={el.x + el.width} y2={el.lineY} />
      <text className="name mid" x={cx} y={el.lineY - 20}>{el.name}</text>
      <text className="small mid" x={cx} y={el.lineY + 23}>{el.address}</text>
    </>
  );
}

function Contact({ el }: { el: Cell & { contactType: 'NO' | 'NC' } }) {
  const cx = el.x + el.width / 2;
  const y = el.lineY;
  return (
    <g data-contact={el.contactType} data-name={el.name}>
      <title>{el.description}</title>
      <Leads el={el} half={7} />
      <line className="contact" x1={cx - 7} y1={y - 11} x2={cx - 7} y2={y + 11} />
      <line className="contact" x1={cx + 7} y1={y - 11} x2={cx + 7} y2={y + 11} />
      {el.contactType === 'NC' && <line className="slash" x1={cx - 11} y1={y + 11} x2={cx + 11} y2={y - 11} />}
    </g>
  );
}

const COIL_LETTER = { NORMAL: '', SET: 'S', RESET: 'R' };

function Coil({ el }: { el: Cell & { coilType: 'NORMAL' | 'SET' | 'RESET' } }) {
  const cx = el.x + el.width / 2;
  const y = el.lineY;
  return (
    <g data-coil={el.coilType} data-name={el.name}>
      <title>{el.description}</title>
      <Leads el={el} half={12} />
      <path className="coil" d={`M ${cx - 7} ${y - 11} A 14.6 14.6 0 0 0 ${cx - 7} ${y + 11}`} />
      <path className="coil" d={`M ${cx + 7} ${y - 11} A 14.6 14.6 0 0 1 ${cx + 7} ${y + 11}`} />
      <text className="letter mid" x={cx} y={y + 4}>{COIL_LETTER[el.coilType]}</text>
    </g>
  );
}

function FunctionBlock({ el, kind }: { el: Block; kind: string }) {
  const cx = el.boxX + el.boxWidth / 2;
  const right = el.boxX + el.boxWidth;
  return (
    <g data-block={kind} data-name={el.name}>
      <title>{el.description}</title>
      <rect className="box" x={el.boxX} y={el.boxY} width={el.boxWidth} height={el.boxHeight} rx={3} />
      <text className="name mid" x={cx} y={el.boxY - 6}>{el.name}</text>
      <text className="kind mid" x={cx} y={el.boxY + 18}>{kind}</text>
      <text className="small mid" x={cx} y={el.boxY + el.boxHeight + 13}>{el.address}</text>
      {el.pins.map((pin) => (
        <g key={pin.name}>
          {pin.wired && (pin.side === 'left'
            ? <line className="wire" x1={el.x} y1={pin.y} x2={el.boxX} y2={pin.y} />
            : <line className="wire" x1={right} y1={pin.y} x2={el.x + el.width} y2={pin.y} />)}
          <text className={pin.side === 'left' ? undefined : 'end'} x={pin.side === 'left' ? el.boxX + 6 : right - 6} y={pin.y + 4}>
            {pin.name}
          </text>
          {pin.value && <text className="end" x={el.boxX - 6} y={pin.y + 4}>{pin.value}</text>}
        </g>
      ))}
    </g>
  );
}
