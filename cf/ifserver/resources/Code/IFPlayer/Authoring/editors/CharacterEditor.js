/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder CharacterEditor editor
 *
 * Purpose: Implements the specialized authoring UI and preview behavior for this editor.
 * Ownership boundary: The editor consumes the shared OWB runtime; it must not become a second owner of IFPlayer navigation or application input.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

// CinterForge Character Editor
// ---------------------------------------------------------------------------
// Retained from the OpenRPG character-creation workflow, but intentionally
// detached from OpenRPG's bundled four-character GLB and backdrop assets.
// CinterForge supplies one standardized Mixamo-compatible humanoid; classes and
// backgrounds are gameplay metadata, never mesh-index selectors.

const CHARACTER_CLASSES = {
  WARRIOR: { name: "Warrior" },
  MAGE: { name: "Mage" },
  ROGUE: { name: "Rogue" },
};

const CHARACTER_BACKGROUNDS = {
  Descendant: {
    name: "Descendant of a Minor God-King",
    description: "Hardened by years of military service",
    clearColor: [0.12, 0.16, 0.22],
    groundColor: [0.18, 0.22, 0.28],
  },
  Acolyte: {
    name: "Acolyte of the Veiled Monastery",
    description: "Born into privilege and trained in the arts of leadership",
    clearColor: [0.11, 0.15, 0.13],
    groundColor: [0.16, 0.22, 0.18],
  },
  Citizen: {
    name: "Citizen of the Crescent City-States",
    description: "Survived by wit and guile in the urban underbelly",
    clearColor: [0.18, 0.13, 0.12],
    groundColor: [0.24, 0.18, 0.15],
  },
  STREET_RAT: {
    name: "Escaped Slave of Tidemarch",
    description: "Survived by wit and guile in the coastal underbelly",
    clearColor: [0.08, 0.16, 0.20],
    groundColor: [0.12, 0.22, 0.25],
  },
};

export class CharacterData {
  constructor(options = {}) {
    this.characterId = String(options.characterId || "");
    this.characterLabel = String(options.characterLabel || "Mixamo character");
    this.class = null;
    this.background = null;
    this.name = "";
    this.stats = new CharacterStats();
  }
}

export class CharacterStats {
  constructor() {
    this.health = 100;
    this.mana = 100;
    this.strength = 10;
    this.agility = 10;
  }
}

export class CharacterViewer {
  constructor(scene, characterData, camera, characterRoot) {
    this.scene = scene;
    this.currentModel = characterRoot;
    this.characterData = characterData;
    this.camera = camera;
    this.groundMaterial = scene.getMaterialByName("characterCreatorGroundMaterial");

    let dragging = false;
    let previousX = 0;
    this.pointerObserver = this.scene.onPointerObservable.add(pointerInfo => {
      if (pointerInfo.type === BABYLON.PointerEventTypes.POINTERDOWN) {
        dragging = true;
        previousX = Number(pointerInfo.event.clientX || 0);
      } else if (pointerInfo.type === BABYLON.PointerEventTypes.POINTERUP) {
        dragging = false;
      } else if (pointerInfo.type === BABYLON.PointerEventTypes.POINTERMOVE && dragging && this.currentModel) {
        const currentX = Number(pointerInfo.event.clientX || 0);
        const deltaX = currentX - previousX;
        const delta = BABYLON.Quaternion.RotationAxis(BABYLON.Axis.Y, -deltaX * 0.008);
        const current = this.currentModel.rotationQuaternion || BABYLON.Quaternion.FromEulerAngles(
          this.currentModel.rotation?.x || 0,
          this.currentModel.rotation?.y || 0,
          this.currentModel.rotation?.z || 0,
        );
        this.currentModel.rotationQuaternion = current.multiply(delta);
        previousX = currentX;
      }
    });
  }

  loadCharacterModel() {
    // Deliberately a no-op.  The old creator switched among child mesh indices
    // inside 4char.glb.  CinterForge loads one selected humanoid and never hides
    // or swaps its authored skinned meshes when class/background changes.
    return this.currentModel;
  }

