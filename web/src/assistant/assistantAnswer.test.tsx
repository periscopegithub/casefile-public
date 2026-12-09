import {renderToReadableStream, renderToStaticMarkup} from 'react-dom/server';
import {describe, expect, it, vi} from 'vitest';
import {AnalyticalAnswer} from './AnalyticalAnswer';
import {analyticalResult, chatRunProps, chatTurn, withSession} from './analyticalTestFixtures';
import {ChatRun} from './ChatRun';
import {runSchema} from './runContracts';

async function render(interpretation: string) {
  const stream = await renderToReadableStream(withSession(<AnalyticalAnswer
    result={{...analyticalResult, interpretation}} canDraft={false} onReference={vi.fn()} onPropose={vi.fn()} />));
  await stream.allReady;
  return (await new Response(stream).text()).replaceAll('<!-- -->', '');
}

describe('P3 safe answers and citations', () => {
  it.each(['`[[evidence-hash]]`', '[record [[evidence-hash]]](https://example.test)'])('retains an actionable declared citation in Markdown literal context: %s', interpretation => {
    const html = renderToStaticMarkup(withSession(<AnalyticalAnswer result={{...analyticalResult, interpretation: '',
      claims: [{interpretation, reference_ids: ['evidence-hash']}]}} canDraft={false} onReference={vi.fn()} onPropose={vi.fn()} />));
    expect(html).toContain('class="assistant-citation"');
  });
  it('uses the same numbered citations and record-only style for deterministic search', () => {
    const citation = {evidence_id: 'E1', quote: 'Exact assertion', locator: 'lines 1-2'};
    const run = runSchema.parse({id: 'r', question: 'Find assertions', status: 'completed', mode: 'evidence_search',
      created_at: '2026-10-11T00:00:00Z', error: null, model: '', attempts: 0, steps: [],
      result: {summary: '**Evidence excerpts** require interpretation.', abstained: false, findings: [
        {statement: 'Exact assertion', kind: 'source_assertion', citations: [citation]},
        {statement: 'Another statement', kind: 'hypothesis', citations: [citation]},
      ], alternatives: [], gaps: [], next_steps: []}});
    const html = renderToStaticMarkup(withSession(<ChatRun {...chatRunProps(chatTurn(run))} />));
    expect(html).toContain('**Evidence excerpts** require interpretation.');
    expect(html).not.toContain('<strong>Evidence excerpts</strong>');
    expect(html).toContain('Sources (1)');
    expect(html.match(/class="assistant-citation"/g)).toHaveLength(2);
    expect(html).toContain('From the record');
    expect(html).toContain('Source assertion'); expect(html).toContain('Hypothesis');
  });
  it('renders headings, lists, emphasis, code, tables and distinct safe external links', async () => {
    const html = await render('# Heading\n\n- **Strong** and *emphasis*\n\n```text\nexact code\n```\n\n| A | B |\n|---|---|\n| one | two |\n\n[Read more](https://example.test/reference)');
    expect(html).toContain('<h1>Heading</h1>');
    expect(html).toContain('<strong>Strong</strong>');
    expect(html).toContain('<em>emphasis</em>');
    expect(html).toContain('<table>');
    expect(html).toContain('target="_blank"');
    expect(html).toContain('rel="noopener noreferrer"');
    expect(html).toContain('assistant-external-link');
    expect(html).toContain('↗');
  });
  it('strips HTML and unsafe URLs without giving model blockquotes the record style', async () => {
    const html = await render('> Model assertion\n\n<script>alert(1)</script>\n\n<img src="https://bad.test/pixel" onerror="alert(2)">\n\n[Bad](javascript:alert(3))');
    expect(html).not.toContain('<script'); expect(html).not.toContain('<img');
    expect(html).not.toContain('javascript:'); expect(html).not.toContain('onerror=');
    expect(html).toContain('<blockquote>');
    expect(html).not.toMatch(/<blockquote[^>]*assistant-record/);
    expect(html).toContain('assistant-record');
  });
  it('numbers only cited sources consistently and starts the Sources list collapsed', async () => {
    const html = await render('Known [[summary-hash]], again [[summary-hash]].');
    expect(html).toContain('Sources (3)');
    expect(html).toContain('[1]'); expect(html).toContain('[2]'); expect(html).toContain('[3]');
    expect(html).not.toContain('comparison-hash'); expect(html).not.toContain('From · run-1');
    expect(html).toMatch(/<details class="assistant-sources"/);
    expect(html).not.toMatch(/<details class="assistant-sources"[^>]*open/);
    expect(html).toContain('Quotes and values from Ontograph data, not written by the AI');
    expect(html).toContain('From the record');
  });
});
