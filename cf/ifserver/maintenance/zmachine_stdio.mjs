#!/usr/bin/env node
import fs from 'node:fs';
import readline from 'node:readline';
import { fileURLToPath } from 'node:url';
import path from 'node:path';

const here = path.dirname(fileURLToPath(import.meta.url));
const runtimeUrl = new URL('../../Runtime/Libs/ZMachine/dist/index.js', import.meta.url);
const { ZMachine } = await import(runtimeUrl.href);
const { createQuetzalSave, parseQuetzalSave, verifySaveCompatibility, decompressMemory } = await import(new URL('../../Runtime/Libs/ZMachine/dist/core/state/Quetzal.js', import.meta.url).href);

function parseArgs(argv) {
  const out = { story: '', randomSeed: 1, restoreSnapshot: '', checkpointPath: '' };
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--story') out.story = argv[++i] || '';
    else if (argv[i] === '--random-seed') out.randomSeed = Number(argv[++i] || 1);
    else if (argv[i] === '--restore-snapshot') out.restoreSnapshot = argv[++i] || '';
    else if (argv[i] === '--checkpoint-path') out.checkpointPath = argv[++i] || '';
  }
  if (!out.story) throw new Error('zmachine stdio host requires --story');
  return out;
}

class StdioIO {
  constructor() {
    this.version = 0;
    this.currentWindow = 0;
    this.pending = null;
    this.hasQuit = false;
    this.hasRestarted = false;
    this.saved = null;
    this.queuedInput = [];
    this.transcriptTail = '';
    this.reachedLineInput = false;
    this.autoRestoreAnswered = false;
    this.onInputRequest = null;
  }
  initialize(version) { this.version = version; }
  print(text) { const value=String(text); this.transcriptTail=(this.transcriptTail+value).slice(-2000); process.stdout.write(value); }
  printLine(text) { this.print(String(text) + '\n'); }
  newLine() { this.print('\n'); }
  readLine(maxLength, timeout = 0) {
    this.reachedLineInput = true;
    if (!this.autoRestoreAnswered && /restore\s+(?:a\s+)?saved\s+game/i.test(this.transcriptTail)) { this.autoRestoreAnswered = true; return Promise.resolve({ text: 'no', terminator: 13 }); }
    return this._wait('line', maxLength, timeout);
  }
  readChar(timeout = 0) {
    if (!this.reachedLineInput) return Promise.resolve(32);
    return this._wait('char', 1, timeout);
  }
  _wait(kind, maxLength, timeout) {
    if (this.pending) return Promise.reject(new Error('concurrent Z-machine input request'));
    // Some classic Infocom stories print their own `>` parser prompt before
    // issuing the Z-machine line-input opcode.  The maintenance host's input
    // marker must not turn that into `>> `, because the replay synchronizer
    // intentionally recognizes one prompt token at the beginning of a line.
    // If the story already emitted the line prompt, terminate it with the
    // marker's trailing space; otherwise emit the host marker normally.
    if (this.onInputRequest) this.onInputRequest();
    if (kind === 'line' && /(^|\n)>[ \t]*$/.test(this.transcriptTail)) {
      // The story already emitted a complete parser prompt.  Do not append a
      // second host marker: the replay synchronizer can use the story's own
      // line-leading `> ` as the input-request marker.
    } else process.stdout.write(kind === 'char' ? ') ' : '> ');
    return new Promise((resolve) => {
      this.pending = { kind, maxLength, resolve };
      if (this.queuedInput.length) this.submit(this.queuedInput.shift());
    });
  }
  submit(line) {
    const p = this.pending;
    if (!p) { this.queuedInput.push(String(line)); return true; }
    this.pending = null;
    if (p.kind === 'char') {
      const c = String(line || ' ').charAt(0) || ' ';
      p.resolve(c === '\n' ? 13 : c.charCodeAt(0));
    } else {
      p.resolve({ text: String(line).slice(0, p.maxLength), terminator: 13 });
    }
    return true;
  }
  quit() { this.hasQuit = true; }
  restart() { this.hasRestarted = true; }
  setWindow(window) { this.currentWindow = window; }
  splitWindow(_lines) {}
  eraseWindow(_window) {}
  eraseLine() {}
  setCursor(_line, _column) {}
  getCursor() { return { line: 1, column: 1 }; }
  setTextStyle(_style) {}
  setBufferMode(_mode) {}
  setForegroundColor(_color) {}
  setBackgroundColor(_color) {}
  soundEffect(_number, _effect, _volume) {}
  setOutputStream(_stream, _enable, _table) {}
  setInputStream(_stream) {}
  showStatusLine(location, score, turns, isTime) {
    process.stdout.write(`\n${location}${isTime ? ` ${score}:${String(turns).padStart(2,'0')}` : ` ${score}/${turns}`}\n`);
  }
  async save(data) { this.saved = new Uint8Array(data); return true; }
  async restore() { return this.saved ? new Uint8Array(this.saved) : null; }
}

