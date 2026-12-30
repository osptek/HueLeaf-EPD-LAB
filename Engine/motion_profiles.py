"""Six-colour DW2 track definitions. The built-in profile never drives a panel."""
from __future__ import annotations

from hashlib import sha256
import json
import re

import motion_schedule

SCHEMA = "hueleaf.community.motion/1"
DEFAULT = "hold"
SLOTS = ("K·K", "S·SK", "W·W", "0·0", "SK·SK", "SW·SW", "WK·WK", "S·S")
MAX_TRACK = 24
COLORS = "KRYBG"


def resolve(profile=DEFAULT, recovery=None):
    """Validate the input and derive flags from the actual sequences."""
    if profile is None:
        profile = DEFAULT
    if isinstance(profile, str):
        profile = {"id": profile}
    fields = {"schema", "id", "name", "form", "exit", "schedule", "recovery",
              "custom", "profileSha256", "previewOnly", "opticalVerified"}
    if not isinstance(profile, dict) or set(profile) - fields or profile.get("schema", SCHEMA) != SCHEMA:
        raise ValueError("动画轨迹配置格式错误")
    if profile.get("id", DEFAULT) not in (DEFAULT, "custom"):
        raise ValueError("未知轨迹配置")
    if recovery not in (None, "off") or profile.get("recovery", "off") != "off":
        raise ValueError("请在退场轨道中直接定义动作")

    result = dict(schema=SCHEMA, recovery="off", opticalVerified=False)
    for field in ("form", "exit"):
        source = profile.get(field, {})
        if not isinstance(source, dict) or set(source) - set(COLORS):
            raise ValueError("色轨仅支持 K、R、Y、B、G")
        result[field] = {}
        for key in COLORS:
            code = source.get(key, "3")
            if not isinstance(code, str) or not re.fullmatch(r"[0-7]{1,24}", code):
                raise ValueError(f"{key} 轨需填入 1–24 位动作槽号 0–7")
            result[field][key] = code

    active = set()
    for key in COLORS:
        enters = bool(set(result["form"][key]) - {"3"})
        leaves = bool(set(result["exit"][key]) - {"3"})
        if enters != leaves:
            raise ValueError(f"{key} 轨请同时填写显影和退场动作，或两项均用保持")
        if enters:
            active.add(key)
    if "schedule" in profile:
        plan = motion_schedule.normalize(profile["schedule"], "off")
        for rule in plan["rules"]:
            if rule["color"] not in active:
                raise ValueError("保持轨不接受调度规则")
        result["schedule"] = plan

    result.update(id="custom" if active else DEFAULT, custom=bool(active),
                  name="自定义轨迹" if active else "全保持预演", previewOnly=not active)
    encoded = json.dumps(result, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    result["profileSha256"] = sha256(encoded.encode("utf-8")).hexdigest()
    return result


def catalog():
    return {"profiles": [resolve()], "slots": list(SLOTS), "schema": SCHEMA, "default": DEFAULT,
            "maxTrack": MAX_TRACK, "recovery": [{"id": "off", "name": "按退场轨迹"}]}


def dumps(profile=DEFAULT, recovery=None):
    return json.dumps(resolve(profile, recovery), ensure_ascii=False, indent=2, allow_nan=False)


def loads(text):
    def unique(pairs):
        result = dict(pairs)
        if len(result) != len(pairs):
            raise ValueError("轨迹配置包含重复字段")
        return result

    if not isinstance(text, (str, bytes)) or len(text) > 65_536:
        raise ValueError("轨迹文件不得超过 64 KiB")
    return resolve(json.loads(text, object_pairs_hook=unique))
