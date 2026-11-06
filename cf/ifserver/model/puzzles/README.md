# Interactive Fiction Puzzles

Puzzle source files are grouped by what a player is trying to do. Each mechanic is one `.py` file. Internal `puzzle_id` values stay stable for saves/runtime compatibility, while source filenames and player-facing names use plain language suitable for a broad Steam audience. The registry discovers puzzle modules recursively.

- `getting_past/` — `lock.py`, `darkness.py`, `lightness.py`, `force_open.py`, `break_barrier.py`, `get_past_creature.py`, `climb.py`, `loosen_something.py`, `stay_safe.py`
- `getting_items/` — `capture.py`, `dig.py`, `hard_to_reach_item.py`, `find_hidden.py`
- `carrying_items/` — `carry_liquid.py`, `store_treasure.py`, `put_inside.py`, `right_place.py`, `tie_or_attach.py`
- `people_and_creatures/` — `trade.py`, `give_or_pay.py`, `calm_creature.py`, `tell_someone.py`
- `using_things/` — `use_control.py`, `light_something.py`, `pump_it_up.py`, `explosion.py`, `controls_in_order.py`, `change_something.py`
- `changing_things/` — `eat_or_drink.py`, `change_area.py`, `grow_something.py`
- `words_and_clues/` — `read_and_learn.py`, `magic_word.py`, `steps_in_order.py`
- `moving_around/` — `ride_or_travel.py`

`base.py` and `registry.py` stay directly in `puzzles/` because they are infrastructure rather than playable mechanics.
