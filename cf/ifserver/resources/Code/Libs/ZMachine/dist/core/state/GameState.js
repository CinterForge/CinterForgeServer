/**
 * Game State Management
 *
 * Handles save, restore, and undo operations using the Quetzal format.
 *
 * @module
 */
import { createQuetzalSave, parseQuetzalSave, verifySaveCompatibility, } from './Quetzal.js';
/**
 * Maximum number of undo states to keep
 */
const MAX_UNDO_STATES = 10;
/**
 * Manages game state for save/restore/undo
 */
export class GameState {
    memory;
    stack;
    originalMemory;
    /** Undo stack */
    undoStack = [];
    /** Current PC (updated before save/undo operations) */
    currentPC = 0;
    constructor(memory, stack) {
        this.memory = memory;
        this.stack = stack;
        // Store original memory for CMem compression
        const staticBase = memory.staticBase;
        this.originalMemory = new Uint8Array(staticBase);
        for (let i = 0; i < staticBase; i++) {
            this.originalMemory[i] = memory.readByte(i);
        }
    }
    /**
     * Update the current PC (call before save/undo operations)
     */
    setPC(pc) {
        this.currentPC = pc;
    }
    /**
     * Create a save file in Quetzal format
     */
    createSaveData() {
        return createQuetzalSave(this.memory, this.stack.snapshot(), this.currentPC);
    }
    /**
     * Restore game state from Quetzal save data
     *
     * @returns The PC to resume execution at, or null if restore failed
     */
    restoreFromSaveData(data) {
        try {
            const saveState = parseQuetzalSave(data);
            // Verify compatibility
            if (!verifySaveCompatibility(saveState, this.memory)) {
                return null;
            }
            // Determine if memory is compressed
            // The parsed dynamicMemory could be CMem or UMem
            // For now, assume UMem (uncompressed) since that's what we create
            const dynamicMem = saveState.dynamicMemory;
            // Restore dynamic memory
            const staticBase = this.memory.staticBase;
            const restoreSize = Math.min(dynamicMem.length, staticBase);
            for (let i = 0; i < restoreSize; i++) {
                this.memory.writeByte(i, dynamicMem[i]);
            }
            // Restore call stack
            this.stack.restore(saveState.callStack);
            // Clear undo stack on restore
            this.undoStack = [];
            return saveState.gameId.pc;
        }
        catch {
            return null;
        }
    }
    /**
     * Save current state for undo
     *
     * @returns true if undo state was saved
     */
    saveUndo() {
        const staticBase = this.memory.staticBase;
        const dynamicMemory = new Uint8Array(staticBase);
        for (let i = 0; i < staticBase; i++) {
            dynamicMemory[i] = this.memory.readByte(i);
        }
        const snapshot = {
            dynamicMemory,
            callStack: this.stack.snapshot(),
            pc: this.currentPC,
        };
        this.undoStack.push(snapshot);
        // Limit undo stack size
        while (this.undoStack.length > MAX_UNDO_STATES) {
            this.undoStack.shift();
        }
        return true;
    }
    /**
     * Restore from undo stack
     *
     * @returns The PC to resume at, or null if no undo available
     */
    restoreUndo() {
        const snapshot = this.undoStack.pop();
        if (!snapshot) {
            return null;
        }
        // Restore dynamic memory
        const staticBase = this.memory.staticBase;
        const restoreSize = Math.min(snapshot.dynamicMemory.length, staticBase);
        for (let i = 0; i < restoreSize; i++) {
            this.memory.writeByte(i, snapshot.dynamicMemory[i]);
        }
        // Restore call stack
        this.stack.restore(snapshot.callStack);
        return snapshot.pc;
    }
    /**
     * Check if undo is available
     */
    hasUndo() {
        return this.undoStack.length > 0;
    }
    /**
     * Clear all undo history
     */
    clearUndo() {
        this.undoStack = [];
    }
    /**
     * Get the original memory (for CMem compression)
     */
    getOriginalMemory() {
        return this.originalMemory;
    }
}
//# sourceMappingURL=GameState.js.map