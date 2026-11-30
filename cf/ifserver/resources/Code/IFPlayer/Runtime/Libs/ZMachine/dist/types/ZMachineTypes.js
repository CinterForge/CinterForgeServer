/**
 * Core Z-machine types
 *
 * These types are used throughout the emulator and have no external dependencies.
 */
/**
 * True color special values for set_true_colour opcode
 * Reference: Z-Machine Specification §8.3.4
 */
export const TrueColor = {
    /** Keep the current color (do not change) */
    KEEP_CURRENT: 0xffff,
    /** Use the default color */
    USE_DEFAULT: 0xfffe,
};
/**
 * Text style flags (can be combined with bitwise OR)
 * Reference: Z-Machine Specification §8.7.2
 */
export const TextStyle = {
    /** Roman (reset all styles) */
    ROMAN: 0,
    /** Reverse video (swap foreground/background) */
    REVERSE_VIDEO: 1,
    /** Bold text */
    BOLD: 2,
    /** Italic text */
    ITALIC: 4,
    /** Fixed-pitch (monospace) font */
    FIXED_PITCH: 8,
};
/**
 * Standard Z-machine color codes
 * Reference: Z-Machine Specification §8.3.1
 */
export const ZColor = {
    /** Current color (no change) */
    CURRENT: 0,
    /** Default color for the platform */
    DEFAULT: 1,
    /** Black */
    BLACK: 2,
    /** Red */
    RED: 3,
    /** Green */
    GREEN: 4,
    /** Yellow */
    YELLOW: 5,
    /** Blue */
    BLUE: 6,
    /** Magenta */
    MAGENTA: 7,
    /** Cyan */
    CYAN: 8,
    /** White */
    WHITE: 9,
    /** Light grey (V6 only) */
    LIGHT_GREY: 10,
    /** Medium grey (V6 only) */
    MEDIUM_GREY: 11,
    /** Dark grey (V6 only) */
    DARK_GREY: 12,
};
/**
 * Output stream numbers
 * Reference: Z-Machine Specification §7.1
 */
export const OutputStream = {
    /** Screen output */
    SCREEN: 1,
    /** Transcript file */
    TRANSCRIPT: 2,
    /** Memory table (for text encoding) */
    MEMORY: 3,
    /** Player input script recording */
    COMMANDS: 4,
};
/**
 * Input stream numbers
 * Reference: Z-Machine Specification §7.2
 */
export const InputStream = {
    /** Keyboard input */
    KEYBOARD: 0,
    /** File input (command playback) */
    FILE: 1,
};
/**
 * Window numbers
 * Reference: Z-Machine Specification §8.7
 */
export const ZWindow = {
    /** Lower/main window (scrolling text) */
    LOWER: 0,
    /** Upper/status window (non-scrolling) */
    UPPER: 1,
};
// ============================================
// Instruction Decoding Constants
// ============================================
/**
 * Magic bytes and masks for instruction decoding
 *
 * §4: Instruction encoding
 */
export const InstructionBytes = {
    /** Extended opcode marker (V5+) */
    EXTENDED_OPCODE: 0xbe,
    /** Mask for top 2 bits (form detection) */
    FORM_MASK: 0xc0,
    /** Variable form indicator (top 2 bits = 11) */
    VARIABLE_FORM: 0xc0,
    /** Short form indicator (top 2 bits = 10) */
    SHORT_FORM: 0x80,
    /** Mask for opcode in long form (bottom 5 bits) */
    LONG_OPCODE_MASK: 0x1f,
    /** Mask for opcode in short form (bottom 4 bits) */
    SHORT_OPCODE_MASK: 0x0f,
    /** Bit 6 - first operand type in long form */
    LONG_OPERAND1_BIT: 0x40,
    /** Bit 5 - second operand type in long form / VAR indicator */
    LONG_OPERAND2_BIT: 0x20,
    /** VAR opcodes that use double type bytes (call_vs2, call_vn2) */
    VAR_CALL_VS2: 0x0c,
    VAR_CALL_VN2: 0x1a,
    /** Branch condition bit (bit 7 of branch byte) */
    BRANCH_CONDITION_BIT: 0x80,
    /** Branch short form bit (bit 6 of branch byte) */
    BRANCH_SHORT_BIT: 0x40,
    /** Mask for short branch offset (bottom 6 bits) */
    BRANCH_OFFSET_MASK: 0x3f,
    /** Sign bit for 14-bit branch offset */
    BRANCH_SIGN_BIT: 0x2000,
    /** Value to subtract for negative 14-bit offset */
    BRANCH_SIGN_EXTEND: 0x4000,
    /** Text end marker (high bit set) */
    TEXT_END_MARKER: 0x8000,
};
// ============================================
// Execution Constants
// ============================================
/**
 * Random number generator constants (Linear Congruential Generator)
 * Uses the classic Numerical Recipes parameters
 */
