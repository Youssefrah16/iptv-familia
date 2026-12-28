#!/usr/bin/env python3
"""
Generador y verificador de listas IPTV Familiares (5 grupos exactos con banderas y orden por fama).
Grupos:
  1. 🇲🇦 Marruecos
  2. 🇪🇸 España
  3. 🇫🇷 Francia
  4. 🇪🇸⚽ Deportes España
  5. 🇲🇦⚽ Deportes Marruecos

Uso:
    python build_iptv.py
"""

from __future__ import annotations

import re
import ssl
import sys
import urllib.parse
import urllib.request
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent

EPG_URLS = ",".join([
    "https://www.tdtchannels.com/epg/TV.xml.gz",
    "https://iptv-org.github.io/epg/guides/es.xml",
    "https://iptv-org.github.io/epg/guides/ma.xml",
])

SOURCES: dict[str, str] = {
    "ma": "https://iptv-org.github.io/iptv/countries/ma.m3u",
    "es": "https://iptv-org.github.io/iptv/countries/es.m3u",
    "tdt": "https://www.tdtchannels.com/lists/tv.m3u8",
    "fr": "https://iptv-org.github.io/iptv/countries/fr.m3u",
    "ara": "https://iptv-org.github.io/iptv/languages/ara.m3u",
    "sports": "https://iptv-org.github.io/iptv/categories/sports.m3u",
    "freetv": "https://raw.githubusercontent.com/Free-TV/IPTV/master/playlist.m3u8",
}

DEFAULT_UA = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
    "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/125.0.0.0 Safari/537.36"
)

SSL_CTX = ssl.create_default_context()
SSL_CTX.check_hostname = False
SSL_CTX.verify_mode = ssl.CERT_NONE

GROUP_MA = "🇲🇦 Marruecos"
GROUP_ES = "🇪🇸 España"
GROUP_FR = "🇫🇷 Francia"
GROUP_SPORT_ES = "🇪🇸⚽ Deportes España"
GROUP_SPORT_MA = "🇲🇦⚽ Deportes Marruecos"

GROUP_ORDER = [
    GROUP_MA,
    GROUP_ES,
    GROUP_FR,
    GROUP_SPORT_ES,
    GROUP_SPORT_MA,
]


@dataclass
class Channel:
    name: str
    url: str
    group: str
    tvg_id: str = ""
    logo: str = ""
    ua: str = ""
    ref: str = ""
    priority: int = 500


def fetch_text(url: str, timeout: int = 20) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": DEFAULT_UA})
    with urllib.request.urlopen(req, timeout=timeout, context=SSL_CTX) as resp:
        return resp.read().decode("utf-8", errors="replace")


def parse_m3u(text: str) -> list[Channel]:
    entries: list[Channel] = []
    lines = [line.strip() for line in text.splitlines()]
    i = 0
    while i < len(lines):
        if lines[i].startswith("#EXTINF"):
            extinf = lines[i]
            ua = ""
            ref = ""
            j = i + 1
            while j < len(lines) and (lines[j].startswith("#") or not lines[j]):
                if "http-user-agent=" in lines[j]:
                    ua = lines[j].split("http-user-agent=", 1)[1].strip()
                elif "http-referrer=" in lines[j]:
                    ref = lines[j].split("http-referrer=", 1)[1].strip()
                j += 1
            url = lines[j] if j < len(lines) else ""
            in_q = False
            last_comma = -1
            for idx, ch in enumerate(extinf):
                if ch == '"':
                    in_q = not in_q
                elif ch == "," and not in_q:
                    last_comma = idx
            name = extinf[last_comma + 1 :].strip() if last_comma != -1 else ""
            group_m = re.search(r'group-title="([^"]*)"', extinf)
            tvg_m = re.search(r'tvg-id="([^"]*)"', extinf)
            logo_m = re.search(r'tvg-logo="([^"]*)"', extinf)
            ua_attr = re.search(r'http-user-agent="([^"]*)"', extinf)
            if ua_attr and not ua:
                ua = ua_attr.group(1)
            entries.append(
                Channel(
                    name=name,
                    url=url,
                    group=group_m.group(1) if group_m else "",
                    tvg_id=tvg_m.group(1) if tvg_m else "",
                    logo=logo_m.group(1) if logo_m else "",
                    ua=ua,
                    ref=ref,
                )
            )
            i = j + 1
        else:
            i += 1
    return entries


