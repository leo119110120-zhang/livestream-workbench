"""Local display names. The monthly Excel template has four host slots."""

import os
import re
import unicodedata


def host_labels(value):
    if not value.strip():
        return ("主播甲", "主播乙", "主播丙", "主播丁")
    labels = tuple(s.strip() for s in re.split("[,，]", unicodedata.normalize("NFKC", value)))
    if (len(labels) != 4 or len({s.casefold() for s in labels}) != 4
            or any(not re.fullmatch(r"[一-鿿A-Za-z0-9][一-鿿A-Za-z0-9· _-]{0,23}", s)
                   for s in labels)):
        raise ValueError("LIVESTREAM_HOSTS 需要四个互不相同的主播代号，使用逗号分隔。")
    return labels


HOSTS = host_labels(os.environ.get("LIVESTREAM_HOSTS", ""))
