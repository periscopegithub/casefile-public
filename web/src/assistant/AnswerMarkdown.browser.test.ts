import {expect as browserExpect} from '@playwright/test';
import {afterAll, beforeAll, expect, test} from 'vitest';
import {answerReviewBrowser, captureAnswerReview} from './answerReviewBrowser.testSupport';

let fixture: Awaited<ReturnType<typeof answerReviewBrowser>>;
beforeAll(async () => {fixture = await answerReviewBrowser();}, 120000);
afterAll(async () => {await fixture?.browser.close();}, 60000);

test('keeps escaped text and actionable citation markers while the Markdown chunk is delayed', async () => {
  const page = await fixture.browser.newPage({viewport: {width: 1280, height: 800}});
  const state = await fixture.mount(page, {markdown: 'hold'});
  try {
    await browserExpect(page.getByText('Sources (1)', {exact: true})).toBeVisible();
    expect(state.markdownRequests).toHaveLength(0);
    await page.getByRole('button', {name: 'Show AI answer'}).click();
    await browserExpect.poll(() => state.markdownRequests.length, {timeout: 2000}).toBe(1);
    const fallback = page.locator('.assistant-markdown-fallback');
    await browserExpect(fallback).toContainText('# Heading');
    await browserExpect(fallback).toContainText('*approved* by J_Smith_');
    await browserExpect(fallback).toContainText('<script>alert(1)</script>');
    await browserExpect(fallback).toContainText('[Unavailable reference]');
    await browserExpect(fallback.locator('a, script, em')).toHaveCount(0);
    expect(await fallback.evaluate(element => getComputedStyle(element).whiteSpace)).toBe('pre-wrap');
    const markers = fallback.getByRole('button', {name: 'Reference 1 · Evidence · Document page 2', exact: true});
    await browserExpect(markers).toHaveCount(2);
    await markers.first().focus();
    await browserExpect(page.getByRole('tooltip')).toContainText('From the record');
    await markers.first().click();
    await browserExpect(page.getByLabel('Opened source')).toHaveText('evidence-hash');
    await captureAnswerReview(page, 10, 'pending-citation');
    state.release();
    await browserExpect(page.getByRole('heading', {name: 'Heading', exact: true})).toBeVisible();
    await browserExpect(page.locator('.assistant-markdown table')).toBeVisible();
    await browserExpect(page.locator('.assistant-markdown em')).toHaveText('approved');
    const link = page.getByRole('link', {name: /Read more/});
    await browserExpect(link).toHaveAttribute('target', '_blank');
    await browserExpect(link).toHaveAttribute('rel', 'noopener noreferrer');
    await browserExpect(link.locator('[aria-label="External link"]')).toHaveText('↗');
    await browserExpect(page.locator('.assistant-markdown script')).toHaveCount(0);
    await browserExpect(page.locator('.assistant-markdown-fallback')).toHaveCount(0);
    await captureAnswerReview(page, 10, 'loaded-markdown');
    expect(state.errors).toEqual([]); expect(state.outbound).toEqual([]);
  } finally {state.release(); await page.close();}
}, 15000);

test('retains a usable plain-text answer and citations when the Markdown chunk cannot load', async () => {
  const page = await fixture.browser.newPage();
  try {
    const state = await fixture.mount(page, {markdown: 'fail'});
    await page.getByRole('button', {name: 'Show AI answer'}).click();
    await browserExpect.poll(() => state.markdownRequests.length, {timeout: 2000}).toBe(1);
    const fallback = page.locator('.assistant-markdown-fallback');
    await browserExpect(fallback).toContainText('# Heading');
    await fallback.getByRole('button', {name: 'Reference 1 · Evidence · Document page 2', exact: true}).first().click();
    await browserExpect(page.getByLabel('Opened source')).toHaveText('evidence-hash');
    await browserExpect(page.getByText('Sources (1)', {exact: true})).toBeVisible();
    await captureAnswerReview(page, 10, 'failed-chunk-citation');
    expect(state.errors).toEqual([]); expect(state.outbound).toEqual([]);
  } finally {await page.close();}
}, 15000);