export const RandomLCG = {
    /** LCG multiplier */
    MULTIPLIER: 1103515245,
    /** LCG increment */
    INCREMENT: 12345,
    /** LCG modulus mask (2^31 - 1) */
    MODULUS: 0x7fffffff,
};
/**
 * ZSCII special character codes
 *
 * §3: ZSCII encoding
 */
export const ZSCII = {
    /** Newline/Enter key */
    NEWLINE: 13,
    /** Delete/Backspace key */
    DELETE: 8,
    /** Escape key */
    ESCAPE: 27,
    /** Space character */
    SPACE: 32,
};
/**
 * Header flag bits
 */
export const HeaderFlags = {
    /** FLAGS1 bit 1: Time game (V3) */
    FLAGS1_TIME_GAME: 0x02,
    /** FLAGS1 bit 4: Status line not available */
    FLAGS1_NO_STATUS: 0x10,
    /** FLAGS1 bit 5: Screen splitting available */
    FLAGS1_SPLIT_AVAILABLE: 0x20,
    /** FLAGS1 bit 6: Variable-width font default */
    FLAGS1_VARIABLE_FONT: 0x40,
};
/**
 * Operand types as encoded in instruction operand type bytes
 *
 * §4.2: Operand types
 */
export var OperandType;
(function (OperandType) {
    /** 2-byte constant (0-65535) */
    OperandType[OperandType["LargeConstant"] = 0] = "LargeConstant";
    /** 1-byte constant (0-255) */
    OperandType[OperandType["SmallConstant"] = 1] = "SmallConstant";
    /** Variable number (1 byte) */
    OperandType[OperandType["Variable"] = 2] = "Variable";
    /** Omitted operand (marks end of operand list) */
    OperandType[OperandType["Omitted"] = 3] = "Omitted";
})(OperandType || (OperandType = {}));
/**
 * Instruction forms
 *
 * §4.3: Instruction forms
 */
export var InstructionForm;
(function (InstructionForm) {
    /** Long form: 2OP, operands in bits 6 and 5 */
    InstructionForm["Long"] = "long";
    /** Short form: 0OP or 1OP based on bits 5-4 */
    InstructionForm["Short"] = "short";
    /** Extended form: VAR with opcode in next byte (V5+) */
    InstructionForm["Extended"] = "extended";
    /** Variable form: 2OP or VAR, operand types in following byte(s) */
    InstructionForm["Variable"] = "variable";
})(InstructionForm || (InstructionForm = {}));
/**
 * Operand count categories
 *
 * §4.3.1: Operand counts
 */
export var OperandCount;
(function (OperandCount) {
    /** Zero operands */
    OperandCount["OP0"] = "0OP";
    /** One operand */
    OperandCount["OP1"] = "1OP";
    /** Two operands */
    OperandCount["OP2"] = "2OP";
    /** Variable number of operands (0-4 or 0-8) */
    OperandCount["VAR"] = "VAR";
})(OperandCount || (OperandCount = {}));
//# sourceMappingURL=ZMachineTypes.js.map