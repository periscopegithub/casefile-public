import {useEffect, useRef, useState} from 'react';
import {isHiddenTurn, type ChatTurn, type ConversationDetail} from './chatContracts';
import {citedReferences, evidenceReferences} from './referenceText';
import type {Run} from './runContracts';

const LIMIT = 140, READY = 'Answer ready.';
function plainMarkdown(line: string): string {
  return line.replace(/\s*\[\[[^\]]*\]\]/g, '').replace(/^\s*(?:>|[-*+]|\d+[.)])\s+/, '')
    .replace(/!?\[([^\]]*)\]\([^)]*\)/g, '$1').replace(/[*`]/g, '');
}
function firstSentence(text: string, markdown: boolean): string {
  const lines = markdown ? text.split('\n').filter(line => !/^\s*#{1,6}\s/.test(line)).map(plainMarkdown) : text.split('\n');
  const line = lines.map(item => item.replace(/\s+/g, ' ').trim()).find(Boolean) ?? '';
  return /^.*?(?:[.!?](?=\s|$)|[。！？])/.exec(line)?.[0] ?? line;
}
function shorten(sentence: string, room: number): string {
  if (sentence.length <= room) return sentence;
  const cut = sentence.slice(0, room - 1);
  return `${(/\s/.test(sentence[room - 1] ?? '') ? cut : cut.replace(/\s+\S*$/, '')).trimEnd()}…`;
}
function answerAnnouncement({text, markdown, cited}: {readonly text: string; readonly markdown: boolean; readonly cited: number}): string {
  const sources = `${cited} ${cited === 1 ? 'source' : 'sources'}.`, first = firstSentence(text, markdown);
  const sentence = !first || /[.!?。！？…]$/.test(first) ? first : `${first}.`;
  return [READY, shorten(sentence, LIMIT - READY.length - sources.length - 2), sources].filter(Boolean).join(' ');
}

export function turnAnnouncement(run: Run): string {
  switch (run.status) {
    case 'queued': case 'running': return '';
    case 'failed': return 'Investigation failed.';
    case 'cancelled': return 'Investigation stopped.';
    case 'completed': {
      const analytical = run.analytical_result, evidence = run.result;
      const answer = analytical ? {abstained: analytical.abstained, text: analytical.interpretation, markdown: true, cited: citedReferences(analytical).length}
        : evidence && {abstained: evidence.abstained, text: evidence.summary, markdown: run.mode !== 'evidence_search', cited: evidenceReferences(evidence).length};
      return !answer || answer.abstained ? 'No supported answer.' : answerAnnouncement(answer);
    }
  }
}

export type TurnsSeen = {readonly conversationId: string; readonly lastSequence: number; readonly statuses: ReadonlyMap<string, Run['status']>};

// Hidden turns are never announced; a turn hidden last time and readable now is not new either.
export function trackTurns(seen: TurnsSeen | null, detail: ConversationDetail): {
  readonly seen: TurnsSeen; readonly finished: ChatTurn | undefined; readonly reset: boolean;
} {
  const previous = seen?.conversationId === detail.conversation.id ? seen : null;
  const turns = detail.turns.filter((turn): turn is ChatTurn => !isHiddenTurn(turn));
  const next = {conversationId: detail.conversation.id, lastSequence: Math.max(detail.last_sequence, ...detail.turns.map(turn => turn.sequence)),
    statuses: new Map<string, Run['status']>(turns.map(turn => [turn.id, turn.run.status]))};
  const changed = previous ? turns.filter(turn => {
    const before = previous.statuses.get(turn.id);
    return before === undefined ? turn.sequence > previous.lastSequence : before !== turn.run.status;
  }) : [];
  const finished = changed.filter(turn => turn.run.status !== 'queued' && turn.run.status !== 'running').at(-1);
  return {seen: next, finished, reset: !previous || changed.length > 0};
}

export function TurnAnnouncer({detail, onFinish}: {
  readonly detail: ConversationDetail | null; readonly onFinish: (turn: ChatTurn) => void;
}) {
  const seen = useRef<TurnsSeen | null>(null);
  const [message, setMessage] = useState('');
  useEffect(() => {
    if (!detail) return;
    const result = trackTurns(seen.current, detail);
    seen.current = result.seen;
    if (result.finished) {setMessage(turnAnnouncement(result.finished.run)); onFinish(result.finished);}
    else if (result.reset) setMessage('');
  }, [detail]);
  return <p className="sr-only" role="status" aria-live="polite" aria-atomic="true">{message}</p>;
}
