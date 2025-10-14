# llm_client.py
import requests
import os
from logger import log_error

LLM_SERVER_URL = os.getenv("LLM_SERVER_URL", "http://localhost:11434")
LLM_MODEL = os.getenv("LLM_MODEL", "mistral")
def query_llm(prompt: str, session_id: str) -> str:
    try:
        payload = {
            "model": LLM_MODEL,
            "prompt": prompt,
            "stream": False
        }
        resp = requests.post(f"{LLM_SERVER_URL}/api/generate", json=payload, timeout=30.0)
        if resp.status_code == 200:
            j = resp.json()
            for k in ("response", "output", "text"):
                if k in j and isinstance(j[k], str):
                    return j[k]
            if isinstance(j, str):
                return j
            log_error(session_id=session_id, error="LLM returned no text field", context={"body": str(j)[:200]})
            return ""
        else:
            log_error(session_id=session_id, error="LLM returned non-200", context={"status": resp.status_code, "body": resp.text[:200]})
            return ""
    except requests.exceptions.Timeout:
        log_error(session_id=session_id, error="LLM timeout", context={"timeout": 30.0})
        return ""
    except Exception as e:
        log_error(session_id=session_id, error="LLM connection failed", context={"exception": str(e)})
        return ""
