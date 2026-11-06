# Interactive Fiction Device Cards

Devices are the reusable world things that Puzzles reason about. Boss behavior is a runtime policy of a Device, not a separate ontology.

## Taxonomy

- `natural/`
  - `nature/` — plants, natural landscape features, and environmental phenomena
  - `animals/` — animals and creatures
  - `people/` — people, humanoids, helpers, adversaries, and character-like actors
  - `food/` — food, drink, and consumable puzzle items
- `mechanical/`
  - `tools/` — carried tools, weapons, implements, and player capabilities
  - `controls/` — switches, buttons, dials, panels, and control fixtures
  - `doors/` — doors, grates, lids, openings, and access barriers
  - `lightables/` — lamps, candles, matches, batteries, fuel, and light equipment
  - `machines/` — machines, mechanisms, fixtures, and machine-like actors
  - `vehicles/` — things the player can ride or travel in
  - `containers/` — things that hold other things or liquids
- `collectible/`
  - `clothing/` — wearable items
  - `treasures/` — valuables and treasure-class items
  - `documents/` — books, papers, pictures, clues, and learned words
- `core/` — Device definitions, capabilities, discovery, toolkit support, and Boss runtime policy infrastructure

Device modules are discovered recursively, so this taxonomy is organizational rather than a hard-coded registry.
