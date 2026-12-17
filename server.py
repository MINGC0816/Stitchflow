"""Compatibility launcher: python server.py [--open]."""
if __name__ == '__main__':
    import runpy
    runpy.run_module('app.server', run_name='__main__')
else:
    import importlib
    import sys
    sys.modules[__name__] = importlib.import_module('app.server')
