# Public Synthetic Combat Registry

The public Combat Design Guide uses a small synthetic Registry so a clean checkout
and an installed wheel can serve the read-only guide without private Canon files.
It is an example catalog, not a source of Along the Street character or story data.

## Data boundaries

| Data set | Location or selection | Use | Distributed |
| --- | --- | --- | --- |
| Synthetic Public Registry | `along_street_resources/public/combat_design/combat_design_public_v1.yaml` | Clean checkout, package smoke, public Guide | Yes |
| Private Combat Registry | `data/combat_design/combat_design_v1.yaml` under the selected data root | Local formal Combat design | No; excluded from package data |
| Canon | Existing complete data root, including the current character and world resources | Formal character and world data | Follows existing authorization and packaging rules |

The public file keeps the existing six attribute IDs, six archetype IDs, and
passive/E/Q/support/R slot IDs. Its role descriptions, actor, reaction example,
source references, and recovery record are synthetic display data. The reaction
list has no confirmed rules. No character combat references are included. Nothing
in this Registry writes to Canon, a database, or Runtime.

## Selection and priority

No new environment variable is introduced. Selection is:

1. `load_combat_design_catalog(data_dir=...)` explicitly selects a private Registry
   at `<data_dir>/combat_design/combat_design_v1.yaml`. A missing file is an error.
2. `ALONG_STREET_DATA_ROOT`, when set, remains the existing complete external data
   root override. It must pass the existing packaged-resource completeness check
   and contain `combat_design/combat_design_v1.yaml`. Missing or invalid private
   data fails with a diagnostic; the loader never substitutes the public example.
3. With no override, a source checkout continues to use its existing local
   `data/combat_design/combat_design_v1.yaml` when that file exists.
4. Otherwise, the loader reads the bundled synthetic Registry using package
   resources. This is the default for a clean checkout and an installed wheel.

The private Registry remains at its current local path and is not modified by this
change. The package-data exclusion prevents an untracked local file from entering
either the wheel or source distribution through the existing YAML wildcard.

## Installation and verification

The public Registry is inside the `along_street_resources` package and is loaded
through `importlib.resources`, so the Guide does not need the repository root.
The installed smoke starts the Guide route outside the checkout, checks that six
attributes and six archetypes load, and verifies that the private Registry is not
in the wheel. The build also includes the public package resource in both wheel
and sdist.

To select private data locally, point `ALONG_STREET_DATA_ROOT` at the existing
complete data root that contains the formal Registry. Do not copy private Registry
records into the public file or package the private root.
