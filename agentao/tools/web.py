"""Web-related tools."""

import asyncio
import logging
import os
import threading
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING, Any, Dict, Optional
from urllib.parse import urlparse, urlsplit, urlunparse

# `httpx`, `bs4`, and `playwright` are deferred (P0.5): the web tools may
# never be registered in an embedded host that doesn't expose web
# capabilities, so importing this module should not pay for the parsing /
# HTTP / headless-browser stack until a tool actually runs.
if TYPE_CHECKING:
    from bs4 import BeautifulSoup as _BeautifulSoup_t

from .base import AsyncToolBase, Tool
from ..logging_utils import info_once
from ..capabilities.process import build_child_env, note_credential_value
from ..security.url_policy import (
    ResponseTooLargeError,
    UrlPolicyError,
    aread_capped,
    guarded_get_async,
    read_allow_cidrs_setting,
    validate_outbound_url_async,
)

logger = logging.getLogger("agentao.tools.web")

# Fallback when the fast httpx path doesn't yield usable content (JS-rendered
# page or HTTP error). Default is "none" — the tool never silently proxies
# the user-supplied URL through a third party. Hosts opt in explicitly.
_FALLBACK_NONE = "none"
_FALLBACK_JINA = "jina"
_FALLBACK_PLAYWRIGHT = "playwright"
_FALLBACK_DEEPSEEK = "deepseek"
_VALID_FALLBACKS = {
    _FALLBACK_NONE, _FALLBACK_JINA, _FALLBACK_PLAYWRIGHT, _FALLBACK_DEEPSEEK,
}

#: Retired value → its replacement. ``crawl4ai`` named the *engine*, and the
#: engine changed (0.4.18) while the behavior — render locally in a headless
#: Chromium, never proxy through a third party — did not. Keeping the old
#: value working spares every existing `.env`, but the substitution is loud:
#: silently running a different engine than the operator configured is exactly
#: the kind of thing this tool refuses to do elsewhere.
_RETIRED_FALLBACKS = {"crawl4ai": _FALLBACK_PLAYWRIGHT}


def _read_fallback_setting() -> tuple[str, str | None]:
    """Return ``(fallback, retired_value)``.

    ``retired_value`` is the deprecated spelling the operator actually
    configured, so the caller can surface the substitution somewhere a human
    will see it. The ``logger.warning`` below is not that place: the only
    handler on the ``agentao`` logger is `agentao.log`'s file handler, so a
    warning alone reaches nobody's terminal.
    """
    raw = (os.getenv("AGENTAO_WEB_FETCH_FALLBACK") or "").strip().lower()
    if raw in _VALID_FALLBACKS:
        return raw, None
    if raw in _RETIRED_FALLBACKS:
        replacement = _RETIRED_FALLBACKS[raw]
        logger.warning(
            "AGENTAO_WEB_FETCH_FALLBACK=%r is retired — the local headless-browser"
            " fallback now drives Playwright directly instead of crawl4ai. Using"
            " %r for this session; update your configuration, and install it with"
            " `pip install 'agentao[playwright]'` + `playwright install chromium`.",
            raw, replacement,
        )
        return replacement, raw
    if raw:
        logger.warning(
            "Ignoring invalid AGENTAO_WEB_FETCH_FALLBACK=%r; expected one of %s",
            raw, sorted(_VALID_FALLBACKS),
        )
    return _FALLBACK_NONE, None

_JS_MARKERS = [
    "__NEXT_DATA__",        # Next.js
    "__nuxt__",             # Nuxt.js
    "data-reactroot",       # React
    "data-react-helmet",    # React Helmet
    "ng-version",           # Angular
    "__vue__",              # Vue devtools hook
    "data-server-rendered", # Vue SSR (but still needs hydration)
    "ember-application",    # Ember
    "svelte-",              # Svelte
    "__remix_manifest",     # Remix
]

_TEXT_RATIO_THRESHOLD = 0.05
_MIN_TEXT_LENGTH = 200

#: Sent by the httpx path only. Deliberately *not* forced onto the headless
#: browser: this string stops before the `(KHTML, like Gecko) Chrome/<ver>
#: Safari/537.36` tail, so as a browser UA it would contradict the truthful
#: `Sec-CH-UA` headers and `navigator.userAgentData` Chromium keeps sending —
#: a stronger bot signal than Chromium's own identity. The fallback lets
#: Playwright present its real UA.
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
)


def _needs_js_rendering(html: str, soup: "_BeautifulSoup_t") -> bool:
    for marker in _JS_MARKERS:
        if marker in html:
            return True

    text = soup.get_text(separator=" ", strip=True)
    text_len = len(text)
    html_len = len(html)

    if html_len > 0 and text_len / html_len < _TEXT_RATIO_THRESHOLD:
        return True
    if text_len < _MIN_TEXT_LENGTH and html_len > 5000:
        return True

    return False


def _extract_text(soup: "_BeautifulSoup_t") -> str:
    for tag in soup(["script", "style", "nav", "footer"]):
        tag.decompose()
    text = soup.get_text()
    lines = (line.strip() for line in text.splitlines())
    chunks = (phrase.strip() for line in lines for phrase in line.split("  "))
    return "\n".join(chunk for chunk in chunks if chunk)


def _truncate(text: str, limit: int) -> str:
    if len(text) > limit:
        return text[:limit] + "\n\n[Content truncated...]"
    return text


def _error_text(e: BaseException) -> str:
    """``str(e)``, or the exception's type name when that is empty.

    ``asyncio.TimeoutError`` (every whole-call ceiling here) and some httpx
    transport errors have an empty ``str``; a reported failure is never blank.
    """
    return str(e) or type(e).__name__


def _format_fallback_body(url: str, label: str, body: str) -> str:
    body = body or "[No content extracted]"
    return f"URL: {url}\nFallback: {label}\n\n{_truncate(body, 20000)}"


#: Navigation ceiling — matches the 30s the httpx path allows itself.
_BROWSER_NAV_TIMEOUT_MS = 30_000
#: Extra grace for client-side rendering *after* DOMContentLoaded. Deliberately
#: short and deliberately optional: a page holding a websocket or long-poll open
#: never reaches `networkidle`, and its DOM is already usable, so expiring here
#: is a normal outcome rather than a failure.
_BROWSER_SETTLE_TIMEOUT_MS = 5_000
#: Wall-clock ceiling on the whole render. The two timeouts above bound
#: *navigation* only — `page.content()` takes no timeout at all (its signature
#: is `(self) -> str`), so a page that pegs its renderer after DOMContentLoaded
#: would otherwise wait on the driver channel forever with the browser tree
#: left running.
_BROWSER_TOTAL_TIMEOUT_S = 45.0
#: Teardown gets its own small budget so a wedged browser cannot turn cleanup
#: into a second unbounded wait.
_BROWSER_CLOSE_TIMEOUT_S = 10.0
#: Teardown budget when unwinding from a *cancellation* rather than finishing.
#: Applied per step, and there are two (browser, then driver), so the pair has to
#: fit inside ``tool_executor._ASYNC_CANCEL_ACK_TIMEOUT_S`` (5s) — that is how
#: long the AsyncTool dispatcher waits for this coroutine before it emits
#: ``TOOL_COMPLETE`` and moves on. Spending the full ``_BROWSER_CLOSE_TIMEOUT_S``
#: twice would report the invocation complete with Chromium still shutting down.
#: A normal (non-cancelled) close keeps the generous budget: there, nothing is
#: waiting on a deadline. Pinned against the dispatcher by
#: ``test_browser_teardown_fits_inside_the_dispatcher_ack_budget``.
_BROWSER_CANCEL_CLOSE_TIMEOUT_S = 2.0
#: Driver startup — spawning node and completing the protocol handshake. A
#: driver that starts but never handshakes would otherwise hang `__aenter__`
#: before any other deadline applies.
_BROWSER_STARTUP_TIMEOUT_S = 30.0
#: Request timeout on the httpx path, and — now that resolution is bounded too —
#: the per-hop budget for the outbound-policy check. One number because they are
#: two halves of the same "reach this host" attempt. The sync predecessor left
#: resolution unbounded, which was tolerable only because it blocked its own
#: thread.
_HTTP_TIMEOUT_S = 30.0
#: Whole-fetch ceiling on the httpx path: every hop's resolution, connect and
#: read, and the body. ``_HTTP_TIMEOUT_S`` is httpx's *per-operation* timeout,
#: so a server that keeps sending — a byte every few seconds — resets it on each
#: read and is never cut off by it alone.
_FETCH_TOTAL_TIMEOUT_S = 60.0
#: Decoded bytes the httpx, jina and deepseek paths will hold for one response. The tool
#: returns at most 10,000 characters, so anything near this is already mostly
#: discarded; 5 MiB leaves room for a heavy HTML page (a 2.2 MB DOM is the
#: largest measured below) while keeping a hostile or accidental multi-GB body
#: — a release asset one redirect behind an auto-allowed domain — out of memory.
_MAX_BODY_BYTES = 5 * 1024 * 1024
#: Per-origin budget for the outbound-policy check on an intercepted browser
#: request. Much tighter than the httpx path's: here the *page* chooses the
#: hostnames, so a slow-resolving name is an attacker-controlled input rather
#: than the user's own target.
_POLICY_CHECK_TIMEOUT_S = 5.0
#: Checks in flight at once for a single render. The page picks the hostnames,
#: so this is what keeps a burst of distinct origins from becoming a burst of
#: threads; anything over the limit waits on the loop, bounded by the render
#: ceiling above. (The process-wide thread ceiling that backs it lives with the
#: policy itself — ``url_policy._POLICY_THREAD_HARD_CAP``.)
_POLICY_CHECK_CONCURRENCY = 8


