"""Example custom backend plugin for sql-gateway.

To use this plugin, add the following to your gateway.yaml:

    backends:
      - type: plugin
        name: my_example
        plugin_class: plugins.example_backend.ExampleBackend
        params:
          greeting: Hello
"""

from plugins.example_backend.backend import ExampleBackend

__all__ = ["ExampleBackend"]
