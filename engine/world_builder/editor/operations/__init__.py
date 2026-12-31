"""Operation families of the World Builder editor (spec 97 §Operation catalog).

Importing this package registers every operation. One module per group:

- `document_ops`   scenario, simulation, control defaults, money, currency
                   catalog, fx, MAL
- `world_ops`      calendars, regions, vendors, products, role bindings,
                   openings, claims
- `pop_ops`        Pops, own funds, custodian binding, spending needs,
                   product links, channel links
- `pipeline_ops`   profiles and every rule list of a profile
- `pricing_ops`    fee and demand drivers, parties, netting, payment terms,
                   non-payment sequences
- `rename_ops`     renames that rewrite references
- `delete_ops`     deletes of referenced entities (spec 97 §Delete)
- `kits`           kits: named batches of primitives
"""

from engine.world_builder.editor.operations import (  # noqa: F401
    document_ops,
    world_ops,
    pop_ops,
    pipeline_ops,
    pricing_ops,
    rename_ops,
    delete_ops,
    kits,
)
