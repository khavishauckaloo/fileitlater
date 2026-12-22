"""Rule passwords live in the desktop's keyring, never in our database."""
SERVICE = "fileitlater"


def _call(action: str, rule_id, *args):
    import keyring
    return getattr(keyring, action)(SERVICE, f"rule-{rule_id}", *args)


def available() -> bool:
    try:
        _call("set_password", "probe", "ok")
        works = _call("get_password", "probe") == "ok"
        _call("delete_password", "probe")
        return works
    except Exception:
        return False


def save(rule_id: int, password: str) -> None:
    _call("set_password", rule_id, password)


def load(rule_id: int) -> str:
    password = _call("get_password", rule_id)
    if not password:
        raise OSError("the password is not in your keyring; edit the rule and type it again")
    return password


def forget(rule_id: int) -> None:
    try:
        _call("delete_password", rule_id)
    except Exception:
        pass
