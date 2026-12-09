import {expect, test} from 'vitest';
import {readFile} from 'node:fs/promises';
import ts from 'typescript';

test('standalone card typechecking has a bounded timeout suitable for a loaded test runner', async () => {
  const source = await readFile(new URL('./assistant-card-contract.test.mjs', import.meta.url), 'utf8');
  const file = ts.createSourceFile('assistant-card-contract.test.mjs', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.JS);
  const registration = file.statements.find(statement => ts.isExpressionStatement(statement)
    && ts.isCallExpression(statement.expression)
    && statement.expression.arguments[0]?.text === 'standalone card sources typecheck against the host ABI without emitting runtime imports');
  expect(registration, 'the actual card typechecking test must remain registered').toBeDefined();
  const timeout = registration.expression.arguments[2];
  expect(timeout, 'card typechecking must override Vitest’s 5-second default').toBeDefined();
  expect(ts.isNumericLiteral(timeout)).toBe(true);
  expect(Number(timeout.text)).toBeGreaterThanOrEqual(30000);
  expect(Number(timeout.text)).toBeLessThanOrEqual(60000);
});

test('every asynchronous card compilation also gets the loaded-runner timeout', async () => {
  const source = await readFile(new URL('./assistant-card-contract.test.mjs', import.meta.url), 'utf8');
  const file = ts.createSourceFile('assistant-card-contract.test.mjs', source, ts.ScriptTarget.Latest, true, ts.ScriptKind.JS);
  const configuration = file.statements.find(statement => ts.isExpressionStatement(statement)
    && ts.isCallExpression(statement.expression) && statement.expression.expression.getText(file) === 'vi.setConfig');
  expect(configuration, 'the entire card contract file needs a realistic timeout, including async compilation').toBeDefined();
  const timeout = configuration.expression.arguments[0].properties.find(property => property.name.text === 'testTimeout').initializer;
  expect(ts.isNumericLiteral(timeout)).toBe(true);
  expect(Number(timeout.text)).toBeGreaterThanOrEqual(30000);
  expect(Number(timeout.text)).toBeLessThanOrEqual(60000);
});
