/**
 * Test I/O Adapter
 *
 * A simple in-memory I/O adapter for testing purposes.
 * Captures all output and can be configured with pre-set inputs.
 * Implements V5 screen model for proper game support.
 *
 * @module
 */
/**
 * Test I/O adapter that records output and uses predefined inputs
 */
export class TestIOAdapter {
    /** All captured output from lower window (window 0) */
    output = [];
    /** Captured output from upper window (window 1) */
    upperOutput = [];
    /** Current window (0 = lower/main, 1 = upper/status) */
    currentWindow = 0;
    /** Number of lines in upper window */
    upperWindowLines = 0;
    /** Cursor position for upper window */
    upperCursor = { line: 1, column: 1 };
    /** Pending line inputs */
    lineInputs = [];
    /** Pending character inputs */
    charInputs = [];
    /** Whether the game has quit */
    hasQuit = false;
    /** Whether the game has restarted */
    hasRestarted = false;
    /** Last status line shown */
    lastStatusLine;
    /** Current text style */
    textStyle = 0;
    /** Buffer mode (true = buffered) */
    bufferMode = true;
    /** Z-machine version for version-specific behavior */
    currentVersion = 3;
    /** Get current text style */
    getTextStyle() {
        return this.textStyle;
    }
    /** Get current version */
    getVersion() {
        return this.currentVersion;
    }
    // Optional I/O adapter methods that can be set for testing
    save;
    restore;
    eraseLine;
    setForegroundColor;
    setBackgroundColor;
    soundEffect;
    setOutputStream;
    setInputStream;
    getCursor = () => ({
        ...this.upperCursor,
    });
    initialize(version) {
        this.currentVersion = version;
        this.currentWindow = 0;
        this.upperWindowLines = 0;
    }
    print(text) {
        const targetOutput = this.currentWindow === 0 ? this.output : this.upperOutput;
        // Append to last output element if it exists and doesn't end with newline
        if (targetOutput.length > 0 && !targetOutput[targetOutput.length - 1].endsWith('\n')) {
            targetOutput[targetOutput.length - 1] += text;
        }
        else {
            targetOutput.push(text);
        }
    }
    printLine(text) {
        this.print(text + '\n');
    }
    newLine() {
        this.print('\n');
    }
    async readLine(maxLength, timeout) {
        if (this.lineInputs.length === 0) {
            // If timeout is specified and no input, return empty (timeout expired)
            if (timeout !== undefined && timeout > 0) {
                return { text: '', terminator: 0 }; // 0 = timeout
            }
            throw new Error('No line input available');
        }
        const text = this.lineInputs.shift().substring(0, maxLength);
        return { text, terminator: 13 }; // Enter key
    }
    async readChar(timeout) {
        if (this.charInputs.length === 0) {
            // If timeout is specified and no input, return 0 (no key pressed)
            if (timeout !== undefined && timeout > 0) {
                return 0; // No key pressed before timeout
            }
            throw new Error('No character input available');
        }
        return this.charInputs.shift();
    }
    // V5 Screen Model Methods
    setWindow(window) {
        this.currentWindow = window;
    }
    splitWindow(lines) {
        this.upperWindowLines = lines;
        // Clear upper window content when splitting
        if (lines > 0) {
            this.upperOutput.length = 0;
        }
    }
    eraseWindow(window) {
        if (window === -1) {
            // Erase all and unsplit
            this.output.length = 0;
            this.upperOutput.length = 0;
            this.upperWindowLines = 0;
            this.currentWindow = 0;
        }
        else if (window === -2) {
            // Erase all, keep split
            this.output.length = 0;
            this.upperOutput.length = 0;
        }
        else if (window === 0) {
            this.output.length = 0;
        }
        else if (window === 1) {
            this.upperOutput.length = 0;
        }
    }
    setCursor(line, column) {
        this.upperCursor = { line, column };
    }
    setTextStyle(style) {
        this.textStyle = style;
    }
    setBufferMode(mode) {
        this.bufferMode = mode;
    }
    getBufferMode() {
        return this.bufferMode;
    }
    showStatusLine(location, score, turns, isTime) {
        this.lastStatusLine = { location, score, turns, isTime };
    }
    quit() {
        this.hasQuit = true;
    }
    restart() {
        this.hasRestarted = true;
        this.output.length = 0;
        this.upperOutput.length = 0;
        this.currentWindow = 0;
        this.upperWindowLines = 0;
    }
    // Test helper methods
    /**
     * Add a line input to the queue
     */
    queueLineInput(text) {
        this.lineInputs.push(text);
    }
    /**
     * Add a character input to the queue
     */
    queueCharInput(char) {
        this.charInputs.push(char);
    }
    /**
     * Get all output as a single string (both windows)
     */
    getFullOutput() {
        const upper = this.upperOutput.join('');
        const lower = this.output.join('');
        return upper + lower;
    }
    /**
     * Get lower window output only
     */
    getLowerOutput() {
        return this.output.join('');
    }
    /**
     * Get upper window output only
     */
    getUpperOutput() {
        return this.upperOutput.join('');
    }
    /**
     * Clear all output
     */
    clearOutput() {
        this.output.length = 0;
        this.upperOutput.length = 0;
    }
    /**
     * Reset the adapter to initial state
     */
    reset() {
        this.output.length = 0;
        this.upperOutput.length = 0;
        this.lineInputs.length = 0;
        this.charInputs.length = 0;
        this.hasQuit = false;
        this.hasRestarted = false;
        this.lastStatusLine = undefined;
        this.currentWindow = 0;
        this.upperWindowLines = 0;
        this.textStyle = 0;
        this.bufferMode = true;
    }
    /**
     * Get current window number
     */
    getCurrentWindow() {
        return this.currentWindow;
    }
    /**
     * Get number of upper window lines
     */
    getUpperWindowLines() {
        return this.upperWindowLines;
    }
}
//# sourceMappingURL=TestIOAdapter.js.map