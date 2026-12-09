import {test, vi} from 'vitest';
import assert from 'node:assert/strict';
import {readFile} from 'node:fs/promises';
import {fileURLToPath} from 'node:url';
import ts from 'typescript';
import {createElement, Fragment, isValidElement, Children} from 'react';
import {renderToStaticMarkup} from 'react-dom/server';
import {compileCard} from './assistant-cards.mjs';

vi.setConfig({testTimeout: 60000});

const root = new URL('../../src/harbor/assistant/tool_plugins/', import.meta.url);
const input = {tool: 'search_evidence', query: '<script>stored query</script>', object_id: '', summary_id: '', run_id: '',
  other_run_id: '', group_index: 0, measure: '', offset: 0};
const reference = {kind: 'evidence', id: 'evidence-stored', evidence_id: 'stored-evidence', locator: 'Page 12, lines 4–7', quote: '<img src=x>Stored quote'};
const runtime = {createElement, Fragment};
async function loadCard(name) {
  const filename = new URL(`${name}/card.tsx`, root);
  const code = await compileCard(await readFile(filename, 'utf8'), filename.pathname);
  return import(`data:text/javascript,${encodeURIComponent(code)}`);
}
function props(overrides = {}) {
  return {runtime, input, references: [{number: 7, reference}], unresolvedCount: 2,
    outcome: 'completed', refusal: null, onOpen() {}, onGraph() {}, ...overrides};
}

const cards = ['search_evidence', 'inspect_object', 'list_summaries', 'inspect_summary', 'contributions', 'compare_summaries', 'case_timeline'];
const source = {kind: 'source', id: 'source-stored', locator: reference.locator, quote: reference.quote,
  dataset_id: 'dataset', revision_id: 'revision', upload_id: 'upload', source_sha256: 'hash', row_number: 0};
const summary = {kind: 'summary', id: 'summary-stored', summary_id: 'summary', run_id: 'run', input_revision_id: 'revision', result_sha256: 'hash',
  group_index: 0, group_key: 'Stored group', measure: 'amount_minor', value: '900719925474099312345', unit: 'minor_units', currency: 'USD',
  contributing_count: 0, missing_count: 2, null_count: 0};
const comparison = {kind: 'comparison', id: 'comparison-stored', summary_id: 'summary', earlier_run_id: 'earlier', later_run_id: 'later',
  group_key: 'Stored group', measure: 'amount_minor', earlier: '900719925474099312345', later: null, difference: null, change: 'absent', unit: 'minor_units', currency: 'USD'};
function elements(node) {
  return Children.toArray(node).flatMap(child => isValidElement(child) ? [child, ...elements(child.props.children)] : []);
}

