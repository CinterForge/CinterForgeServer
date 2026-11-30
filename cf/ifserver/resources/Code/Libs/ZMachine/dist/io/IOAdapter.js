/**
 * I/O Adapter Interfaces
 *
 * Abstract interfaces for platform-specific I/O operations.
 * Split into focused interfaces for better modularity and testability.
 * Implementations can target browser (DOM), terminal, testing, etc.
 *
 * Interface hierarchy:
 * - {@link IOAdapterCore} - Required methods all adapters must implement
 * - {@link IOAdapterWindowed} - Window management (V3+)
 * - {@link IOAdapterStyled} - Text styling (V4+)
 * - {@link IOAdapterColor} - Color support (V5+)
 * - {@link IOAdapterSound} - Sound effects (V3+)
 * - {@link IOAdapterSave} - Save/restore functionality
 * - {@link IOAdapterCursor} - Advanced cursor control (V4+/V6+)
 * - {@link IOAdapterStreams} - I/O stream management
 * - {@link IOAdapterStatus} - Status line display (V3)
 *
 * The combined {@link IOAdapter} type includes all interfaces.
 *
 * Reference: Z-Machine Specification §8 (Output Streams)
 *
 * @module
 */
export {};
//# sourceMappingURL=IOAdapter.js.map