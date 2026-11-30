/**
 * Web I/O Adapter - Minimal Implementation
 *
 * Browser-based I/O adapter that connects the Z-machine to a web interface.
 *
 * @module
 */
/**
 * Minimal web-based I/O adapter for browser gameplay
 */
export class WebIOAdapter {
    output;
    input;
    status;
    // The resolver for the current readLine promise
    lineResolver = null;
    constructor(config) {
        this.output = config.outputElement;
        this.input = config.inputElement;
        this.status = config.statusElement;
        // Set up the Enter key handler
        this.input.addEventListener('keydown', (e) => {
            if (e.key === 'Enter' && this.lineResolver) {
                const text = this.input.value;
                this.input.value = '';
                // Echo input to output
                this.print(text + '\n');
                // Resolve the pending readLine promise
                const resolver = this.lineResolver;
                this.lineResolver = null;
                resolver({ text, terminator: 13 });
            }
        });
    }
    initialize(_version) {
        this.output.innerHTML = '';
    }
    print(text) {
        // Simple text append
        const span = document.createElement('span');
        span.textContent = text;
        this.output.appendChild(span);
        this.output.scrollTop = this.output.scrollHeight;
    }
    printLine(text) {
        this.print(text + '\n');
    }
    newLine() {
        this.output.appendChild(document.createElement('br'));
        this.output.scrollTop = this.output.scrollHeight;
    }
    async readLine(maxLength, _timeout) {
        // Show prompt
        this.print('>');
        // Focus input
        this.input.focus();
        this.input.maxLength = maxLength;
        // Return a promise that resolves when Enter is pressed
        return new Promise((resolve) => {
            this.lineResolver = resolve;
        });
    }
    async readChar(_timeout) {
        // Simple implementation - wait for any key
        return new Promise((resolve) => {
            const handler = (e) => {
                const charCode = e.key.length === 1 ? e.key.charCodeAt(0) : 13;
                this.input.removeEventListener('keydown', handler);
                resolve(charCode);
            };
            this.input.addEventListener('keydown', handler);
            this.input.focus();
        });
    }
    showStatusLine(location, scoreOrHours, turnsOrMinutes, isTime) {
        if (!this.status)
            return;
        const rightSide = isTime
            ? `Time: ${scoreOrHours}:${turnsOrMinutes.toString().padStart(2, '0')}`
            : `Score: ${scoreOrHours}  Moves: ${turnsOrMinutes}`;
        this.status.textContent = `${location}    ${rightSide}`;
    }
    // Window management - minimal stubs
    splitWindow(_lines) { }
    setWindow(_window) { }
    eraseWindow(_window) {
        if (_window === -1 || _window === 0) {
            this.output.innerHTML = '';
        }
    }
    eraseLine() { }
    setCursor(_line, _column) { }
    setBufferMode(_mode) { }
    setTextStyle(_style) { }
    setColor(_foreground, _background) { }
    quit() {
        this.print('\n[Game ended]\n');
        this.input.disabled = true;
    }
    restart() {
        this.output.innerHTML = '';
    }
    async save(_data) {
        // Simple localStorage save
        try {
            const base64 = btoa(String.fromCharCode(..._data));
            localStorage.setItem('zmachine-save', base64);
            this.print('[Game saved]\n');
            return true;
        }
        catch {
            this.print('[Save failed]\n');
            return false;
        }
    }
    async restore() {
        try {
            const base64 = localStorage.getItem('zmachine-save');
            if (base64) {
                const binary = atob(base64);
                const data = new Uint8Array(binary.length);
                for (let i = 0; i < binary.length; i++) {
                    data[i] = binary.charCodeAt(i);
                }
                this.print('[Game restored]\n');
                return data;
            }
        }
        catch {
            // ignore
        }
        this.print('[No saved game found]\n');
        return null;
    }
    soundEffect(_number, _effect, _volume) { }
    setFont(_font) {
        return 0;
    }
}
//# sourceMappingURL=WebIOAdapter.js.map