test.each(cards)('%s card follows its manifest and preserves structured recorded input and all reference kinds', async name => {
  const module = await loadCard(name), manifest = await readFile(new URL(`${name}/plugin.yml`, root), 'utf8');
  assert.equal(module.plugin, manifest.match(/^id: (.+)$/m)?.[1]);
  assert.deepEqual(module.supportedToolVersions, [...manifest.matchAll(/^  - (.+)$/gm)].map(match => match[1]));
  const opened = [], graphed = [];
  const savedInput = {...input, tool: name, object_id: 'stored-object', summary_id: 'stored-summary', run_id: 'stored-run', other_run_id: 'other-run', measure: 'stored-measure', group_index: 4, offset: 25};
  const refs = [reference, source, summary, comparison].map((item, index) => ({number: index + 7, reference: item}));
  const tree = module.Card(props({input: savedInput, references: refs, onOpen: item => opened.push(item), onGraph: id => graphed.push(id)}));
  const html = renderToStaticMarkup(tree);
  for (const value of ['stored-object', 'stored-summary', 'stored-run', 'other-run', 'stored-measure', 'Page 12, lines 4–7', '900719925474099312345', 'minor units', 'USD'])
    assert.ok(html.includes(value), `${name} omits stored ${value}`);
  assert.match(html, /Group index<\/dt><dd>4<\/dd>/);
  const defaults = renderToStaticMarkup(module.Card(props({input: {...input, tool: name}, references: []})));
  if (name === 'contributions') assert.match(defaults, /Group index<\/dt><dd>0<\/dd>/, 'contributions must show its required group 0');
  else assert.doesNotMatch(defaults, /Group index<\/dt>/, `${name} must hide the default group 0`);
  assert.doesNotMatch(defaults, /Offset<\/dt>/);
  assert.match(html, /Offset<\/dt><dd>25<\/dd>/);
  assert.match(html, /Group index<\/th><td>0<\/td>/);
  assert.match(html, /<table/);
  assert.match(html, /No value|No numeric value/);
  assert.equal((html.match(/From the record/g) ?? []).length, 4);
  assert.doesNotMatch(html, /\bcases?\b/i, `${name} must not speak of cases`);
  assert.match(html, /<h5>Cited [^<]+ \(4\)<\/h5>/, `${name} must show the cited-reference count`);
  const buttons = elements(tree).filter(element => element.type === 'button');
  for (const number of [7, 8, 9, 10]) {
    const button = buttons.find(element => renderToStaticMarkup(element).includes(`Open source [${number}]`));
    assert.ok(button, `missing global citation ${number}`); button.props.onClick();
  }
  assert.deepEqual(opened, [reference, source, summary, comparison]);
  if (name === 'inspect_object') {
    const graph = buttons.find(element => renderToStaticMarkup(element).includes('Show in graph'));
    assert.ok(graph); graph.props.onClick(); assert.deepEqual(graphed, ['stored-object']);
  } else assert.equal(buttons.some(element => renderToStaticMarkup(element).includes('Show in graph')), false);
});

test.each(cards)('%s card hides absent sections, counts uncited references and retains recorded failure reasons', async name => {
  const {Card} = await loadCard(name);
  const html = renderToStaticMarkup(createElement(Card, props({input: {...input, tool: name, query: ''}, references: [], unresolvedCount: 0,
    outcome: 'failed', refusal: '<script>Recorded refusal reason</script>'})));
  assert.match(html, /&lt;script&gt;Recorded refusal reason&lt;\/script&gt;/);
  assert.equal(html.split('This step&#x27;s full results weren&#x27;t saved; showing the request and cited sources.').length - 1, 0);
  assert.doesNotMatch(html, /<section|<ul|<table|<button|Object filter|Search query|uncited|<script|Duration|seconds|Name|Properties/);
  const count = renderToStaticMarkup(createElement(Card, props({references: [], unresolvedCount: 3})));
  assert.match(count, /3 uncited references/); assert.doesNotMatch(count, /<li|Open source/);
  const zeroReason = renderToStaticMarkup(createElement(Card, props({references: [], outcome: 'failed', refusal: null})));
  assert.match(zeroReason, /Failed/); assert.doesNotMatch(zeroReason, /undefined|null/);
});

// Offset 0 is always a default. Group 0 is a default except for contributions, which requires it.
function assertDefaultInputs(name, html) {
  assert.doesNotMatch(html, /Offset<\/dt>/);
  if (name === 'contributions') assert.match(html, /Group index<\/dt><dd>0<\/dd>/);
  else assert.doesNotMatch(html, /Group index<\/dt>/);
}

test.each(cards)('%s hides default inputs and the result-gap sentence while started', async name => {
  const {Card} = await loadCard(name);
  const html = renderToStaticMarkup(createElement(Card, props({outcome: 'started',
    references: [{number: 1, reference: summary}]})));
  assert.doesNotMatch(html, /full results weren/);
  assertDefaultInputs(name, html);
  assert.match(html, /Group index<\/th><td>0<\/td>/);
  assert.match(html, /Contributing<\/th><td>0<\/td>/);
});

test.each(cards)('%s hides default inputs on completed steps', async name => {
  const {Card} = await loadCard(name);
  const html = renderToStaticMarkup(createElement(Card, props()));
  assertDefaultInputs(name, html);
  assert.equal((html.match(/full results weren/g) ?? []).length, 1);
});

