/**
 * Stack Frame for Z-machine routine calls
 *
 * Each routine call creates a new stack frame containing:
 * - Return address (where to resume after routine returns)
 * - Local variables (0-15 per routine)
 * - Evaluation stack for the routine
 * - Store variable (where to put return value)
 *
 * Reference: Z-Machine Specification §5
 *
 * @module
 */
import { StackError } from '../errors/ZMachineError.js';
/**
 * Represents a single routine call frame on the call stack
 */
export class StackFrame {
    /** Address to return to when routine completes */
    returnPC;
    /** Variable to store return value (undefined for V3 call with no store) */
    storeVariable;
    /** Local variables for this routine (0-15) */
    locals;
    /** Evaluation stack for this routine */
    evalStack;
    /** Number of arguments passed to this routine (for argc checks) */
    argumentCount;
    /**
     * Create a new stack frame
     *
     * @param returnPC - Address to return to when routine completes
     * @param storeVariable - Variable to store return value (undefined if discarded)
     * @param localCount - Number of local variables (0-15)
     * @param argumentCount - Number of arguments passed
     */
    constructor(returnPC, storeVariable, localCount, argumentCount) {
        if (localCount < 0 || localCount > 15) {
            throw new StackError(`Invalid local variable count: ${localCount} (must be 0-15)`);
        }
        this.returnPC = returnPC;
        this.storeVariable = storeVariable;
        this.locals = new Array(localCount).fill(0);
        this.evalStack = [];
        this.argumentCount = argumentCount;
    }
    /**
     * Get the number of local variables in this frame
     */
    get localCount() {
        return this.locals.length;
    }
    /**
     * Get the current evaluation stack depth
     */
    get stackDepth() {
        return this.evalStack.length;
    }
    /**
     * Get a local variable value
     *
     * @param index - Local variable number (0-14, as 1-15 in opcodes)
     * @returns The variable value
     */
    getLocal(index) {
        if (index < 0 || index >= this.locals.length) {
            throw new StackError(`Local variable ${index + 1} out of range (routine has ${this.locals.length} locals)`);
        }
        return this.locals[index];
    }
    /**
     * Set a local variable value
     *
     * @param index - Local variable number (0-14, as 1-15 in opcodes)
     * @param value - The value to set
     */
    setLocal(index, value) {
        if (index < 0 || index >= this.locals.length) {
            throw new StackError(`Local variable ${index + 1} out of range (routine has ${this.locals.length} locals)`);
        }
        this.locals[index] = value & 0xffff;
    }
    /**
     * Initialize local variables with values (for V3 routine headers or arguments)
     *
     * @param values - Array of initial values
     */
    initializeLocals(values) {
        for (let i = 0; i < values.length && i < this.locals.length; i++) {
            this.locals[i] = values[i] & 0xffff;
        }
    }
    /**
     * Push a value onto the evaluation stack
     *
     * @param value - The value to push
     */
    push(value) {
        this.evalStack.push(value & 0xffff);
    }
    /**
     * Pop a value from the evaluation stack
     *
     * @returns The popped value
     * @throws Error if stack is empty
     */
    pop() {
        if (this.evalStack.length === 0) {
            throw new StackError('Stack underflow: cannot pop from empty evaluation stack');
        }
        return this.evalStack.pop();
    }
    /**
     * Peek at the top of the evaluation stack without removing it
     *
     * @returns The top value
     * @throws Error if stack is empty
     */
    peek() {
        if (this.evalStack.length === 0) {
            throw new StackError('Stack underflow: cannot peek at empty evaluation stack');
        }
        return this.evalStack[this.evalStack.length - 1];
    }
    /**
     * Get a copy of all local variables (for save/restore)
     */
    getLocalsSnapshot() {
        return [...this.locals];
    }
    /**
     * Get a copy of the evaluation stack (for save/restore)
     */
    getStackSnapshot() {
        return [...this.evalStack];
    }
    /**
     * Restore evaluation stack from a snapshot
     */
    restoreStack(stack) {
        this.evalStack.length = 0;
        this.evalStack.push(...stack);
    }
}
//# sourceMappingURL=StackFrame.js.map