"""Offline parts of the tool-selection accuracy eval (docs/design/tool-selection-eval.md).

Everything here is deterministic and sends no request:

- ``dataset``: pi's billing invoices, bit for bit, and the reference answers;
- ``tools``: the billing tools, the confusers, the generic distractors and the
  built-in stand-ins, as agentao ``Tool`` objects;
- ``pool``: which tools a tier declares;
- ``harness``: a hermetic ``Agentao`` that declares exactly a tier's tools.

The live runner (``scripts/eval_tool_selection.py``) is a later stage.
"""
