import {test} from 'vitest';
import assert from 'node:assert/strict';
import {compileCard} from './assistant-cards.mjs';

test('compiles a card to a deterministic standalone ES module', async()=>{
  const source='export function Card(): null { return null; }';
  const code=await compileCard(source,'card.tsx');
  const loaded=await import(`data:text/javascript,${encodeURIComponent(code)}`);
  assert.equal(loaded.Card(),null);
  assert.equal(await compileCard(source,'card.tsx'),code);
  assert.doesNotMatch(code,/eval\(|new Function|sourceMappingURL/);
});
