/**
 * Z-Machine Error Classes
 *
 * Custom error hierarchy for Z-machine emulator errors.
 * Provides structured error information for better debugging.
 *
 * @module
 */
/**
 * Base error class for all Z-machine errors
 */
export class ZMachineError extends Error {
    constructor(message) {
        super(message);
        this.name = 'ZMachineError';
        Object.setPrototypeOf(this, ZMachineError.prototype);
    }
}
/**
 * Error during memory operations (read/write out of bounds, static memory write)
 */
export class MemoryError extends ZMachineError {
    address;
    operation;
    constructor(message, address, operation) {
        super(`${message} at address 0x${address.toString(16).toUpperCase().padStart(4, '0')}`);
        this.name = 'MemoryError';
        this.address = address;
        this.operation = operation;
        Object.setPrototypeOf(this, MemoryError.prototype);
    }
}
/**
 * Error during opcode execution
 */
export class OpcodeError extends ZMachineError {
    opcode;
    address;
    constructor(message, opcode, address) {
        super(`${message} (opcode: ${opcode} at 0x${address.toString(16).toUpperCase().padStart(4, '0')})`);
        this.name = 'OpcodeError';
        this.opcode = opcode;
        this.address = address;
        Object.setPrototypeOf(this, OpcodeError.prototype);
    }
}
/**
 * Error during instruction decoding
 */
export class DecodeError extends ZMachineError {
    address;
    opcodeByte;
    constructor(message, address, opcodeByte) {
        super(`${message} at 0x${address.toString(16).toUpperCase().padStart(4, '0')} (byte: 0x${opcodeByte.toString(16).toUpperCase().padStart(2, '0')})`);
        this.name = 'DecodeError';
        this.address = address;
        this.opcodeByte = opcodeByte;
        Object.setPrototypeOf(this, DecodeError.prototype);
    }
}
/**
 * Error during stack operations
 */
export class StackError extends ZMachineError {
    constructor(message) {
        super(message);
        this.name = 'StackError';
        Object.setPrototypeOf(this, StackError.prototype);
    }
}
/**
 * Error with object operations (invalid object number, etc.)
 */
export class ObjectError extends ZMachineError {
    objectNumber;
    constructor(message, objectNumber) {
        super(`${message} (object: ${objectNumber})`);
        this.name = 'ObjectError';
        this.objectNumber = objectNumber;
        Object.setPrototypeOf(this, ObjectError.prototype);
    }
}
/**
 * Error during save/restore operations
 */
export class SaveError extends ZMachineError {
    constructor(message) {
        super(message);
        this.name = 'SaveError';
        Object.setPrototypeOf(this, SaveError.prototype);
    }
}
/**
 * Error with I/O operations
 */
export class IOError extends ZMachineError {
    constructor(message) {
        super(message);
        this.name = 'IOError';
        Object.setPrototypeOf(this, IOError.prototype);
    }
}
/**
 * Error with variable operations (invalid variable number)
 */
export class VariableError extends ZMachineError {
    variableNumber;
    constructor(message, variableNumber) {
        super(`${message} (variable: ${variableNumber})`);
        this.name = 'VariableError';
        this.variableNumber = variableNumber;
        Object.setPrototypeOf(this, VariableError.prototype);
    }
}
/**
 * Error with dictionary operations
 */
export class DictionaryError extends ZMachineError {
    constructor(message) {
        super(message);
        this.name = 'DictionaryError';
        Object.setPrototypeOf(this, DictionaryError.prototype);
    }
}
/**
 * Format an address as a hex string
 */
export function formatAddress(address) {
    return `0x${address.toString(16).toUpperCase().padStart(4, '0')}`;
}
/**
 * Format a byte as a hex string
 */
export function formatByte(byte) {
    return `0x${(byte & 0xff).toString(16).toUpperCase().padStart(2, '0')}`;
}
/**
 * Format a word as a hex string
 */
export function formatWord(word) {
    return `0x${(word & 0xffff).toString(16).toUpperCase().padStart(4, '0')}`;
}
//# sourceMappingURL=ZMachineError.js.map