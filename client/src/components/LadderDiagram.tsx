import { useCallback, useRef, useState } from 'react';
import { ZoomIn, ZoomOut, RotateCcw, Download } from 'lucide-react';

interface DiagramElement {
  type: string;
  x?: number;
  y?: number;
  x1?: number;
  y1?: number;
  x2?: number;
  y2?: number;
  width?: number;
  height?: number;
  name?: string;
  address?: string;
  text?: string;
  contactType?: string;
  timerType?: string;
  counterType?: string;
  preset?: number;
  description?: string;
}

interface DiagramData {
  elements: DiagramElement[];
  rungs: { number: number; y: number; height: number }[];
  width: number;
  height: number;
  railX: number;
  rightRailX: number;
}

interface Props {
  diagram: DiagramData;
}

export default function LadderDiagram({ diagram }: Props) {
  const svgRef = useRef<SVGSVGElement>(null);
  const [zoom, setZoom] = useState(1);

  const zoomIn = useCallback(() => setZoom((z) => Math.min(z + 0.2, 3)), []);
  const zoomOut = useCallback(() => setZoom((z) => Math.max(z - 0.2, 0.4)), []);
  const resetZoom = useCallback(() => setZoom(1), []);

  const exportSVG = useCallback(() => {
    if (!svgRef.current) return;
    const clone = svgRef.current.cloneNode(true) as SVGSVGElement;
    clone.removeAttribute('style');
    clone.setAttribute('width', String(diagram.width));
    clone.setAttribute('height', String(diagram.height));
    const blob = new Blob([new XMLSerializer().serializeToString(clone)], { type: 'image/svg+xml' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `ladder-diagram-${Date.now()}.svg`;
    a.click();
    URL.revokeObjectURL(url);
  }, [diagram]);

  const exportPNG = useCallback(() => {
    if (!svgRef.current) return;
    const clone = svgRef.current.cloneNode(true) as SVGSVGElement;
    clone.removeAttribute('style');
    clone.setAttribute('width', String(diagram.width * 2));
    clone.setAttribute('height', String(diagram.height * 2));
    const svgData = new XMLSerializer().serializeToString(clone);
    const img = new Image();
    img.onload = () => {
      const canvas = document.createElement('canvas');
      canvas.width = diagram.width * 2;
      canvas.height = diagram.height * 2;
      const ctx = canvas.getContext('2d')!;
      ctx.fillStyle = '#ffffff';
      ctx.fillRect(0, 0, canvas.width, canvas.height);
      ctx.drawImage(img, 0, 0);
      canvas.toBlob((blob) => {
        if (!blob) return;
        const url = URL.createObjectURL(blob);
        const a = document.createElement('a');
        a.href = url;
        a.download = `ladder-diagram-${Date.now()}.png`;
        a.click();
        URL.revokeObjectURL(url);
      });
    };
    img.src = 'data:image/svg+xml;base64,' + btoa(unescape(encodeURIComponent(svgData)));
  }, [diagram]);

  if (!diagram.elements.length) return null;

  return (
    <div className="card">
      <div className="flex items-center justify-between border-b border-border px-5 py-3">
        <h2 className="text-sm font-semibold text-ink">Ladder Logic Diagram</h2>
        <div className="flex items-center gap-1">
          <button onClick={zoomOut} className="rounded-lg p-2 text-muted transition hover:bg-bg hover:text-ink" title="Zoom out">
            <ZoomOut className="h-4 w-4" />
          </button>
          <span className="text-xs text-muted tabular-nums w-12 text-center">{Math.round(zoom * 100)}%</span>
          <button onClick={zoomIn} className="rounded-lg p-2 text-muted transition hover:bg-bg hover:text-ink" title="Zoom in">
            <ZoomIn className="h-4 w-4" />
          </button>
          <button onClick={resetZoom} className="rounded-lg p-2 text-muted transition hover:bg-bg hover:text-ink" title="Reset zoom">
            <RotateCcw className="h-4 w-4" />
          </button>
          <div className="w-px h-5 bg-border mx-1" />
          <button onClick={exportSVG} className="rounded-lg px-2.5 py-1.5 text-xs text-muted transition hover:bg-bg hover:text-ink" title="Download SVG">
            SVG
          </button>
          <button onClick={exportPNG} className="rounded-lg px-2.5 py-1.5 text-xs text-muted transition hover:bg-bg hover:text-ink" title="Download PNG">
            PNG
          </button>
          <button onClick={exportPNG} className="rounded-lg p-2 text-muted transition hover:bg-bg hover:text-ink" title="Download">
            <Download className="h-4 w-4" />
          </button>
        </div>
      </div>

      <div className="overflow-auto p-4 bg-white" style={{ maxHeight: '600px' }}>
        <svg
          ref={svgRef}
          viewBox={`0 0 ${diagram.width} ${diagram.height}`}
          style={{ width: diagram.width * zoom, height: diagram.height * zoom, minWidth: '100%' }}
          xmlns="http://www.w3.org/2000/svg"
        >
          <defs>
            <style>{`
              .rail { stroke: #334155; stroke-width: 3; }
              .wire { stroke: #334155; stroke-width: 2; }
              .contact-body { stroke: #2563EB; stroke-width: 2; fill: none; }
              .contact-nc-slash { stroke: #DC2626; stroke-width: 2; }
              .coil-body { stroke: #16A34A; stroke-width: 2; fill: none; }
              .box-body { stroke: #7C3AED; stroke-width: 2; fill: #F5F3FF; }
              .label { font-family: Inter, sans-serif; font-size: 11px; fill: #0F172A; text-anchor: middle; }
              .label-sm { font-family: Inter, sans-serif; font-size: 9px; fill: #64748B; text-anchor: middle; }
              .rung-num { font-family: JetBrains Mono, monospace; font-size: 12px; fill: #64748B; text-anchor: middle; dominant-baseline: middle; }
            `}</style>
          </defs>

          {/* Power rails */}
          <line className="rail" x1={diagram.railX} y1={0} x2={diagram.railX} y2={diagram.height} />
          <line className="rail" x1={diagram.rightRailX} y1={0} x2={diagram.rightRailX} y2={diagram.height} />

          {/* Rung horizontal connections to rails */}
          {diagram.rungs.map((r) => {
            const lineY = r.y + 30;
            const firstEl = diagram.elements.find(
              (e) => e.type === 'rung_label' && e.y === r.y,
            );
            const startX = firstEl ? (firstEl.x ?? 0) + (firstEl.width ?? 0) : 90;
            const lastCoil = [...diagram.elements]
              .reverse()
              .find((e) => e.type === 'coil' && e.y === r.y);
            const endX = lastCoil ? (lastCoil.x ?? 0) + (lastCoil.width ?? 0) : diagram.rightRailX;
            return (
              <g key={`rung-rail-${r.number}`}>
                <line className="wire" x1={diagram.railX} y1={lineY} x2={startX} y2={lineY} />
                <line className="wire" x1={endX} y1={lineY} x2={diagram.rightRailX} y2={lineY} />
              </g>
            );
          })}

          {diagram.elements.map((el, i) => (
            <g key={i}>{renderElement(el)}</g>
          ))}
        </svg>
      </div>
    </div>
  );
}

function renderElement(el: DiagramElement) {
  switch (el.type) {
    case 'rung_label':
      return (
        <text className="rung-num" x={(el.x ?? 0) + (el.width ?? 0) / 2} y={(el.y ?? 0) + (el.height ?? 0) / 2}>
          {el.text}
        </text>
      );

    case 'contact': {
      const cx = (el.x ?? 0) + (el.width ?? 0) / 2;
      const cy = (el.y ?? 0) + (el.height ?? 0) / 2;
      const hw = 14;
      const isNC = el.contactType === 'NC';
      return (
        <>
          {/* Contact symbol: two vertical lines with gap */}
          <line className="contact-body" x1={cx - hw} y1={cy - 10} x2={cx - hw} y2={cy + 10} />
          <line className="contact-body" x1={cx + hw} y1={cy - 10} x2={cx + hw} y2={cy + 10} />
          {isNC && <line className="contact-nc-slash" x1={cx - hw + 3} y1={cy + 8} x2={cx + hw - 3} y2={cy - 8} />}
          <text className="label" x={cx} y={(el.y ?? 0) + 12}>{el.name}</text>
          <text className="label-sm" x={cx} y={(el.y ?? 0) + (el.height ?? 0) - 4}>{el.address}</text>
        </>
      );
    }

    case 'coil': {
      const cx = (el.x ?? 0) + (el.width ?? 0) / 2;
      const cy = (el.y ?? 0) + (el.height ?? 0) / 2;
      return (
        <>
          <circle className="coil-body" cx={cx} cy={cy} r={12} />
          <text className="label" x={cx} y={(el.y ?? 0) + 12}>{el.name}</text>
          <text className="label-sm" x={cx} y={(el.y ?? 0) + (el.height ?? 0) - 4}>{el.address}</text>
        </>
      );
    }

    case 'timer':
    case 'counter': {
      const x = el.x ?? 0;
      const y = el.y ?? 0;
      const w = el.width ?? 120;
      const h = el.height ?? 60;
      const typeName = el.timerType || el.counterType || '';
      return (
        <>
          <rect className="box-body" x={x + 10} y={y + 5} width={w - 20} height={h - 10} rx={4} />
          <text className="label" x={x + w / 2} y={y + 22}>{el.name}</text>
          <text className="label-sm" x={x + w / 2} y={y + 36}>{typeName}</text>
          <text className="label-sm" x={x + w / 2} y={y + 48}>PT: {el.preset}</text>
        </>
      );
    }

    case 'wire':
      return <line className="wire" x1={el.x1} y1={el.y1} x2={el.x2} y2={el.y2} />;

    default:
      return null;
  }
}