async def _render_page(page: Any, url: str) -> tuple[Optional[int], str]:
    """Navigate, settle, and return ``(http_status, html)``.

    The status is the caller's only signal that Chromium rendered an error
    page: unlike httpx, ``page.goto`` does not raise on 4xx/5xx, and this
    fallback is reached *from* ``except httpx.HTTPError`` — so without it a 404
    or bot-challenge body is indistinguishable from the article.
    """
    from playwright.async_api import TimeoutError as PlaywrightTimeoutError

    # `page.goto`'s Response describes the *initial* navigation. A 200 shell
    # that client-side navigates to a 401/404/paywall after DOMContentLoaded
    # leaves `page.content()` describing the later page while goto still
    # reports 200 — which would walk straight past the status check below.
    # Track the most recent main-frame navigation response instead.
    latest_status: Dict[str, Optional[int]] = {"value": None}

    def _on_response(response: Any) -> None:
        try:
            if (
                response.request.is_navigation_request()
                and response.frame == page.main_frame
            ):
                latest_status["value"] = response.status
        except Exception:  # pragma: no cover - defensive around a callback
            pass

    page.on("response", _on_response)

    response = await page.goto(
        url, wait_until="domcontentloaded", timeout=_BROWSER_NAV_TIMEOUT_MS
    )
    try:
        await page.wait_for_load_state(
            "networkidle", timeout=_BROWSER_SETTLE_TIMEOUT_MS
        )
    except PlaywrightTimeoutError:
        # The documented, expected outcome for long-poll / websocket pages:
        # they never go idle and their DOM is already usable.
        logger.debug("networkidle not reached for %s; using current DOM", url)
    except Exception as e:
        # Anything else is a real failure — a crashed renderer, or a Playwright
        # release that stopped accepting the "networkidle" literal (upstream
        # already marks it DISCOURAGED). Logging and continuing to
        # `page.content()` would hand back an unhydrated DOM *as a success*,
        # which is the failure mode this fallback exists to avoid. Treat it as
        # a fallback failure so the caller keeps the static shell and says why.
        logger.warning("settle wait failed for %s: %s", url, e)
        raise
    html = await page.content()
    # The tracked value wins; goto's own response is the fallback for the case
    # where no response event fired at all (a cached or non-HTTP navigation).
    status = latest_status["value"]
    if status is None and response is not None:
        status = response.status
    return status, html


def _kill_playwright_driver(manager: Any) -> None:
    """Last-resort teardown when the Playwright driver stops responding.

    The driver is a node subprocess; if it is wedged, the context manager's
    ``__aexit__`` waits on it with no deadline of its own and the process is
    left running. The handle lives at
    ``PlaywrightContextManager._connection._transport._proc``, or from
    Playwright 1.65 at ``._client._transport._proc`` — note it hangs
    off the *context manager*, not off the ``Playwright`` object ``__aenter__``
    returns, which only carries ``_impl_obj`` / ``_loop`` / ``_wrap_handler``.
    Every step is guarded, and a miss degrades to a warning: the alternative
    (an unbounded wait) is strictly worse. One known miss: from 1.65,
    ``_client`` is set only when startup completes, so a driver that wedges
    *during startup* cannot be reached there.

    Deliberately **not** ``kill_process_tree``. That helper documents its own
    precondition — ``start_new_session=True`` makes the child a group leader,
    so ``pid == pgid`` and ``killpg(pid)`` reaps the tree. Playwright spawns
    its driver via ``asyncio.create_subprocess_exec`` with no new session, so
    the driver shares agentao's process group and its pid is not a pgid.
    ``killpg`` on it would either fail or, on a pid/pgid coincidence, signal an
    unrelated process group. Killing the driver directly is what is actually
    safe here; a Chromium that outlives its own driver is the residual risk,
    and it is the smaller one.
    """
    target = getattr(manager, "_connection", None) or getattr(manager, "_client", None)
    for attribute in ("_transport", "_proc"):
        if target is None:
            break
        target = getattr(target, attribute, None)
    if target is None:
        logger.warning(
            "playwright driver is wedged and its process handle could not be"
            " reached; the driver process may be orphaned"
        )
        return
    try:
        target.kill()
        logger.warning("killed the wedged playwright driver (pid %s)",
                       getattr(target, "pid", "?"))
    except Exception as e:  # pragma: no cover - platform-dependent
        logger.warning("failed to kill the playwright driver: %s", e)


async def _render_with_playwright(
    url: str, *, allow_networks: tuple = ()
) -> tuple[Optional[int], str]:
    """Render ``url`` in a local headless Chromium; return ``(status, html)``.

    Deferred import: Playwright ships a large driver and the caller may never
    select this fallback.

    The context manager is driven by hand rather than with ``async with``
    because its ``__aexit__`` waits on the driver with no deadline of its own:
    bounding ``browser.close()`` alone still leaves the exact wedged-driver
    case unbounded, which is the one this budget exists for.
    """
    from playwright.async_api import async_playwright

    manager = async_playwright()
    try:
        # Startup is inside the budget too: the driver can spawn and then never
        # complete its protocol handshake, and `__aenter__` waits on that with
        # no deadline — a wedge that would never even reach the teardown below.
        p = await asyncio.wait_for(
            manager.__aenter__(), timeout=_BROWSER_STARTUP_TIMEOUT_S
        )
    except BaseException:
        _kill_playwright_driver(manager)
        raise
    browser: Any = None

    async def _setup_and_render() -> tuple[Optional[int], str]:
        nonlocal browser
        # Scrubbed env, same as every other child agentao spawns. This is the
        # one child that executes attacker-controlled JavaScript, so handing it
        # the provider credentials in `os.environ` is the worst version of the
        # leak `build_child_env()` exists to close.
        browser = await p.chromium.launch(headless=True, env=build_child_env())
        # The guard is installed on the *context*, not the page: a route
        # registered on one Page does not cover a popup the page opens with
        # `window.open`, and that popup's very first request would reach an
        # internal target before any policy ran. Context routes apply to every
        # page in the context, popups included — so the context must exist
        # before navigation, which `browser.new_page()` (which creates its own
        # context implicitly) gives no chance to do.
        # accept_downloads defaults to true ("Whether to automatically download
        # all the attachments" — Playwright's own docs). `web_fetch` reads
        # `page.content()` and nothing else, so a download can only ever be a
        # hostile page writing to the host's disk until teardown. crawl4ai
        # defaulted it off; keep it off.
        context = await browser.new_context(
            accept_downloads=False,
            # Playwright's own docs for `route`: "will not intercept requests
            # intercepted by Service Worker... We recommend disabling Service
            # Workers when using request interception by setting
            # `serviceWorkers` to `'block'`." Default is 'allow', so an
            # untrusted page could register one and reach loopback or
            # cloud-metadata straight through the guard. A one-shot render has
            # no use for them regardless.
            service_workers="block",
            # Explicit, though it matches Playwright's default, because this is
            # a deliberate divergence from crawl4ai — whose BrowserConfig
            # defaulted `ignore_https_errors` to True — and an invisible
            # reliance on a default invites a later "restore parity" edit.
            #
            # The fallback is reached *from* `except httpx.HTTPError`, and the
            # httpx path verifies certificates. Ignoring them here would mean a
            # site with an expired or attacker-supplied certificate fails
            # correctly on the primary path and is then rendered and handed to
            # the model as though it were fine — the same "clean failure turned
            # into apparent success" shape as returning a 404 body as content.
            # A JS-rendering fallback is not a licence to relax TLS.
            ignore_https_errors=False,
        )
        await _guard_context_requests(context, allow_networks)
        page = await context.new_page()
        return await _render_page(page, url)

    cancelled = False
    try:
        # The budget covers launch and setup, not just navigation: `launch`,
        # `new_context`, `route` and `new_page` are all driver channel calls
        # with no timeout of their own, so a driver that wedges during any of
        # them would hang here with the browser left running. `browser` is
        # assigned through the closure so teardown can still reach it when the
        # deadline fires after launch succeeded.
        return await asyncio.wait_for(
            _setup_and_render(), timeout=_BROWSER_TOTAL_TIMEOUT_S
        )
    except asyncio.CancelledError:
        # Teardown below has to be quick in this case: something is waiting on a
        # deadline for us. `wait_for`'s own expiry raises TimeoutError, not this,
        # so a plain render timeout keeps the generous budget.
        cancelled = True
        raise
    finally:
        # Teardown must never replace the in-flight result or exception:
        # Playwright's `Browser.close` re-raises anything that is not a
        # target-closed error, so an OOM-killed Chromium would otherwise
        # report a driver-transport failure instead of the navigation
        # timeout that actually explains the failure.
        close_budget = (
            _BROWSER_CANCEL_CLOSE_TIMEOUT_S if cancelled else _BROWSER_CLOSE_TIMEOUT_S
        )
        if browser is not None:
            try:
                await asyncio.wait_for(browser.close(), timeout=close_budget)
            # CancelledError included deliberately: if the canceller re-cancels
            # us mid-teardown it would otherwise escape here and skip the driver
            # teardown below, leaving the node process orphaned.
            except (Exception, asyncio.CancelledError) as e:
                logger.warning("browser teardown failed for %s: %s", url, e)
        try:
            await asyncio.wait_for(
                manager.__aexit__(None, None, None), timeout=close_budget
            )
        except (Exception, asyncio.CancelledError) as e:
            logger.warning("playwright driver teardown failed for %s: %s", url, e)
            _kill_playwright_driver(manager)


