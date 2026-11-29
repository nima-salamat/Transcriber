"""OS-backed credential storage for Custom API tokens."""
from __future__ import annotations
_SERVICE = "Transcriber"
_USERNAME = "custom-openai-compatible-api"

def load_custom_api_token() -> tuple[str,str]:
    try:
        import keyring
        return keyring.get_password(_SERVICE,_USERNAME) or "", ""
    except Exception as exc:
        return "", f"OS credential store unavailable; token will need re-entry after restart ({type(exc).__name__})."

def store_custom_api_token(token: str) -> tuple[bool,str]:
    try:
        import keyring
        value=str(token or "")
        if value:
            keyring.set_password(_SERVICE,_USERNAME,value)
        else:
            try:
                keyring.delete_password(_SERVICE,_USERNAME)
            except Exception:
                pass
        return True,""
    except Exception as exc:
        return False,f"OS credential store could not save token ({type(exc).__name__}); it remains in memory until exit."
