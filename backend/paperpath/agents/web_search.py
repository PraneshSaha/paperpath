"""Running an agent with its provider's own web search: who searches, and the retries a search needs.

Shared by the path builder's web step (path_web_scout) and the reader's web search (reader_web_search),
so both pick the provider the same way ("Search with" in Preferences → Data sources, else the routed
provider if it can search, else another provider you added that can) and recover the same way.
"""

from __future__ import annotations

import re
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

GO_AHEAD = (
    "Go ahead: call your web search tool now. Writing a search as text (like <tool_search>...</tool_search>) "
    "doesn't run it. When you have searched, {reply}."
)


@dataclass
class Searcher[T]:
    """`run` is None when nobody can search; `reason` then says why."""

    run: Callable[[Any], Awaitable[T]] | None = None
    reason: str = ""
    provider: str = ""  # "name (model)" of the provider that searches
    for_routed: str = ""  # set when it searches for the routed provider, which can't
    chosen: bool = False  # picked under Preferences → Data sources → "Search with"


def searcher[T](
    factory: Any,
    agent_id: str,
    parse: Callable[[str], T],
    *,
    whose: str,
    reply: str,
    check_cancelled: Callable[[], None] = lambda: None,
) -> Searcher[T]:
    """A runner for `agent_id` with web search on. `parse` turns its reply into the result, raising
    ValueError when the reply shows it didn't really search. `whose` names the routed provider in reasons
    ("the path builder's provider"); `reply` says what the nudge asks it to reply with."""
    info = factory.web_search_for(agent_id)
    if info is None or not info.available:
        if info is None or not info.routed:
            return Searcher(reason=f"{whose} can't search the web")
        return Searcher(reason=f"{info.routed} can't search the web, and no other provider you added can")
    who = f"{info.provider} ({info.model})" if info.model else info.provider

    async def once(deps: Any, follow_up: Any = None) -> Any:
        check_cancelled()
        extra: dict[str, Any] = {"follow_up": follow_up} if follow_up is not None else {}
        if info.fallback:  # the routed provider can't search: another one you added does the search only
            model = factory.model_for(info.provider_id)
            return await factory.run(
                agent_id, deps, web_search=True, model=model, provider_id=info.provider_id, **extra
            )
        return await factory.run(agent_id, deps, web_search=True, **extra)

    async def run(deps: Any) -> T:
        """Up to two more tries when the reply shows no search. A model sometimes only announces the
        search, or writes one as text (<tool_search>…</tool_search>), and stops (seen live on deepseek-flash).
        The first retry continues that exchange and tells it to call the tool; the second starts afresh.
        The last failure names what it said."""
        first = await once(deps)  # a provider hiccup is retried in the factory
        text = str(first.output or "")
        try:
            return parse(text)
        except ValueError:
            nudge = GO_AHEAD.format(reply=reply)
            text = str((await once(deps, (first.result.all_messages(), nudge))).output or "")
        try:
            return parse(text)
        except ValueError:  # seen live: still a search written as text after the nudge; a fresh start
            text = str((await once(deps)).output or "")
        try:
            return parse(text)
        except ValueError as e:
            said = re.sub(r"\s+", " ", text).strip()[:140] or "nothing"
            raise ValueError(f"{e}, three times (the last reply began: {said!r})") from None

    return Searcher(
        run=run,
        provider=who,
        chosen=bool(info.chosen),
        for_routed=info.routed if info.fallback and not info.chosen else "",
    )
