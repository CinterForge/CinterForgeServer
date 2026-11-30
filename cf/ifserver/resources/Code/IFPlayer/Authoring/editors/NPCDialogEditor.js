/*
 * CINTERFORGE MODULE PURPOSE
 * Open World Builder NPCDialogEditor editor
 *
 * Purpose: Implements the specialized authoring UI and preview behavior for this editor.
 * Ownership boundary: The editor consumes the shared OWB runtime; it must not become a second owner of IFPlayer navigation or application input.
 *
 * Maintenance rule: this is production CinterForge/IFPlayer code. Preserve existing
 * runtime behavior while refactoring; prefer explicit, descriptive classes/functions
 * and keep compatibility exports when older OWB callers depend on them.
 */

// CinterForge NPC Dialog Editor
// Edits the retained NPC conversationTopics model and visualizes topic edges.
// The optional ifConnections array is the future IF-engine bridge surface.

const HTML_ESCAPE_CHARACTERS = {
  '&': '&amp;',
  '<': '&lt;',
  '>': '&gt;',
  '"': '&quot;',
  "'": '&#39;'
};

function escapeHTML(value) {
  return String(value ?? '').replace(
    /[&<>"']/g,
    (character) => HTML_ESCAPE_CHARACTERS[character]
  );
}

export function createNPCDialogEditor({
  host = document.body,
  npcs = [],
  selectedNPC = null,
  ifConnections = [],
  onChange = null,
  onClose = null
} = {}) {
  const candidates = Array.from(
    new Set(
      (npcs || []).filter(Boolean)
    )
  );

  if (
    selectedNPC &&
    !candidates.includes(selectedNPC)
  ) {
    candidates.unshift(selectedNPC);
  }

  let npc =
    selectedNPC ||
    candidates[0] ||
    {
      name: 'NPC',
      conversationTopics: []
    };

  if (!Array.isArray(npc.conversationTopics)) {
    npc.conversationTopics = [];
  }

  let selectedIndex =
    npc.conversationTopics.length > 0
      ? 0
      : -1;

  // -------------------------------------------------------------------------
  // Editor DOM
  // -------------------------------------------------------------------------

  const root = document.createElement('section');

  root.className = 'npc-dialog-editor';
  root.setAttribute(
    'aria-label',
    'NPC Dialog Editor'
  );

  root.innerHTML = `
        <header class="nde-head">
            <div>
                <strong>NPC Dialog</strong>
                <small>Conversation + IF story connections</small>
            </div>

            <button
                type="button"
                data-close
                aria-label="Close NPC Dialog Editor"
            >
                ×
            </button>
        </header>

        <div class="nde-body">
            <aside class="nde-side">
                <label>
                    NPC

                    <select data-npc></select>
                </label>

                <div class="nde-topic-head">
                    <span>Topics</span>

                    <button
                        type="button"
                        data-add
                    >
                        +
                    </button>
                </div>

                <div
                    class="nde-topics"
                    data-topics
                ></div>
            </aside>

            <main class="nde-main">
                <div
                    class="nde-fields"
                    data-fields
                ></div>

                <section class="nde-graph">
                    <header>
                        <strong>Connections</strong>
                        <small>IF engine bridge visualization</small>
                    </header>

                    <svg
                        data-graph
                        viewBox="0 0 760 360"
                        role="img"
                        aria-label="NPC dialog connection graph"
                    ></svg>
                </section>
            </main>
        </div>
    `;

  host.appendChild(root);

  // -------------------------------------------------------------------------
  // Editor Styles
  // -------------------------------------------------------------------------

  const style = document.createElement('style');

  style.textContent = `
        .npc-dialog-editor {
            position: absolute;
            left: 18px;
            right: 18px;
            top: var(--rpg-editor-overlay-top, 154px);
            bottom: 72px;
            z-index: 82;

            display: flex;
            flex-direction: column;

            overflow: hidden;
            pointer-events: auto;

            background: rgba(15, 18, 24, 0.98);
            border: 1px solid rgba(255, 255, 255, 0.24);
            border-radius: 10px;

            color: #eee;
            font: 12px/1.35 system-ui;

            box-shadow: 0 18px 70px rgba(0, 0, 0, 0.58);
        }

        .nde-head {
            display: flex;
            align-items: center;
            justify-content: space-between;

            padding: 11px 14px;

            border-bottom: 1px solid rgba(255, 255, 255, 0.14);
        }

        .nde-head div {
            display: grid;
            gap: 1px;
        }

        .nde-head small,
        .nde-graph small {
            opacity: 0.62;
        }

        .nde-head button {
            border: 0;

            background: transparent;
            color: #fff;

            font-size: 22px;
            cursor: pointer;
        }

        .nde-body {
            display: grid;
            grid-template-columns: 230px minmax(0, 1fr);

            min-height: 0;
            flex: 1;
        }

        .nde-side {
            padding: 12px;
            overflow: auto;

            border-right: 1px solid rgba(255, 255, 255, 0.12);
        }

        .nde-side label {
            display: grid;
            gap: 5px;
        }

        .nde-side select,
        .nde-fields input,
        .nde-fields textarea {
            width: 100%;
            box-sizing: border-box;

            padding: 8px;

            background: #252a32;
            color: #fff;

            border: 1px solid #4a5260;
            border-radius: 6px;

            font: inherit;
        }

        .nde-topic-head {
            display: flex;
            align-items: center;
            justify-content: space-between;

            margin: 14px 0 6px;
        }

        .nde-topic-head button {
            width: 28px;
            height: 28px;
        }

        .nde-topics {
            display: grid;
            gap: 5px;
        }

        .nde-topic {
            display: flex;
            gap: 5px;
        }

        .nde-topic button {
            padding: 7px;

            background: #252a32;
            color: #eee;

            border: 1px solid #444b57;
            border-radius: 6px;

            cursor: pointer;
        }

        .nde-topic button:first-child {
            flex: 1;
            text-align: left;
        }

        .nde-topic button.active {
            background: #344156;
            border-color: #9fb5d5;
        }

        .nde-topic [data-delete] {
            flex: 0 0 28px;
            color: #f4b4b4;
        }

        .nde-main {
            display: grid;
            grid-template-rows: auto minmax(240px, 1fr);

            min-width: 0;
            overflow: auto;
        }

        .nde-fields {
            display: grid;
            grid-template-columns: 1fr 1fr;
            gap: 10px;

            padding: 14px;
        }

        .nde-fields label {
            display: grid;
            gap: 5px;
        }

        .nde-fields .wide {
            grid-column: 1 / -1;
        }

        .nde-fields textarea {
            min-height: 92px;
            resize: vertical;
        }

        .nde-empty {
            grid-column: 1 / -1;

            padding: 8px;
            opacity: 0.66;
        }

        .nde-graph {
            margin: 0 14px 14px;
            overflow: hidden;

            background: #11151b;

            border: 1px solid rgba(255, 255, 255, 0.12);
            border-radius: 8px;
        }

        .nde-graph header {
            display: flex;
            justify-content: space-between;

            padding: 8px 10px;

            border-bottom: 1px solid rgba(255, 255, 255, 0.1);
        }

        .nde-graph svg {
            display: block;

            width: 100%;
            height: auto;
            min-height: 260px;
        }

        .nde-edge {
            stroke: #6d7889;
            stroke-width: 2;
        }

        .nde-if-edge {
            stroke: #b08bd1;
            stroke-dasharray: 6 5;
        }

        .nde-node {
            fill: #26303d;
            stroke: #8593a6;
            stroke-width: 1.5;
        }

        .nde-topic-node {
            fill: #302d3c;
        }

        .nde-if-node {
            fill: #3a2b40;
        }

        .nde-label {
            fill: #f3f4f6;
            font: 12px system-ui;
            pointer-events: none;
        }

        .nde-sub {
            fill: #aeb7c4;
            font: 10px system-ui;
            pointer-events: none;
        }

        @media (max-width: 720px) {
            .nde-body {
                grid-template-columns: 1fr;
            }

            .nde-side {
                max-height: 210px;

                border-right: 0;
                border-bottom: 1px solid rgba(255, 255, 255, 0.12);
            }

            .nde-fields {
                grid-template-columns: 1fr;
            }
        }
    `;

  root.prepend(style);

  // -------------------------------------------------------------------------
  // Element References
  // -------------------------------------------------------------------------

  const npcSelect = root.querySelector('[data-npc]');
  const topicsElement = root.querySelector('[data-topics]');
  const fieldsElement = root.querySelector('[data-fields]');
  const graphElement = root.querySelector('[data-graph]');

  // -------------------------------------------------------------------------
  // State Helpers
  // -------------------------------------------------------------------------

  function getSelectedTopic() {
    if (selectedIndex < 0) {
      return null;
    }

    return npc.conversationTopics[selectedIndex];
  }

  function notifyChanged() {
    try {
      onChange?.(npc);
    } catch (_) {
      // A consumer callback should not prevent the editor from updating.
    }

    renderGraph();
  }

  // -------------------------------------------------------------------------
  // NPC List
  // -------------------------------------------------------------------------

  function renderNPCs() {
    const rows =
      candidates.length > 0
        ? candidates
        : [npc];

    npcSelect.innerHTML = rows
      .map((row, index) => {
        const name =
          row.name ||
          `NPC ${index + 1}`;

        return `
                    <option value="${index}">
                        ${escapeHTML(name)}
                    </option>
                `;
      })
      .join('');

    const selectedNPCIndex = rows.indexOf(npc);

    npcSelect.value = String(
      Math.max(
        0,
        selectedNPCIndex
      )
    );
  }

  // -------------------------------------------------------------------------
  // Conversation Topics
  // -------------------------------------------------------------------------

  function renderTopics() {
    if (npc.conversationTopics.length === 0) {
      topicsElement.innerHTML =
        '<div class="nde-empty">No topics yet.</div>';

      return;
    }

    topicsElement.innerHTML = npc.conversationTopics
      .map((row, index) => {
        const topicName =
          row.topic ||
          `Topic ${index + 1}`;

        const activeClass =
          index === selectedIndex
            ? 'active'
            : '';

        return `
                    <div class="nde-topic">
                        <button
                            type="button"
                            data-topic="${index}"
                            class="${activeClass}"
                        >
                            ${escapeHTML(topicName)}
                        </button>

                        <button
                            type="button"
                            data-delete="${index}"
                            aria-label="Delete ${escapeHTML(topicName || 'topic')}"
                        >
                            −
                        </button>
                    </div>
                `;
      })
      .join('');

    const topicButtons =
      topicsElement.querySelectorAll('[data-topic]');

    for (const button of topicButtons) {
      button.addEventListener(
        'click',
        () => {
          selectedIndex = Number(
            button.dataset.topic
          );

          renderTopics();
          renderFields();
          renderGraph();
        }
      );
    }

    const deleteButtons =
      topicsElement.querySelectorAll('[data-delete]');

    for (const button of deleteButtons) {
      button.addEventListener(
        'click',
        () => {
          const index = Number(
            button.dataset.delete
          );

          npc.conversationTopics.splice(
            index,
            1
          );

          selectedIndex = Math.min(
            selectedIndex,
            npc.conversationTopics.length - 1
          );

          renderTopics();
          renderFields();
          notifyChanged();
        }
      );
    }
  }

  // -------------------------------------------------------------------------
  // Topic Fields
  // -------------------------------------------------------------------------

  function renderFields() {
    const selectedTopic = getSelectedTopic();

    if (!selectedTopic) {
      fieldsElement.innerHTML = `
                <div class="nde-empty">
                    Add or select a conversation topic.
                </div>
            `;

      return;
    }

    const ifNode =
      selectedTopic.if_node ||
      selectedTopic.story_node ||
      '';

    fieldsElement.innerHTML = `
            <label>
                <span>Topic</span>

                <input
                    data-topic-name
                    value="${escapeHTML(selectedTopic.topic || '')}"
                >
            </label>

            <label>
                <span>Story / IF node</span>

                <input
                    data-if-node
                    value="${escapeHTML(ifNode)}"
                >
            </label>

            <label class="wide">
                <span>NPC response</span>

                <textarea data-response>${escapeHTML(
      selectedTopic.response || ''
    )}</textarea>
            </label>
        `;

    const topicNameInput =
      fieldsElement.querySelector('[data-topic-name]');

    const responseInput =
      fieldsElement.querySelector('[data-response]');

    const ifNodeInput =
      fieldsElement.querySelector('[data-if-node]');

    topicNameInput.addEventListener(
      'input',
      (event) => {
        selectedTopic.topic =
          event.target.value;

        renderTopics();
        notifyChanged();
      }
    );

    responseInput.addEventListener(
      'input',
      (event) => {
        selectedTopic.response =
          event.target.value;

        notifyChanged();
      }
    );

    ifNodeInput.addEventListener(
      'input',
      (event) => {
        selectedTopic.if_node =
          event.target.value;

        notifyChanged();
      }
    );
  }

  // -------------------------------------------------------------------------
  // Connection Graph
  // -------------------------------------------------------------------------

  function renderGraph() {
    const conversationTopics =
      npc.conversationTopics || [];

    const graphWidth = 760;
    const graphHeight = 360;

    const npcX = 160;
    const npcY = graphHeight / 2;

    const topicX = 410;

    const topicSpacing = Math.max(
      54,
      Math.min(
        82,
        280 / Math.max(
          1,
          conversationTopics.length - 1 || 1
        )
      )
    );

    const firstTopicY =
      npcY -
      topicSpacing *
      (conversationTopics.length - 1) /
      2;

    const nodes = [
      {
        id: 'npc',
        x: npcX,
        y: npcY,
        label: npc.name || 'NPC',
        kind: 'npc'
      }
    ];

    conversationTopics.forEach(
      (conversationTopic, index) => {
        const ifNode = String(
          conversationTopic.if_node ||
          conversationTopic.story_node ||
          ''
        ).trim();

        nodes.push({
          id: `topic-${index}`,
          x: topicX,
          y: firstTopicY + index * topicSpacing,
          label:
            conversationTopic.topic ||
            `Topic ${index + 1}`,
          kind: 'topic',
          ifNode
        });
      }
    );

    const connectedIFNodes = (ifConnections || [])
      .map((connection) => {
        return String(
          connection?.to ||
          connection?.node ||
          ''
        ).trim();
      })
      .filter(Boolean);

    const topicIFNodes = nodes
      .map((node) => node.ifNode)
      .filter(Boolean);

    const ifNames = [
      ...new Set([
        ...topicIFNodes,
        ...connectedIFNodes
      ])
    ];

    ifNames.forEach(
      (name, index) => {
        const spacing = Math.min(
          58,
          250 / Math.max(
            1,
            ifNames.length - 1 || 1
          )
        );

        nodes.push({
          id: `if-${index}`,
          x: 650,
          y: 70 + index * spacing,
          label: name,
          kind: 'if'
        });
      }
    );

    let graphHTML = '';

    // Connect the NPC to each conversation topic.
    conversationTopics.forEach(
      (_, index) => {
        const topicNode = nodes.find(
          (node) => {
            return node.id === `topic-${index}`;
          }
        );

        graphHTML += `
                    <line
                        class="nde-edge"
                        x1="${npcX + 55}"
                        y1="${npcY}"
                        x2="${topicNode.x - 65}"
                        y2="${topicNode.y}"
                    ></line>
                `;

        if (!topicNode.ifNode) {
          return;
        }

        const targetNode = nodes.find(
          (node) => {
            return (
              node.kind === 'if' &&
              node.label === topicNode.ifNode
            );
          }
        );

        if (!targetNode) {
          return;
        }

        graphHTML += `
                    <line
                        class="nde-if-edge"
                        x1="${topicNode.x + 65}"
                        y1="${topicNode.y}"
                        x2="${targetNode.x - 55}"
                        y2="${targetNode.y}"
                    ></line>
                `;
      }
    );

    // Render graph nodes after the edges so nodes remain visually on top.
    graphHTML += nodes
      .map((node) => {
        const isTopic =
          node.kind === 'topic';

        const isIFNode =
          node.kind === 'if';

        const nodeWidth =
          isTopic
            ? 140
            : 120;

        const nodeHalfWidth =
          isTopic
            ? 70
            : 60;

        let nodeClass = 'nde-node';

        if (isTopic) {
          nodeClass += ' nde-topic-node';
        } else if (isIFNode) {
          nodeClass += ' nde-if-node';
        }

        const label = escapeHTML(
          (node.label || '').slice(
            0,
            22
          )
        );

        return `
                    <g>
                        <rect
                            class="${nodeClass}"
                            x="${node.x - nodeHalfWidth}"
                            y="${node.y - 20}"
                            width="${nodeWidth}"
                            height="40"
                            rx="7"
                        ></rect>

                        <text
                            class="nde-label"
                            text-anchor="middle"
                            x="${node.x}"
                            y="${node.y + 4}"
                        >
                            ${label}
                        </text>
                    </g>
                `;
      })
      .join('');

    graphElement.innerHTML = graphHTML;
  }

  // -------------------------------------------------------------------------
  // Editor Actions
  // -------------------------------------------------------------------------

  root
    .querySelector('[data-add]')
    .addEventListener(
      'click',
      () => {
        npc.conversationTopics.push({
          topic: 'New Topic',
          response: '',
          if_node: ''
        });

        selectedIndex =
          npc.conversationTopics.length - 1;

        renderTopics();
        renderFields();
        notifyChanged();
      }
    );

  npcSelect.addEventListener(
    'change',
    () => {
      const rows =
        candidates.length > 0
          ? candidates
          : [npc];

      const npcIndex = Number(
        npcSelect.value
      );

      npc =
        rows[npcIndex] ||
        npc;

      if (!Array.isArray(npc.conversationTopics)) {
        npc.conversationTopics = [];
      }

      selectedIndex =
        npc.conversationTopics.length > 0
          ? 0
          : -1;

      renderTopics();
      renderFields();
      renderGraph();
    }
  );

  root
    .querySelector('[data-close]')
    .addEventListener(
      'click',
      () => {
        root.remove();

        try {
          onClose?.();
        } catch (_) {
          // Closing the editor should succeed even if its callback fails.
        }
      }
    );

  // -------------------------------------------------------------------------
  // Initial Render
  // -------------------------------------------------------------------------

  renderNPCs();
  renderTopics();
  renderFields();
  renderGraph();

  return {
    root,

    getNPC() {
      return npc;
    },

    close() {
      root
        .querySelector('[data-close]')
        ?.click();
    },

    refresh() {
      renderNPCs();
      renderTopics();
      renderFields();
      renderGraph();
    }
  };
}