def clean_display_name(name: str) -> str:
    n = re.sub(r"\s*\((?:1080p|1080i|720p|576p|540p|480p|360p)\)", "", name, flags=re.I)
    n = re.sub(r"\s*\[(?:Not 24/7|Geo-blocked)\]", "", n, flags=re.I)
    n = re.sub(r"\s+GEO(?:\s+CAT)?\b", "", n, flags=re.I)
    return re.sub(r"\s+", " ", n).strip()


def norm_key(name: str) -> str:
    n = clean_display_name(name).lower()
    n = re.sub(r"\b(hd|sd|fhd|uhd|originals)\b", "", n)
    n = re.sub(r"[^a-z0-9áéíóúàèìòùçñü]+", "", n)
    return n


def verify_stream(ch: Channel) -> tuple[Channel, bool]:
    url = ch.url.strip()
    if not url.startswith("http"):
        return ch, False
    if any(bad in url for bad in ("youtube.com", "youtu.be", "dailymotion.com", "twitch.tv")):
        return ch, False

    headers = {"User-Agent": ch.ua or DEFAULT_UA}
    if ch.ref:
        headers["Referer"] = ch.ref

    try:
        req = urllib.request.Request(url, headers=headers)
        with urllib.request.urlopen(req, timeout=7, context=SSL_CTX) as resp:
            if resp.getcode() != 200:
                return ch, False
            ctype = (resp.headers.get("Content-Type") or "").lower()
            chunk = resp.read(4096)
            if not chunk:
                return ch, False
            text = chunk.decode("utf-8", errors="ignore").lstrip()
            if text.startswith("#EXTM3U"):
                sub_url = next(
                    (
                        urllib.parse.urljoin(resp.geturl(), l.strip())
                        for l in text.splitlines()
                        if l.strip() and not l.strip().startswith("#")
                    ),
                    None,
                )
                if sub_url:
                    req2 = urllib.request.Request(sub_url, headers=headers)
                    with urllib.request.urlopen(req2, timeout=6, context=SSL_CTX) as r2:
                        if r2.getcode() == 200 and r2.read(256):
                            return ch, True
                        return ch, False
                return ch, True
            if any(t in ctype for t in ("video/", "mpegurl", "octet-stream", "mp2t")) or chunk[:1] == b"G":
                return ch, True
            return ch, False
    except Exception:
        return ch, False


def rank_by_list(name: str, ordered_keys: list[str], base: int = 10, default: int = 400) -> int:
    low = clean_display_name(name).lower()
    for idx, key in enumerate(ordered_keys):
        if key in low:
            return base + idx * 2
    return default


