/**
 * Z-Machine Runner
 *
 * High-level runner that manages the Z-machine execution loop.
 * Handles async I/O operations and provides a clean interface for the web UI.
 *
 * @module
 */
import { ZMachine, RunState } from '../core/ZMachine.js';
/**
 * Manages Z-machine execution with async I/O
 */
export class ZMachineRunner {
    machine;
    _state = 'stopped';
    onStateChange;
    onError;
    constructor(config) {
        this.onStateChange = config.onStateChange;
        this.onError = config.onError;
        // Create Z-machine with the story data
        this.machine = new ZMachine(config.storyData, config.io);
    }
    /**
     * Get the current runner state
     */
    getState() {
        return this._state;
    }
    /**
     * Get the Z-machine instance
     */
    getMachine() {
        return this.machine;
    }
    /**
     * Start running the Z-machine
     */
    async run() {
        this.setState('running');
        try {
            // Run the machine - this handles its own async loop
            const state = await this.machine.run();
            // Map Z-machine state to runner state
            switch (state) {
                case RunState.Halted:
                    this.setState('stopped');
                    break;
                case RunState.WaitingForInput:
                    this.setState('waiting-input');
                    break;
                default:
                    this.setState('stopped');
            }
        }
        catch (error) {
            this.setState('error');
            if (error instanceof Error) {
                this.onError?.(error);
            }
            else {
                this.onError?.(new Error(String(error)));
            }
        }
    }
    /**
     * Stop execution
     */
    stop() {
        this.setState('stopped');
    }
    /**
     * Restart the game
     */
    restart() {
        this.machine.restart();
    }
    setState(state) {
        if (this._state !== state) {
            this._state = state;
            this.onStateChange?.(state);
        }
    }
}
//# sourceMappingURL=ZMachineRunner.js.map