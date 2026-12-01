# Type stubs

Hand-written stubs for third-party packages that ship without type information. ty finds them through `extra-paths` in `ty.toml`.

Add one directory per package, named after its import name, with `.pyi` files mirroring its modules, e.g. `typings/untyped_lib/__init__.pyi`. Only stub what the project uses.
