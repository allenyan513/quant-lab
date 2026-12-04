"""ql admin store: the versions of the data directory. To point the data back to an old version: ql admin job rollback
(it holds the pipeline lock).

    ql admin store versions     list the data versions
    ql admin store info         rows and date range of each table
"""


def register(user, admin) -> None:
    store = admin.add_parser("store", help="Data directory versions").add_subparsers(dest="store_command", required=True)
    store.add_parser("versions", help="List data versions").set_defaults(func=_versions)
    store.add_parser("info", help="Rows and date range of each table").set_defaults(func=_info)


def _versions(args, settings) -> int:
    from quantlab.data.store import Store
    for v in Store.versions(settings.data_root):
        print(f"{'*' if v['current'] else ' '} {v['version']}  {v['created_at'][:19]}  {v['note']}")
    return 0


def _info(args, settings) -> int:
    from quantlab.data.store import Store
    store = Store(settings.data_root)
    print(f"Data directory {store.root}, version {store.version}")
    for name in store.tables():
        i = store.info(name)
        span = f"{i['min_date']} .. {i['max_date']}" if i["min_date"] else ""
        print(f"  {name:<14} {i['rows']:>12,} rows  {i['files']:>3} files  {span}")
    return 0


