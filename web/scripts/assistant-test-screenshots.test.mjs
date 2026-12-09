import {expect, test} from 'vitest';
import {access} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {dirname, isAbsolute, relative, sep} from 'node:path';
import {createTestScreenshots} from './assistant-test-screenshots.mjs';

test('each screenshot run gets its own temporary directory and removes it at teardown', async () => {
  const first = await createTestScreenshots('casefile-screenshot-test-');
  const second = await createTestScreenshots('casefile-screenshot-test-');
  const paths = [];
  const locator = {screenshot: async ({path}) => {paths.push(path);}};
  try {
    await first.capture(locator, 'proof.png');
    await second.capture(locator, 'proof.png');
    expect(dirname(paths[0])).not.toBe(dirname(paths[1]));
    for (const path of paths) {
      const suffix = relative(tmpdir(), path);
      expect(isAbsolute(suffix)).toBe(false);
      expect(suffix.split(sep)).not.toContain('..');
      await access(dirname(path));
    }
  } finally {await Promise.all([first.close(), second.close()]);}
  for (const path of paths) await expect(access(dirname(path))).rejects.toMatchObject({code: 'ENOENT'});
});

test('rejects a tracked or escaping screenshot destination before calling screenshot', async () => {
  const screenshots = await createTestScreenshots('casefile-screenshot-test-');
  const paths = [];
  const locator = {screenshot: async ({path}) => {paths.push(path);}};
  try {
    const tracked = new URL('../package.json', import.meta.url).pathname;
    await expect(screenshots.capture(locator, tracked)).rejects.toThrow('temporary directory');
    await expect(screenshots.capture(locator, '../tracked.png')).rejects.toThrow('temporary directory');
    expect(paths).toEqual([]);
  } finally {await screenshots.close();}
});
