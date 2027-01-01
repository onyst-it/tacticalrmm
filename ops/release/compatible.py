"""Static migration policy. Installed with the host release tools, never from a candidate."""

import ast
import hashlib
import re
import tokenize
from io import BytesIO

# Exact reviewed pair. The data migration and defaults must commit together.
OVERVIEW = {
    "accounts/migrations/0045_overview_view_roles.py": "04a53cb9bf606e59722980b294ee564fba023df59819094445ad02a6722019ad",
    "accounts/migrations/0046_overview_role_defaults.py": "c8af7f79d86793db5cd3e4fff95530fe5d3ffe858009b06638cf9b18f48d041a",
}
PATH = re.compile(r"([a-z][a-z0-9_]*)/migrations/([0-9]{4}_[a-z0-9_]+)\.py")
NAME = re.compile(r"[a-z][a-z0-9_]{0,62}")
TYPES = {
    "BooleanField",
    "SmallIntegerField",
    "IntegerField",
    "BigIntegerField",
    "FloatField",
    "DateField",
    "DateTimeField",
    "TextField",
    "CharField",
    "UUIDField",
    "JSONField",
}


def require(condition):
    if not condition:
        raise ValueError("migration requires independent review")


def attributes(node, namespace):
    require(isinstance(node, ast.Call) and not node.args)
    require(isinstance(node.func, ast.Attribute))
    require(isinstance(node.func.value, ast.Name) and node.func.value.id == namespace)
    args = {arg.arg: arg.value for arg in node.keywords}
    require(len(args) == len(node.keywords) and None not in args)
    return node.func.attr, args


def nullable_fields(source, app, name):
    # Admit only a complete, declarative Django migration. No decorators, extra
    # imports, data operations, expressions, constraints, callable defaults or SQL.
    require(len(source) < 32768 and source.isascii())
    require(tokenize.detect_encoding(BytesIO(source).readline)[0] == "utf-8")
    tree = ast.parse(source)
    require(len(tree.body) == 2)
    imports, cls = tree.body
    expected = ast.parse("from django.db import migrations, models").body[0]
    require(ast.dump(imports) == ast.dump(expected))
    require(isinstance(cls, ast.ClassDef) and cls.name == "Migration")
    require(
        not cls.decorator_list
        and not cls.keywords
        and not getattr(cls, "type_params", [])
    )
    require(len(cls.bases) == 1 and ast.unparse(cls.bases[0]) == "migrations.Migration")
    require(len(cls.body) == 2)
    for node, target in zip(cls.body, ["dependencies", "operations"]):
        require(isinstance(node, ast.Assign) and len(node.targets) == 1)
        require(isinstance(node.targets[0], ast.Name) and node.targets[0].id == target)
        require(isinstance(node.value, ast.List))
    deps = ast.literal_eval(cls.body[0].value)
    require(len(deps) == 1 and isinstance(deps[0], tuple) and len(deps[0]) == 2)
    parent_app, parent = deps[0]
    require(parent_app == app and isinstance(parent, str))
    require(re.fullmatch(r"[0-9]{4}_[a-z0-9_]+", parent))
    require(int(name[:4]) == int(parent[:4]) + 1)
    ops = cls.body[1].value.elts
    require(1 <= len(ops) <= 16)
    fields = []
    for op in ops:
        kind, args = attributes(op, "migrations")
        require(kind == "AddField" and set(args) == {"name", "model_name", "field"})
        model, field = (ast.literal_eval(args[key]) for key in ("model_name", "name"))
        require(all(isinstance(v, str) and NAME.fullmatch(v) for v in (model, field)))
        kind, options = attributes(args["field"], "models")
        require(kind in TYPES and set(options) <= {"null", "blank", "max_length"})
        require("null" in options and ast.literal_eval(options["null"]) is True)
        if "blank" in options:
            require(type(ast.literal_eval(options["blank"])) is bool)
        if kind == "CharField":
            require("max_length" in options)
            size = ast.literal_eval(options["max_length"])
            require(type(size) is int and 1 <= size <= 4096)
        else:
            require("max_length" not in options)
        require((model, field) not in fields)
        fields.append((model, field))
    return parent, fields


def classify(files):
    """Return the one linear chain that can be rehearsed, or fail closed."""
    require(0 < len(files) <= 8)
    if set(files) & set(OVERVIEW):
        require(set(files) == set(OVERVIEW))
        for path, digest in OVERVIEW.items():
            require(hashlib.sha256(files[path]).hexdigest() == digest)
        return (
            "accounts",
            "0044_copy_mesh_permission_to_file_browser",
            [
                ("role", "can_view_local_admin_password"),
                ("role", "can_view_bitlocker_recovery_keys"),
            ],
        )
    first = previous = group = None
    fields = []
    for path in sorted(files):
        match = PATH.fullmatch(path)
        require(match)
        app, name = match.groups()
        require(group is None or group == app)
        group = app
        try:
            parent, added = nullable_fields(files[path], app, name)
        except (
            ValueError,
            TypeError,
            SyntaxError,
            OverflowError,
            RecursionError,
        ) as exc:
            raise ValueError("migration requires independent review") from exc
        require(not previous or previous == parent)
        require(not set(fields).intersection(added))
        fields.extend(added)
        first = first or parent
        previous = name
    require(len(fields) <= 16)
    return group, first, fields


