/** Runs the image's readiness script against a temporary web root and a local server. */
import { execFile } from 'node:child_process';
import { mkdirSync, mkdtempSync, readFileSync, rmSync, writeFileSync } from 'node:fs';
import { createServer, type Server } from 'node:http';
import type { AddressInfo } from 'node:net';
import { tmpdir } from 'node:os';
import { join, resolve } from 'node:path';
import { afterEach, beforeEach, describe, expect, it } from 'vitest';

const SCRIPT = readFileSync(resolve(__dirname, '../../readyz.sh'), 'utf8');

let dir: string;
let server: Server;
let port: number;
let status: number;

/** Resolves to the exit code and output of the script with its fixed paths pointed at `dir`. */
function readyz(): Promise<{ code: number; out: string }> {
  const script = SCRIPT.replace(/\/usr\/share\/nginx\/html/g, join(dir, 'html'))
    .replace(/\/runtime\//g, `${join(dir, 'runtime')}/`)
    .replace(/http:\/\/127\.0\.0\.1\//g, `http://127.0.0.1:${port}/`);
  return new Promise((done) => {
    execFile('sh', ['-c', script], (error, stdout) => {
      done({ code: error ? Number(error.code) : 0, out: stdout.trim() });
    });
  });
}

beforeEach(async () => {
  dir = mkdtempSync(join(tmpdir(), 'readyz-'));
  mkdirSync(join(dir, 'html'));
  mkdirSync(join(dir, 'runtime'));
  writeFileSync(join(dir, 'html/index.html'), '<script type="module" src="/entry.js"></script>');
  writeFileSync(join(dir, 'html/entry.js'), '');
  writeFileSync(join(dir, 'runtime/__nkz_runtime__.js'), '');
  status = 200;
  server = createServer((req, res) => {
    res.statusCode = req.url === '/health' ? status : 404;
    res.end();
  });
  await new Promise<void>((done) => server.listen(0, '127.0.0.1', done));
  port = (server.address() as AddressInfo).port;
});

afterEach(async () => {
  await new Promise((done) => server.close(done));
  rmSync(dir, { recursive: true, force: true });
});

describe('readyz.sh', () => {
  it('is ready when the files are in place and the server answers', async () => {
    expect(await readyz()).toEqual({ code: 0, out: 'ready' });
  });

  it('is not ready while nothing listens', async () => {
    await new Promise((done) => server.close(done));
    expect(await readyz()).toEqual({ code: 1, out: 'nginx does not answer' });
  });

  it('is not ready when the server answers with an error', async () => {
    status = 503;
    expect(await readyz()).toEqual({ code: 1, out: 'nginx does not answer' });
  });

  it('is not ready when an entry script is missing', async () => {
    rmSync(join(dir, 'html/entry.js'));
    expect(await readyz()).toEqual({ code: 1, out: 'entry script /entry.js missing on disk' });
  });
});
