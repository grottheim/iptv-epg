"""Världsmästerskap i ishockey (JVM, VM, dam-VM) för swe.py: spelschema och matchning av kanaler.

Spelschemat läses från turneringens sidor på engelska Wikipedia (IIHF:s egen sida släpper inte in servern).
Lagen är länder, som står på olika språk i strömmarnas namn och tablåerna; se NATIONS.
"""
import html
import json
import re
import urllib.parse
import urllib.request
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import nhl
from epgcommon import UA
from nhl import archive_days, clean, dates_in

SE_TZ, US_TZ = ZoneInfo("Europe/Stockholm"), ZoneInfo("America/New_York")
BEFORE_MIN, AFTER_MIN = 75, 20                  # programmets start får ligga så nära matchstarten
SUBPAGES = ("", " Group A", " Group B", " playoff round", " final")

# Landskod -> (svenskt namn, namn på andra språk i versaler utan accenter).
NATIONS = {
    "SWE": ("Sverige", "SWEDEN SUEDE RUOTSI SCHWEDEN SVERIGE"),
    "FIN": ("Finland", "FINLAND FINLANDE SUOMI FINNLAND"),
    "CAN": ("Kanada", "CANADA KANADA"),
    "USA": ("USA", "USA UNITED_STATES ETATS_UNIS YHDYSVALLAT"),
    "CZE": ("Tjeckien", "CZECHIA CZECH_REPUBLIC TJECKIEN TCHEQUIE TSJEKKIA TJEKKIET TSEKKI TSCHECHIEN"),
    "SVK": ("Slovakien", "SLOVAKIA SLOVAKIEN SLOVAQUIE SLOVAKIET SLOWAKEI"),
    "SUI": ("Schweiz", "SWITZERLAND SCHWEIZ SUISSE SVEITS SVEITSI"),
    "GER": ("Tyskland", "GERMANY TYSKLAND ALLEMAGNE SAKSA DEUTSCHLAND"),
    "LAT": ("Lettland", "LATVIA LETTLAND LETTONIE LETLAND"),
    "DEN": ("Danmark", "DENMARK DANMARK DANEMARK TANSKA DANEMARK"),
    "NOR": ("Norge", "NORWAY NORGE NORVEGE NORJA NORWEGEN"),
    "AUT": ("Österrike", "AUSTRIA OSTERRIKE AUTRICHE OSTERRIKE OSTRIG ITAVALTA OSTERREICH"),
    "KAZ": ("Kazakstan", "KAZAKHSTAN KAZAKSTAN KASAKHSTAN KASAKSTAN"),
    "SLO": ("Slovenien", "SLOVENIA SLOVENIEN SLOVENIE SLOWENIEN"),
    "HUN": ("Ungern", "HUNGARY UNGERN HONGRIE UNGARN UNKARI"),
    "GBR": ("Storbritannien", "GREAT_BRITAIN STORBRITANNIEN GRANDE_BRETAGNE STORBRITANNIA ISO_BRITANNIA"),
    "FRA": ("Frankrike", "FRANCE FRANKRIKE FRANKRIG RANSKA FRANKREICH"),
    "ITA": ("Italien", "ITALY ITALIEN ITALIE ITALIA"),
    "POL": ("Polen", "POLAND POLEN POLOGNE PUOLA"),
    "JPN": ("Japan", "JAPAN JAPON JAPANI"),
    "UKR": ("Ukraina", "UKRAINE UKRAINA"),
    "BLR": ("Belarus", "BELARUS VITRYSSLAND"),
    "RUS": ("Ryssland", "RUSSIA RYSSLAND RUSSIE RUSSLAND VENAJA"),
}
WORDS = {code: [f' {w.replace("_", " ")} ' for w in names.split()] for code, (_, names) in NATIONS.items()}

JUNIOR = r"JUNIORS?|JVM|U ?20|U ?18"
WOMEN = r"WOMENS?|WOMEN S|DAM|DAMER|DAMERNAS|DAMKRONORNA|FEMININ|FEMININE|KVINNER|KVINDER|NAISTEN"
WORLDS = (r"IIHF\b.*\bWORLD|WORLD\b.*\bIIHF|HOCKEY\b.{0,30}\b(VM|WORLD CHAMPIONSHIPS?)|VM\b.{0,30}\bI?S?HOCKEY|"
          r"HOCKEYVM|WORLD\b.{0,30}\bHOCKEY|(CHAMPIONNAT|MONDIAL)\b.{0,30}\bHOCKEY")
# Andra sporter där länder möts; kategorin räknas inte, för JVM ligger ibland i "CA| SOCCER PPV".
OTHER_SPORT = re.compile(r"\b(FOTBOLL|FOOTBALL|SOCCER|HANDBO?LL|HANDBALL|BASKET|BASKETBALL|VOLLEYBO?LL|VOLLEYBALL|"
                         r"INNEBANDY|FLOORBALL|BANDY|CURLING|TENNIS|RUGBY|CRICKET|UEFA|FIFA|FUTSAL|ESPORTS?|BEACH|"
                         r"INLINE|FIELD HOCKEY|LANDHOCKEY)\b")