#: Schemes a page issues that are not network requests to a host — inline
#: images, object URLs, `about:blank`. `validate_outbound_url` rejects anything
#: that is not http(s), so passing these through it would block them and break
#: ordinary rendering.
_NON_NETWORK_SCHEMES = frozenset({"data", "blob", "about", "file", "chrome-extension"})

#: WebSocket schemes mapped onto the http(s) equivalents `validate_outbound_url`
#: understands. They share default ports (80/443), so the swap does not change
#: which target is being checked.
_WS_SCHEME_MAP = {"ws": "http", "wss": "https"}


async def _guard_context_requests(context: Any, allow_networks: tuple) -> None:
    """Re-apply the outbound URL policy to every request Chromium makes.

    The httpx path validates the initial URL and every redirect hop. Once the
    browser takes over it chases redirects and client-side navigation on its
    own, so without this a page that passes the guard and then navigates to
    ``http://169.254.169.254/latest/meta-data/`` hands that body to the LLM.

    Subresources are guarded too, not just navigations. "It never reaches the
    model" is false: a permissive-CORS or JSONP endpoint lets the page's own
    JavaScript read an internal response and write it into the DOM, which is
    exactly what ``page.content()`` returns — and a no-CORS request still
    reaches an internal service as a side effect even when the response is
    opaque.

    Verdicts are cached per ``(scheme, host, port)`` so a page pulling fifty
    assets from one origin costs one DNS resolution, not fifty.
    """
    verdicts: Dict[tuple, Optional[str]] = {}
    pending: Dict[tuple, "asyncio.Future"] = {}
    gate = asyncio.Semaphore(_POLICY_CHECK_CONCURRENCY)

    async def _decide(key: tuple, request_url: str) -> Optional[str]:
        async with gate:
            try:
                # The async validator runs `getaddrinfo` off the loop thread and
                # bounds it: on the loop thread it would stall the
                # `asyncio.wait_for` timer enforcing the render ceiling, so a
                # page-controlled subresource hostname could defeat that ceiling
                # just by resolving slowly. A stall, a refusal, or any unexpected
                # resolver error arrives here as `UrlPolicyError` — fail-closed
                # is the validator's contract, not this caller's job.
                await validate_outbound_url_async(
                    request_url,
                    allow_networks=allow_networks,
                    timeout=_POLICY_CHECK_TIMEOUT_S,
                )
                verdicts[key] = None
            except UrlPolicyError as e:
                verdicts[key] = str(e)
            except Exception as e:
                # Unreachable by that contract, and kept anyway: this is the one
                # branch where an escaping exception is a fail-*open*. A route
                # handler that raises leaves the request to hang, not to be
                # blocked, and the request is an SSRF probe.
                verdicts[key] = f"policy check failed: {e}"
        return verdicts[key]

    async def _verdict(request_url: str) -> Optional[str]:
        """Return None to allow, or a string reason to block."""
        parsed = urlparse(request_url)
        if (parsed.scheme or "").lower() in _NON_NETWORK_SCHEMES:
            return None
        key = ((parsed.scheme or "").lower(), (parsed.hostname or "").lower(), parsed.port)
        if key in verdicts:
            return verdicts[key]

        # Dedup *in flight*, not just once a verdict is stored: a page can
        # schedule a hundred requests to one origin before the first lookup
        # returns, and a cache that only holds finished verdicts would start a
        # hundred threads for them.
        task = pending.get(key)
        if task is None:
            task = asyncio.ensure_future(_decide(key, request_url))
            pending[key] = task
            task.add_done_callback(lambda _t, k=key: pending.pop(k, None))
        # Shielded: one aborted request must not cancel the lookup its
        # siblings are waiting on.
        return await asyncio.shield(task)

    async def _act(coro: Any, url: str) -> None:
        # The page can be torn down between interception and the verdict (nav
        # timeout, renderer crash), at which point abort/continue_ raise. An
        # exception escaping a route handler leaves the request hanging until
        # the navigation timeout, so it is logged and swallowed here.
        try:
            await coro
        except Exception as e:
            logger.debug("route action failed for %s: %s", url, e)

    async def _handler(route: Any) -> None:
        request = route.request
        reason = await _verdict(request.url)
        if reason is not None:
            logger.warning(
                "blocked in-browser request to %s: %s", request.url, reason
            )
            await _act(route.abort(), request.url)
            return
        await _act(route.continue_(), request.url)

    # Context-level, so popups opened by the page are covered from their very
    # first request. A page-level route is not.
    await context.route("**/*", _handler)

    async def _ws_handler(ws: Any) -> None:
        # WebSockets do not go through `context.route`; Playwright gives them
        # their own interception API. Without this, rendered JavaScript could
        # open `ws://169.254.169.254/` — reaching an internal endpoint, causing
        # side effects, and copying accepted frames into the DOM that
        # `page.content()` then returns.
        parsed = urlparse(ws.url)
        scheme = (parsed.scheme or "").lower()
        # `validate_outbound_url` only speaks http(s). ws/wss share their
        # default ports (80/443) with http/https, so the swap is faithful.
        probe = urlunparse(
            parsed._replace(scheme=_WS_SCHEME_MAP.get(scheme, scheme))
        )
        reason = await _verdict(probe)
        if reason is not None:
            logger.warning(
                "blocked in-browser websocket to %s: %s", ws.url, reason
            )
            await _act(ws.close(), ws.url)
            return
        # Not awaited: `connect_to_server` is a plain method in the async API.
        try:
            ws.connect_to_server()
        except Exception as e:
            logger.debug("websocket passthrough failed for %s: %s", ws.url, e)

    await context.route_web_socket("**/*", _ws_handler)


def _html_to_text(html: str) -> str:
    from bs4 import BeautifulSoup

    return _extract_text(BeautifulSoup(html, "html.parser"))


#: How long a cancelled fetch waits for its in-flight parse to finish before
#: giving up and letting it run unwatched. Must stay **below**
#: ``tool_executor._ASYNC_CANCEL_ACK_TIMEOUT_S`` (5s): that is how long the
#: AsyncTool dispatcher waits for this coroutine's cleanup before it emits
#: ``TOOL_COMPLETE`` and moves on. Draining for longer than the dispatcher will
#: wait produces exactly the detached work this drain exists to prevent, only
#: now with the invocation already reported complete. Not imported from
#: ``runtime`` — tools do not depend on the runtime — so
#: ``test_the_drain_fits_inside_the_dispatcher_ack_budget`` pins the relation.
_CPU_CANCEL_DRAIN_TIMEOUT_S = 3.0

#: Workers for the HTML pool below. Small on purpose: it bounds how many
#: multi-megabyte parses can be in flight at once, and parsing is CPU-bound, so
#: more threads than a handful buy nothing but memory.
_CPU_POOL_MAX_WORKERS = 4

_cpu_pool: Optional[ThreadPoolExecutor] = None
_cpu_pool_lock = threading.Lock()