test('search card exports the manifest ABI and shows only supplied stored citations', async () => {
  const module = await loadCard('search_evidence');
  assert.equal(module.plugin, 'harbor/tool-search-evidence');
  assert.deepEqual(module.supportedToolVersions, ['analytical-tools-v8']);
  const html = renderToStaticMarkup(createElement(module.Card, props()));
  assert.match(html, /&lt;script&gt;stored query&lt;\/script&gt;/);
  assert.match(html, /\[7\]/);
  assert.match(html, /Page 12, lines 4–7/);
  assert.match(html, /&lt;img src=x&gt;Stored quote/);
  assert.match(html, /2 uncited references/);
  assert.equal(html.split('This step&#x27;s full results weren&#x27;t saved; showing the request and cited sources.').length - 1, 1);
  assert.doesNotMatch(html, /<script|<img|Not recorded|duration|seconds|https?:/);
});

const graphInput = {...input, query: '', object_set: '', other_object_id: '', max_hops: 0, follow_direction: false, object_ids: []};
const graphCards = [
  ['analyze_path', {object_id: 'stored-object', other_object_id: 'stored-other', max_hops: 3, follow_direction: true},
    'Looked for a path between two objects.', 'Find path on graph',
    {kind: 'path', source: 'stored-object', target: 'stored-other', maxHops: 3, followDirection: true}],
  ['compare_objects', {object_id: 'stored-object', other_object_id: 'stored-other'},
    'Compared two objects.', 'Compare these two on graph', {kind: 'compare', left: 'stored-object', right: 'stored-other'}],
  ['suggest_graph_view', {object_ids: ['stored-object', 'stored-other']},
    'Suggested 2 objects to show together.', 'Show 2 objects on graph', {kind: 'objects', ids: ['stored-object', 'stored-other']}],
];
const graphRefusals = {
  analyze_path: [{other_object_id: ''}, {object_id: ''}, {other_object_id: 'stored-object'}, {max_hops: 7}],
  compare_objects: [{other_object_id: ''}, {object_id: ''}, {other_object_id: 'stored-object'}],
  suggest_graph_view: [{object_ids: []}, {object_ids: ['stored-object', 'stored-object']}, {object_ids: Array.from({length: 11}, (_, index) => `O${index}`)}],
};
const buttonsOf = tree => elements(tree).filter(element => element.type === 'button');
const labelled = (tree, label) => buttonsOf(tree).filter(element => renderToStaticMarkup(element).includes(label));

test.each(graphCards)('%s card shows its recorded input in plain words, its numbered sources and one button that passes its graph view',
  async (name, call, words, label, view) => {
    const module = await loadCard(name), manifest = await readFile(new URL(`${name}/plugin.yml`, root), 'utf8');
    assert.equal(module.plugin, manifest.match(/^id: (.+)$/m)?.[1]);
    assert.deepEqual(module.supportedToolVersions, [...manifest.matchAll(/^  - (.+)$/gm)].map(match => match[1]));
    const opened = [], shown = [], graphed = [];
    const refs = [reference, source, summary, comparison].map((item, index) => ({number: index + 7, reference: item}));
    const tree = module.Card(props({input: {...graphInput, tool: name, ...call}, references: refs, unresolvedCount: 0,
      onOpen: item => opened.push(item), onGraph: id => graphed.push(id), onShowOnGraph: item => shown.push(item)}));
    const html = renderToStaticMarkup(tree);
    assert.ok(html.includes(words), `${name} must describe its input as "${words}"`);
    for (const value of ['stored-object', 'stored-other', 'Page 12, lines 4–7', '900719925474099312345']) assert.ok(html.includes(value), `${name} omits ${value}`);
    assert.match(html, /<h5>Cited [^<]+ \(4\)<\/h5>/);
    for (const number of [7, 8, 9, 10]) {
      const [button] = labelled(tree, `Open source [${number}]`);
      assert.ok(button, `missing citation ${number}`); button.props.onClick();
    }
    assert.deepEqual(opened, [reference, source, summary, comparison]);
    const offered = labelled(tree, label);
    assert.equal(offered.length, 1, `${name} must offer exactly one "${label}" button`);
    assert.deepEqual(shown, [], 'rendering must not apply a view');
    offered[0].props.onClick();
    assert.deepEqual(shown, [view]);
    assert.deepEqual(graphed, []);
    assert.equal(labelled(tree, 'on graph').length, 1);
    assert.equal(labelled(tree, 'Show in graph').length, 0);
  });

