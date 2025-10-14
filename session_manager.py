# session_manager.py
import re
import time
from typing import Dict, Optional, Tuple, List
from llm_client import query_llm
from logger import log_error
from prompts import PROMPT_LIST, PROMPT_RETR, STATIC_RESPONSES, USER_PROMPT_TEMPLATE


# ---------------- Session Storage ----------------
_sessions: Dict[str, dict] = {}


# ---------------- Utility Functions ----------------
def _normalize_crlf(text: Optional[str]) -> str:
    """Normalize text to use CRLF line endings."""
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = text.rstrip("\n")
    text = text.replace("\n", "\r\n")
    if not text.endswith("\r\n"):
        text += "\r\n"
    return text


def _parse_listing_lines(raw: str) -> List[str]:
    """Extract valid 'ls -l' lines from raw LLM output."""
    if not raw:
        return []

    raw = raw.replace("```bash", "").replace("```", "")
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]

    candidates = [ln for ln in lines if re.match(r"^[\-dl]", ln)]
    if candidates:
        return candidates

    ls_like = []
    for ln in lines:
        parts = ln.split()
        if len(parts) >= 6 and re.match(r"^\d+$", parts[4]):
            ls_like.append(ln)
    if ls_like:
        return ls_like

    return lines[:40]


def _extract_filename_from_ls(line: str) -> str:
    """Extract filename from LIST."""
    parts = line.split()
    if not parts:
        return ""
    if "->" in parts:
        try:
            idx = parts.index("->")
            return parts[idx - 1]
        except Exception:
            return parts[-1]
    return parts[-1]


# ---------------- Session Management ----------------
def init_session(session_id: str, session_history: str = ""):
    """Ensure a session record exists."""
    if session_id in _sessions:
        return _sessions[session_id]
    _sessions[session_id] = {
        "listing_lines": None,
        "files_meta": {},
        "files_content": {},
        "created_at": time.time(),
        "history_snapshot": session_history or "",
    }
    return _sessions[session_id]


def clear_session(session_id: str):
    _sessions.pop(session_id, None)


# ---------------- LIST Handling ----------------
def get_listing(session_id: str, session_history: str = "") -> Tuple[bool, str]:
    """
    Return (True, body) if listing exists.
    Otherwise, ask the LLM to generate one and cache it.
    """
    sess = init_session(session_id, session_history)
    if sess["listing_lines"] is not None:
        body = "".join(line + "\r\n" for line in sess["listing_lines"])
        return True, _normalize_crlf(body) 
    prompt = PROMPT_LIST + USER_PROMPT_TEMPLATE % ("LIST",session_history)

    try:
        raw = query_llm(prompt, session_id)
    except Exception as e:
        log_error(session_id, "LLM call failed for LIST", {"exception": str(e)})
        raw = ""

    if not raw:
        fallback = [
            "-rw-r--r--   1 user  group   1234 Jan 01 00:00 README.txt",
            "-rw-r--r--   1 user  group    987 Jan 02 11:11 notes.txt",
            "drwxr-xr-x   2 user  group   4096 Jan 03 10:10 logs",
        ]
        sess["listing_lines"] = fallback
        for ln in fallback:
            name = _extract_filename_from_ls(ln)
            sess["files_meta"][name] = {"size": 0}
        body = "".join(line + "\r\n" for line in fallback)
        return True, _normalize_crlf(body)

    lines = _parse_listing_lines(raw)
    if not lines:
        log_error(session_id, "LLM returned empty listing", {"raw": raw[:300]})
        return False, "550 Failed to generate listing.\r\n"

    sess["listing_lines"] = lines
    for ln in lines:
        name = _extract_filename_from_ls(ln)
        parts = ln.split()
        try:
            size = int(parts[4]) if len(parts) >= 5 else None
        except ValueError:
            size = None
        sess["files_meta"][name] = {"size": size}
    body = "".join(line + "\r\n" for line in lines)
    return True, _normalize_crlf(body)


# ---------------- RETR Handling ----------------
def retrieve_file(session_id: str, filename: str, session_history: str = "") -> Tuple[bool, str]:
    """
    Retrieve or generate file content for a session.
    Keeps consistent content between RETR calls.
    """
    sess = init_session(session_id, session_history)
    if sess["listing_lines"] is None:
        return False, "550 File not found.\r\n"

    names = [_extract_filename_from_ls(ln) for ln in sess["listing_lines"]]
    if filename not in names:
        return False, "550 File not found.\r\n"

    if filename in sess["files_content"]:
        return True, _normalize_crlf(sess["files_content"][filename])

    prompt = PROMPT_RETR.format(filename=filename) + USER_PROMPT_TEMPLATE % ("RETR",session_history)

    try:
        content = query_llm(prompt, session_id)
    except Exception as e:
        log_error(session_id, "LLM call failed for RETR", {"exception": str(e)})
        content = ""

    if not content:
        content = f"[placeholder content for {filename}]\n"

    sess["files_content"][filename] = content
    sess["files_meta"].setdefault(filename, {})["size"] = len(content)
    return True, _normalize_crlf(content)


# ---------------- Debug / Inspection ----------------
def session_info(session_id: str) -> dict:
    """Return a summary of a session (for debugging)."""
    s = _sessions.get(session_id)
    if not s:
        return {}
    return {
        "has_listing": s["listing_lines"] is not None,
        "files_listed": [_extract_filename_from_ls(ln) for ln in (s["listing_lines"] or [])],
        "files_with_content": list(s["files_content"].keys()),
        "created_at": s["created_at"],
    }