def build_candidates(parsed: dict[str, list[Channel]]) -> list[Channel]:
    cands: list[Channel] = []
    seen: set[tuple[str, str]] = set()

    def add(group: str, ch: Channel, priority: int) -> None:
        u = ch.url.strip()
        if not u or (group, u) in seen:
            return
        seen.add((group, u))
        cands.append(
            Channel(
                name=clean_display_name(ch.name),
                url=u,
                group=group,
                tvg_id=ch.tvg_id,
                logo=ch.logo,
                ua=ch.ua,
                ref=ch.ref,
                priority=priority,
            )
        )

    # =========================================================================
    # 1. 🇲🇦 MARRUECOS (Marruecos famosos arriba + Corán, MBC, Al Jazeera, Rotana)
    # =========================================================================
    ma_order = [
        "2m monde hd", "2m monde +1", "2m monde", "2m",
        "mbc 5", "medi1tv arabic", "medi1tv maghreb", "medi1tv afrique",
        "chada tv", "storychannel",
    ]
    for ch in parsed["ma"]:
        low = ch.name.lower()
        if "algeria" in low or "cna" in low or "arryadia" in low:
            continue
        add(GROUP_MA, ch, priority=rank_by_list(ch.name, ma_order, base=1, default=40))

    ara_order = [
        "makkah tv", "qatar tv the holy quran", "alquran", "iqraa quran", "bahrain quran",
        "mbc 1", "mbc 2", "mbc 3", "mbc 4", "mbc action", "mbc drama", "mbc masr 2", "mbc masr",
        "al jazeera", "alarabiya", "al arabiya",
        "rotana cinema", "rotana classic", "rotana music", "rotana clip",
    ]
    for ch in parsed["ara"]:
        low = ch.name.lower()
        if "[geo-blocked]" in low or "usa" in low or "radio" in low or "mbc 5" in low:
            continue
        if any(k in low for k in (
            "makkah", "qatar tv the holy quran", "alquran", "iqraa quran", "bahrain quran",
            "mbc 1", "mbc 2", "mbc 3", "mbc 4", "mbc action", "mbc drama", "mbc masr",
            "al jazeera", "alarabiya", "al arabiya",
            "rotana cinema", "rotana classic", "rotana music", "rotana clip",
        )):
            add(GROUP_MA, ch, priority=rank_by_list(ch.name, ara_order, base=50, default=150))

    # =========================================================================
    # 2. 🇪🇸 ESPAÑA (Top España + 3Cat/betevé arriba del todo, luego TDT y Autonómicas)
    # =========================================================================
    es_top_order = [
        "la 1", "la 2", "24h", "clan",
        "tv3", "3catinfo", "33", "sx3", "betevé",
        "antena 3 internacional", "atreseries internacional", "dmax",
        "la 1 catalunya", "la 2cat", "24h catalunya",
        "3cat exclusiu 1", "3cat exclusiu 2", "3cat anime",
        "trece", "bom cine", "squirrel", "euronews", "negocios tv", "el toro tv", "el país",
        "canal sur", "telemadrid", "la otra", "etb", "tvg", "à punt", "a punt",
        "aragón tv", "cmm", "ib3", "tv canaria", "tpa", "7rm", "canal extremadura", "cyltv",
    ]
    cat_keep = (
        "tv3", "3catinfo", "33", "sx3", "betevé",
        "la 1 catalunya", "la 2cat", "24h catalunya",
        "3cat exclusiu 1", "3cat exclusiu 2", "3cat anime",
    )
    auton_groups = {
        "andalucía", "c. de madrid", "madrid", "país vasco", "galicia",
        "c. valenciana", "aragón", "castilla-la mancha", "islas baleares",
        "canarias", "asturias", "región de murcia", "murcia", "extremadura", "navarra", "castilla y león",
    }
    auton_keep = (
        "canal sur", "telemadrid", "la otra", "etb", "tvg", "à punt", "a punt",
        "aragón tv", "cmm", "ib3", "tv canaria", "tpa", "7rm", "canal extremadura", "cyltv",
    )

    for ch in parsed["tdt"]:
        low = clean_display_name(ch.name).lower()
        g = ch.group.lower()
        if any(bad in low for bad in ("radio", "ràdio", "rne", "esport3", "teledeporte", "cofrade", "canal 33 madrid")):
            continue
        # Top Cataluña (solo 3Cat esenciales + betevé)
        if "catalu" in g or low.startswith(("tv3", "3cat", "sx3", "betev")):
            if any(low == k or low.startswith(k + " ") for k in cat_keep):
                add(GROUP_ES, ch, priority=rank_by_list(ch.name, es_top_order, base=1, default=80))
            continue
        # Generalistas / Informativos / Infantiles / Entretenimiento TDT
        if g in ("generalistas", "informativos", "infantiles"):
            add(GROUP_ES, ch, priority=rank_by_list(ch.name, es_top_order, base=1, default=120))
            continue
        # Autonómicas principales
        if g in auton_groups and any(k in low for k in auton_keep):
            add(GROUP_ES, ch, priority=rank_by_list(ch.name, es_top_order, base=100, default=200))

    for ch in parsed["es"]:
        low = ch.name.lower()
        if any(k in low for k in ("antena 3 internacional", "atreseries internacional", "dmax (spain)")):
            add(GROUP_ES, ch, priority=rank_by_list(ch.name, es_top_order, base=1, default=50))

    # =========================================================================
    # 3. 🇫🇷 FRANCIA (TNT famosa -> menos famosa)
    # =========================================================================
    fr_order = [
        "tf1", "france 2", "france 3", "france 4", "france 5", "m6", "arte",
        "w9", "tmc", "tfx", "6ter", "gulli", "tf1 series films",
        "bfm tv", "cnews", "lci", "franceinfo", "france 24",
        "tv5", "euronews french", "l'equipe",
        "rmc story", "rmc decouverte", "rmc life", "bfm business", "m6 music",
    ]
    fr_sources = parsed["fr"] + [c for c in parsed["freetv"] if "france" in c.group.lower()]
    for ch in fr_sources:
        low = ch.name.lower()
        if any(bad in low for bad in ("cote d'azur", "lorraine", "lyon", "marseille", "normandie", "var", "littoral", "prime")):
            continue
        for idx, key in enumerate(fr_order):
            if low.startswith(key) or (key == "tv5" and "tv5" in low):
                add(GROUP_FR, ch, priority=1 + idx * 2)
                break

    # =========================================================================
    # 4. 🇪🇸⚽ DEPORTES ESPAÑA (Fútbol y deportes en español/catalán, de más famoso a menos)
    # =========================================================================
    sport_es_order = [
        "teledeporte", "esport3", "movistar deportes", "bein sports xtra en espanol",
        "real madrid tv", "top barça", "betis tv",
        "fifa+ spain", "fifa+ hispanic", "fifa+",
        "espn deportes", "espn premium", "espn latin", "espn 2 latin", "espn 3", "espn 4", "espn 5", "espn 6", "espn 2", "espn",
        "tnt sports premium", "tnt sports", "tudn", "fox deportes", "fox sports hd", "fox sports 1", "fox sports 2",
        "dsports", "tyc sports", "win+ futbol", "win sports", "claro sports", "tigo sports", "l1 max",
        "dazn combat", "cbs sports golazo", "etb deportes", "azteca deportes", "vtv plus",
        "pluto tv deportes", "futsalmafer", "garage tv",
    ]
    for ch in parsed["tdt"]:
        low = ch.name.lower()
        g = ch.group.lower()
        if "deportiv" in g and not any(bad in low for bad in ("7tv", "101tv", "ptv", "cofrade", "usa en", "horse", "nautical")):
            add(GROUP_SPORT_ES, ch, priority=rank_by_list(ch.name, sport_es_order, base=1, default=200))

    sport_es_match = (
        "bein sports xtra en espanol", "movistar deportes", "betis tv", "real madrid tv",
        "fifa+ spain", "fifa+ hispanic", "espn deportes", "espn premium",
        "espn latin", "espn 2 latin", "espn 3", "espn 4", "espn 5", "espn 6",
        "tnt sports", "tudn", "fox deportes", "fox sports hd", "fox sports 1", "fox sports 2",
        "dsports", "tyc sports", "win+ futbol", "win sports", "claro sports", "tigo sports",
        "l1 max", "dazn combat", "cbs sports golazo", "azteca deportes", "vtv plus",
        "pluto tv deportes", "cdn deportes", "itv deportes",
    )
    for ch in parsed["sports"]:
        low = (ch.name + " " + ch.tvg_id).lower()
        if "[geo-blocked]" in low or "english" in low or "ocho" in low or "espnu" in low or "news" in low:
            continue
        if any(k in low for k in sport_es_match):
            add(GROUP_SPORT_ES, ch, priority=rank_by_list(ch.name, sport_es_order, base=1, default=200))

    # =========================================================================
    # 5. 🇲🇦⚽ DEPORTES MARRUECOS (Fútbol y deportes en árabe / Marruecos)
    # =========================================================================
    sport_ma_order = [
        "arryadia", "bein sports", "bein sports xtra",
        "ksa sports 1", "ksa sports 2", "ksa sports 3", "ksa sports 4",
        "ktv sport", "bahrain sports 1", "bahrain sports 2",
        "oman sports", "jordan sport", "el-heddaf", "al iraqia sport",
        "sharjah sport", "dubai sport", "abu dhabi", "alkass", "prime",
    ]
    for ch in parsed["ma"] + parsed["ara"] + parsed["sports"]:
        low = (ch.name + " " + ch.tvg_id).lower()
        if "radio" in low or "espanol" in low or "france" in low:
            continue
        if any(k in low for k in (
            "arryadia", "bein sports xtra", "bein sports english", "bein sports arabic",
            "ksa sports", "ktv sport", "bahrain sports", "oman sports",
            "jordan sport", "el-heddaf", "iraqia sport", "sharjah sport",
            "dubai sport", "abu dhabi", "alkass", "prime (syria)",
        )):
            add(GROUP_SPORT_MA, ch, priority=rank_by_list(ch.name, sport_ma_order, base=1, default=100))

    return cands