def _get_cpu_pool() -> ThreadPoolExecutor:
    """The dedicated pool for this tool's blocking HTML work.

    **Not the loop's default executor**, which is what ``asyncio.to_thread``
    would use — and which is where :meth:`Agentao.arun` parks ``chat()`` for the
    whole turn (``agent.py``, ``loop.run_in_executor(None, self.chat, ...)``).
    That worker then blocks in ``tool_executor._run_async_tool`` waiting on this
    very coroutine, so asking the same pool for a parse worker is a textbook
    pool-exhaustion deadlock: measured, a default executor with one free worker
    hangs the fetch outright, and ``max_workers`` concurrent turns reproduce it
    on a normally-sized pool.

    Created lazily so a host that never fetches never pays for the threads, and
    shared across instances rather than per-tool so N registrations do not mean
    N pools. ``ThreadPoolExecutor``'s own ``atexit`` hook retires idle workers,
    so a module-level pool does not hold the interpreter open.

    (``arun`` monopolising the *default* executor is a hazard for any future
    async tool that reaches for ``to_thread``; giving it its own executor would
    fix the class rather than this instance, but that is a core-runtime change
    and not this tool's call to make.)
    """
    global _cpu_pool
    with _cpu_pool_lock:
        if _cpu_pool is None:
            _cpu_pool = ThreadPoolExecutor(
                max_workers=_CPU_POOL_MAX_WORKERS,
                thread_name_prefix="agentao-web-html",
            )
        return _cpu_pool


async def _in_worker(fn: Any, *args: Any) -> Any:
    """Run blocking CPU work on a worker thread without orphaning it on cancel.

    A job that has not started yet is simply cancelled. One that is *running*
    cannot be: there is no way to interrupt a Python call from outside it, so
    returning straight away would leave a multi-megabyte DOM parse burning CPU
    and holding its memory with nobody waiting on the result. A host that
    cancels fetches repeatedly could stack several of those up.

    Since the work will finish either way, waiting for it is the honest choice:
    the canceller pays latency it was going to pay anyway, and nothing outlives
    the call. The wait is bounded — if it expires we are back to orphaning, but
    loudly rather than silently.

    Two scope notes, because the budget above does less than it looks like:

    * It bounds the **persistent-host-loop** case, which is the one that can
      accumulate orphans: the loop keeps running, so nothing else would ever
      wait for the worker.
    * It does **not** guarantee prompt process exit — ``ThreadPoolExecutor``'s
      ``atexit`` hook joins in-flight work. Fine here, and deliberately not the
      choice made for ``getaddrinfo``: a parse always terminates, a name lookup
      may not.

    A bounded pool rather than a daemon thread per call, because it caps
    concurrent parses. A thread per parse would trade a bounded pool that gets
    joined for an unbounded one that does not — the problem
    ``url_policy._POLICY_THREAD_HARD_CAP`` exists to patch over on the lookup
    path, where abandonment is mandatory and so a cap has to be bolted on.
    """
    # ``submit`` rather than ``loop.run_in_executor``, which hides the
    # ``concurrent.futures.Future`` — and that handle is the only way to cancel a
    # job that has not *started*. With the pool saturated, later fetches queue;
    # draining a queued job would keep its multi-megabyte response alive and then
    # run work nobody wants, which is exactly the bound the pool is for.
    cf = _get_cpu_pool().submit(fn, *args)
    task = asyncio.ensure_future(asyncio.wrap_future(cf))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        if cf.cancel():
            raise  # never started — dropped from the queue, nothing to drain
        try:
            await asyncio.wait_for(
                asyncio.shield(task), timeout=_CPU_CANCEL_DRAIN_TIMEOUT_S
            )
        except (Exception, asyncio.CancelledError):
            # Either the work itself failed — irrelevant, we are unwinding — or
            # the drain budget expired, or the canceller re-cancelled us while we
            # waited. Report only the case a reader would care about.
            if not task.done():
                logger.warning(
                    "cancelled fetch left %s running after %ss; it holds CPU and"
                    " memory until it finishes",
                    getattr(fn, "__name__", fn),
                    _CPU_CANCEL_DRAIN_TIMEOUT_S,
                )
        raise


# Bodies returned as they arrived instead of parsed as HTML. ``html.parser`` reads
# ``<stdio.h>`` as a tag and ``a<b && c>d`` as one too, so a C file, a JSON API or
# a raw README came back with parts deleted. An absent header still parses: a
# server that omits it is most often serving a page. XML is left to the parser,
# whose text extraction reads a feed the way it reads a page.
_RAW_TEXT_TYPES = frozenset({
    "application/json",
    "application/javascript",
    "application/x-javascript",
    "application/ecmascript",
    "application/x-ndjson",
    "application/yaml",
    "application/x-yaml",
    "application/toml",
})


def _is_raw_text(content_type: Optional[str]) -> bool:
    """Whether a ``Content-Type`` names text that is not markup."""
    if not content_type:
        return False
    media = content_type.split(";", 1)[0].strip().lower()
    if media in ("text/html", "text/xml"):
        return False
    return (
        media.startswith("text/")
        or media in _RAW_TEXT_TYPES
        or media.endswith("+json")
    )


def _decode_body(response: Any) -> str:
    return response.text


def _parse_page(response: Any) -> tuple[str, "_BeautifulSoup_t", bool]:
    """Decode, parse, and JS-sniff a response. Returns ``(html, soup, needs_js)``.

    Grouped into one function so the whole CPU-bound stretch crosses to a worker
    thread in a single hop (see the call site for why it must).
    """
    from bs4 import BeautifulSoup

    html = response.text
    soup = BeautifulSoup(html, "html.parser")
    return html, soup, _needs_js_rendering(html, soup)


def _run_coroutine_blocking(coro):
    """Drive ``coro`` to completion from synchronous code, nested loop or not.

    Used only by the sync :meth:`WebFetchTool.execute` convenience wrapper.
    The tool's real implementation is ``async_execute``; nothing inside agentao
    reaches this function.

    Asking whether a loop is running answers the nesting question directly.
    (An earlier form guessed from ``except RuntimeError`` around
    ``asyncio.run``, which could not tell "refused to nest" from "the coroutine
    itself raised ``RuntimeError``", and retried an already-closed coroutine.)

    **The nested branch blocks the caller's loop** for the duration —
    ``Future.result()`` is a synchronous wait executed on the loop thread, so no
    other task on that loop runs and a ``CancelledError`` cannot be delivered.
    That is inherent to demanding a synchronous return value from inside a
    running loop; there is no version of this function that avoids it. A caller
    on a loop thread should ``await tool.async_execute(...)`` instead, which is
    exactly why that method exists.
    """
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coro)

    # Already inside a running loop. A nested asyncio.run is illegal, so give
    # the coroutine its own loop on a worker thread and block for the result.
    with ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(asyncio.run, coro).result()


def _jina_proxy_url(url: str) -> str:
    return f"https://r.jina.ai/{url}"


async def _fetch_via_jina(url: str) -> str:
    import httpx

    proxy_url = _jina_proxy_url(url)
    headers = {"Accept": "text/markdown, text/plain;q=0.9"}
    api_key = os.getenv("JINA_API_KEY")
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    # No `validate_outbound_url` here, deliberately: the target is r.jina.ai
    # itself, a fixed public host, and it is *jina* that fetches the
    # user-supplied URL server-side. That is the whole reason this fallback is
    # opt-in and disclosed in the tool description.
    async with httpx.AsyncClient(
        follow_redirects=True, timeout=_HTTP_TIMEOUT_S
    ) as client:

        async def _get() -> "httpx.Response":
            # Streamed and capped like the primary path: the reader's output is
            # the whole remote document as markdown, and jina does not bound it.
            response = await client.send(
                client.build_request("GET", proxy_url, headers=headers),
                stream=True,
            )
            await aread_capped(response, _MAX_BODY_BYTES)
            return response

        response = await asyncio.wait_for(_get(), timeout=_FETCH_TOTAL_TIMEOUT_S)
        response.raise_for_status()
    return response.text or ""


