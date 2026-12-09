export type TestScreenshots = {
  readonly directory: string;
  // A Playwright Locator or Page: anything that can write a screenshot to a path.
  readonly capture: (target: {screenshot(options: {path: string}): Promise<unknown>}, filename: string) => Promise<void>;
  readonly close: () => Promise<void>;
};
export function createTestScreenshots(prefix: string): Promise<TestScreenshots>;