ROUND = re.compile(r"\b(KVARTSFINAL|SEMIFINAL|FINAL|BRONSMATCH|QUARTER ?FINALS?|SEMI ?FINALS?|GOLD MEDAL|BRONZE MEDAL|"
                   r"QUART DE FINALE|DEMI FINALE|FINALE|MEDAILLE)\b")
ROUND_NAMES = ((r"QUARTER", "Kvartsfinal"), (r"SEMI", "Semifinal"), (r"BRONZE|THIRD", "Bronsmatch"),
               (r"RELEGATION", "Nedflyttningsmatch"), (r"FINAL|GOLD", "Final"))


def level(text):
    """Vilken turnering texten gäller: "jvm" (U20), "u18", "dam" eller "" om det inte framgår."""
    t = clean(fold(text))
    if re.search(r"\bU ?18\b", t):
        return "u18"
    if re.search(rf"\b({WOMEN})\b", t):
        return "dam"
    return "jvm" if re.search(rf"\b({JUNIOR})\b", t) else ""


def fold(text):
    """Bokstäver som clean() annars tappar."""
    return (text or "").translate(str.maketrans({"ø": "o", "Ø": "O", "æ": "ae", "Æ": "AE", "ß": "ss"}))


def nations_in(text):
    flat = clean(fold(text))
    return {c for c, ws in WORDS.items() if any(w in flat for w in ws)}


# ---------- spelschema ----------

def pages(titles):
    q = urllib.parse.urlencode({"action": "query", "prop": "revisions", "rvprop": "content", "rvslots": "main",
                                "format": "json", "formatversion": "2", "titles": "|".join(titles)})
    req = urllib.request.Request(f"https://en.wikipedia.org/w/api.php?{q}", headers={"User-Agent": UA})
    with urllib.request.urlopen(req, timeout=40) as r:
        data = json.load(r)
    found = {p["title"]: p["revisions"][0]["slots"]["main"]["content"]
             for p in data["query"]["pages"] if p.get("revisions")}
    return [found[t] for t in titles if t in found]