class WebFetchTool(AsyncToolBase):
    def __init__(self) -> None:
        # Read env once at construction (matches WebSearchTool pattern). The
        # fallback target is part of the audit surface — the description below
        # tells the LLM and the host operator exactly where outbound traffic
        # can go before the user is ever asked to confirm a fetch.
        self._fallback, self._retired_fallback_value = _read_fallback_setting()
        # ``deepseek`` needs a key, under the same rule as ``web_search``. With
        # none, there is no fallback, and the description says so: telling the
        # model the URL may go to DeepSeek when nothing will be sent would make
        # the audit surface wrong in the other direction.
        self._deepseek_api_key: Optional[str] = None
        self._deepseek_unavailable = False
        if self._fallback == _FALLBACK_DEEPSEEK:
            self._deepseek_api_key = _deepseek_key_from_env("web_fetch", "fetch fallback")
            if not self._deepseek_api_key:
                self._fallback = _FALLBACK_NONE
                self._deepseek_unavailable = True
        # Opt-in SSRF allowlist (AGENTAO_WEB_FETCH_ALLOW_CIDRS): CIDRs that are
        # not globally routable but the operator trusts — e.g. a fake-IP proxy
        # range (Clash/V2Ray → 198.18.0.0/15) or an internal service. Empty =
        # fully strict. Reading it here (not per-call) keeps it on the same
        # audit surface as the fallback and emits its WARNING once.
        self._allow_cidrs = read_allow_cidrs_setting()

    @property
    def is_read_only(self) -> bool:
        return True

    @property
    def name(self) -> str:
        return "web_fetch"

    @property
    def description(self) -> str:
        base = "Fetch content from a URL via HTTP (GET) and extract readable text."
        if self._fallback == _FALLBACK_JINA:
            base += (
                " If the page requires JavaScript rendering or the direct"
                " fetch fails, falls back to Jina Reader — the URL is sent"
                " to https://r.jina.ai and rendered server-side."
            )
        elif self._fallback == _FALLBACK_DEEPSEEK:
            base += (
                " If the page requires JavaScript rendering or the direct"
                " fetch fails, falls back to DeepSeek's Fetch API — the URL is"
                " sent to https://api.deepseek.com and fetched server-side."
            )
        elif self._fallback == _FALLBACK_PLAYWRIGHT:
            base += (
                " If the page requires JavaScript rendering or the direct"
                " fetch fails, falls back to a local headless browser"
                " (Playwright/Chromium) — the URL is not sent to any third"
                " party."
            )
        else:
            base += " No JS-rendering fallback is configured."
        if self._deepseek_unavailable:
            base += f" NOTE: {_DEEPSEEK_NO_KEY_NOTE}, so no fallback is configured."
        if self._retired_fallback_value:
            base += (
                f" NOTE: AGENTAO_WEB_FETCH_FALLBACK={self._retired_fallback_value}"
                f" is retired and was mapped to '{self._fallback}'; update the"
                " configuration."
            )
        if self._allow_cidrs:
            base += (
                " SSRF allowlist active (AGENTAO_WEB_FETCH_ALLOW_CIDRS): also"
                " permits otherwise-blocked non-public target(s) in "
                + ", ".join(str(n) for n in self._allow_cidrs)
                + "."
            )
        return base

    @property
    def parameters(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "url": {
                    "type": "string",
                    "description": "URL to fetch",
                },
                "extract_text": {
                    "type": "boolean",
                    "description": "If true, return only the text content. Default true.",
                    "default": True,
                },
            },
            "required": ["url"],
        }

    @property
    def requires_confirmation(self) -> bool:
        return True

    def execute(self, url: str, extract_text: bool = True) -> str:
        """Synchronous wrapper over :meth:`async_execute`, for sync embedders.

        Kept because a host may hold this tool instance and fetch from ordinary
        synchronous code, where blocking is what it asked for. Callers already
        on an event loop must ``await async_execute(...)`` instead — see
        :func:`_run_coroutine_blocking` for what this method does to their loop.
        """
        return _run_coroutine_blocking(
            self.async_execute(url, extract_text=extract_text)
        )

    async def async_execute(self, url: str, extract_text: bool = True) -> str:
        import httpx

        headers = {"User-Agent": _USER_AGENT}

        try:
            # SSRF guard: follow_redirects=False so guarded_get_async owns the
            # redirect chase and re-validates the target on every hop. The
            # static PermissionEngine blocklist already ran at the plan-phase
            # gate on the original URL; this catches what a string check
            # can't — names that *resolve* to private/loopback addresses and
            # redirects into the internal network.
            #
            # The body is read under `_MAX_BODY_BYTES` and the whole chase under
            # `_FETCH_TOTAL_TIMEOUT_S`; redirect hops are released unread.
            async with httpx.AsyncClient(
                follow_redirects=False, timeout=_HTTP_TIMEOUT_S
            ) as client:
                response = await asyncio.wait_for(
                    guarded_get_async(
                        client,
                        url,
                        headers=headers,
                        allow_networks=self._allow_cidrs,
                        resolve_timeout=_HTTP_TIMEOUT_S,
                        max_body_bytes=_MAX_BODY_BYTES,
                    ),
                    timeout=_FETCH_TOTAL_TIMEOUT_S,
                )
                response.raise_for_status()

            # Not markup: returned as it arrived (see `_RAW_TEXT_TYPES`); the
            # decode still runs off the loop, for the reason given below.
            if _is_raw_text(response.headers.get("content-type")):
                text = await _in_worker(_decode_body, response)
                return (
                    f"URL: {url}\nStatus: {response.status_code}\n\n"
                    f"{_truncate(text, 10000)}"
                )

            # Off the loop thread. The body is remote input of up to
            # `_MAX_BODY_BYTES`, already in memory, and decoding it,
            # parsing it, and walking the tree are all pure-Python CPU work.
            # Measured on a 2.2MB DOM (0.74s to parse): run inline on the loop, a
            # 10ms heartbeat task ticks **0** times; on a worker it ticks 31.
            # CPython hands the GIL over every `sys.getswitchinterval()` (5ms
            # default) between bytecodes, so a worker thread does not lock the
            # loop out — it shares with it, and cancellation stays deliverable.
            #
            # This is also what the sync tool got for free: agentao dispatched it
            # on an executor thread, so the parse was never on the loop. Keeping
            # it inline here would have made the port a regression on exactly the
            # axis it exists to improve.
            #
            # The pool is this tool's own, not the loop's default executor:
            # `arun` parks `chat()` there for the whole turn, so borrowing from
            # it deadlocks. See `_get_cpu_pool`.
            html, soup, js_detected = await _in_worker(_parse_page, response)
            fallback_error: str | None = None
            if js_detected:
                fallback_result, fallback_error = await self._run_fallback(
                    url, reason="JS rendering detected", extract_text=extract_text
                )
                if fallback_result is not None:
                    return fallback_result

            if not js_detected:
                js_note = ""
            elif fallback_error:
                # The static shell is still the best thing we have; say why the
                # richer render is missing instead of discarding both.
                js_note = (
                    "Note: page appears to require JS rendering and the"
                    f" configured fallback failed ({fallback_error}); only the"
                    " static shell was captured.\n"
                )
            elif self._deepseek_unavailable:
                # ``=deepseek`` is already set; telling the model to set it
                # would be wrong. Name what is missing instead.
                js_note = (
                    "Note: page appears to require JS rendering; only the static"
                    f" shell was captured. {_DEEPSEEK_NO_KEY_NOTE}.\n"
                )
            else:
                js_note = (
                    "Note: page appears to require JS rendering; only the static"
                    " shell was captured. Set AGENTAO_WEB_FETCH_FALLBACK=jina"
                    " (sends URL to r.jina.ai), =deepseek (sends URL to"
                    " api.deepseek.com) or =playwright (local headless"
                    " browser) to enable a fallback.\n"
                )
            # Second hop rather than folding this into `_parse_page`: the
            # extraction walks and mutates the whole tree, and a successful
            # fallback above returns without ever needing it.
            body = (
                await _in_worker(_extract_text, soup) if extract_text else html
            )
            return (
                f"URL: {url}\nStatus: {response.status_code}\n{js_note}\n"
                f"{_truncate(body, 10000)}"
            )

        except UrlPolicyError as e:
            # Blocked target — do NOT fall through to the jina/playwright
            # fallbacks: those would exfiltrate the internal URL through a
            # third party or fetch it via a local headless browser.
            return f"Error: blocked outbound request — {e}"
        except ResponseTooLargeError as e:
            # No fallback: both would fetch the same oversized resource again —
            # jina server-side and back through the same cap, playwright into a
            # local browser that this limit does not reach.
            return f"Error: {url} — {e}"
        except (httpx.TimeoutException, asyncio.TimeoutError):
            # `asyncio.TimeoutError` is the whole-fetch ceiling; on 3.10 it is
            # not the builtin `TimeoutError`, and it is not an `httpx.HTTPError`.
            fallback_result, fallback_error = await self._run_fallback(
                url, reason="httpx timeout", extract_text=extract_text
            )
            if fallback_result is not None:
                return fallback_result
            message = f"Error: Request timed out for {url}"
            if fallback_error:
                message += f"\nFallback also failed: {fallback_error}"
            return message
        except httpx.HTTPError as e:
            fallback_result, fallback_error = await self._run_fallback(
                url, reason=f"httpx error: {_error_text(e)}", extract_text=extract_text
            )
            if fallback_result is not None:
                return fallback_result
            # The httpx error is the more accurate diagnosis of what the site
            # did; the fallback's failure is appended, not substituted.
            message = f"Error fetching URL: {_error_text(e)}"
            if fallback_error:
                message += f"\nFallback also failed: {fallback_error}"
            return message
        except Exception as e:
            return f"Error: {_error_text(e)}"

    async def _run_fallback(
        self, url: str, *, reason: str, extract_text: bool = True
    ) -> tuple[str | None, str | None]:
        """Run the configured fallback; return ``(body, error)``.

        Both ``None`` means no fallback is configured — the caller keeps its
        own result. A non-None ``error`` means the fallback was attempted and
        failed, which is **not** the same thing: the caller still has a
        successfully-fetched static page (or its own more accurate HTTP error)
        and must not throw it away for a browser-setup message. Returning a
        single string conflated the two, so a host that installed the extra but
        never ran ``playwright install chromium`` turned every JS-flagged fetch
        into a hard failure strictly worse than ``fallback=none``.

        SSRF note: ``url`` reaching here has already passed
        ``validate_outbound_url`` on the primary path (a blocked target raises
        ``UrlPolicyError``, which the caller returns without falling back).
        In-browser navigation is re-validated per request by
        ``_guard_context_requests``. **Jina and DeepSeek are not** — they
        fetch the target server-side, where agentao has no visibility. Those
        fallbacks stay opt-in (``AGENTAO_WEB_FETCH_FALLBACK``, default
        ``none``) and are surfaced in the tool description.
        """
        if self._fallback == _FALLBACK_NONE:
            return None, None
        if self._fallback == _FALLBACK_JINA:
            logger.info("web_fetch fallback=jina for %s (%s)", url, reason)
            return await self._jina_fetch(url)
        if self._fallback == _FALLBACK_DEEPSEEK:
            logger.info("web_fetch fallback=deepseek for %s (%s)", url, reason)
            return await self._deepseek_fetch(url)
        logger.info("web_fetch fallback=playwright for %s (%s)", url, reason)
        return await self._playwright_fetch(url, extract_text=extract_text)

    async def _jina_fetch(self, url: str) -> tuple[str | None, str | None]:
        label = f"jina reader ({_jina_proxy_url(url)})"
        try:
            markdown = await _fetch_via_jina(url)
        except Exception as e:
            logger.warning("jina reader failed for %s: %r", url, e)
            return None, f"{label}: {_error_text(e)}"
        return _format_fallback_body(url, label, markdown), None

    async def _deepseek_fetch(self, url: str) -> tuple[str | None, str | None]:
        import httpx

        label = f"deepseek fetch ({_DEEPSEEK_FETCH_URL})"
        # Refused here, not by the API: a URL's credentials must never reach a
        # third party, and an over-long URL would only cost a 400 round trip.
        try:
            parts = urlsplit(url)
            has_credentials = parts.username is not None or parts.password is not None
        except ValueError:
            # Fail closed: a URL we cannot parse is not sent to a third party.
            return None, f"{label}: the URL cannot be parsed, so it is not sent to DeepSeek"
        if has_credentials:
            return None, f"{label}: the URL carries credentials, which are not sent to DeepSeek"
        if len(url) > _DEEPSEEK_FETCH_MAX_URL_CHARS:
            return None, (
                f"{label}: the URL is {len(url)} characters; the Fetch API accepts"
                f" at most {_DEEPSEEK_FETCH_MAX_URL_CHARS}"
            )
        try:
            title, content = await _fetch_via_deepseek(url, self._deepseek_api_key or "")
        except Exception as e:
            logger.warning("deepseek fetch failed for %s: %r", url, e)
            if isinstance(e, httpx.HTTPStatusError) and e.response.status_code == 404:
                return None, f"{label}: HTTP 404 — DeepSeek could not get usable content"
            return None, f"{label}: {_error_text(e)}"
        body = f"Title: {title}\n\n{content}" if title else content
        return _format_fallback_body(url, label, body), None

    async def _playwright_fetch(
        self, url: str, *, extract_text: bool = True
    ) -> tuple[str | None, str | None]:
        label = "playwright (local headless browser)"
        try:
            status, html = await _render_with_playwright(
                url, allow_networks=self._allow_cidrs
            )
            # `page.goto` does not raise on 4xx/5xx, and this fallback is
            # reached *from* `except httpx.HTTPError` — so without this check a
            # rendered 404 / paywall / bot-challenge page is handed to the model
            # as though it were the requested document.
            if status is not None and status >= 400:
                return None, f"{label}: HTTP {status}"
            # Off the loop for the same reason as the httpx path: a rendered SPA
            # DOM is the largest, least bounded HTML this tool ever parses.
            body = (
                await _in_worker(_html_to_text, html) if extract_text else html
            )
        except ImportError as e:
            return None, (
                f"{label}: playwright not installed — install with"
                f" `pip install 'agentao[playwright]'` and run"
                f" `playwright install chromium`. ({e})"
            )
        except Exception as e:
            # Covers the other half of the setup story (the package imports
            # fine but the browser binary was never downloaded, which
            # Playwright reports at launch, not at import), the render
            # timeout, and a parse failure on a multi-megabyte SPA DOM —
            # which must not escape into the caller's own except handler.
            logger.warning("playwright render failed for %s: %r", url, e)
            return None, f"{label}: {_error_text(e)}"
        return _format_fallback_body(url, label, body), None


