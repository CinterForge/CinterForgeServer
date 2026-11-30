/**
 * Z-Machine
 *
 * The main class that ties together all Z-machine components.
 * This is the primary interface for running Z-machine games.
 *
 * Usage:
 * ```typescript
 * const io = new WebIOAdapter(/* ... *\/);
 * const zm = await ZMachine.load(storyData, io);
 * await zm.run();
 * ```
 *
 * Reference: Z-Machine Specification
 *
 * @module
 */
import { Memory } from './memory/Memory.js';
import { Header, HeaderAddress } from './memory/Header.js';
import { Stack } from './cpu/Stack.js';
import { Variables } from './variables/Variables.js';
import { Decoder } from './instructions/Decoder.js';
import { Executor } from './execution/Executor.js';
import { ObjectTable } from './objects/ObjectTable.js';
import { Properties } from './objects/Properties.js';
import { Dictionary } from './dictionary/Dictionary.js';
import { Tokenizer } from './dictionary/Tokenizer.js';
import { ZCharDecoder } from './text/ZCharDecoder.js';
import { IOError } from './errors/ZMachineError.js';
/**
 * Z-Machine run state
 */
export var RunState;
(function (RunState) {
    /** Not started yet */
    RunState["Stopped"] = "stopped";
    /** Running normally */
    RunState["Running"] = "running";
    /** Waiting for user input */
    RunState["WaitingForInput"] = "waiting";
    /** Game has ended (quit or restart) */
    RunState["Halted"] = "halted";
})(RunState || (RunState = {}));
/**
 * The Z-Machine virtual machine
 */
