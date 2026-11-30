/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder skill subsystem: SkillIcons
 *
 * Purpose: Defines or presents reusable combat-skill behavior for OWB gameplay and editors.
 * Ownership boundary: Skill definitions/effects remain reusable data/runtime components; scene and input ownership stay with IFPlayer/OWB orchestration.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

// Repo-owned lightweight skill/NPC icons.  The original OWB PNG icon pack is
// not shipped with CinterForge; use deterministic SVG data URIs so the retained
// HUD/editors never render broken images or depend on demo art.

function escapeXml(value) {
  return String(value || '').replace(/[&<>"']/g, ch => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&apos;'}[ch]));
}

export function semanticIcon(label = '?', {glyph = '', hue = 28} = {}) {
  const text = escapeXml(glyph || String(label || '?').trim().slice(0, 2).toUpperCase());
  const h = Number.isFinite(Number(hue)) ? Number(hue) : 28;
  const svg = `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 96 96"><defs><radialGradient id="g"><stop offset="0" stop-color="hsl(${h} 95% 72%)"/><stop offset=".62" stop-color="hsl(${h} 88% 45%)"/><stop offset="1" stop-color="hsl(${h} 72% 18%)"/></radialGradient></defs><rect width="96" height="96" rx="18" fill="#11151d"/><circle cx="48" cy="48" r="34" fill="url(#g)" stroke="rgba(255,255,255,.55)" stroke-width="3"/><text x="48" y="57" text-anchor="middle" font-family="system-ui,sans-serif" font-size="25" font-weight="800" fill="white">${text}</text></svg>`;
  return `data:image/svg+xml;charset=utf-8,${encodeURIComponent(svg)}`;
}

export const SKILL_ICONS = Object.freeze({
  fireball: semanticIcon('Fireball', {glyph:'F', hue:18}),
  doubleSlash: semanticIcon('Double Slash', {glyph:'DS', hue:205}),
  heavySwing: semanticIcon('Heavy Swing', {glyph:'H', hue:35}),
  dodge: semanticIcon('Dodge', {glyph:'R', hue:285}),
  instantBurn: semanticIcon('Instant Burn', {glyph:'B', hue:5}),
  guardPunch: semanticIcon('Guard Punch', {glyph:'P', hue:42}),
  splash: semanticIcon('Splash', {glyph:'W', hue:195}),
  customSkill: semanticIcon('Custom Skill', {glyph:'+', hue:320}),
  customMeele: semanticIcon('Custom Melee', {glyph:'M', hue:20}),
  guard: semanticIcon('Guard', {glyph:'G', hue:46}),
  wolf: semanticIcon('Wolf', {glyph:'W', hue:210}),
});

export const SKILL_ICON_CHOICES = Object.freeze([
  SKILL_ICONS.fireball, SKILL_ICONS.doubleSlash, SKILL_ICONS.heavySwing,
  SKILL_ICONS.dodge, SKILL_ICONS.instantBurn, SKILL_ICONS.guardPunch,
  SKILL_ICONS.splash, SKILL_ICONS.customSkill, SKILL_ICONS.customMeele,
]);
