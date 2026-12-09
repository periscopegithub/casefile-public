import {renderToStaticMarkup} from 'react-dom/server';
import {expect, test} from 'vitest';
import {SessionContext, type SignedIn} from '../api/session';
import {sourceDetailSchema} from '../sources/sourcesContracts';
import {EvidenceRecord} from './SourcePaneContent';

const signedIn: SignedIn = {
  token: 'fixture', signOut: () => {}, refresh: () => {},
  config: {auth_mode: 'development', supabase_url: '', supabase_publishable_key: '', ai_available: true,
    deployment_profile: 'local', connection_console_url: null, release_id: null, qa: false},
  session: {user: {staff_id: 'S1', display_name: 'Reader', is_admin: false}, team: {id: 'T1', label: 'Team', function: 'read'}, ai_admin: false},
};

function render(content: string, quote: string) {
  const document = sourceDetailSchema.parse({id: 'E1', title: 'Synthetic text', kind: 'text', content, occurred_at: '2026-10-12',
    locator: 'Full record', version: 1, source_label: 'SPF', sha256: 'fixture-digest'});
  return renderToStaticMarkup(<SessionContext.Provider value={signedIn}>
    <EvidenceRecord document={document} quote={quote} locator="Record line"/>
  </SessionContext.Provider>);
}

test.each([
  {content: 'approved then approved', quote: 'approved', times: 2},
  {content: 'ababa', quote: 'aba', times: 2},
  {content: 'x x x', quote: 'x', times: 3},
])('names a repeated quote instead of choosing one: $content / $quote', ({content, quote, times}) => {
  const html = render(content, quote);
  expect(html).not.toContain('<mark');
  expect(html).toContain(`This passage appears ${times} times in the source, so it isn&#x27;t highlighted.`);
  expect(html).not.toContain('not found exactly');
  expect(html).toContain(`>${content}</pre>`);
});

test.each([
  {content: 'approved', quote: 'Approved'},
  {content: 'approved', quote: ''},
])('does not choose a substitute for an absent quote: $content / $quote', ({content, quote}) => {
  const html = render(content, quote);
  expect(html).not.toContain('<mark');
  expect(html).toContain('The cited passage was not found exactly in the supplied text. No substitute is highlighted.');
  expect(html).toContain(`>${content}</pre>`);
});

test.each(['Unique quote before', 'Before Unique quote', 'Unique quote'])('highlights one unique exact match: %s', content => {
  const html = render(content, 'Unique quote');
  expect(html).toMatch(/<mark[^>]*>Unique quote<\/mark>/);
  expect(html).not.toContain('No substitute is highlighted.');
});

test('preserves escaped CJK source text around a unique quote', () => {
  const html = render('前文\n<redacted> 核准\n後文', '<redacted> 核准');
  expect(html).toMatch(/前文\n<mark[^>]*>&lt;redacted&gt; 核准<\/mark>\n後文/);
});

test('names the data source and offers the original file', () => {
  // Given a cited source document read through /api/sources/{id}.
  const html = render('Unique quote', 'Unique quote');
  // Then its data-source label, its cited location and the download button are shown.
  expect(html).toContain('SPF');
  expect(html).toContain('Cited location: Record line');
  expect(html).toContain('Download original text');
});
