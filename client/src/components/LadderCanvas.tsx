import { useEffect, useMemo, useRef, useState, useCallback } from 'react';
import { Maximize2, ZoomIn, ZoomOut } from 'lucide-react';
import { renderLadderSvg, type PlcProject, type SimState } from '@plc/core';

interface Props {
  ir: PlcProject;
  sim?: SimState | null;
  selectedId?: string | null;
  highlightTags?: string[];
  interactive?: boolean;
  onSelectElement?: (id: string, rungId: string | null) => void;
  onSelectRung?: (rungId: string) => void;
  onBackground?: () => void;
  height?: string;
}

/**
 * Displays the ladder exactly as the shared core renderer draws it (the same SVG is
 * used for SVG/PNG/PDF exports). Clicks map back to IR element ids via data-id.
 */
export function LadderCanvas({ ir, sim, selectedId, highlightTags, interactive, onSelectElement, onSelectRung, onBackground, height = '100%' }: Props) {
  const { svg, layout } = useMemo(
    () => renderLadderSvg(ir, { sim, selectedId, highlightTags, comments: true, interactive }),
    [ir, sim, selectedId, highlightTags, interactive],
  );
  const box = useRef<HTMLDivElement>(null);
  const [zoom, setZoom] = useState(1);
  const drag = useRef<{ x: number; y: number; sl: number; st: number } | null>(null);

  const fit = useCallback(() => {
    const el = box.current;
    if (!el) return;
    const z = Math.min(1.5, Math.max(0.3, (el.clientWidth - 24) / layout.width));
    setZoom(Number(z.toFixed(2)));
  }, [layout.width]);

  useEffect(() => {
    fit();
    // fit once per program size change only
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [layout.width === 0]);

  const onClick = (e: React.MouseEvent) => {
    const t = e.target as Element;
    const hit = t.closest('[data-id]');
    if (hit) {
      const id = hit.getAttribute('data-id')!;
      const rungId = rungForY(e);
      onSelectElement?.(id, rungId);
      return;
    }
    const rung = t.closest('[data-rung]');
    if (rung) {
      onSelectRung?.(rung.getAttribute('data-rung')!);
      return;
    }
    const rid = rungForY(e);
    if (rid && onSelectRung) onSelectRung(rid);
    else onBackground?.();
  };

  function rungForY(e: React.MouseEvent): string | null {
    const svgEl = box.current?.querySelector('svg');
    if (!svgEl) return null;
    const r = svgEl.getBoundingClientRect();
    const y = (e.clientY - r.top) / zoom;
    return layout.rungs.find((g) => y >= g.y && y <= g.y + g.height)?.id ?? null;
  }

  return (
    <div className="relative flex h-full min-h-0 flex-col" style={{ height }}>
      <div className="absolute right-3 top-3 z-10 flex items-center gap-1 rounded-md border border-line bg-white p-0.5 shadow-card">
        <button className="rounded p-1.5 hover:bg-panel" title="Zoom out (-)" aria-label="Zoom out" onClick={() => setZoom((z) => Math.max(0.3, +(z - 0.1).toFixed(2)))}>
          <ZoomOut className="h-4 w-4" />
        </button>
        <span className="w-11 text-center text-xs tabular-nums text-muted">{Math.round(zoom * 100)}%</span>
        <button className="rounded p-1.5 hover:bg-panel" title="Zoom in (+)" aria-label="Zoom in" onClick={() => setZoom((z) => Math.min(3, +(z + 0.1).toFixed(2)))}>
          <ZoomIn className="h-4 w-4" />
        </button>
        <button className="rounded p-1.5 hover:bg-panel" title="Fit to screen" aria-label="Fit to screen" onClick={fit}>
          <Maximize2 className="h-4 w-4" />
        </button>
      </div>
      <div
        ref={box}
        className="ladder-canvas min-h-0 flex-1 overflow-auto bg-white p-3"
        data-testid="ladder-canvas"
        onWheel={(e) => {
          if (!e.ctrlKey) return;
          e.preventDefault();
          setZoom((z) => Math.min(3, Math.max(0.3, +(z - Math.sign(e.deltaY) * 0.1).toFixed(2))));
        }}
        onMouseDown={(e) => {
          if (e.button !== 1 && !(e.button === 0 && e.altKey)) return;
          e.preventDefault();
          const el = box.current!;
          drag.current = { x: e.clientX, y: e.clientY, sl: el.scrollLeft, st: el.scrollTop };
        }}
        onMouseMove={(e) => {
          if (!drag.current) return;
          const el = box.current!;
          el.scrollLeft = drag.current.sl - (e.clientX - drag.current.x);
          el.scrollTop = drag.current.st - (e.clientY - drag.current.y);
        }}
        onMouseUp={() => (drag.current = null)}
        onMouseLeave={() => (drag.current = null)}
      >
        <div style={{ width: layout.width * zoom, height: layout.height * zoom }}>
          <div
            style={{ transform: `scale(${zoom})`, transformOrigin: '0 0', width: layout.width }}
            onClick={onClick}
            // The SVG is produced by our own renderer from the validated IR; all text is escaped there.
            dangerouslySetInnerHTML={{ __html: svg }}
          />
        </div>
      </div>
    </div>
  );
}