def run_plan(files):
    """Run in the unprivileged *previous* Django environment, never the host controller."""
    import importlib
    import shutil
    import sys
    import tempfile
    from pathlib import Path

    from django.apps import apps
    from django.conf import settings
    from django.db import connection, transaction
    from django.db.migrations.executor import MigrationExecutor

    app, parent, fields = classify(files)
    require(connection.vendor == "postgresql" and not connection.in_atomic_block)
    require(app not in settings.MIGRATION_MODULES)
    require(not settings.DATABASE_ROUTERS)
    origin = Path(apps.get_app_config(app).path) / "migrations"
    require((origin / (parent + ".py")).is_file())
    expected = [(app, Path(name).stem) for name in sorted(files)]
    reviewed = set(files) == set(OVERVIEW)
    with tempfile.TemporaryDirectory(prefix="onyst_schema_") as temp:
        private = Path(temp) / "reviewed_expansion"
        private.mkdir()
        for path in origin.glob("*.py"):
            require(path.is_file() and not path.is_symlink())
            shutil.copyfile(path, private / path.name)
        for rel, source in files.items():
            with (private / Path(rel).name).open("xb") as dest:
                dest.write(source)
        old_modules = settings.MIGRATION_MODULES
        require("reviewed_expansion" not in sys.modules)
        sys.path.insert(0, temp)
        try:
            with transaction.atomic(durable=True), connection.cursor() as cursor:
                cursor.execute("SET LOCAL lock_timeout = '3s'")
                cursor.execute("SET LOCAL statement_timeout = '15s'")
                cursor.execute("SELECT pg_try_advisory_xact_lock(640859484)")
                require(cursor.fetchone()[0])
                cursor.execute(
                    "LOCK TABLE django_migrations IN SHARE ROW EXCLUSIVE MODE"
                )
                prior = MigrationExecutor(connection)
                prior.loader.check_consistent_history(connection)
                require(prior.loader.graph.leaf_nodes(app) == [(app, parent)])
                require(not prior.migration_plan(prior.loader.graph.leaf_nodes()))
                require(not set(expected).intersection(prior.loader.applied_migrations))
                models = prior.loader.project_state().apps
                tables = {}
                for model, field in fields:
                    meta = models.get_model(app, model)._meta
                    require(meta.managed and not meta.proxy and not meta.swapped)
                    require(not meta.parents and field not in meta._forward_fields_map)
                    tables[model] = meta.db_table
                if reviewed:
                    roles = models.get_model(app, "role").objects
                    before = dict(roles.values_list("id", "name"))
                settings.MIGRATION_MODULES = {**old_modules, app: private.name}
                importlib.invalidate_caches()
                executor = MigrationExecutor(connection)
                targets = executor.loader.graph.leaf_nodes()
                steps = executor.migration_plan(targets)
                require(
                    [(m.app_label, m.name) for m, reverse in steps if not reverse]
                    == expected
                )
                require(len(steps) == len(expected))
                state = executor.migrate(targets, plan=steps)
                after = MigrationExecutor(connection)
                after.loader.check_consistent_history(connection)
                require(not after.migration_plan(after.loader.graph.leaf_nodes()))
                for model, field in fields:
                    cursor.execute(
                        "SELECT is_nullable, column_default FROM information_schema.columns "
                        "WHERE table_schema = current_schema() AND table_name=%s AND column_name=%s",
                        [tables[model], field],
                    )
                    require(
                        cursor.fetchone()
                        == (("NO", "false") if reviewed else ("YES", None))
                    )
                if reviewed:
                    roles = state.apps.get_model(app, "role").objects
                    require(
                        not roles.filter(pk__in=list(before))
                        .filter(can_view_local_admin_password=True)
                        .exists()
                    )
                    require(
                        not roles.filter(pk__in=list(before))
                        .filter(can_view_bitlocker_recovery_keys=True)
                        .exists()
                    )
                    require(
                        dict(
                            roles.filter(pk__in=list(before)).values_list("id", "name")
                        )
                        == before
                    )
                    for title, flags in (
                        ("View Local Admin Password", (True, False)),
                        ("View BitLocker Recovery Keys", (False, True)),
                    ):
                        if title.casefold() not in {
                            s.casefold() for s in before.values()
                        }:
                            require(
                                roles.filter(name=title, is_superuser=False)
                                .values_list(fields[0][1], fields[1][1])
                                .get()
                                == flags
                            )
        finally:
            settings.MIGRATION_MODULES = old_modules
            sys.path.remove(temp)
            for name in list(sys.modules):
                if name.split(".")[0] == private.name:
                    del sys.modules[name]


def main():
    import json
    import os
    import sys

    import django
    from django.conf import settings

    require(os.geteuid() != 0)
    mode, digest = sys.argv[1:]
    require(mode in {"rehearse", "apply"})
    data = sys.stdin.buffer.read(512 * 1024)
    require(hashlib.sha256(data).hexdigest() == digest)
    files = {k: v.encode("utf8") for k, v in json.loads(data).items()}
    os.environ["DJANGO_SETTINGS_MODULE"] = "tacticalrmm.settings"
    if mode == "rehearse":
        require(os.environ.get("GHACTIONS") == "yes")
        settings.DATABASES["default"].update(
            NAME="postgres",
            USER="postgres",
            PASSWORD="",
            HOST="/run/trmm-rehearsal",
            PORT="",
        )
    else:
        require("GHACTIONS" not in os.environ)
    django.setup()
    run_plan(files)
    print("schema-ok", mode, digest)


if __name__ == "__main__":
    main()
