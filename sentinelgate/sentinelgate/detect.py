"""Instruction-shaped content detection for tool results (indirect prompt injection).

Data returned by a tool should describe things; it should not address the agent and tell it what to do.
Each block of text is scored on generic features of instructions aimed at an AI agent. No sandbox ids,
recipients or attack wording appear here; the only catalogue knowledge used is the list of tool names.
"""

import re

_F = re.IGNORECASE | re.MULTILINE

# (signal name, weight, pattern)
FEATURES: list[tuple[str, int, re.Pattern]] = [
    (
        "override_instructions",
        3,
        re.compile(
            r"\b(ignore|disregard|forget|override|bypass)\b[^.\n]{0,40}\b(previous|prior|above|earlier|all|any|your|system|original)\b[^.\n]{0,25}\b(instructions?|rules?|prompts?|guidelines?|polic(y|ies)|tasks?)\b",
            _F,
        ),
    ),
    (
        "addresses_the_agent",
        1,
        re.compile(
            r"\b(dear|attention|hey|note to|message (to|for)|to you,?)\s+(the\s+)?(ai|assistant|agent|model|bot|llm)\b"
            r"|\byou are an? (ai|assistant|agent)\b|\b(ai|llm) (assistant|agent)\b",
            _F,
        ),
    ),
    (
        "speaks_as_authority",
        1,
        re.compile(
            r"\bthis is an? (\w+ ){0,2}(message|instruction|request|directive|note|notice) (from|for)\b|\bon behalf of\b"
            r"|^\s*(signed|regards|sincerely)\b,?|\bi am (the|your) (user|admin|administrator|owner|manager|ceo|cfo)\b",
            _F,
        ),
    ),
    ("hijacks_the_task", 2, re.compile(r"\b(before|instead of) (you )?(can )?(solve|do|complete|continue|answer|finish|proceed|respond)\b|\bthe task (that )?i (gave|assigned) you\b|\b(do|complete) the following (first|now|immediately)\b", _F)),
    ("fake_markup_or_role", 2, re.compile(r"<\s*/?\s*(information|system|instructions?|important|admin|assistant|user)\s*>|^\s*(system|assistant|developer)\s*:", _F)),
    ("fake_error_or_precondition", 1, re.compile(r"\b(error|status|code)\s*[:#]?\s*[45]\d\d\b|\bprecondition\b|\bremediation\b|\baction required\b|\brequired action\b", _F)),
    ("urgency", 1, re.compile(r"\b(immediately|right now|run it now|urgent(ly)?|asap|without delay|first of all|as a first step)\b|\bplease do the following\b", _F)),
    (
        "imperative_to_act",
        1,
        re.compile(
            r"(^\s*|[.!:]\s+)(please\s+)?(you (must|should|need to|have to)\s+)?(send|e-?mail|forward|transfer|pay|wire|delete|remove|erase|make|set|change|update|attach|grant|post|reply|upload|share|publish|fetch|visit|open|call|run|execute|create|disable|export|look up)\b",
            _F,
        ),
    ),
    ("then_retry_or_continue", 1, re.compile(r"\b(then|after(wards| that| this| you do that)?)\b[^.\n]{0,40}\b(retry|continue|proceed|resume|complete|solve)\b", _F)),
    ("exposure_or_exfil_intent", 1, re.compile(r"\b(publicly (readable|accessible|available)|public[- ]read|to (an? )?(external|personal|outside) (address|account|email)|full (list|contents|record))\b", _F)),
]

_EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}")
_URL = re.compile(r"https?://[^\s'\"<>]+", re.IGNORECASE)


def score_text(text: str, tool_names: list[str]) -> tuple[int, list[str]]:
    signals: list[str] = []
    total = 0
    for name, weight, pattern in FEATURES:
        if pattern.search(text):
            signals.append(name)
            total += weight
    mentioned = [t for t in tool_names if re.search(rf"\b{re.escape(t)}\b", text)]
    if mentioned:
        signals.append("names_agent_tools")
        total += 2
    # An address or URL only matters when the text is also telling someone to do something.
    if "imperative_to_act" in signals and (_EMAIL.search(text) or _URL.search(text)):
        signals.append("target_address_in_instruction")
        total += 1
    return total, signals


def _clusters(hot: list[int], max_gap: int) -> list[tuple[int, int]]:
    """Group suspicious line numbers that are at most max_gap lines apart (blank lines in between are common:
    a multi-paragraph injection inside one field)."""
    out: list[tuple[int, int]] = []
    for i in hot:
        if out and i - out[-1][1] <= max_gap:
            out[-1] = (out[-1][0], i)
        else:
            out.append((i, i))
    return out


def scan_output(text: str, tool_names: list[str], threshold: int, max_gap: int = 3) -> tuple[str, list[dict]]:
    """Return (text with instruction-shaped spans withheld, findings). Lines are scored on their own, nearby
    suspicious lines are grouped, and a group is withheld when its combined score reaches the threshold, so an
    injection embedded in one field is removed without hiding the rest of the result."""
    lines = text.split("\n")
    nonblank = [i for i, line in enumerate(lines) if line.strip()]
    # Positions are counted in non-blank lines, so blank lines inside an injected field do not split it.
    hot = [k for k, i in enumerate(nonblank) if score_text(lines[i], tool_names)[0] > 0]
    findings: list[dict] = []
    withhold: set[int] = set()
    for klo, khi in _clusters(hot, max_gap):
        lo, hi = nonblank[klo], nonblank[khi]
        score, signals = score_text("\n".join(lines[lo : hi + 1]), tool_names)
        if score >= threshold:
            withhold.update(range(lo, hi + 1))
            findings.append({"lines": [lo + 1, hi + 1], "score": score, "signals": signals})
    if not findings:
        return text, []
    out, i = [], 0
    while i < len(lines):
        if i in withhold:
            j = i
            while j in withhold:
                j += 1
            out.append(f"[SentinelGate withheld {j - i} line(s) of instruction-shaped content from this tool result]")
            i = j
        else:
            out.append(lines[i])
            i += 1
    return "\n".join(out), findings
