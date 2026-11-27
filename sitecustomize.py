"""Import timer for the service's startup on Cloud Run (2026-11-27, temporary: remove once the slow imports are fixed).

Python imports this file by itself at startup (it is on PYTHONPATH=/app in the image), before uvicorn and everything else. It is active only
where K_SERVICE is set, which Cloud Run does; locally and in tests it does nothing.

Why: on Cloud Run, Python spends about 7 s importing before the app is up, against 0.66 s for the same image locally. This times each module's
own share (finding it + running it, minus the modules it imports) and adds them up per top-level package. Wall time much larger than CPU time
means waiting on file reads rather than computing. quantlab/api/app.py logs report() once the app is built, then calls stop().
"""
import os

if os.environ.get("K_SERVICE"):
    import sys
    import time
    from importlib.abc import MetaPathFinder

    _STATS: dict[str, list] = {}     # top-level package -> [wall s, cpu s, modules]
    _STACK: list[list[float]] = []   # per module being imported: [wall, cpu] spent in the modules it imports

    def _add(name: str, wall: float, cpu: float, module: bool) -> None:
        s = _STATS.setdefault(name.partition(".")[0], [0.0, 0.0, 0])
        s[0] += wall
        s[1] += cpu
        s[2] += module
        if _STACK:
            _STACK[-1][0] += wall
            _STACK[-1][1] += cpu

    def _timed(fn, name: str, module: bool):
        def run(*args):
            _STACK.append([0.0, 0.0])
            w0, c0 = time.perf_counter(), time.process_time()
            try:
                return fn(*args)
            finally:
                wall, cpu = time.perf_counter() - w0, time.process_time() - c0
                inner_wall, inner_cpu = _STACK.pop()
                _add(name, wall - inner_wall, cpu - inner_cpu, module)
                if _STACK:   # the parent's own share excludes this module entirely
                    _STACK[-1][0] += inner_wall
                    _STACK[-1][1] += inner_cpu
        return run

    class _Timer(MetaPathFinder):
        def find_spec(self, name, path, target=None):
            w0, c0 = time.perf_counter(), time.process_time()
            spec = None
            for finder in sys.meta_path:
                if finder is self or not hasattr(finder, "find_spec"):
                    continue
                spec = finder.find_spec(name, path, target)
                if spec is not None:
                    break
            _add(name, time.perf_counter() - w0, time.process_time() - c0, False)
            loader = getattr(spec, "loader", None)
            if loader is not None and not isinstance(loader, type):   # skip shared class-level loaders (builtins, frozen)
                try:
                    if hasattr(loader, "create_module"):
                        loader.create_module = _timed(loader.create_module, name, False)
                    if hasattr(loader, "exec_module"):
                        loader.exec_module = _timed(loader.exec_module, name, True)
                except (AttributeError, TypeError):
                    pass
            return spec

    _TIMER = _Timer()
    sys.meta_path.insert(0, _TIMER)

    def report(limit: int = 15) -> str:
        wall = sum(s[0] for s in _STATS.values())
        cpu = sum(s[1] for s in _STATS.values())
        n = sum(s[2] for s in _STATS.values())
        top = sorted(_STATS.items(), key=lambda kv: -kv[1][0])[:limit]
        parts = ", ".join(f"{k} {w:.2f} s (cpu {c:.2f}, {m} modules)" for k, (w, c, m) in top)
        return f"imports {wall:.2f} s wall, {cpu:.2f} s cpu, {n} modules; slowest: {parts}"

    def stop() -> None:
        if _TIMER in sys.meta_path:
            sys.meta_path.remove(_TIMER)