#: Per-snippet cap so one verbose result can't dominate the tool output.
_SNIPPET_LIMIT = 300


def _format_search_results(query: str, items: list[dict]) -> str:
    """Render a normalized result list to the shared ``web_search`` text block.

    Each backend (deepseek / tavily / jina) maps its own response shape to a
    list of ``{"title", "url", "snippet"}`` dicts and calls this — the single
    source for the heading, numbering, the "No search results" sentinel, and
    snippet capping. Values are coerced to ``str`` so a non-string field in a
    backend payload can never raise (the f-strings stringify ``title``/``url``;
    ``snippet`` is coerced explicitly because it is sliced).

    Other keys on an item (DeepSeek's ``date``) are not rendered. DeepSeek's
    ``date`` is unreliable (measured 2026-11-15: python.org's 3.13.13 release
    page, released 2026-04, came back as ``2013-03-12``), and the model would
    read a ``Date:`` line as fact.
    """
    if not items:
        return f"No search results found for: {query}"
    out = f"Search results for: {query}\n\n"
    for i, item in enumerate(items, 1):
        snippet = item.get("snippet") or ""
        if not isinstance(snippet, str):
            snippet = str(snippet)
        # One line per snippet: DeepSeek summaries carry newlines and Markdown
        # headings, which would break the indented layout and read as structure.
        snippet = " ".join(snippet.split())
        if len(snippet) > _SNIPPET_LIMIT:
            snippet = snippet[:_SNIPPET_LIMIT] + "…"
        out += f"{i}. {item.get('title') or '(no title)'}\n"
        out += f"   URL: {item.get('url') or ''}\n"
        if snippet:
            out += f"   {snippet}\n"
        out += "\n"
    return out


#: The only host whose ``DEEPSEEK_BASE_URL`` lets ``web_search`` and the
#: ``web_fetch`` fallback reuse the chat key ``DEEPSEEK_API_KEY``. A key behind
#: any other base URL is a key for some other service (a proxy, a reseller, a
#: self-hosted gateway), and sending it to DeepSeek's Search or Fetch API would
#: be wrong at best.
_DEEPSEEK_OFFICIAL_HOST = "api.deepseek.com"
_DEEPSEEK_SEARCH_URL = "https://api.deepseek.com/v1/tools/search"
#: Measured from the API reference (2026-11): ``query`` is 1–128 characters,
#: ``count`` is 1–50.
_DEEPSEEK_MAX_QUERY_CHARS = 128
_DEEPSEEK_MAX_COUNT = 50
#: Fetch API (2026-11 reference): ``url`` is 1–8192 characters, ``http`` or
#: ``https`` with a host, and must not carry a username or password.
_DEEPSEEK_FETCH_URL = "https://api.deepseek.com/v1/tools/fetch"
_DEEPSEEK_FETCH_MAX_URL_CHARS = 8192
#: Shared by the tool description and the JS-shell note, so the two never drift.
_DEEPSEEK_NO_KEY_NOTE = (
    "AGENTAO_WEB_FETCH_FALLBACK=deepseek is set but no DeepSeek key resolves"
    " (DEEPSEEK_API_KEY with DEEPSEEK_BASE_URL on https://api.deepseek.com)"
)
_TAVILY_SEARCH_URL = "https://api.tavily.com/search"
_TAVILY_MAX_RESULTS = 20


def _is_official_deepseek_base_url(url: Optional[str]) -> bool:
    """Return True only for an ``https`` URL on ``api.deepseek.com``.

    The path is not checked: the official endpoint is served under ``/``,
    ``/v1``, ``/beta`` and ``/anthropic``, and the Search API URL is fixed
    anyway. Anything else fails closed: another scheme, another host (a
    subdomain or a lookalike included), credentials in the URL, a port other
    than 443, or a URL that does not parse.
    """
    if not isinstance(url, str) or not url.strip():
        return False
    try:
        parts = urlsplit(url.strip())
        port = parts.port
    except ValueError:
        return False
    return (
        parts.scheme.lower() == "https"
        and parts.hostname == _DEEPSEEK_OFFICIAL_HOST
        and parts.username is None
        and parts.password is None
        and port in (None, 443)
    )


