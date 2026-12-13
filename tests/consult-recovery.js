const assert = require('node:assert/strict');
const { spawn } = require('node:child_process');
const { mkdtemp, rm } = require('node:fs/promises');
const { tmpdir } = require('node:os');
const path = require('node:path');
const { chromium } = require('playwright');

const modelQuestion = 'What counts as strength training?';
const safeQuestion = 'I want to get stronger at home with a resistance band. Show me options.';
const editedQuestion = 'I only have a resistance band and want to get stronger at home.';
const turnRoute = '**/api/consultations/*/turns';

function awaitOrigin(server) {
  return new Promise((resolve, reject) => {
    let output = '';
    const timer = setTimeout(() => reject(new Error('Local test server did not start.')), 10000);
    server.once('error', (error) => { clearTimeout(timer); reject(error); });
    server.once('exit', (code) => { clearTimeout(timer); reject(new Error(`Local test server exited (${code}).`)); });
    server.stdout.on('data', (chunk) => {
      output += chunk;
      const match = output.match(/http:\/\/127\.0\.0\.1:\d+/);
      if (match) { clearTimeout(timer); resolve(match[0]); }
    });
  });
}

async function open(page, origin) {
  await page.goto(`${origin}/consult.html`);
  await page.locator('#welcome').waitFor();
}

async function send(page, message) {
  await page.locator('#message').fill(message);
  await page.locator('#send').click();
}

function consultationId(page) {
  return new URL(page.url()).searchParams.get('consultation');
}

async function savedTurns(page, origin) {
  const response = await page.request.get(`${origin}/api/consultations/${consultationId(page)}`);
  if (response.status() === 404) return [];
  assert.equal(response.status(), 200);
  return (await response.json()).consultation.turns;
}

async function confirmedFailure(page, origin) {
  await open(page, origin);
  await send(page, modelQuestion);
  await page.getByText('The local model is unavailable. You can edit your message or try again.').waitFor();
  const id = consultationId(page);
  assert.ok(id);
  assert.equal((await savedTurns(page, origin)).length, 0);
  assert.equal(await page.locator('#message').inputValue(), modelQuestion);
  assert.equal(await page.locator('#send').isEnabled(), true);
  assert.equal(await page.locator('#check-reply').isHidden(), true);
  assert.equal(await page.locator('#retry-reply').isHidden(), true);

  await page.locator('#message').clear();
  assert.equal(await page.locator('#send').isDisabled(), true);
  await send(page, editedQuestion);
  await page.locator('#transcript .turn').waitFor();
  assert.equal(consultationId(page), id);
  const turns = await savedTurns(page, origin);
  assert.equal(turns.length, 1);
  assert.equal(turns[0].input.message, editedQuestion);

  const direction = page.locator('[data-direction="band-strength"]');
  await direction.click();
  await page.getByText('The local model is unavailable. You can edit your message or try again.').waitFor();
  assert.equal(await direction.isEnabled(), true);
  assert.equal(await page.locator('#retry-reply').isHidden(), true);
  assert.equal((await savedTurns(page, origin)).length, 1);
}

async function draftExamples(page, origin) {
  await open(page, origin);
  const message = page.locator('#message');
  const example = page.getByRole('button', { name: /Understand strength training/ });
  await example.click();
  assert.equal(await message.inputValue(), modelQuestion);
  await message.fill('My unsent question');

  let warning;
  page.once('dialog', async (dialog) => {
    warning = dialog.message();
    await dialog.dismiss();
  });
  await example.click();
  assert.equal(warning, 'Replace your current draft with this example?');
  assert.equal(await message.inputValue(), 'My unsent question');
  assert.equal(await message.evaluate((element) => element === document.activeElement), true);

  await page.reload();
  assert.equal(await message.inputValue(), 'My unsent question');
  page.once('dialog', (dialog) => dialog.accept());
  await example.click();
  assert.equal(await message.inputValue(), modelQuestion);
  assert.equal(consultationId(page), null);
}

async function lostResponse(page, origin) {
  await open(page, origin);
  let original;
  await page.route(turnRoute, async (route) => {
    original = route.request().postDataJSON();
    const response = await route.fetch();
    assert.equal(response.status(), 200);
    await route.abort('failed');
  }, { times: 1 });
  await send(page, safeQuestion);
  await page.locator('#check-reply').waitFor();
  assert.equal(await page.locator('#send').isDisabled(), true);
  assert.equal(await page.locator('#retry-reply').isVisible(), true);
  await page.locator('#message').fill(editedQuestion);
  assert.equal(await page.locator('#send').isDisabled(), true);

  await page.locator('#check-reply').click();
  await page.locator('#transcript .turn').waitFor();
  assert.equal(await page.locator('#message').inputValue(), editedQuestion);
  assert.equal(await page.locator('#send').isEnabled(), true);
  const turns = await savedTurns(page, origin);
  assert.equal(turns.length, 1);
  assert.equal(turns[0].requestId, original.requestId);
  assert.equal(turns[0].input.message, safeQuestion);
}

async function requestInFlight(page, origin) {
  await open(page, origin);
  let original;
  await page.route(turnRoute, async (route) => {
    original = route.request().postDataJSON();
    await route.fulfill({ status: 409, json: { code: 'request_pending' } });
  }, { times: 1 });
  await send(page, safeQuestion);
  await page.getByText('The original request is still running. Check for its reply before retrying.').waitFor();
  assert.equal(await page.locator('#send').isDisabled(), true);
  const retry = page.locator('#retry-reply');
  await retry.waitFor();
  await retry.click();
  await page.locator('#transcript .turn').waitFor();
  const turns = await savedTurns(page, origin);
  assert.equal(turns.length, 1);
  assert.equal(turns[0].requestId, original.requestId);
  assert.equal(turns[0].input.message, safeQuestion);
}

async function run() {
  const data = await mkdtemp(path.join(tmpdir(), 'coach-recovery-'));
  const server = spawn(process.env.AI_COACH_PYTHON || 'python3', [
    '-B', 'server.py', '--rules-only', '--port', '0', '--data', data,
  ], {
    cwd: path.resolve(__dirname, '..'),
    env: { ...process.env, LIFE_COACH_ORIGIN: '' },
    stdio: ['ignore', 'pipe', 'inherit'],
  });
  const checks = [confirmedFailure, draftExamples, lostResponse, requestInFlight];
  let browser;
  try {
    const origin = await awaitOrigin(server);
    browser = await chromium.launch({ executablePath: process.env.AI_COACH_CHROMIUM });
    for (const width of [390, 1440]) {
      for (const check of checks) {
        const page = await browser.newPage({ viewport: { width, height: 844 }, hasTouch: width < 500 });
        page.setDefaultTimeout(10000);
        const errors = [];
        page.on('pageerror', (error) => errors.push(error.message));
        try {
          await check(page, origin);
          assert.deepEqual(errors, []);
          console.log(`${width}px ${check.name} passed`);
        } finally {
          await page.close();
        }
      }
    }
  } finally {
    await browser?.close();
    if (server.exitCode === null && server.pid) {
      const closed = new Promise((resolve) => server.once('close', resolve));
      server.kill();
      await closed;
    }
    await rm(data, { recursive: true, force: true });
  }
}

run().catch((error) => { console.error(error); process.exitCode = 1; });
