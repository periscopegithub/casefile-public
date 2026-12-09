import {test} from 'vitest';
import assert from 'node:assert/strict';
import {readFile, readdir} from 'node:fs/promises';
import {join, resolve} from 'node:path';
import {fileURLToPath} from 'node:url';
import {compileCard} from './assistant-cards.mjs';

// The override exercises this same guard against disposable stale-bundle fixtures.
const root=process.env.ASSISTANT_CARDS_TEST_ROOT
  ? resolve(process.env.ASSISTANT_CARDS_TEST_ROOT)
  : fileURLToPath(new URL('../../src/harbor/assistant/tool_plugins/',import.meta.url));
const plugins=(await readdir(root,{withFileTypes:true}))
  .filter(item=>item.isDirectory() && !item.name.startsWith('_'))
  .map(item=>item.name).sort();
assert.ok(plugins.length>0,'No assistant card plugins found');

test.each(plugins)('committed %s/card.js matches recompilation of card.tsx',async plugin=>{
  const sourcePath=join(root,plugin,'card.tsx');
  const committed=await readFile(join(root,plugin,'card.js'),'utf8');

  const compiled=await compileCard(await readFile(sourcePath,'utf8'),sourcePath);

  assert.equal(committed,compiled,`${plugin}/card.js is stale; run node web/scripts/assistant-cards.mjs`);
});
