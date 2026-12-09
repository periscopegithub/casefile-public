import tailwindcss from '@tailwindcss/vite';
import react from '@vitejs/plugin-react';
import {build, type Rollup} from 'vite';
import {expect, test} from 'vitest';

const webRoot = decodeURIComponent(new URL('../../', import.meta.url).pathname);
const markdownDependencies = ['/react-markdown/', '/remark-gfm/'];

function chunksOf(result: Awaited<ReturnType<typeof build>>) {
  if (!('output' in result)) throw new Error('Missing build output');
  return result.output.flatMap(item => item.type === 'chunk' ? [item] : []);
}

function eagerFiles(chunks: Rollup.OutputChunk[]) {
  const entry = chunks.find(chunk => chunk.isEntry);
  if (!entry) throw new Error('Missing build entry');
  const eager = new Set<string>();
  function visit(file: string) {
    if (eager.has(file)) return;
    eager.add(file);
    chunks.find(chunk => chunk.fileName === file)?.imports.forEach(visit);
  }
  visit(entry.fileName);
  return eager;
}

test('the answer renderer defers Markdown parser dependencies outside its entry import graph', async () => {
  // Given a production build whose only input is the answer renderer.
  const chunks = chunksOf(await build({configFile: false, envDir: false, logLevel: 'error', plugins: [react()],
    define: {'process.env.NODE_ENV': '"production"'},
    build: {write: false, rollupOptions: {
      input: decodeURIComponent(new URL('./AnswerMarkdown.tsx', import.meta.url).pathname),
      preserveEntrySignatures: 'exports-only',
      output: {manualChunks(id) {
        if (id.includes('commonjsHelpers') || id.includes('/tslib/')) return 'shared-runtime';
      }}}}}));
  // When the chunks reachable through static imports from the entry are collected.
  const eager = eagerFiles(chunks);
  const measurements = await Promise.all(chunks.map(async chunk => {
    const bytes = new TextEncoder().encode(chunk.code);
    const compressed = new Blob([bytes]).stream().pipeThrough(new CompressionStream('gzip'));
    return {file: chunk.fileName, entry: chunk.isEntry, eager: eager.has(chunk.fileName), bytes: bytes.byteLength,
      gzip: (await new Response(compressed).arrayBuffer()).byteLength, imports: chunk.imports, dynamicImports: chunk.dynamicImports};
  }));
  console.log('BUNDLE_MEASUREMENT', JSON.stringify(measurements));
  // Then each Markdown parser is built, but only into a lazily loaded chunk.
  for (const dependency of markdownDependencies) {
    const owners = chunks.filter(chunk => Object.keys(chunk.modules).some(id => id.includes(dependency)));
    expect(owners.length, `${dependency} is present in the build`).toBeGreaterThan(0);
    expect(owners.filter(chunk => eager.has(chunk.fileName)).map(chunk => chunk.fileName),
      `${dependency} must be reachable only through a dynamic import`).toEqual([]);
  }
}, 180000);

test('the actual application defers Markdown parser dependencies outside the entry import graph', async () => {
  // Given a production build of the application entry, whose co-pilot pane renders assistant answers.
  const chunks = chunksOf(await build({configFile: false, envDir: false, logLevel: 'error', root: webRoot,
    plugins: [react(), tailwindcss()], define: {'process.env.NODE_ENV': '"production"'},
    build: {write: false, rollupOptions: {input: `${webRoot}index.html`}}}));
  // When the chunks reachable through static imports from the entry are collected.
  const eager = eagerFiles(chunks);
  // Then each Markdown parser is built into the application, but only into a lazily loaded chunk.
  for (const dependency of markdownDependencies) {
    const owners = chunks.filter(chunk => Object.keys(chunk.modules).some(id => id.includes(dependency)));
    expect(owners.length, `${dependency} is present in the application build`).toBeGreaterThan(0);
    expect(owners.filter(chunk => eager.has(chunk.fileName)).map(chunk => chunk.fileName),
      `${dependency} must be reachable only through a dynamic import`).toEqual([]);
  }
}, 180000);
