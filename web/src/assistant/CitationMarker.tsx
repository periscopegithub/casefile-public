import {useId, useRef, useState} from 'react';
import {createPortal} from 'react-dom';
import type {AnalyticalReference} from './analyticalContracts';
import {useAssistantLayer} from './AssistantLayers';
import {referenceLabel, referencePreview} from './referenceText';

export function CitationMarker({reference, number, sourceLabel, onOpen}: {
  readonly reference: AnalyticalReference; readonly number: number; readonly sourceLabel?: string | undefined;
  readonly onOpen: (reference: AnalyticalReference) => void;
}) {
  const id = useId(), trigger = useRef<HTMLButtonElement>(null);
  const [position, setPosition] = useState<{left: number; top: number; width: number} | null>(null);
  const preview = referencePreview(reference);
  function show() {
    const rect = trigger.current?.getBoundingClientRect();
    if (!rect) return;
    const width = Math.min(320, window.innerWidth - 24);
    setPosition({left: Math.max(12, Math.min(rect.left, window.innerWidth - width - 12)), top: Math.max(12, rect.top - 168), width});
  }
  useAssistantLayer('preview', position ? () => setPosition(null) : undefined);
  const label = referenceLabel(reference, number) + (sourceLabel ? ` · ${sourceLabel}` : '');
  return <><button ref={trigger} type="button" className="assistant-citation" aria-label={label} data-source={sourceLabel || undefined}
    aria-describedby={position ? id : undefined} onMouseEnter={show} onMouseLeave={() => setPosition(null)}
    onFocus={show} onBlur={() => setPosition(null)} onClick={() => {setPosition(null); onOpen(reference);}}>[{number}]{sourceLabel
      ? <span className="font-sans text-muted-foreground">{sourceLabel}</span> : null}</button>
    {position && createPortal(<div id={id} role="tooltip" style={{position: 'fixed', ...position}}
      className="assistant-citation-preview pointer-events-none z-[100] flex flex-col gap-1.5 rounded-lg border border-border bg-popover p-3 text-sm text-popover-foreground shadow-lg">
      <span className="assistant-record-tag text-[11px] font-semibold text-muted-foreground">From the record</span>
      <strong className="block text-xs [overflow-wrap:anywhere]">{preview.locator}</strong>
      <div className="assistant-record assistant-preview-value line-clamp-3 whitespace-pre-wrap border-l-[3px] border-primary pl-3 [font-family:Georgia,'Times_New_Roman',serif] tabular-nums">{preview.value}</div>
    </div>, document.body)}</>;
}
