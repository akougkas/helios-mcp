"""Turn transcripts and message lists into ledger observations.

``ingest_session`` is what the Stop and SessionEnd hooks run. Each call parses
the whole transcript and appends one heuristic observation per turn. Appends
are idempotent on (persona, session, turn, source), so repeated calls add
only the turns that are new.

A turn's endorsement comes from what the user did next, which is unknown
until the next prompt arrives. Because the ledger never rewrites a row, the
newest turn is held back until something follows it, and is written with no
endorsement, under its open id, only when the session ends (``final=True``).
The final call also runs the model labeler over the whole session, adding
``llm`` rows that the estimator prefers over heuristic ones for the same turn.
"""

from __future__ import annotations

import hashlib
import time
from collections.abc import Sequence
from dataclasses import replace
from pathlib import Path
from typing import Any

from .classify import classify_turn
from .endorsement import judge_turn, opener_hints
from .llm import LLMClient, LLMTurnLabel, default_client, label_session
from .store import ObservationStore, TurnObservation, open_turn_id
from .transcript import AgentTurn, UserInput, parse_transcript


def heuristic_observation(
    persona: str, session_id: str, turn: AgentTurn, source: str = "heuristic"
) -> TurnObservation | None:
    """Heuristic labels plus endorsement for one turn, or None if it carries nothing."""
    labels = classify_turn(turn)
    verdict = judge_turn(turn)
    if not labels.labels and verdict.correction_hint is None:
        return None
    return TurnObservation(
        persona=persona,
        session_id=session_id,
        turn_id=turn.turn_id,
        timestamp=turn.timestamp,
        source=source,
        labels=labels.labels,
        confidence=round(labels.overall_confidence, 4),
        endorsement=verdict.value,
        correction_hint=verdict.correction_hint,
        dim_confidence=dict(labels.confidence) or None,
        model=turn.model,
    )


def llm_observation(
    persona: str, session_id: str, turn: AgentTurn, label: LLMTurnLabel
) -> TurnObservation:
    """Model labels for one turn, with hard transcript facts kept authoritative."""
    endorsement = label.endorsement
    if turn.interrupted or turn.denials:
        # An interrupt or a denied tool call is a recorded fact, not a reading.
        endorsement = -1.0
    elif endorsement is not None and turn.next_input is None and not turn.steers:
        endorsement = None
    # The model reads hints only from what the user said after the turn; a
    # hint on a turn nobody answered came from the task text itself. Opener
    # preferences come from the narrow heuristic lexicon instead.
    hint = dict(label.correction_hint or {}) if _human_followed(turn) else {}
    for dim, state in opener_hints(turn).items():
        hint.setdefault(dim, state)
    # A row is written even when the model found nothing, so a resumed
    # SessionEnd does not send the same turn back to it.
    return TurnObservation(
        persona=persona,
        session_id=session_id,
        turn_id=turn.turn_id,
        timestamp=turn.timestamp,
        source="llm",
        labels=label.labels,
        confidence=round(label.confidence, 4),
        endorsement=endorsement,
        correction_hint=hint or None,
        model=turn.model,
    )


def _human_followed(turn: AgentTurn) -> bool:
    nxt = turn.next_input
    return bool(
        (nxt is not None and nxt.kind == "prompt")
        or turn.steers
        or any(c.denial_feedback for c in turn.denials)
    )


def _settled(turns: Sequence[AgentTurn], final: bool) -> list[AgentTurn]:
    """Turns whose endorsement can no longer change within this session run.

    At the final call, a trailing turn nobody answered is written under its
    open id, so a reply that arrives after the session is resumed still lands
    under the plain id instead of being dropped as a duplicate.
    """
    if not turns:
        return []
    if turns[-1].next_input is not None:
        return list(turns)
    if not final:
        return list(turns[:-1])
    last = replace(turns[-1], turn_id=open_turn_id(turns[-1].turn_id))
    return [*turns[:-1], last]