def plain(text):
    text = re.sub(r"<!--.*?-->|<ref.*?(?:/>|</ref>)", "", html.unescape(text), flags=re.S)
    return " ".join(re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", text).split())


def utc_offset(text):
    """Tidszonen i "All times are local (… UTC−6)", eller None."""
    m = re.search(r"All times are[^\n]*?\bUTC\s*([+\-\u2212\u2013])\s*(\d{1,2})(?::(\d\d))?", text)
    if not m:
        return None
    delta = timedelta(hours=int(m[2]), minutes=int(m[3] or 0))
    return timezone(delta if m[1] == "+" else -delta)


def when(date, clock, tz):
    t = re.search(r"(\d{1,2}):(\d\d)\s*([ap])?", clock, re.I)
    d = next((datetime.strptime(m[0], fmt) for rx, fmt in ((r"[A-Z][a-z]+ \d{1,2}, \d{4}", "%B %d, %Y"),
                                                            (r"\d{1,2} [A-Z][a-z]+ \d{4}", "%d %B %Y"))
              if (m := re.search(rx, date))), None)
    if not (t and d):
        return None
    hour = int(t[1])
    if t[3]:
        hour = hour % 12 + (12 if t[3].lower() == "p" else 0)
    return d.replace(hour=hour, minute=int(t[2]), tzinfo=tz).astimezone(timezone.utc)


def parse(texts):
    """Matcherna i turneringens wikitexter. Slutspelsmatcher utan klara lag får bara rondens namn."""
    default = next((tz for t in texts if (tz := utc_offset(t))), None)
    games, seen = [], set()
    for text in texts:
        tz = utc_offset(text) or default
        parts = re.split(r"\{\{\s*ice ?hockey ?box\b", text, flags=re.I)
        if len(parts) > 1 and tz is None:
            raise RuntimeError("tidszonen saknas på turneringens sida")
        page, heading = [], ""
        for before, box in zip(parts, parts[1:]):
            heads = re.findall(r"^=+\s*(.*?)\s*=+\s*$", before, re.M)
            heading = heads[-1] if heads else heading
            f = {k.lower(): v for k, v in re.findall(r"^\s*\|\s*(date|time|team1|team2|stadium)\s*=[ \t]*(.*)$", box, re.M)}
            start = when(plain(f.get("date", "")), plain(f.get("time", "")), tz)
            if not start:
                continue
            codes = [m[1] if (m := re.search(r"\{\{\s*ih\w*(?:-rt)?\s*\|\s*([A-Z]{3})\b", f.get(k, ""))) else ""
                     for k in ("team1", "team2")]
            names = [NATIONS[c][0] if c in NATIONS else c for c in codes]
            rnd = next((n for rx, n in ROUND_NAMES if re.search(rx, heading.upper())), "")
            known = all(codes)
            page.append({"start": start.isoformat(), "home": names[0], "away": names[1],
                         "codes": codes if known else [], "round": rnd, "city": "",
                         "venue": plain(f.get("stadium", "")).split(",")[0],
                         "title": f"{names[0]} - {names[1]}" if known else rnd or "Lagen är inte klara"})
        games += [g for g in page if (g["start"], g["title"]) not in seen]
        seen |= {(g["start"], g["title"]) for g in page}
    return games


def schedule(league):
    # JVM spelas över nyår och heter efter året då det slutar.
    year = (datetime.now(timezone.utc) + timedelta(days=150 if league["level"] == "jvm" else 0)).year
    title = league["wiki"].format(year=year)
    return parse(pages([title + s for s in SUBPAGES]))


# ---------- kanaler ----------

def near(name, start):
    """Stämmer datumet (måste finnas) och klockslaget (om det har känd tidszon) i strömmens namn?"""
    m = re.search(r"(\d{4}-\d\d-\d\d)T(\d\d:\d\d)\S*Z", name)
    if m:
        return abs(datetime.fromisoformat(f"{m[1]}T{m[2]}+00:00") - start) <= timedelta(minutes=90)
    allowed = {(d.month, d.day) for d in (start, start.astimezone(SE_TZ), start.astimezone(US_TZ))}
    if not dates_in(name) & allowed:
        return False
    m = re.search(r"(\d{1,2}):(\d\d)(?::\d\d)?\s*([AP]M)?\s*(CES?T|E[SD]?T)\b", name.upper())
    if m:                                        # "GMT" i namnen är ofta fel och används inte
        hour = int(m[1]) % 12 + (12 if m[3] == "PM" else 0) if m[3] else int(m[1])
        local = start.astimezone(SE_TZ if m[4].startswith("C") else US_TZ)
        diff = abs(hour * 60 + int(m[2]) - local.hour * 60 - local.minute)
        return min(diff, 1440 - diff) <= 90
    return True


def carries(name, g, league):
    """Är strömmen den här matchen? Båda länderna, rätt tid, och ingen annan sport eller turnering."""
    if not g["codes"] or re.match(r"\s*(END|ENDED)\b", name, re.I) or "NO EVENT" in name.upper():
        return False
    if OTHER_SPORT.search(re.sub(r"\b[A-Z]{2}: SOCCER PPV", "", name.upper())):
        return False
    return (set(g["codes"]) <= nations_in(name) and level(name) in ("", league["level"])
            and near(name, datetime.fromisoformat(g["start"])))


def shows(text, heading, g, league, alone):
    """Är programmet den här matchen? `heading` är titeln utan beskrivning (där står ofta värdlandet)."""
    t = clean(fold(text))
    if not (re.search(WORLDS, t) or re.search(r"\bJVM\b|\bJUNIOR VM\b", t)) or level(text) != league["level"]:
        return False
    if g["codes"] and set(g["codes"]) <= nations_in(text):
        return True
    # "Kvartsfinal" utan lag: bara om ingen annan match i turneringen börjar samtidigt.
    return alone and bool(g["round"]) and len(nations_in(heading)) < 2 and bool(ROUND.search(clean(fold(heading))))


def tv_for(g, league, games, streams, cats, tv, epg, limit):
    """Tv-kanaler vars tablå visar matchen: svenska först, sedan TSN, NHL Network, RDS …"""
    start = datetime.fromisoformat(g["start"])
    lo, hi = start - timedelta(minutes=BEFORE_MIN), start + timedelta(minutes=AFTER_MIN)
    alone = sum(abs(datetime.fromisoformat(o["start"]) - start) < timedelta(minutes=BEFORE_MIN) for o in games) == 1
    swedish = [s for eid, s in tv.items()
               if any(lo <= a <= hi and shows(f"{head} {text}", head, g, league, alone)
                      for a, _, text, head in epg.get(eid, []))]
    swedish.sort(key=lambda s: s.get("name", ""))
    cids = dict.fromkeys(c for c, text in nhl.epg_programmes_between(lo, hi) if shows(text, text, g, league, alone))
    abroad = nhl.streams_for_channels(cids, streams, cats)

    def rank(s):
        n = clean(s["name"])
        return next((i for i, w in enumerate((" TSN", " NHL NETWORK ", " RDS")) if w in n), 3), not archive_days(s), n
    abroad.sort(key=rank)
    out, tsn, seen = list(swedish), 0, set()
    for s in abroad:
        key = nhl.name_key(s)
        tsn += " TSN" in clean(s["name"])
        if key in seen or (" TSN" in clean(s["name"]) and tsn > 2):   # TSN1–5 sänder samma bild
            continue
        seen.add(key)
        out.append(s)
    return out[:limit]
