"""A digest of a request's tool definitions (docs/design/llm-cache-diagnostics.md D1).

``tools_hash`` on ``LLM_CALL_STARTED`` covers the sorted tool names only, so a
renamed parameter or a new description leaves it unchanged, yet the provider
caches the tool schemas as part of the prompt. This digest covers the complete
definitions the runner supplies, and their order: names, descriptions and
parameters. Keys are not sorted, because their order is part of what is sent.

Taken over the runner's OpenAI-shaped list, never over a wire's translated
body, so the replay event and ``agentao.log`` digest the same input (D2).

Standard library only: ``runtime/`` and ``llm/_logging.py`` both import it.
"""

import hashlib
import json
from typing import Any, Optional, Sequence


def tool_schema_digest(tools: Optional[Sequence[Any]]) -> Optional[str]:
    """The first 16 hex digits of SHA-256 over the compact JSON of ``tools``.

    ``None`` and an empty list give the same digest. A value JSON cannot
    encode is written with ``repr``. A list that cannot be serialized at all
    (a cycle, a non-string key, nesting past the recursion limit) gives
    ``None``: the digest is a diagnostic and must never stop the request it
    describes. Whether such a schema can be sent is the adapter's business.
    """
    try:
        text = json.dumps(
            list(tools or []), ensure_ascii=False, separators=(",", ":"), default=repr,
        )
    except (TypeError, ValueError, RecursionError):
        return None
    return hashlib.sha256(text.encode("utf-8", errors="replace")).hexdigest()[:16]
