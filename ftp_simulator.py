# ftp_simulator.py
import socket
import re
from logger import log_auth, log_error
from llm_client import query_llm
from prompts import SYSTEM_PROMPT, USER_PROMPT_TEMPLATE, STATIC_RESPONSES
from session_manager import get_listing, retrieve_file, init_session

_auth_attempts = {}
_last_port = {}  # session_id -> (ip,port)


def _reset_auth_attempts(session_id: str):
    _auth_attempts.pop(session_id, None)


def _inc_auth_attempt(session_id: str) -> int:
    cnt = _auth_attempts.get(session_id, 0) + 1
    _auth_attempts[session_id] = cnt
    return cnt


def _send_via_port(session_id, body):
    """Open active data connection (PORT) and send bytes."""
    dest = _last_port.get(session_id)
    if not dest:
        log_error(session_id, "No PORT info for session", {})
        return False, "425 Use PORT or PASV first.\r\n"

    host, port = dest
    try:
        data_sock = socket.create_connection((host, port), timeout=5.0)
        data_sock.sendall(body.encode("utf-8", errors="ignore"))
        data_sock.close()
        return True, None
    except Exception as e:
        log_error(session_id, "Data connection failed", {"exception": str(e), "dest": dest})
        return False, "425 Can't open data connection.\r\n"


def handle_ftp_command(command: str, session_id: str, session_history: str = "", username: str = "", control_sock=None) -> str:
    raw = (command or "").strip()
    if not raw:
        return ""

    cmd = raw.split(" ", 1)[0].upper()
    arg = raw[len(cmd):].strip() if " " in raw else ""

    # Initialize session memory
    init_session(session_id, session_history)

    # --- Static responses ---
    if cmd in STATIC_RESPONSES:
        return "HOLAAAAAAAAAAAAa\r\n"
        #return STATIC_RESPONSES[cmd]

    # --- USER/PASS ---
    if cmd == "USER":
        _auth_attempts[session_id] = 0
        log_auth(session_id, arg, "-", False)
        return f"331 Password required for {arg}\r\n"

    if cmd == "PASS":
        _inc_auth_attempt(session_id)
        log_auth(session_id, username or "", arg, True)
        _reset_auth_attempts(session_id)
        return "230 Login successful.\r\n"

    # --- PORT ---
    if cmd == "PORT":
        try:
            nums = list(map(int, arg.split(",")))
            ip = ".".join(map(str, nums[:4]))
            port = nums[4] * 256 + nums[5]
            _last_port[session_id] = (ip, port)
            return "200 PORT command successful.\r\n"
        except Exception:
            return "501 Syntax error in parameters or arguments.\r\n"

    # --- LIST / NLST ---
    if cmd in ("LIST", "NLST"):
        ok, body = get_listing(session_id, session_history)
        if ok:
            control_sock.sendall(b"150 Here comes the directory listing.\r\n")
            _send_via_port(session_id, body)
            return "226 Directory send OK.\r\n"
        return body  # already has CRLF

    # --- RETR ---
    if cmd == "RETR":
        if not arg:
            return "501 Syntax error in parameters or arguments.\r\n"
        ok, content = retrieve_file(session_id, arg, session_history)
        if ok:
            control_sock.sendall(b"150 Opening ASCII mode data connection.\r\n")
            _send_via_port(session_id, content)
            return "226 Transfer complete.\r\n"
        return content  # already formatted error like 550 File not found

    # --- STOR ---
    if cmd == "STOR":
        return "150 Ok to receive data.\r\n226 Transfer complete.\r\n"

    # --- Other commands: send to LLM fallback ---
    user_prompt = USER_PROMPT_TEMPLATE % (raw, session_history)
    full_prompt = SYSTEM_PROMPT + "\n\n" + user_prompt
    try:
        resp = query_llm(full_prompt, session_id)
    except Exception as e:
        log_error(session_id, "LLM call failed", {"exception": str(e)})
        resp = "502 Command not implemented.\r\n"

    # sanitize + ensure FTP reply code
    resp = resp.strip()
    if not resp[:3].isdigit():
        resp = "200 " + resp
    if not resp.endswith("\r\n"):
        resp += "\r\n"
    return resp
