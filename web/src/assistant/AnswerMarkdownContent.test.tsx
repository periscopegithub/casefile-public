import {renderToStaticMarkup} from 'react-dom/server';
import Markdown from 'react-markdown';
import remarkGfm from 'remark-gfm';
import {expect, test} from 'vitest';
import {analyticalResult} from './analyticalTestFixtures';
import {AnswerMarkdownContent} from './AnswerMarkdownContent';
import {CitationMarker} from './CitationMarker';

const evidence = analyticalResult.references[0];
if (evidence?.kind !== 'evidence') throw new Error('Missing evidence fixture');
const text = 'Turnover rose[^a] in March [[evidence-hash]].\n\nA second remark[^b].\n\n[^a]: The model compared two months.\n[^b]: Rounded by the model.';
const html = renderToStaticMarkup(<AnswerMarkdownContent text={text}
  reference={id => <CitationMarker key={id} reference={evidence} number={1} onOpen={() => {}} />} />);

test('remark-gfm marks a footnote reference with data-footnote-ref and its section with data-footnotes', () => {
  const plain = renderToStaticMarkup(<Markdown skipHtml remarkPlugins={[remarkGfm]}>{text}</Markdown>);
  expect(plain).toContain('<a href="#user-content-fn-a" id="user-content-fnref-a" data-footnote-ref="true"');
  expect(plain).toContain('<section data-footnotes="true" class="footnotes">');
});

test('renders a model footnote reference as a muted note, not as a citation', () => {
  expect(html).toContain('<span class="assistant-model-note">note 1</span>');
  expect(html).toContain('<span class="assistant-model-note">note 2</span>');
  expect(html).not.toContain('href="#user-content-fn');
  expect(html).not.toMatch(/<sup>(<span>)?1(<\/span>)?<\/sup>/);
  expect(html.match(/class="assistant-citation"/g)).toHaveLength(1);
});

test('heads the footnote section "Model notes (not citations)"', () => {
  expect(html).toMatch(/<section class="assistant-model-notes"><h4>Model notes \(not citations\)<\/h4>/);
  expect(html).not.toContain('Footnotes');
  expect(html).toContain('The model compared two months.');
  expect(html).toContain('Rounded by the model.');
});

test('leaves the [n] citation button unchanged beside a footnote', () => {
  expect(html).toContain('in March <button type="button" class="assistant-citation" aria-label="Reference 1 · Evidence · Document page 2">[1]</button>.');
});
