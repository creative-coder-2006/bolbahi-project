"""Literal English translation of what a caller said, for on-screen brackets only.

Amazon Translate (ap-south-1). Never used for decisions: amounts and names come from the
deterministic parser. Odia is not supported by Amazon Translate, so it returns None and the
UI shows only BolBahi's structured "Understood" line.
"""
from __future__ import annotations

import logging
import os
from functools import lru_cache

import boto3
from botocore.config import Config

log = logging.getLogger("bolbahi.translate")
ENABLED = os.environ.get("TRANSLATE_ENABLED", "on") != "off"
UNSUPPORTED = {"or"}
_client = None


def _c():
    global _client
    if _client is None:
        profile = os.environ.get("LOCAL_AWS_PROFILE")
        sess = boto3.Session(profile_name=profile) if profile else boto3.Session()
        _client = sess.client("translate", region_name=os.environ.get("AWS_REGION", "ap-south-1"),
                              config=Config(connect_timeout=2, read_timeout=3, retries={"max_attempts": 1}))
    return _client


@lru_cache(maxsize=2000)
def to_english(text: str, locale: str | None) -> str | None:
    if not ENABLED or not text or not locale:
        return None
    src = locale.split("-")[0]
    if src == "en" or src in UNSUPPORTED or text.startswith("[keypad"):
        return None
    try:
        return _c().translate_text(Text=text[:1000], SourceLanguageCode=src, TargetLanguageCode="en")["TranslatedText"]
    except Exception as e:  # best effort: never blocks a call
        log.warning("translate failed (%s): %s", src, e)
        return None