test.each(graphCards)('%s card offers its graph button only for a completed, unrefused step with sources and a host that takes views',
  async (name, call, _words, label) => {
    const {Card} = await loadCard(name);
    const render = (overrides = {}) => Card(props({input: {...graphInput, tool: name, ...call}, onShowOnGraph() {}, ...overrides}));
    assert.equal(labelled(render(), label).length, 1);
    assert.equal(labelled(render({references: [], unresolvedCount: 1}), label).length, 1, 'an uncited source still counts');
    for (const overrides of [{outcome: 'started'}, {outcome: 'failed'}, {refusal: 'Scope denied'}, {outcome: 'failed', refusal: 'Scope denied'},
      {references: [], unresolvedCount: 0}, {onShowOnGraph: undefined}])
      assert.equal(labelled(render(overrides), 'on graph').length, 0, `${name} offered a view for ${JSON.stringify(overrides)}`);
    for (const refused of graphRefusals[name])
      assert.equal(labelled(render({input: {...graphInput, tool: name, ...call, ...refused}}), 'on graph').length, 0,
        `${name} offered a view the graph refuses: ${JSON.stringify(refused)}`);
  });

test('path card uses four hops when the call left them at the default, and says so', async () => {
  const {Card} = await loadCard('analyze_path');
  const shown = [];
  const tree = Card(props({input: {...graphInput, tool: 'analyze_path', object_id: 'stored-object', other_object_id: 'stored-other'},
    onShowOnGraph: view => shown.push(view)}));
  assert.match(renderToStaticMarkup(tree), /Most links<\/dt><dd>4 \(default\)<\/dd>/);
  assert.match(renderToStaticMarkup(tree), /Link direction<\/dt><dd>Ignored<\/dd>/);
  labelled(tree, 'Find path on graph')[0].props.onClick();
  assert.deepEqual(shown, [{kind: 'path', source: 'stored-object', target: 'stored-other', maxHops: 4, followDirection: false}]);
});

test('objects card counts one object in the singular', async () => {
  const {Card} = await loadCard('suggest_graph_view');
  const tree = Card(props({input: {...graphInput, tool: 'suggest_graph_view', object_ids: ['stored-object']}, onShowOnGraph() {}}));
  assert.ok(renderToStaticMarkup(tree).includes('Suggested 1 object to show together.'));
  assert.equal(labelled(tree, 'Show 1 object on graph').length, 1);
});

test('standalone card sources typecheck against the host ABI without emitting runtime imports', () => {
  const web = new URL('../', import.meta.url);
  const config = ts.readConfigFile(fileURLToPath(new URL('tsconfig.json', web)), ts.sys.readFile);
  assert.equal(config.error, undefined);
  const parsed = ts.parseJsonConfigFileContent(config.config, ts.sys, fileURLToPath(web));
  const files = [...cards, ...graphCards.map(([name]) => name)].map(name => fileURLToPath(new URL(`${name}/card.tsx`, root)));
  files.push(fileURLToPath(new URL('src/vite-env.d.ts', web)));
  const program = ts.createProgram(files, {...parsed.options, noEmit: true,
    paths: {'react/jsx-runtime': [fileURLToPath(new URL('node_modules/@types/react/jsx-runtime.d.ts', web))]}});
  const diagnostics = ts.getPreEmitDiagnostics(program);
  assert.equal(diagnostics.length, 0, ts.formatDiagnosticsWithColorAndContext(diagnostics, {
    getCurrentDirectory: () => fileURLToPath(web), getCanonicalFileName: name => name, getNewLine: () => '\n',
  }));
}, 60000);