  setBackground() {
    const background = CHARACTER_BACKGROUNDS[this.characterData.background];
    if (!background) return;
    const [r, g, b] = background.clearColor;
    this.scene.clearColor = new BABYLON.Color4(r, g, b, 1);
    if (this.groundMaterial) {
      const [gr, gg, gb] = background.groundColor;
      this.groundMaterial.albedoColor = new BABYLON.Color3(gr, gg, gb);
    }
  }

  update() {
    this.loadCharacterModel();
    this.setBackground();
  }

  dispose() {
    if (this.pointerObserver) this.scene.onPointerObservable.remove(this.pointerObserver);
    this.pointerObserver = null;
  }
}

export class CharacterCreatorUI {
  constructor(characterData, onUpdate) {
    this.characterData = characterData;
    this.onUpdate = onUpdate;
    this.container = null;
  }

  createUI() {
    this.container = document.createElement("section");
    this.container.className = "character-editor";
    this.container.innerHTML = `
      <div class="character-editor-card">
        <div class="character-editor-kicker">${this.escape(this.characterData.characterLabel)}</div>
        <h2>Create Character</h2>
        <div data-section="class"><h3>Class</h3><div class="character-editor-options" data-class-options></div></div>
        <div data-section="background"><h3>Background</h3><div class="character-editor-options" data-background-options></div></div>
        <label class="character-editor-field"><span>Character Name</span><input type="text" data-name placeholder="Enter character name"></label>
        <div class="character-editor-stats" data-stats></div>
        <button class="character-editor-save" type="button" data-save>Save Character</button>
      </div>`;
    document.body.appendChild(this.container);

    const classHost = this.container.querySelector('[data-class-options]');
    Object.entries(CHARACTER_CLASSES).forEach(([key, value]) => {
      classHost.appendChild(this.optionButton(value.name, () => {
        this.characterData.class = key;
        this.refreshSelection();
        this.onUpdate();
      }, 'class', key));
    });

    const backgroundHost = this.container.querySelector('[data-background-options]');
    Object.entries(CHARACTER_BACKGROUNDS).forEach(([key, value]) => {
      const button = this.optionButton(value.name, () => {
        this.characterData.background = key;
        this.refreshSelection();
        this.onUpdate();
      }, 'background', key);
      button.title = value.description;
      backgroundHost.appendChild(button);
    });

    const name = this.container.querySelector('[data-name]');
    name.addEventListener('input', event => {
      this.characterData.name = String(event.target.value || '');
    });
    this.container.querySelector('[data-save]').addEventListener('click', () => this.save());
    this.refreshSelection();
    this.renderStats();
  }

  optionButton(label, action, kind, key) {
    const button = document.createElement('button');
    button.type = 'button';
    button.className = 'character-editor-option';
    button.dataset.kind = kind;
    button.dataset.value = key;
    button.textContent = label;
    button.addEventListener('click', action);
    return button;
  }

  refreshSelection() {
    this.container?.querySelectorAll('.character-editor-option').forEach(button => {
      const selected = button.dataset.kind === 'class'
        ? this.characterData.class === button.dataset.value
        : this.characterData.background === button.dataset.value;
      button.classList.toggle('selected', selected);
    });
  }

  renderStats() {
    const host = this.container?.querySelector('[data-stats]');
    if (!host) return;
    const stats = this.characterData.stats;
    host.textContent = `Health ${stats.health} \u00b7 Mana ${stats.mana} \u00b7 Strength ${stats.strength} \u00b7 Agility ${stats.agility}`;
  }

  save() {
    const payload = JSON.stringify(this.characterData);
    localStorage.setItem('characterData', payload);
    localStorage.setItem('selectedCharacter', payload);
    window.dispatchEvent(new CustomEvent('cinterforge-character-saved', { detail: this.characterData }));
    try { window.close(); } catch (_) { }
  }

