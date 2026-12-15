# Portable Story entities — catalog contract

An existing inline People, Places or Things catalog remains valid. A portable
entry is explicit, e.g. `{"id":"cinter","entity":"Media/People/cinter/entity.json","initial_location_id":"lobby"}`.
The corresponding `Source/Media/People/cinter/entity.json` contains the same stable
`id`, portable fields such as `name`, `description`, and entity-local resource
paths. Example: `{"id":"cinter","name":"Cinter","portrait":"Portrait.webp","dialogue":"Cinter.rive","javascript":"Cinter.js"}`.
The Story catalog owns relationships/placement associations; `layout.json`
continues owning coordinates. A field belongs to exactly one authored source.

Organized projects are identified by `Source/Story/`; their catalog JSON lives in that directory. The resolver maps internal folder roles to `Code/`, `Media/`, `Minecraft/`, `Story/`, and `UI/`. Catalog asset references remain relative to `Source/` and entity-local resources remain relative to their entity definition. Flat `Source/` and legacy `Data/` layouts remain readable. Mixed flat and organized catalogs are rejected. Generated semantic products for organized projects belong in top-level `Intermediates/`.

The Server-owned resolver returns the existing catalog row contract to native
runtime, dialogue, Inform inspection and Website generation. Local file paths
are expanded to authored-root-relative references. No source is generated or
modified. Missing resources, invalid references and overlapping fields fail
with the actual error. Only explicitly named JavaScript is executed through the
existing SDK script closure. The existing inline format is not a fallback for
an invalid portable reference.

Native custom Things can additionally declare `item_artwork` in `entity.json`.
Its `texture` is entity-local, starting with `Java/assets/`. The Java item
model, geometry, texture and atlas entry belong under `Java/`; the Bedrock item
and texture atlas entry belong under `Bedrock/Behavior/` and `Bedrock/Resources/`.
The existing Story-level pack headers and atlas containers remain shared. The
native exporter merges declared fragments into the existing pack layout,
validates native bindings and generates the Bedrock PNG from the Java PNG.
Duplicate registry identities, atlas entries and pack members are errors.
The Website uses the same local artwork. Shared SDK products (Arcade, Map,
Binder, etc.) remain references to their existing product definitions.

Legacy inline catalog records and Story-level native artwork registries remain
valid. A Story can contain both forms, with distinct IDs and native resources.
The native exporter does not rewrite authored inputs. The authoring workspace and native adapters use the same organized role contract; native client acceptance remains separate.
