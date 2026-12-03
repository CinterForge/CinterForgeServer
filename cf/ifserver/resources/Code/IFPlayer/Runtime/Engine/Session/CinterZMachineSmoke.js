/* IFPlayer hook for the browser-native JavaScript Z-machine smoke test. */
window.cinterZMachineSmokeTest = async function(commands = ['look']) {
    await (window.CINTERFORGE_IF_IMPORT_MODULE || (url => import(url)))(new URL('Runtime/Engine/Session/CinterZMachineRuntime.js', document.baseURI).href);
    if (typeof window.cinterZMachineSmokeTestLoaded !== 'function') {
        throw new Error('CinterZMachineRuntime module loaded without smoke-test entrypoint');
    }
    return window.cinterZMachineSmokeTestLoaded(commands);
};