  escape(value) {
    return String(value || '').replace(/[&<>"']/g, ch => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[ch]));
  }

  dispose() {
    this.container?.remove?.();
    this.container = null;
  }
}
import { setupCamera } from "../../Runtime/Engine/Rendering/camera.js";
import { setupPhysics } from "../../Runtime/Engine/Rendering/physics.js";
import { loadHumanoidAnimationContract } from "../../Runtime/Engine/Character/humanoidAnimations.js";
import { Health } from "../../Runtime/Engine/Character/health.js";
import { loadHeroModelVibe } from "/rpg/character/hero.js";

export async function createCharacterEditor(
  engine,
  options = {}
) {
  const scene = new BABYLON.Scene(engine);

  const camera = await setupCharacter(
    scene,
    engine,
    options
  );

  const characterData = new CharacterData(options);

  const viewer = new CharacterViewer(
    scene,
    characterData,
    camera,
    PLAYER
  );

  const ui = new CharacterCreatorUI(
    characterData,
    () => {
      viewer.update();
    }
  );

  ui.createUI();

  return scene;
}

async function setupCharacter(
  scene,
  engine,
  options = {}
) {
  // -------------------------------------------------------------------------
  // Scene Lighting
  // -------------------------------------------------------------------------

  scene.clearColor = new BABYLON.Color4(
    0.11,
    0.13,
    0.16,
    1
  );

  const fillLight = new BABYLON.HemisphericLight(
    "characterCreatorFill",
    new BABYLON.Vector3(0.2, 1, 0.3),
    scene
  );

  fillLight.intensity = 1.25;

  const keyLight = new BABYLON.DirectionalLight(
    "characterCreatorKey",
    new BABYLON.Vector3(-0.5, -1, 0.6),
    scene
  );

  keyLight.intensity = 1.1;

  // -------------------------------------------------------------------------
  // Ground
  // -------------------------------------------------------------------------

  const ground = BABYLON.MeshBuilder.CreateDisc(
    "characterCreatorGround",
    {
      radius: 4,
      tessellation: 72
    },
    scene
  );

  ground.rotation.x = Math.PI / 2;
  ground.position.y = 0;
  ground.isPickable = false;

  const groundMaterial = new BABYLON.PBRMaterial(
    "characterCreatorGroundMaterial",
    scene
  );

  groundMaterial.albedoColor = new BABYLON.Color3(
    0.18,
    0.20,
    0.23
  );

  groundMaterial.metallic = 0;
  groundMaterial.roughness = 0.92;

  ground.material = groundMaterial;

  // -------------------------------------------------------------------------
  // Character Physics
  // -------------------------------------------------------------------------

  const spawnPoint = new BABYLON.Vector3(
    0,
    1,
    0
  );

  const {
    character,
    dummyAggregate
  } = await setupPhysics(
    scene,
    spawnPoint
  );

  character.position.y = 1;

  // -------------------------------------------------------------------------
  // Hero Model
  // -------------------------------------------------------------------------

  const heroModel = await loadHeroModelVibe(
    scene,
    character,
    {
      modelUrl: options.modelUrl,
      targetHeight: options.targetHeight || 2.0
    }
  );

  const {
    hero
  } = heroModel;

  // -------------------------------------------------------------------------
  // Animation Contract
  // -------------------------------------------------------------------------

  const animationContract = await loadHumanoidAnimationContract(
    scene,
    heroModel,
    options.animationManifestUrl
  );

  const animationController = animationContract.anim;

  // -------------------------------------------------------------------------
  // Camera
  // -------------------------------------------------------------------------

  const camera = setupCamera(
    scene,
    character,
    engine
  );

  camera.alpha = Math.PI / 2;
  camera.beta = Math.PI / 2.25;
  camera.radius = 4.4;

  camera.lowerRadiusLimit = 2.2;
  camera.upperRadiusLimit = 8;

  camera.anim = animationController;

  // -------------------------------------------------------------------------
  // Health
  // -------------------------------------------------------------------------

  character.health = new Health(
    "Hero",
    100,
    dummyAggregate
  );

  character.health.rotationCheck = hero;
  character.health.rangeCheck = character;

  // PLAYER is the runtime character used by the editor viewer.
  PLAYER = character;

  return camera;
}