def deduplicate(channels: list[Channel]) -> list[Channel]:
    channels_sorted = sorted(channels, key=lambda c: (c.priority, len(c.name)))
    out: list[Channel] = []
    seen_per_group: dict[tuple[str, str], int] = {}
    for ch in channels_sorted:
        k = (ch.group, norm_key(ch.name))
        max_keep = 2 if ch.group == GROUP_MA and "2m" in ch.name.lower() else 1
        cnt = seen_per_group.get(k, 0)
        if cnt < max_keep:
            seen_per_group[k] = cnt + 1
            out.append(ch)
    return out


def write_m3u(path: Path, channels: list[Channel]) -> None:
    lines = [f'#EXTM3U x-tvg-url="{EPG_URLS}"']
    for ch in channels:
        attrs = []
        if ch.tvg_id:
            attrs.append(f'tvg-id="{ch.tvg_id}"')
        if ch.logo:
            attrs.append(f'tvg-logo="{ch.logo}"')
        attrs.append(f'group-title="{ch.group}"')
        lines.append(f'#EXTINF:-1 {" ".join(attrs)},{ch.name}')
        if ch.ua:
            lines.append(f"#EXTVLCOPT:http-user-agent={ch.ua}")
        if ch.ref:
            lines.append(f"#EXTVLCOPT:http-referrer={ch.ref}")
        lines.append(ch.url)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> int:
    print("1/3 Descargando fuentes IPTV públicas...")
    parsed: dict[str, list[Channel]] = {}
    with ThreadPoolExecutor(max_workers=len(SOURCES)) as ex:
        futs = {k: ex.submit(fetch_text, u) for k, u in SOURCES.items()}
        for k, fut in futs.items():
            try:
                parsed[k] = parse_m3u(fut.result())
            except Exception as e:
                print(f"  [WARN] {k}: {e}")
                parsed[k] = []

    candidates = build_candidates(parsed)
    print(f"2/3 Verificando {len(candidates)} streams en paralelo...")

    verified: list[Channel] = []
    with ThreadPoolExecutor(max_workers=40) as ex:
        for ch, ok in ex.map(verify_stream, candidates):
            if ok:
                verified.append(ch)

    clean = deduplicate(verified)
    group_rank = {g: idx for idx, g in enumerate(GROUP_ORDER)}
    clean.sort(key=lambda c: (group_rank.get(c.group, 99), c.priority, c.name.lower()))

    print(f"3/3 Escribiendo lista principal ({len(clean)} canales activos y deduplicados)...")
    write_m3u(BASE_DIR / "iptv_familia.m3u8", clean)

    counts = Counter(c.group for c in clean)
    print("\nResumen final (5 grupos):")
    for g in GROUP_ORDER:
        print(f"  {g}: {counts[g]} canales")
    return 0


if __name__ == "__main__":
    sys.exit(main())