export class ZMachine {
    memory;
    header;
    stack;
    variables;
    decoder;
    executor;
    objectTable;
    properties;
    dictionary;
    tokenizer;
    textDecoder;
    io;
    version;
    _pc;
    _state = RunState.Stopped;
    /** Original story data for restart */
    originalStory;
    /**
     * Create a new Z-Machine instance
     *
     * @param storyData The story file data
     * @param io The I/O adapter for input/output
     */
    constructor(storyData, io) {
        // Keep original for restart
        this.originalStory = storyData.slice(0);
        this.memory = new Memory(storyData);
        this.header = new Header(this.memory);
        this.version = this.header.version;
        this.io = io;
        // Initialize components
        this.stack = new Stack();
        this.stack.initialize(0); // No locals at top level
        this.variables = new Variables(this.memory, this.stack, this.header.globalsAddress);
        this.textDecoder = new ZCharDecoder(this.memory, this.version, this.header.abbreviationsAddress);
        this.decoder = new Decoder(this.memory, this.version);
        this.decoder.setTextDecoder((addr) => this.textDecoder.decode(addr));
        this.executor = new Executor(this.memory, this.header, this.stack, this.variables, this.version, io, this.textDecoder);
        this.objectTable = new ObjectTable(this.memory, this.version, this.header.objectTableAddress);
        this.properties = new Properties(this.memory, this.version, this.objectTable);
        this.dictionary = new Dictionary(this.memory, this.version, this.header.dictionaryAddress);
        this.tokenizer = new Tokenizer(this.memory, this.version, this.dictionary);
        // Initialize PC
        this._pc = this.header.initialPC;
        // Initialize interpreter info in header for V4+
        if (this.version >= 4) {
            // Interpreter number: 6 = IBM PC
            // Interpreter version: ASCII character for version
            this.header.setInterpreterInfo(6, 'Z'.charCodeAt(0));
            // Set default screen dimensions (80x25 terminal)
            this.header.setScreenDimensions(80, 25);
            // Set FLAGS1 interpreter capabilities for V4+
            // Bit 2: Boldface available
            // Bit 3: Italic available
            // Bit 4: Fixed-space style available
            // Bit 7: Timed keyboard input available
            this.memory.writeByte(HeaderAddress.FLAGS1, 0b10011100); // bits 2,3,4,7
            // For V5+, also set font dimensions and colors
            if (this.version >= 5) {
                // Font width (1 unit per char) and height (1 unit per line)
                this.memory.writeByte(HeaderAddress.FONT_WIDTH, 1);
                this.memory.writeByte(HeaderAddress.FONT_HEIGHT, 1);
                // Default colors: white on black
                // Color 2 = black, Color 9 = white (standard Z-machine colors)
                this.memory.writeByte(HeaderAddress.DEFAULT_BACKGROUND, 2);
                this.memory.writeByte(HeaderAddress.DEFAULT_FOREGROUND, 9);
                // Standard revision 1.1
                this.memory.writeByte(HeaderAddress.STANDARD_REVISION, 1); // major
                this.memory.writeByte(HeaderAddress.STANDARD_REVISION + 1, 1); // minor
            }
        }
    }
    /**
     * Load a Z-machine story file
     *
     * @param storyData The story file data (ArrayBuffer or Uint8Array)
     * @param io The I/O adapter
     * @returns A new ZMachine instance
     */
    static load(storyData, io) {
        let buffer;
        if (storyData instanceof Uint8Array) {
            // Copy to a new ArrayBuffer to handle SharedArrayBuffer case
            buffer = new ArrayBuffer(storyData.byteLength);
            new Uint8Array(buffer).set(storyData);
        }
        else {
            buffer = storyData;
        }
        return new ZMachine(buffer, io);
    }
    /**
     * Current program counter
     */
    get pc() {
        return this._pc;
    }
    /**
     * Current run state
     */
    get state() {
        return this._state;
    }
    /** Flag to prevent multiple parallel run() calls */
    isRunning = false;
    /**
     * Run the Z-machine until it halts or needs input
     *
     * @returns The run state when execution pauses
     */
    async run() {
        // Prevent multiple parallel run() calls
        if (this.isRunning) {
            throw new Error('ZMachine.run() called while already running');
        }
        this.isRunning = true;
        this._state = RunState.Running;
        try {
            while (this._state === RunState.Running) {
                await this.step();
            }
        }
        finally {
            this.isRunning = false;
        }
        return this._state;
    }
    /**
     * Execute a single instruction
     */
    async step() {
        if (this._state === RunState.Halted) {
            return;
        }
        // Decode instruction at current PC
        const instruction = this.decoder.decode(this._pc);
        // Execute instruction
        const result = await this.executor.execute(instruction);
        // Handle result
        if (result.halted) {
            this._state = RunState.Halted;
            return;
        }
        if (result.waitingForInput) {
            this._state = RunState.WaitingForInput;
            return;
        }
        // Update PC
        if (result.jumpTo !== undefined) {
            this._pc = result.jumpTo;
        }
        else if (result.nextPC !== undefined) {
            this._pc = result.nextPC;
        }
        else {
            // Should not happen - advance by instruction length as fallback
            this._pc = instruction.address + instruction.length;
        }
    }
    /**
     * Provide input when waiting for it
     *
     * Note: This is an alternative push-based API for input.
     * The primary path is through IOAdapter.readLine() which is
     * called by the read opcodes and awaited asynchronously.
     *
     * @param _input The input text (currently unused - reserved for future use)
     */
    async provideInput(_input) {
        if (this._state !== RunState.WaitingForInput) {
            throw new IOError('Not waiting for input');
        }
        // The actual input handling happens through IOAdapter.readLine()
        // which the read opcode awaits. This method is reserved for
        // potential push-based input scenarios.
        this._state = RunState.Running;
    }
    /**
     * Restart the game
     */
    restart() {
        // Re-copy dynamic memory from original
        const dynamicEnd = this.header.staticMemoryBase;
        for (let i = 0; i < dynamicEnd; i++) {
            const original = new DataView(this.originalStory);
            this.memory.writeByte(i, original.getUint8(i));
        }
        // Reset stack
        this.stack.clear();
        this.stack.initialize(0);
        // Reset PC
        this._pc = this.header.initialPC;
        this._state = RunState.Stopped;
    }
    /**
     * Get an object's short name
     */
    getObjectName(objectNum) {
        const nameInfo = this.objectTable.getShortNameAddress(objectNum);
        if (nameInfo.lengthBytes === 0) {
            return '';
        }
        const result = this.textDecoder.decode(nameInfo.address);
        return result.text;
    }
    /**
     * Print text at an address
     */
    printText(address) {
        const result = this.textDecoder.decode(address);
        return result.text;
    }
    /**
     * Look up a word in the dictionary
     */
    lookupWord(word) {
        const tokens = this.tokenizer.tokenize(word);
        if (tokens.length === 0) {
            return 0;
        }
        return tokens[0].dictionaryAddress;
    }
}
//# sourceMappingURL=ZMachine.js.map