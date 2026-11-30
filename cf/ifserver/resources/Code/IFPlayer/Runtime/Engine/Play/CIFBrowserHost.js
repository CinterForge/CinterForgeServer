/* CinterForge browser host for standalone and CinterCore-hosted IFPlayer runtime resources. */
export class CIFBrowserHost {
    constructor(options = {}) {
        const config = options || {};
        const game = String(config.game || window.CINTERFORGE_IF_ACTIVE_GAME || '').trim();
        const browserStory = (window.CINTERFORGE_IF_BROWSER_STORIES || {})[game] || {};
        this.game = game;
        this.storyUrl = String(config.storyUrl || browserStory.story_url || window.CINTERFORGE_IF_STORY_URL || '').trim();
        this.zmachineBaseUrl = String(config.zmachineBaseUrl || browserStory.zmachine_base_url || window.CINTERFORGE_IF_ZMACHINE_BASE_URL || './zmachine/').trim();
        this.programUrl = String(config.programUrl || browserStory.program_url || window.CINTERFORGE_IF_PROGRAM_URL || '').trim();
        this.program = Array.isArray(config.program) ? config.program.slice() :
            (Array.isArray(window.CINTERFORGE_IF_PROGRAM) ? window.CINTERFORGE_IF_PROGRAM.slice() : null);
        this.programData = null;
        this.storyBytes = config.storyBytes || window.CINTERFORGE_IF_STORY_BYTES || null;
        this.storyFileName = String(config.storyFileName || window.CINTERFORGE_IF_STORY_FILENAME || '').trim();
    }


    presentationBaseUrl() {
        const explicit = String(window.CINTERFORGE_IFPLAYER_PRESENTATION_BASE || '').trim();
        if (explicit && /^[a-z][a-z0-9+.-]*:/i.test(explicit)) return explicit;
        return document.baseURI || window.location.href;
    }

    resolvePresentationUrl(value) {
        return new URL(String(value || ''), this.presentationBaseUrl()).href;
    }

    resolveZMachineAsset(name) {
        const base = this.zmachineBaseUrl.endsWith('/') ? this.zmachineBaseUrl : `${this.zmachineBaseUrl}/`;
        return new URL(String(name || ''), new URL(base, this.presentationBaseUrl())).href;
    }

    resolveBocfelAsset(name) {
        const base = this.bocfelBaseUrl.endsWith('/') ? this.bocfelBaseUrl : `${this.bocfelBaseUrl}/`;
        return new URL(String(name || ''), new URL(base, window.location.href)).href;
    }

    async loadBocfelWasm() {
        const response = await fetch(this.resolveBocfelAsset('bocfel.wasm'), {cache:'no-store'});
        if (!response.ok) throw new Error(`Unable to load Bocfel WASM: HTTP ${response.status}`);
        const bytes = new Uint8Array(await response.arrayBuffer());
        if (!bytes.length) throw new Error('Bocfel WASM is empty');
        return bytes;
    }

    async loadStory() {
        if (this.storyBytes) {
            const bytes = this.storyBytes instanceof Uint8Array ? this.storyBytes : new Uint8Array(this.storyBytes);
            if (!bytes.length) throw new Error('Configured Z-machine story is empty');
            return {bytes, fileName:this.storyFileName || `story.z${bytes[0]}`};
        }
        const url = this.storyUrl || './story.z8';
        const response = await fetch(this.resolvePresentationUrl(url), {cache:'no-store'});
        if (!response.ok) throw new Error(`Unable to load current story: HTTP ${response.status}`);
        const bytes = new Uint8Array(await response.arrayBuffer());
        if (!bytes.length) throw new Error('Current Z-machine story is empty');
        const pathname = (() => { try { return new URL(url, this.presentationBaseUrl()).pathname; } catch (_) { return ''; } })();
        const leaf = pathname.split('/').filter(Boolean).pop() || '';
        return {bytes, fileName:this.storyFileName || (leaf.includes('.') ? leaf : `story.z${bytes[0]}`)};
    }

    async loadProgramData() {
        if (this.programData) return this.programData;
        if (this.program) return {commands:this.program.map(value => String(value || '').trim()).filter(Boolean), observations:[]};
        const url = this.programUrl || './program.json';
        const response = await fetch(this.resolvePresentationUrl(url), {cache:'no-store'});
        const payload = await response.json().catch(() => ({}));
        if (!response.ok || payload.ok === false) throw new Error(payload.error || `Unable to load verified Play program: HTTP ${response.status}`);
        this.programData = {
            commands:Array.isArray(payload.commands) ? payload.commands.map(value => String(value || '').trim()).filter(Boolean) : [],
            verified_flow:Array.isArray(payload.verified_flow) ? payload.verified_flow.filter(row => row && String(row.command || '').trim()).map(row => ({...row, command:String(row.command || '').trim()})) : [],
            observations:Array.isArray(payload.observations) ? payload.observations : [],
            random_seed:Math.max(1, Number(payload.random_seed || 1) | 0),
        };
        return this.programData;
    }

    async loadProgram() { return (await this.loadProgramData()).commands; }
}

window.CIFBrowserHost = CIFBrowserHost;