function readU32BE(bytes, offset) {
  if (offset < 0 || offset + 4 > bytes.length) throw new Error(`truncated Blorb integer at offset ${offset}`);
  return bytes.readUInt32BE(offset);
}

function extractZCode(bytes, sourcePath) {
  if (bytes.length < 12 || bytes.toString('ascii', 0, 4) !== 'FORM') return bytes;
  if (bytes.toString('ascii', 8, 12) !== 'IFRS') {
    throw new Error(`unsupported IFF FORM (expected IFRS Blorb): ${sourcePath}`);
  }

  const formEnd = 8 + readU32BE(bytes, 4);
  if (formEnd > bytes.length) throw new Error(`truncated Blorb FORM: ${sourcePath}`);
  let resourceIndex = null;
  const chunks = new Map();
  for (let offset = 12; offset + 8 <= formEnd;) {
    const id = bytes.toString('ascii', offset, offset + 4);
    const size = readU32BE(bytes, offset + 4);
    const dataStart = offset + 8;
    const dataEnd = dataStart + size;
    if (dataEnd > formEnd) throw new Error(`truncated Blorb chunk ${id} at offset ${offset}: ${sourcePath}`);
    chunks.set(offset, { id, dataStart, dataEnd });
    if (id === 'RIdx') resourceIndex = bytes.subarray(dataStart, dataEnd);
    offset = dataEnd + (size & 1);
  }
  if (!resourceIndex || resourceIndex.length < 4) throw new Error(`Blorb has no valid RIdx resource index: ${sourcePath}`);
  const count = readU32BE(resourceIndex, 0);
  if (resourceIndex.length < 4 + count * 12) throw new Error(`truncated Blorb RIdx: ${sourcePath}`);
  for (let i = 0; i < count; i++) {
    const entry = 4 + i * 12;
    const usage = resourceIndex.toString('ascii', entry, entry + 4);
    const resourceNumber = readU32BE(resourceIndex, entry + 4);
    const chunkOffset = readU32BE(resourceIndex, entry + 8);
    if (usage !== 'Exec' || resourceNumber !== 0) continue;
    const chunk = chunks.get(chunkOffset);
    if (!chunk) throw new Error(`Blorb Exec resource points to missing chunk at offset ${chunkOffset}: ${sourcePath}`);
    if (chunk.id !== 'ZCOD') throw new Error(`Blorb Exec resource is ${chunk.id}, not ZCOD: ${sourcePath}`);
    return bytes.subarray(chunk.dataStart, chunk.dataEnd);
  }
  throw new Error(`Blorb contains no Exec/0 ZCOD resource: ${sourcePath}`);
}

