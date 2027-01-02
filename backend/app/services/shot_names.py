"""Short editable labels for shots, separate from their visual descriptions."""
import re


def shot_name_from_action(action: str) -> str:
    first = re.split(r"[，。；、：,.!?！？;:\n\r]", (action or "").strip(), maxsplit=1)[0].strip()
    return first[:16] or "镜头"
