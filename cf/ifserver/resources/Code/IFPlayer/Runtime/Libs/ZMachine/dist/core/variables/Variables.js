/**
 * Variables Module
 *
 * Handles reading and writing Z-machine variables:
 * - Variable 0: Top of stack
 * - Variables 1-15: Local variables
 * - Variables 16-255: Global variables
 *
 * Reference: Z-Machine Specification §4.2
 *
 * @module
 */
import { VariableError } from '../errors/ZMachineError.js';
/**
 * Manages Z-machine variable access
 */
export class Variables {
    memory;
    stack;
    globalsAddress;
    /**
     * Create a Variables manager
     *
     * @param memory - The Z-machine memory
     * @param stack - The call stack
     * @param globalsAddress - Address of the global variables table
     */
    constructor(memory, stack, globalsAddress) {
        this.memory = memory;
        this.stack = stack;
        this.globalsAddress = globalsAddress;
    }
    /**
     * Read a variable value
     *
     * @param variable - Variable number (0-255)
     * @returns The variable value (16-bit)
     */
    read(variable) {
        if (variable < 0 || variable > 255) {
            throw new VariableError('Invalid variable number', variable);
        }
        if (variable === 0) {
            // Stack variable - pop from stack
            return this.stack.pop();
        }
        else if (variable <= 15) {
            // Local variable (1-15)
            return this.stack.currentFrame.getLocal(variable - 1);
        }
        else {
            // Global variable (16-255)
            const offset = (variable - 16) * 2;
            return this.memory.readWord(this.globalsAddress + offset);
        }
    }
    /**
     * Read a variable value without popping from stack
     * Used for indirect reads where we need the value but shouldn't modify stack
     *
     * @param variable - Variable number (0-255)
     * @returns The variable value (16-bit)
     */
    peek(variable) {
        if (variable < 0 || variable > 255) {
            throw new VariableError('Invalid variable number', variable);
        }
        if (variable === 0) {
            // Peek at top of stack without popping
            return this.stack.peek();
        }
        else if (variable <= 15) {
            // Local variable (1-15)
            return this.stack.currentFrame.getLocal(variable - 1);
        }
        else {
            // Global variable (16-255)
            const offset = (variable - 16) * 2;
            return this.memory.readWord(this.globalsAddress + offset);
        }
    }
    /**
     * Write a variable value
     *
     * @param variable - Variable number (0-255)
     * @param value - Value to write (16-bit)
     */
    write(variable, value) {
        if (variable < 0 || variable > 255) {
            throw new VariableError('Invalid variable number', variable);
        }
        // Ensure 16-bit value
        const maskedValue = value & 0xffff;
        if (variable === 0) {
            // Stack variable - push to stack
            this.stack.push(maskedValue);
        }
        else if (variable <= 15) {
            // Local variable (1-15)
            this.stack.currentFrame.setLocal(variable - 1, maskedValue);
        }
        else {
            // Global variable (16-255)
            const offset = (variable - 16) * 2;
            this.memory.writeWord(this.globalsAddress + offset, maskedValue);
        }
    }
    /**
     * Store a result value to a variable
     * This is used for instruction store operations
     * For variable 0, it pushes (not replacing top)
     *
     * @param variable - Variable number (0-255)
     * @param value - Value to store (16-bit)
     */
    store(variable, value) {
        this.write(variable, value);
    }
    /**
     * Load a value from a variable for operand evaluation
     * For variable 0, it pops the stack
     *
     * @param variable - Variable number (0-255)
     * @returns The variable value (16-bit)
     */
    load(variable) {
        return this.read(variable);
    }
    /**
     * Increment a variable
     *
     * @param variable - Variable number (0-255)
     */
    increment(variable) {
        const value = this.peek(variable);
        const newValue = (value + 1) & 0xffff;
        if (variable === 0) {
            // For stack, pop old value and push new
            this.stack.pop();
            this.stack.push(newValue);
        }
        else {
            this.write(variable, newValue);
        }
    }
    /**
     * Decrement a variable
     *
     * @param variable - Variable number (0-255)
     */
    decrement(variable) {
        const value = this.peek(variable);
        const newValue = (value - 1) & 0xffff;
        if (variable === 0) {
            // For stack, pop old value and push new
            this.stack.pop();
            this.stack.push(newValue);
        }
        else {
            this.write(variable, newValue);
        }
    }
    /**
     * Check if a variable number is the stack
     */
    isStack(variable) {
        return variable === 0;
    }
    /**
     * Check if a variable number is a local
     */
    isLocal(variable) {
        return variable >= 1 && variable <= 15;
    }
    /**
     * Check if a variable number is a global
     */
    isGlobal(variable) {
        return variable >= 16 && variable <= 255;
    }
    /**
     * Get the address of a global variable in memory
     */
    getGlobalAddress(variable) {
        if (!this.isGlobal(variable)) {
            throw new VariableError('Not a global variable', variable);
        }
        return this.globalsAddress + (variable - 16) * 2;
    }
}
//# sourceMappingURL=Variables.js.map