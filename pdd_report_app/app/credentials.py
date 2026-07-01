from __future__ import annotations

import os
import re


ENV_NAME_RE = re.compile(r"^[A-Z_][A-Z0-9_]*$")


def resolve_secret(reference: str, label: str) -> str:
    value = os.environ.get(reference)
    if value:
        return value
    if ENV_NAME_RE.match(reference):
        raise RuntimeError(f"环境变量 {reference} 未设置，无法读取 {label}。")
    return reference


def mask_secret(reference: str) -> str:
    if not reference:
        return ""
    if ENV_NAME_RE.match(reference):
        return reference
    if len(reference) <= 8:
        return "***"
    return f"{reference[:4]}...{reference[-4:]}"

