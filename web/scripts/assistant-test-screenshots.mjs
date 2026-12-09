import assert from 'node:assert/strict';
import {mkdtemp, rm} from 'node:fs/promises';
import {tmpdir} from 'node:os';
import {isAbsolute, join, relative, resolve, sep} from 'node:path';

export async function createTestScreenshots(prefix) {
  const directory = await mkdtemp(join(tmpdir(), prefix));
  return {
    directory,
    async capture(locator, filename) {
      const path = resolve(directory, filename), suffix = relative(directory, path);
      assert.ok(suffix && !isAbsolute(suffix) && !suffix.split(sep).includes('..'),
        'screenshots must stay in the temporary directory');
      await locator.screenshot({path});
    },
    close: () => rm(directory, {recursive: true, force: true}),
  };
}