def _deepseek_key_from_env(tool: str, role: str) -> Optional[str]:
    """Reuse the chat key only when the chat endpoint is DeepSeek's own.

    ``tool`` / ``role`` only word the once-per-process note (``web_search`` /
    ``search backend``, ``web_fetch`` / ``fetch fallback``); the rule is the
    same for both.
    """
    key = os.getenv("DEEPSEEK_API_KEY")
    if not key:
        return None
    if _is_official_deepseek_base_url(os.getenv("DEEPSEEK_BASE_URL")):
        return key
    # Names only, never values: the base URL can carry credentials.
    info_once(
        logger,
        f"{tool}:deepseek-base-url",
        "%s: DEEPSEEK_API_KEY is set but DEEPSEEK_BASE_URL is not "
        "https://%s; the deepseek %s stays off.",
        tool,
        _DEEPSEEK_OFFICIAL_HOST,
        role,
    )
    return None


async def _fetch_via_deepseek(url: str, api_key: str) -> tuple[str, str]:
    """Fetch ``url`` through DeepSeek's Fetch API; return ``(title, content)``.

    Raises on HTTP, parse or shape failure, or on empty content, so the caller
    reports the fallback as failed. A 404 is DeepSeek saying it got no usable content (unavailable
    page, site policy, unsupported type, nothing to extract). Billed only on a
    200 with a result (2026-11 pricing). Like the jina path, the response is
    streamed under ``_MAX_BODY_BYTES`` and the call under
    ``_FETCH_TOTAL_TIMEOUT_S``; there is no ``validate_outbound_url`` because
    the target is the fixed DeepSeek host and DeepSeek fetches ``url``.
    """
    import httpx

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
        "Accept": "application/json",
    }
    async with httpx.AsyncClient(timeout=_HTTP_TIMEOUT_S) as client:

        async def _post() -> "httpx.Response":
            response = await client.send(
                client.build_request(
                    "POST", _DEEPSEEK_FETCH_URL, json={"url": url}, headers=headers
                ),
                stream=True,
            )
            await aread_capped(response, _MAX_BODY_BYTES)
            return response

        response = await asyncio.wait_for(_post(), timeout=_FETCH_TOTAL_TIMEOUT_S)
        response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or not isinstance(data.get("content"), str):
        raise ValueError("unexpected response shape (no 'content' string)")
    # A 200 with nothing in it is not a render: counting it as one would
    # replace the static shell the caller still holds with an empty page.
    if not data["content"].strip():
        raise ValueError("empty 'content' in a 200 response")
    title = data.get("title")
    return (title if isinstance(title, str) else ""), data["content"]


def _post_search_json(url: str, payload: dict, api_key: Optional[str]) -> Any:
    """POST a JSON search request with a Bearer key and return the parsed body.

    Shared by the ``deepseek`` and ``tavily`` backends. Raises on HTTP or
    parse failure so ``WebSearchTool.execute`` falls back.
    """
    import httpx

    headers = {
        "Authorization": f"Bearer {api_key}",
        "Content-Type": "application/json",
    }
    with httpx.Client(timeout=30.0) as client:
        response = client.post(url, json=payload, headers=headers)
        response.raise_for_status()
        return response.json()


def _results_list(data: Any, key: str, backend: str) -> list:
    """Return ``data[key]`` when it is a list, else raise.

    A missing / non-list hit list is a malformed (soft-error) 200: raising
    lets ``WebSearchTool.execute`` fall back instead of reporting a misleading
    "no results". An *empty* list is a genuine no-match answer.
    """
    raw = data.get(key) if isinstance(data, dict) else None
    if not isinstance(raw, list):
        raise ValueError(f"{backend}: unexpected response shape (no {key!r} list)")
    return raw