const args = parseArgs(process.argv.slice(2));
const sourcePath = path.resolve(args.story);
const bytes = fs.readFileSync(sourcePath);
const zcode = extractZCode(bytes, sourcePath);
const story = zcode.buffer.slice(zcode.byteOffset, zcode.byteOffset + zcode.byteLength);
const io = new StdioIO();
const machine = ZMachine.load(story, io);
const originalDynamicMemory = new Uint8Array(zcode.subarray(0, machine.memory.staticBase));
function readCinterForgeRngState(data) {
  if (data.length < 12 || Buffer.from(data.subarray(0, 4)).toString('ascii') !== 'FORM') return null;
  for (let offset = 12; offset + 8 <= data.length;) {
    const id = Buffer.from(data.subarray(offset, offset + 4)).toString('ascii');
    const size = ((data[offset + 4] << 24) | (data[offset + 5] << 16) | (data[offset + 6] << 8) | data[offset + 7]) >>> 0;
    const dataStart = offset + 8;
    if (dataStart + size > data.length) break;
    if (id === 'CFRN' && size >= 4) return ((data[dataStart] << 24) | (data[dataStart + 1] << 16) | (data[dataStart + 2] << 8) | data[dataStart + 3]) >>> 0;
    offset = dataStart + size + (size & 1);
  }
  return null;
}
function appendCinterForgeRngState(saveData, rngState) {
  const source = new Uint8Array(saveData);
  const result = new Uint8Array(source.length + 12);
  result.set(source, 0);
  const offset = source.length;
  result.set(Buffer.from('CFRN', 'ascii'), offset);
  result[offset + 7] = 4;
  const state = rngState >>> 0;
  result[offset + 8] = (state >>> 24) & 0xff;
  result[offset + 9] = (state >>> 16) & 0xff;
  result[offset + 10] = (state >>> 8) & 0xff;
  result[offset + 11] = state & 0xff;
  const formSize = result.length - 8;
  result[4] = (formSize >>> 24) & 0xff;
  result[5] = (formSize >>> 16) & 0xff;
  result[6] = (formSize >>> 8) & 0xff;
  result[7] = formSize & 0xff;
  return result;
}
function restoreMachineSnapshot(snapshotPath) {
  const data = new Uint8Array(fs.readFileSync(snapshotPath));
  const save = parseQuetzalSave(data);
  if (!verifySaveCompatibility(save, machine.memory)) throw new Error(`incompatible Quetzal snapshot: ${snapshotPath}`);
  const dynamic = save.isCompressed ? decompressMemory(save.dynamicMemory, originalDynamicMemory) : save.dynamicMemory;
  const restoreSize = Math.min(dynamic.length, machine.memory.staticBase);
  for (let i = 0; i < restoreSize; i++) machine.memory.writeByte(i, dynamic[i]);
  machine.stack.restore(save.callStack);
  machine._pc = save.gameId.pc;
  const rngState = readCinterForgeRngState(data);
  if (rngState !== null) machine.executor.randomXorshiftState = rngState >>> 0;
}
function writeMachineSnapshot(snapshotPath) {
  if (!snapshotPath) return;
  let data = createQuetzalSave(machine.memory, machine.stack.snapshot(), machine.pc, originalDynamicMemory);
  data = appendCinterForgeRngState(data, machine.executor.randomXorshiftState);
  const resolved = path.resolve(snapshotPath);
  fs.mkdirSync(path.dirname(resolved), { recursive: true });
  const temporary = `${resolved}.${process.pid}.tmp`;
  fs.writeFileSync(temporary, data);
  fs.renameSync(temporary, resolved);
}
io.onInputRequest = () => writeMachineSnapshot(args.checkpointPath);
// The maintenance host's --random-seed must control the interpreter PRNG.
// The upstream VM defaults to Date.now()/Math.random(), so merely parsing the
// flag is not enough: deterministic solution replay would otherwise be random.
if (!Number.isFinite(args.randomSeed) || args.randomSeed < 1) {
  throw new Error(`--random-seed must be a positive integer, got ${args.randomSeed}`);
}
machine.executor.setRandomSeed(Math.trunc(args.randomSeed));
if (args.restoreSnapshot) restoreMachineSnapshot(path.resolve(args.restoreSnapshot));
const rl = readline.createInterface({ input: process.stdin, crlfDelay: Infinity, terminal: false });
let failed = false;
const running = machine.run().catch((error) => {
  failed = true;
  process.stderr.write(`\n[zmachine-js] ${error?.stack || error}\n`);
  process.exitCode = 1;
});
rl.on('line', (line) => { io.submit(line); });
rl.on('close', () => {
  const finishOnIdle = () => {
    if (io.pending && io.queuedInput.length === 0) process.exit(0);
    else setTimeout(finishOnIdle, 10);
  };
  setTimeout(finishOnIdle, 10);
});
await running;
rl.close();
if (failed) process.exitCode = 1;