def ingest_session(
    helios_dir: Path,
    persona: str,
    transcript_path: Path,
    session_id: str,
    *,
    final: bool = False,
    client: LLMClient | None = None,
    agent: str | None = None,
    project: str | None = None,
    scope_key: str | None = None,
) -> int:
    """Append observations for a session transcript. Returns the new row count.

    A missing transcript or a truncated last line is not an error. The model
    labeler runs only when ``final`` is set, using ``client`` or the default
    client when labeling is enabled. Turns that already have a row from a
    source are not classified again, so a Stop costs about one parse.

    Rows carry ``agent`` and ``project``. They go to the global aggregate and,
    with ``scope_key``, also to that scope's own ledger, so the scope's drift
    sees only its own sessions. Returns the rows added to the aggregate.
    """
    session = parse_transcript(Path(transcript_path), session_id)
    turns = [t for t in _settled(session.turns, final) if t.turn_id]
    if not turns:
        return 0

    store = ObservationStore(helios_dir)
    written = {
        (k[2], k[3]) for k in store.keys(persona) if k[1] == session_id
    }
    observations: list[TurnObservation] = []
    for turn in turns:
        if (turn.turn_id, "heuristic") in written:
            continue
        obs = heuristic_observation(persona, session_id, turn)
        if obs is not None:
            observations.append(obs)

    if final:
        # SessionEnd fires again when a session is resumed; only turns the
        # model has not labeled yet go back to it.
        pending = [t for t in turns if (t.turn_id, "llm") not in written]
        if pending and client is None:
            client = default_client(helios_dir)
        if pending and client is not None:
            labels = label_session(pending, client)
            for turn in pending:
                label = labels.get(turn.turn_id)
                if label is None:
                    continue
                observations.append(
                    llm_observation(persona, session_id, turn, label)
                )

    tagged = [replace(o, agent=agent, project=project) for o in observations]
    added = store.append(tagged)
    if scope_key and scope_key != persona:
        store.append([replace(o, persona=scope_key) for o in tagged])
    return added


# ---------------------------------------------------------------------------
# MCP text path
# ---------------------------------------------------------------------------


def _content_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        return "\n".join(
            str(b.get("text", "")) for b in content
            if isinstance(b, dict) and b.get("type", "text") == "text"
        )
    return ""


def turns_from_messages(
    messages: Sequence[dict[str, Any]], session_id: str
) -> list[AgentTurn]:
    """Fold role/content messages into agent turns.

    Turn ids hash the conversation up to and including the assistant message,
    so re-sending a longer version of the same conversation maps the earlier
    turns to the same ids and the ledger ignores them.
    """
    now = time.time()
    digest = hashlib.sha256(session_id.encode())
    turns: list[AgentTurn] = []
    current: AgentTurn | None = None
    pending: UserInput | None = None
    for i, msg in enumerate(messages):
        role = msg.get("role")
        text = _content_text(msg.get("content"))
        digest.update(f"\x00{role}\x00{text}".encode())
        if role == "assistant":
            if current is None:
                current = AgentTurn(
                    turn_id="mcp-" + digest.hexdigest()[:24],
                    session_id=session_id,
                    timestamp=now,
                    prompt=pending,
                )
                pending = None
            current.texts.append(text)
        elif role == "user":
            user = UserInput("prompt", text, now, f"msg-{i}")
            if current is not None:
                current.next_input = user
                turns.append(current)
                current = None
            pending = user
    if current is not None:
        turns.append(current)
    return turns


def observations_from_messages(
    *, persona: str, messages: Sequence[dict[str, Any]], session_id: str | None = None
) -> list[TurnObservation]:
    """Observations for the ``observe_interaction`` tool, one per answered turn.

    A trailing assistant turn nobody has replied to yet is held back, as the
    transcript path does: its row would be final, so the reply that arrives
    when the client re-sends the longer conversation could never land.
    """
    sid = session_id or "mcp"
    out: list[TurnObservation] = []
    for turn in turns_from_messages(messages, sid):
        if turn.next_input is None:
            continue
        obs = heuristic_observation(persona, sid, turn, source="mcp")
        if obs is not None:
            out.append(obs)
    return out
