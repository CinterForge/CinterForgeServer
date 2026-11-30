/**
 * Z-Character Decoder
 *
 * Decodes Z-encoded strings from memory into Unicode text.
 *
 * Z-strings are packed 3 Z-characters per 2-byte word:
 * - Bits 14-10: First Z-character
 * - Bits 9-5: Second Z-character
 * - Bits 4-0: Third Z-character
 * - Bit 15: End of string marker
 *
 * Reference: Z-Machine Specification §3
 *
 * @module
 */
import { zsciiToUnicode } from './ZSCII.js';
import { getAlphabetChar, getShiftedAlphabet, getAbbreviationIndex } from './Alphabet.js';
/**
 * Decodes Z-encoded strings from memory
 */
export class ZCharDecoder {
    memory;
    version;
    abbreviationsAddress;
    customAlphabets;
    constructor(memory, version, abbreviationsAddress) {
        this.memory = memory;
        this.version = version;
        this.abbreviationsAddress = abbreviationsAddress;
    }
    /**
     * Set custom alphabet tables (from header extension, V5+)
     */
    setCustomAlphabets(alphabets) {
        this.customAlphabets = alphabets;
    }
    /**
     * Decode a Z-string at the given address
     *
     * @param address - Start address of the Z-string
     * @returns Decoded text and number of bytes consumed
     */
    decode(address) {
        const zchars = this.extractZChars(address);
        const text = this.zcharsToText(zchars.chars);
        return {
            text,
            bytesConsumed: zchars.bytesConsumed,
        };
    }
    /**
     * Extract raw Z-characters from a packed string
     */
    extractZChars(address) {
        const chars = [];
        let offset = 0;
        let done = false;
        while (!done) {
            const word = this.memory.readWord(address + offset);
            offset += 2;
            // Extract 3 Z-characters from the word
            chars.push((word >> 10) & 0x1f);
            chars.push((word >> 5) & 0x1f);
            chars.push(word & 0x1f);
            // High bit marks end of string
            if (word & 0x8000) {
                done = true;
            }
        }
        return { chars, bytesConsumed: offset };
    }
    /**
     * Convert Z-characters to text
     */
    zcharsToText(zchars, preventAbbreviation = false) {
        let result = '';
        let currentAlphabet = 0;
        let shiftAlphabet = null;
        let i = 0;
        while (i < zchars.length) {
            const zchar = zchars[i];
            i++;
            // Determine which alphabet to use
            const alphabet = shiftAlphabet ?? currentAlphabet;
            shiftAlphabet = null; // Single shift resets
            // Z-char 0: space
            if (zchar === 0) {
                result += ' ';
                continue;
            }
            // Z-char 1: V1 newline or abbreviation
            if (zchar === 1) {
                if (this.version === 1) {
                    result += '\n';
                }
                else if (!preventAbbreviation && i < zchars.length) {
                    // Abbreviation
                    const nextZchar = zchars[i];
                    i++;
                    result += this.expandAbbreviation(zchar, nextZchar);
                }
                continue;
            }
            // Z-chars 2-3: abbreviations (V3+) or shifts (V1-2)
            if (zchar === 2 || zchar === 3) {
                if (this.version <= 2) {
                    // V1-2 shift lock
                    if (zchar === 2) {
                        currentAlphabet = getShiftedAlphabet(currentAlphabet, 4, this.version);
                    }
                    else {
                        currentAlphabet = getShiftedAlphabet(currentAlphabet, 5, this.version);
                    }
                }
                else if (!preventAbbreviation && i < zchars.length) {
                    // V3+ Abbreviation - bounds check before reading next z-char
                    const nextZchar = zchars[i++];
                    result += this.expandAbbreviation(zchar, nextZchar);
                }
                // V3+ with preventAbbreviation or no remaining z-chars: ignore
                continue;
            }
            // Z-chars 4-5: shift
            if (zchar === 4 || zchar === 5) {
                shiftAlphabet = getShiftedAlphabet(currentAlphabet, zchar, this.version);
                continue;
            }
            // Z-char 6 in A2: 10-bit ZSCII escape
            if (alphabet === 2 && zchar === 6) {
                // Need 2 more z-chars for the 10-bit code; missing values default to 0
                const high = zchars[i++] ?? 0;
                const low = zchars[i++] ?? 0;
                const zsciiCode = (high << 5) | low;
                result += zsciiToUnicode(zsciiCode);
                continue;
            }
            // Regular character from alphabet (z-char 6-31)
            // By this point all special z-chars (0-5, and 6 in A2) have been handled
            // In normal operation, Z-chars 6-31 always produce a character, but we
            // defensively handle a missing mapping in case of misconfigured tables
            const decodedChar = getAlphabetChar(zchar, alphabet, this.version, this.customAlphabets);
            if (decodedChar === null || decodedChar === undefined) {
                // Fallback for invalid z-char or misconfigured alphabet: use replacement char
                result += '\uFFFD';
            }
            else {
                result += decodedChar;
            }
        }
        return result;
    }
    /**
     * Expand an abbreviation
     */
    expandAbbreviation(prefixChar, indexChar) {
        const abbrevIndex = getAbbreviationIndex(prefixChar, indexChar);
        // Abbreviation table contains word addresses
        const tableOffset = abbrevIndex * 2;
        const wordAddress = this.memory.readWord(this.abbreviationsAddress + tableOffset);
        // Convert word address to byte address
        const byteAddress = wordAddress * 2;
        // Decode the abbreviation (prevent nested abbreviations)
        const zchars = this.extractZChars(byteAddress);
        return this.zcharsToText(zchars.chars, true);
    }
    /**
     * Decode a Z-string and return just the text
     * (Convenience method for use with Decoder)
     */
    decodeString(address) {
        return this.decode(address);
    }
}
//# sourceMappingURL=ZCharDecoder.js.map