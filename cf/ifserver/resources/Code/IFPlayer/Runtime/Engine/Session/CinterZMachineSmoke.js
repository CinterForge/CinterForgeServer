/* IFPlayer hook for the browser-native JavaScript Z-machine smoke test. */
window.cinterZMachineSmokeTest = async function(commands = ['look']) {
    await import('./CinterZMachineRuntime.js');
    if (typeof window.cinterZMachineSmokeTestLoaded !== 'function') {
        throw new Error('CinterZMachineRuntime module loaded without smoke-test entrypoint');
    }
    return window.cinterZMachineSmokeTestLoaded(commands);
};
