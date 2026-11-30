/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder EffectEditor editor
 *
 * Purpose: Implements the specialized authoring UI and preview behavior for this editor.
 * Ownership boundary: The editor consumes the shared OWB runtime; it must not become a second owner of IFPlayer navigation or application input.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

import { createParticlePreset, particlePresetDefaults, particlePresetNames } from "../../Runtime/Engine/Combat/visual/ParticlePresets.js";

export function createEffectEditor(containerId, scene) {
  // Initialize Vue component
  return Vue.createApp({
    template: `
            <div v-show="isVisible" id="effect-editor">
                <div id="controls">
                    <h3>Presets</h3>
                    <input type="text" v-model="search" placeholder="Search presets..." class="search-box" />

                    <div class="preset-list">
                        <button v-for="preset in filteredPresets" 
                                :key="preset.name" 
                                @click="applyPreset(preset)" 
                                :class="{ 'selected': currentPreset === preset.name }">
                            {{ preset.name }}
                        </button>
                    </div>

                    <br /><br />
                    <div>
                        <label>
                            <input type="checkbox" v-model="circularMotion" /> 
                            Enable Circular Motion
                        </label>
                    </div>

                    <div v-if="circularMotion" class="parameter-controls">
                        <label>Radius: {{ radius.toFixed(1) }}</label>
                        <input type="range" v-model.number="radius" min="1" max="10" step="0.1" />
                    </div>

                    <br /><br />
                    <button @click="exportPS">Export Effects</button>

                    <div v-if="activePreset" class="parameter-controls">
                        <div>
                            <label>Emit Rate: {{ activePreset.emitRate }}</label>
                            <input type="range" v-model.number="activePreset.emitRate" 
                                   min="100" max="1000" @input="rebuild" />
                        </div>

                        <div>
                            <label>Size: {{ activePreset.size.toFixed(2) }}</label>
                            <input type="range" v-model.number="activePreset.size" 
                                   min="0.2" max="2" step="0.1" @input="rebuild" />
                        </div>

                        <div>
                            <label>Lifetime: {{ activePreset.lifetime.toFixed(2) }}</label>
                            <input type="range" v-model.number="activePreset.lifetime" 
                                   min="0.2" max="2" step="0.1" @input="rebuild" />
                        </div>
                    </div>
                </div>
            </div>
        `,

    data() {
      return {
        isVisible: false,
        presets: particlePresetNames().map((name) => particlePresetDefaults(name)),
        activePreset: null,
        currentPreset: null,
        currentSet: null,
        search: "",
        circularMotion: false,
        angle: 0,
        radius: 5,
      };
    },

    computed: {
      filteredPresets() {
        return this.search ? this.presets.filter((p) => p.name.toLowerCase().includes(this.search.toLowerCase())) : this.presets;
      },
    },

    methods: {
      show() {
        this.isVisible = true;
      },

      hide() {
        this.isVisible = false;
      },

      toggle() {
        this.isVisible = !this.isVisible;
      },

      async applyPreset(preset) {
        this.currentPreset = preset.name;
        this.activePreset = { ...particlePresetDefaults(preset.name), ...preset };
        if (this.currentSet) this.currentSet.dispose();
        this.currentSet = createParticlePreset(scene, preset.name, this.activePreset);
        this.currentSet.start();
      },

      rebuild() {
        if (!this.currentPreset || !this.activePreset) return;
        if (this.currentSet) this.currentSet.dispose();
        this.currentSet = createParticlePreset(scene, this.currentPreset, this.activePreset);
        this.currentSet.start();
      },

      exportPS() {
        const systems = scene.particleSystems;
        if (!systems.length) {
          alert("No effects to export");
          return;
        }

        try {
          const exportData = {
            systems: systems.map((ps) => ps.serialize()),
          };

          const json = JSON.stringify(exportData, null, 2);
          const link = document.createElement("a");
          link.href = "data:text/json;charset=utf-8," + encodeURIComponent(json);
          link.download = "effect.json";
          link.click();
        } catch (error) {
          console.error("Export failed:", error);
          alert("Failed to export effects");
        }
      },
      setupPostProcess() {
        // The VFX editor runs inside the live IFPlayer RPG scene.  It must not
        // replace the scene environment, skybox, fog, exposure, LUT, or other
        // rendering state just because the editor was opened.  Preview effects
        // against the actual game scene so authored VFX match gameplay.
        scene.metadata = scene.metadata || {};
        scene.metadata.cinterforgeVFXEditorActive = true;
      },
    },

    mounted() {
      this.setupPostProcess();
      // Setup circular motion update
      scene.onBeforeRenderObservable.add(() => {
        if (this.currentSet && this.circularMotion) {
          const offset = {
            x: this.radius * Math.cos(this.angle),
            z: this.radius * Math.sin((this.angle += 0.01)),
          };

          this.currentSet.systems.forEach((system) => {
            if (system.emitter && typeof system.emitter === "object" && "x" in system.emitter) {
              system.emitter.x = offset.x;
              system.emitter.z = offset.z;
            } else if (system.worldOffset) {
              system.worldOffset.x = offset.x;
              system.worldOffset.z = offset.z;
            }
          });
        }
      });
    },
  });
}
