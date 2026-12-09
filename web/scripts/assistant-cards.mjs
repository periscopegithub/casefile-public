import {readFile, readdir, writeFile} from 'node:fs/promises';
import {fileURLToPath, pathToFileURL} from 'node:url';
import {transformWithEsbuild} from 'vite';

export async function compileCard(source, filename) {
  const result=await transformWithEsbuild(source,filename,{
    loader:'tsx',format:'esm',target:'es2022',minify:true,sourcemap:false,
    jsx:'transform',jsxFactory:'runtime.createElement',jsxFragment:'runtime.Fragment',
  });
  return '// Generated from card.tsx by web/scripts/assistant-cards.mjs.\n'+result.code;
}

export async function buildCards() {
  const root=new URL('../../src/harbor/assistant/tool_plugins/',import.meta.url);
  for(const item of await readdir(root,{withFileTypes:true})) {
    if(!item.isDirectory() || item.name.startsWith('_')) continue;
    const source=new URL(`${item.name}/card.tsx`,root);
    const output=new URL(`${item.name}/card.js`,root);
    const code=await compileCard(await readFile(source,'utf8'),fileURLToPath(source));
    await writeFile(output,code);
  }
}

if(process.argv[1] && import.meta.url===pathToFileURL(process.argv[1]).href) await buildCards();
