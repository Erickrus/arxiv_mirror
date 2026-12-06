#!/usr/bin/env node
// Validate a mermaid diagram the exact way the chat UI renders it: load the
// SAME vendored mermaid.min.js in headless Chrome, run mermaid.parse(), and
// report the verdict. Chrome is launched fresh and closed when the check ends.
//
// Usage:  diagram source on stdin
//           printf 'graph TD\nA-->B' | node chat/check_mermaid.mjs
//         or a file argument
//           node chat/check_mermaid.mjs path/to/diagram.mmd
//
// Exit 0 + "OK" on valid syntax; exit 1 + "ERR: <mermaid message>" otherwise.
// Exit 2 for harness failures (no Chrome, timeout) so the agent can tell a
// bad diagram apart from a broken checker.

import { spawn } from "node:child_process";
import { readFileSync, mkdtempSync, rmSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const HERE = dirname(fileURLToPath(import.meta.url));
const MERMAID_JS = join(HERE, "..", "static", "vendor", "chat", "mermaid.min.js");

const CHROME_CANDIDATES = [
  process.env.CHROME_BIN,
  "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
  "/Applications/Chromium.app/Contents/MacOS/Chromium",
  "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
  "/usr/bin/google-chrome",
  "/usr/bin/chromium",
  "/usr/bin/chromium-browser",
].filter(Boolean);

function die(code, msg) { process.stdout.write(msg + "\n"); process.exit(code); }

// Drive headless Chrome over the DevTools Protocol. We attach to a page
// target (sessionId) and use Runtime.evaluate with awaitPromise:true so we
// actually wait for mermaid.parse()'s promise to settle — --dump-dom cannot.
async function validate(chrome, mermaidSrc, diagram) {
  const TIMEOUT_MS = 15000;
  const wsUrl = await new Promise((res, rej) => {
    let buf = "";
    const t = setTimeout(() => rej(new Error("Chrome did not expose a debug port")), 8000);
    chrome.stderr.on("data", d => {
      buf += d;
      const m = buf.match(/ws:\/\/\S+/);
      if (m) { clearTimeout(t); res(m[0]); }
    });
    chrome.on("exit", c => rej(new Error("Chrome exited early (code " + c + ")")));
  });

  const ws = new WebSocket(wsUrl);
  await new Promise((r, j) => { ws.onopen = r; ws.onerror = () => j(new Error("ws connect failed")); });

  let id = 0;
  const pend = new Map();
  ws.onmessage = e => {
    const m = JSON.parse(e.data);
    if (m.id && pend.has(m.id)) { pend.get(m.id)(m); pend.delete(m.id); }
  };
  const send = (method, params = {}, sessionId) => new Promise(r => {
    const i = ++id;
    pend.set(i, r);
    ws.send(JSON.stringify({ id: i, method, params, sessionId }));
  });

  const guard = new Promise((_, rej) =>
    setTimeout(() => rej(new Error("validation timed out")), TIMEOUT_MS));

  const work = (async () => {
    const { result: { targetId } } = await send("Target.createTarget", { url: "about:blank" });
    const { result: { sessionId } } = await send("Target.attachToTarget", { targetId, flatten: true });
    await send("Runtime.enable", {}, sessionId);
    const expr = mermaidSrc + ";\n(async()=>{"
      + "mermaid.initialize({startOnLoad:false,securityLevel:'loose'});"
      + "try{await mermaid.parse(" + JSON.stringify(diagram) + ");return 'OK';}"
      + "catch(e){return 'ERR: '+((e&&e.message)||String(e)).split('\\n').slice(0,4).join(' / ');}"
      + "})()";
    const r = await send("Runtime.evaluate",
      { expression: expr, awaitPromise: true, returnByValue: true }, sessionId);
    if (r.result?.exceptionDetails)
      return "ERR: evaluation threw: " + (r.result.exceptionDetails.text || "unknown");
    return r.result?.result?.value ?? "ERR: no verdict returned";
  })();

  try { return await Promise.race([work, guard]); }
  finally { try { ws.close(); } catch {} }
}

async function readInput() {
  if (process.argv[2]) return readFileSync(process.argv[2], "utf8");
  const chunks = [];
  for await (const c of process.stdin) chunks.push(c);
  return Buffer.concat(chunks).toString("utf8");
}

async function main() {
  const src = (await readInput()).replace(/\s+$/, "");
  if (!src.trim()) die(1, "ERR: empty diagram");

  const { existsSync } = await import("node:fs");
  const chromeBin = CHROME_CANDIDATES.find(p => existsSync(p));
  if (!chromeBin) die(2, "ERR: no Chrome/Chromium found (set CHROME_BIN)");

  let mermaidSrc;
  try { mermaidSrc = readFileSync(MERMAID_JS, "utf8"); }
  catch { die(2, "ERR: cannot read " + MERMAID_JS); }

  const profile = mkdtempSync(join(tmpdir(), "mmdchk-"));
  const chrome = spawn(chromeBin, [
    "--headless=new", "--disable-gpu", "--no-sandbox",
    "--remote-debugging-port=0", "--user-data-dir=" + profile, "about:blank",
  ], { stdio: ["ignore", "ignore", "pipe"] });

  const cleanup = () => {
    try { chrome.kill("SIGKILL"); } catch {}
    try { rmSync(profile, { recursive: true, force: true }); } catch {}
  };
  process.on("exit", cleanup);

  const verdict = await validate(chrome, mermaidSrc, src).catch(e => {
    cleanup();
    die(2, "ERR: " + (e && e.message ? e.message : e));
  });

  cleanup();
  if (verdict === "OK") die(0, "OK");
  die(1, verdict);
}

main();
