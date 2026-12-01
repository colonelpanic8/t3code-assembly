const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const { once } = require("node:events");
const { mkdtemp, rm } = require("node:fs/promises");
const { createRequire } = require("node:module");
const { tmpdir } = require("node:os");
const path = require("node:path");
const { createInterface } = require("node:readline");
const { setTimeout: delay } = require("node:timers/promises");

const requireFromSource = createRequire(path.resolve("source/scripts/package.json"));
const { chromium } = requireFromSource("playwright-core");
const startTimeout = 60_000;
const appUrl = /^t3code:\/\/app\b/;

async function waitForRendererEndpoint(app) {
  const lines = createInterface({ input: app.stderr });
  const controller = new AbortController();
  const deadline = delay(startTimeout, undefined, { signal: controller.signal }).then(() => {
    throw new Error("Timed out waiting for Electron's renderer debugging endpoint");
  });
  const endpoint = async () => {
    for await (const line of lines) {
      const match = /^DevTools listening on (ws:\/\/127\.0\.0\.1:\d+\/.*)$/.exec(line);
      if (match) return match[1];
    }
    throw new Error("Electron closed stderr before opening its renderer debugging endpoint");
  };
  try {
    return await Promise.race([endpoint(), deadline]);
  } finally {
    controller.abort();
    lines.close();
  }
}

async function main() {
  const home = await mkdtemp(path.join(tmpdir(), "t3code-client-"));
  const env = { ...process.env };
  delete env.NODE_OPTIONS;
  delete env.ELECTRON_RUN_AS_NODE;
  // Packaged builds disable the main-process inspector used by Playwright's Electron launcher.
  const app = spawn(path.resolve(process.argv[2]), ["--remote-debugging-port=0"], {
    env: {
      ...env,
      APPDATA: path.join(home, "appdata"),
      T3CODE_HOME: path.join(home, "t3"),
      T3CODE_TELEMETRY_ENABLED: "false",
    },
    stdio: ["ignore", "inherit", "pipe"],
  });
  app.stderr.pipe(process.stderr, { end: false });
  const exited = once(app, "close");
  let browser;
  try {
    const endpoint = await Promise.race([
      waitForRendererEndpoint(app),
      exited.then(([code, signal]) => {
        throw new Error(`Electron exited before opening a window (${code ?? signal})`);
      }),
    ]);
    browser = await chromium.connectOverCDP(endpoint, { noDefaults: true });
    const [context] = browser.contexts();
    const window =
      context.pages()[0] ?? (await context.waitForEvent("page", { timeout: startTimeout }));
    await window.waitForURL(appUrl, { timeout: startTimeout });
    await window.waitForFunction(() => window.desktopBridge?.getBackendModeState?.(), undefined, {
      timeout: startTimeout,
    });
    const mode = await window.evaluate(() => window.desktopBridge.getBackendModeState());
    assert.equal(mode.effectiveMode, "client-only");
    assert.equal(mode.source, "settings");
    console.log("The installed desktop opened in client-only mode.");
  } finally {
    try {
      await browser?.close();
    } finally {
      app.kill();
      await exited.catch(() => {});
      await rm(home, { recursive: true, force: true, maxRetries: 5 });
    }
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});