class WebSearchTool(Tool):
    #: Known search backends, in auto-chain order. All three need a key.
    #: ``bocha`` and ``duckduckgo`` were retired in 0.5.21: keyless DuckDuckGo
    #: answered a captcha for every query (measured 2026-07-22), so a keyless
    #: install had a search tool that always failed.
    _KNOWN_BACKENDS = ("deepseek", "tavily", "jina")
    _RETIRED_BACKENDS = ("bocha", "duckduckgo")

    def __init__(
        self,
        *,
        backend: Optional[str] = None,
        deepseek_api_key: Optional[str] = None,
        tavily_api_key: Optional[str] = None,
        jina_api_key: Optional[str] = None,
    ) -> None:
        """Web-search tool.

        Args:
            backend: Search provider override (``"deepseek"`` / ``"tavily"`` /
                ``"jina"``). When ``None``, the tool runs in **auto mode** and
                builds a fallback chain from key availability (see below).
            deepseek_api_key: DeepSeek key for the Search API. When ``None``,
                the tool reuses the chat key ``DEEPSEEK_API_KEY``, but **only**
                when ``DEEPSEEK_BASE_URL`` is an ``https`` URL on
                ``api.deepseek.com``. An explicit key skips that check: the
                host chose it, and the Search API URL is fixed.
            tavily_api_key: Tavily key. When ``None``, falls back to the
                ``TAVILY_API_KEY`` process env var.
            jina_api_key: Jina key. When ``None``, falls back to the
                ``JINA_API_KEY`` process env var. Required in practice —
                ``s.jina.ai`` answers 401 without one (see ``_search_jina``) —
                but deliberately *not* enforced at construction the way the
                other two are: the endpoint used to be keyless, so a keyless
                pin stays constructible and surfaces the 401 as a search error.

        Backend resolution:

        * **Explicit ``backend=``** → exactly that one backend, *no* automatic
          fallback. A host that deliberately pins a provider is honored (it is
          never silently re-routed through another third party).
        * **Auto mode (``backend=None``)** → an ordered fallback chain that, on a
          backend *error* (not an empty result), retreats to the next backend:
          ``deepseek`` → ``tavily`` → ``jina``, each only if its key resolves.
          With no key the chain is empty: :attr:`backends` is ``()``, the
          built-in registration leaves the tool out, and ``execute`` returns a
          configuration error.

        Explicit args take precedence over the env var so two Agentao instances
        in the same process can use different search backends — the env read is
        only a fallback, not a process-global override. An explicit ``""``
        forces that backend off. Pass a configured instance via
        ``Agentao(extra_tools=[...])``.

        Raises:
            ValueError: if ``backend`` is unknown or retired, or if
                ``backend="deepseek"`` / ``"tavily"`` is requested without a
                resolvable key. Fails loudly at construction rather than
                emitting a ``Bearer None`` request (401) on the first query.
        """
        # ``is not None`` (not ``or``) so an explicit key="" — a host
        # deliberately forcing "no key" — is honored and does NOT silently
        # fall back to the process-global env var.
        if deepseek_api_key is not None:
            self._deepseek_api_key = deepseek_api_key
        elif backend not in (None, "deepseek"):
            # Pinned to another backend: the deepseek key is never used, so
            # neither read it nor spend the once-per-process base-URL note.
            self._deepseek_api_key = None
        else:
            self._deepseek_api_key = _deepseek_key_from_env("web_search", "search backend")
        self._tavily_api_key = (
            tavily_api_key if tavily_api_key is not None else os.getenv("TAVILY_API_KEY")
        )
        self._jina_api_key = (
            jina_api_key if jina_api_key is not None else os.getenv("JINA_API_KEY")
        )
        if backend in self._RETIRED_BACKENDS:
            raise ValueError(
                f"WebSearchTool(backend=): {backend!r} was retired in 0.5.21; "
                f"use one of {', '.join(repr(b) for b in self._KNOWN_BACKENDS)}."
            )
        if backend is not None and backend not in self._KNOWN_BACKENDS:
            raise ValueError(
                f"WebSearchTool(backend=): unknown backend {backend!r}; "
                f"expected one of {', '.join(repr(b) for b in self._KNOWN_BACKENDS)}."
            )
        if backend == "deepseek" and not self._deepseek_api_key:
            raise ValueError(
                "WebSearchTool: backend 'deepseek' requires an API key — pass "
                "deepseek_api_key=, or set DEEPSEEK_API_KEY with DEEPSEEK_BASE_URL "
                f"on https://{_DEEPSEEK_OFFICIAL_HOST}."
            )
        if backend == "tavily" and not self._tavily_api_key:
            raise ValueError(
                "WebSearchTool: backend 'tavily' requires an API key — pass "
                "tavily_api_key= or set TAVILY_API_KEY."
            )

        if backend is not None:
            # Explicit pin: single backend, no auto-fallback (literal contract).
            self._chain = [backend]
        else:
            keys = {
                "deepseek": self._deepseek_api_key,
                "tavily": self._tavily_api_key,
                "jina": self._jina_api_key,
            }
            self._chain = [b for b in self._KNOWN_BACKENDS if keys[b]]
        # ``_provider`` = the primary (first attempted) backend, ``None`` when
        # no backend is configured. Kept for back-compat (tests + description).
        self._provider: Optional[str] = self._chain[0] if self._chain else None

        # A key the host passes may come from any variable (``MY_TAVILY_PROD``);
        # record its value so ``build_child_env`` drops that variable too, as
        # ``LLMClient`` does for the chat key. Only once construction succeeded,
        # and only for a backend in the chain: a key this tool never sends is
        # not agentao's. The default names are already in ``HARNESS_ENV_KEYS``.
        explicit = {
            "deepseek": deepseek_api_key,
            "tavily": tavily_api_key,
            "jina": jina_api_key,
        }
        for name in self._chain:
            note_credential_value(explicit[name])

    @property
    def backends(self) -> tuple[str, ...]:
        """The backends this instance tries, in order. Empty when none resolved."""
        return tuple(self._chain)

    @property
    def is_read_only(self) -> bool:
        return True

    @property
    def name(self) -> str:
        return "web_search"

    @property
    def description(self) -> str:
        base = "Search the web. Returns search results with titles, URLs, and snippets. "
        if not self._chain:
            return base + "No backend is configured."
        if len(self._chain) > 1:
            return base + f"Backend order (falls back on failure): {' → '.join(self._chain)}."
        return base + f"Backend: {self._provider}."

    @property
    def parameters(self) -> Dict[str, Any]:
        return {
            "type": "object",
            "properties": {
                "query": {
                    "type": "string",
                    "description": "Search query",
                },
                "num_results": {
                    "type": "integer",
                    "description": "Number of results to return (default: 5)",
                    "default": 5,
                },
            },
            "required": ["query"],
        }

    @property
    def requires_confirmation(self) -> bool:
        return True

    def execute(self, query: str, num_results: int = 5) -> str:
        """Run the query down the backend chain, falling back on *error*.

        A backend that raises (HTTP / timeout / parse failure) is logged and the
        next backend in ``self._chain`` is tried; a backend that succeeds —
        *including* a valid "no results" answer — terminates the chain. Every
        fallback is surfaced: the served result is prefixed with a note naming
        the backends that failed. If the whole chain fails, the combined error
        is returned.
        """
        if not self._chain:
            return (
                "Error: web_search has no backend configured. Set DEEPSEEK_API_KEY "
                f"(with DEEPSEEK_BASE_URL on https://{_DEEPSEEK_OFFICIAL_HOST}), "
                "TAVILY_API_KEY or JINA_API_KEY."
            )
        # A blank query is refused here, before the chain: a backend-level
        # refusal would only fall back to a backend that then sends the blank
        # query anyway. (``_search_deepseek`` keeps its own check for direct
        # calls, which never reach this one.)
        if not isinstance(query, str) or not query.strip():
            return "Error: web_search needs a non-empty query."
        # Surrounding whitespace is not part of the query: it would only count
        # against deepseek's 128-character limit and refuse a query that fits.
        query = query.strip()
        # num_results is LLM-supplied: coerce + clamp so a 0/negative value can't
        # silently truncate (slice ``[:-1]``) or yield a header-only "success"
        # that suppresses the fallback chain. Backends differ on degenerate
        # counts; normalize before dispatch.
        try:
            num_results = int(num_results)
        except (TypeError, ValueError):
            num_results = 5
        num_results = max(1, num_results)

        errors: list[tuple[str, str]] = []
        for idx, backend in enumerate(self._chain):
            try:
                result = self._dispatch(backend, query, num_results)
            except Exception as e:  # noqa: BLE001 — any backend failure → fall back
                logger.warning("web_search backend %r failed: %s", backend, e)
                errors.append((backend, str(e)))
                continue
            if idx > 0:
                tried = ", ".join(b for b, _ in errors)
                result = (
                    f"[Note: backend(s) {tried} failed; these results are from the "
                    f"fallback backend '{backend}'.]\n\n{result}"
                )
            return result

        # A pinned single backend reports its own failure plainly; the chain case
        # lists every attempt.
        if len(errors) == 1:
            backend, msg = errors[0]
            return f"Error performing {backend} search: {msg}"
        detail = "; ".join(f"{b}: {msg}" for b, msg in errors)
        return f"Error: all web_search backends failed ({detail})"

    def _dispatch(self, backend: str, query: str, num_results: int) -> str:
        if backend == "deepseek":
            return self._search_deepseek(query, num_results)
        if backend == "tavily":
            return self._search_tavily(query, num_results)
        return self._search_jina(query, num_results)

    def _search_deepseek(self, query: str, num_results: int) -> str:
        """Query DeepSeek's Search API. Raises on HTTP / parse failure so
        ``execute`` falls back.

        The query is refused, not cut, past 128 characters: a cut query
        searches for something the model did not ask for. The refusal is a
        backend error, so the chain falls back to a backend without the limit.
        """
        if not isinstance(query, str) or not query.strip():
            raise ValueError("deepseek: the query is empty")
        if len(query) > _DEEPSEEK_MAX_QUERY_CHARS:
            raise ValueError(
                f"deepseek: the query is {len(query)} characters; the Search API "
                f"accepts at most {_DEEPSEEK_MAX_QUERY_CHARS}"
            )
        payload = {"query": query, "count": min(num_results, _DEEPSEEK_MAX_COUNT)}
        data = _post_search_json(_DEEPSEEK_SEARCH_URL, payload, self._deepseek_api_key)

        # A missing / non-list ``results`` is a malformed 200 — raise so the
        # chain falls back. An *empty* list is the API's documented no-match
        # answer and terminates the chain.
        raw_results = _results_list(data, "results", "deepseek")

        items = [
            {
                "title": item.get("title"),
                "url": item.get("url"),
                # ``summary`` is the API's model-oriented summary; ``snippet``
                # is the short UI line.
                "snippet": item.get("summary") or item.get("snippet") or "",
                # Kept for debugging, never shown: see ``_format_search_results``.
                "date": item.get("date"),
            }
            for item in raw_results[:num_results]
            if isinstance(item, dict)
        ]
        if logger.isEnabledFor(logging.DEBUG):
            logger.debug(
                "web_search deepseek: result dates (not shown to the model): %s",
                [(i["url"], i["date"]) for i in items],
            )
        return _format_search_results(query, items)

    def _search_tavily(self, query: str, num_results: int) -> str:
        """Query Tavily search. Raises on HTTP / parse failure so ``execute``
        falls back.

        ``include_answer`` stays off: with it, Tavily writes an LLM answer, and
        this backend would hand the model a second model's summary instead of
        a result list.
        """
        payload = {
            "query": query,
            "max_results": min(num_results, _TAVILY_MAX_RESULTS),
            "search_depth": "basic",
            "include_answer": False,
        }
        data = _post_search_json(_TAVILY_SEARCH_URL, payload, self._tavily_api_key)

        raw_results = _results_list(data, "results", "tavily")

        items = [
            {
                "title": item.get("title"),
                "url": item.get("url"),
                "snippet": item.get("content") or "",
            }
            for item in raw_results[:num_results]
            if isinstance(item, dict)
        ]
        return _format_search_results(query, items)

    def _search_jina(self, query: str, num_results: int) -> str:
        """Query Jina search (``s.jina.ai``). Needs a ``JINA_API_KEY``: measured
        2026-07-22 the endpoint answers 401 ``AuthenticationRequiredError``
        without one. It was keyless when this backend landed, which is why the
        constructor still accepts a keyless pin. Raises on HTTP / parse failure
        so ``execute`` falls back."""
        import httpx

        headers = {
            "Accept": "application/json",
            # Return only the hit list (title/url/description), not each page's
            # scraped content — faster and all a search listing needs.
            "X-Respond-With": "no-content",
        }
        if self._jina_api_key:
            headers["Authorization"] = f"Bearer {self._jina_api_key}"

        with httpx.Client(timeout=30.0) as client:
            response = client.get(
                "https://s.jina.ai/", params={"q": query}, headers=headers
            )
            response.raise_for_status()
            data = response.json()

        # ``data`` is the hit list. A missing / non-list ``data`` is a malformed
        # (soft-error) 200 — raise so the chain falls back, rather than reporting
        # a misleading "no results". An *empty* list is a genuine no-results
        # answer and terminates the chain.
        raw_results = _results_list(data, "data", "jina")

        items = [
            {
                "title": item.get("title"),
                "url": item.get("url"),
                "snippet": item.get("description") or item.get("content") or "",
            }
            for item in raw_results[:num_results]
            if isinstance(item, dict)
        ]
        return _format_search_results(query, items)
