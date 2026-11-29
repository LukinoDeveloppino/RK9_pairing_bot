#!/usr/bin/env python3
"""
Lettura dei pairing di un torneo RK9 (rk9.gg). Solo pagine pubbliche, nessun login.

  /pairings/<id>                pagina principale: titolo, data, divisioni e round pubblicati
  /pairings/<id>?pod=P&rnd=N    solo i tavoli del round N della divisione P (0 Junior, 1 Senior, 2 Masters).
                                Se il round non è ancora uscito risponde 200 con corpo VUOTO: interrogarla
                                di continuo costa praticamente nulla.
  /roster/<id>                  iscritti: nome, cognome, nazione, divisione (disponibile già prima del torneo)

Uso da terminale (storico avversari di un giocatore):
  python rk9.py <link-o-id-torneo> "Nome Cognome [IT]"
"""
from __future__ import annotations

import html as htmllib
import re
import sys
import time
import unicodedata
from dataclasses import dataclass, field
from datetime import datetime
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

BASE = "https://www.rk9.gg"
HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
        "(KHTML, like Gecko) Chrome/124.0 Safari/537.36"
    ),
    "Accept-Language": "en-GB,en;q=0.9",
}
# numerazione standard dei "pod" RK9 per i tornei TCG
DEFAULT_PODS = {"junior": 0, "senior": 1, "masters": 2}


# ----------------------------------------------------------------------------- modello

@dataclass(frozen=True)
class Player:
    name: str                      # "Nome Cognome" come su RK9, senza nazione
    country: str                   # "IT", oppure "" se assente
    record: tuple[int, int, int] | None   # (vinte, perse, pareggi)
    result: str                    # "W" / "L" / "T", "" se il round è in corso
    dropped: bool = False

    @property
    def label(self) -> str:
        return f"{self.name} [{self.country}]" if self.country else self.name

    @property
    def record_str(self) -> str:
        return "-".join(map(str, self.record)) if self.record else "?"


@dataclass(frozen=True)
class Match:
    table: int                     # 0 = nessun tavolo (bye / sconfitta d'ufficio)
    p1: Player
    p2: Player | None


@dataclass
class Pod:
    division: str                  # "Masters", "Senior", "Junior"
    rounds: int                    # round pubblicati finora


@dataclass
class TournamentInfo:
    tid: str
    title: str
    start: datetime | None         # data/ora di inizio, con fuso orario del torneo
    pods: dict[int, Pod] = field(default_factory=dict)


@dataclass(frozen=True)
class RosterEntry:
    name: str
    country: str
    division: str

    @property
    def label(self) -> str:
        return f"{self.name} [{self.country}]" if self.country else self.name


# ----------------------------------------------------------------------------- nomi

def norm(text: str) -> str:
    """Normalizza un nome per il confronto: niente accenti, minuscolo, solo lettere/cifre/spazi."""
    t = unicodedata.normalize("NFKD", text)
    t = "".join(c for c in t if not unicodedata.combining(c)).casefold()
    t = re.sub(r"[^\w]+", " ", t)
    return re.sub(r"\s+", " ", t).strip()


_COUNTRY_TAIL = re.compile(r"\s*[\[(]\s*([A-Za-z]{2})\s*[\])]\s*$")


def split_name_country(text: str) -> tuple[str, str]:
    """'Mario Rossi [IT]' -> ('Mario Rossi', 'IT');  'Mario Rossi' -> ('Mario Rossi', '')."""
    text = re.sub(r"\s+", " ", text).strip()
    m = _COUNTRY_TAIL.search(text)
    if m:
        return text[: m.start()].strip(), m.group(1).upper()
    return text, ""


def same_player(p_name: str, p_country: str, name: str, country: str) -> bool:
    """Stesse parole (in qualsiasi ordine, senza accenti/maiuscole); la nazione conta solo se
    c'è da entrambe le parti (nei pairing a volte manca)."""
    if sorted(norm(p_name).split()) != sorted(norm(name).split()):
        return False
    return not country or not p_country or p_country.upper() == country.upper()


# ----------------------------------------------------------------------------- id torneo

_ID_IN_URL = re.compile(r"rk9\.gg/(?:pairings|tournament|roster|standings)/([A-Za-z0-9_-]{6,})", re.I)
# id nudo tipo "LA001-jHlXupaysix7HO": lettere+cifre, trattino, codice (un cognome col trattino non ha cifre)
_BARE_ID = re.compile(r"(?<![\w/.-])([A-Za-z]{1,10}\d+-[A-Za-z0-9]{8,})(?![\w/-])")


def find_tournament_id(text: str) -> tuple[str, str] | None:
    """Cerca un id torneo RK9 nel testo (link o id nudo). Ritorna (id, testo rimanente)."""
    m = _ID_IN_URL.search(text) or _BARE_ID.search(text)
    if not m:
        return None
    # togli l'intero link (con eventuali ?query) dal testo
    start = text.rfind(" ", 0, m.start()) + 1
    end = m.end()
    while end < len(text) and not text[end].isspace():
        end += 1
    rest = (text[:start] + " " + text[end:]).strip()
    rest = re.sub(r"^[\s\-–—:|,;]+", "", rest)  # "link - Nome Cognome" -> "Nome Cognome"
    return m.group(1), rest


# ----------------------------------------------------------------------------- parsing round

_ROW_SPLIT = re.compile(r'<div class="row row-cols-3 match')
_CELL = re.compile(r'<div id="cell-[\d-]+-([123])" class="([^"]*)">(.*?)</div>', re.S)
_NAME = re.compile(r'<span class="name">(.*?)</span>', re.S)
_RECORD = re.compile(r"\((\d+)-(\d+)-(\d+)\)")
# il numero può avere decorazioni attorno, es. "&#9733; 319" o "&#9733; 1317 &#9733;" (tavoli con la stella)
_TABLE = re.compile(r'class="tablenumber[^"]*">(.*?)</span>', re.S)


def _text(fragment: str) -> str:
    t = re.sub(r"<[^>]+>", " ", fragment)
    return re.sub(r"\s+", " ", htmllib.unescape(t)).strip()


def _player(classes: str, body: str) -> Player | None:
    m = _NAME.search(body)
    if not m:
        return None
    name, country = split_name_country(_text(m.group(1)))
    if not name:
        return None
    rec = _RECORD.search(body[m.end():])
    cls = classes.split()
    result = "W" if "winner" in cls else "L" if "loser" in cls else "T" if "tie" in cls else ""
    return Player(
        name=name,
        country=country,
        record=tuple(int(x) for x in rec.groups()) if rec else None,
        result=result,
        dropped="dropped" in cls,
    )


def parse_round(html: str) -> list[Match]:
    """Frammento HTML di un round (?pod=P&rnd=N) -> lista dei tavoli."""
    matches = []
    for chunk in _ROW_SPLIT.split(html)[1:]:
        p1 = p2 = None
        table = 0
        for which, classes, body in _CELL.findall(chunk):
            if which == "1":
                p1 = _player(classes, body)
            elif which == "2":
                p2 = _player(classes, body)
            else:
                t = _TABLE.search(body)
                num = re.search(r"\d+", _text(t.group(1))) if t else None
                table = int(num.group()) if num else 0
        if p1 is None and p2 is not None:
            p1, p2 = p2, None
        if p1 is not None:
            matches.append(Match(table, p1, p2))
    return matches


def find_player(matches: list[Match], name: str, country: str = "") -> tuple[Match, Player, Player | None] | None:
    """Trova il tavolo di un giocatore. Ritorna (tavolo, giocatore, avversario o None)."""
    for m in matches:
        if same_player(m.p1.name, m.p1.country, name, country):
            return m, m.p1, m.p2
        if m.p2 and same_player(m.p2.name, m.p2.country, name, country):
            return m, m.p2, m.p1
    return None


# ----------------------------------------------------------------------------- parsing pagine

_DATE = re.compile(r"([A-Z][a-z]+ \d{1,2}, \d{4}) at (\d{1,2}:\d{2})")
_TZ = re.compile(r"Time zone:\s*([A-Za-z_]+(?:/[A-Za-z_+-]+)*)")
_POD_TAB = re.compile(r"^#P(\d+)$")
_ROUND_TAB = re.compile(r"^#P(\d+)R(\d+)$")


def parse_info(tid: str, html: str) -> TournamentInfo:
    soup = BeautifulSoup(html, "html.parser")
    title_el = soup.select_one("h4")
    title = title_el.get_text(" ", strip=True) if title_el else tid

    start = None
    h5 = soup.select_one("h5")
    if h5:
        txt = h5.get_text(" ", strip=True)
        d, z = _DATE.search(txt), _TZ.search(txt)
        if d:
            try:
                start = datetime.strptime(f"{d.group(1)} {d.group(2)}", "%B %d, %Y %H:%M")
                start = start.replace(tzinfo=ZoneInfo(z.group(1)) if z else ZoneInfo("UTC"))
            except (ValueError, KeyError):
                start = None

    pods: dict[int, Pod] = {}
    for a in soup.select('a[data-toggle="tab"]'):
        href = a.get("href", "")
        if m := _POD_TAB.match(href):
            label = a.get_text(" ", strip=True)
            division = re.split(r"\s+in\s+round\b", label, flags=re.I)[0].strip()
            pods.setdefault(int(m.group(1)), Pod(division, 0)).division = division
        elif m := _ROUND_TAB.match(href):
            pod = pods.setdefault(int(m.group(1)), Pod("", 0))
            pod.rounds = max(pod.rounds, int(m.group(2)))
    return TournamentInfo(tid, title, start, pods)


_TH = re.compile(r"<th\b[^>]*>(.*?)</th>", re.S)
_TR = re.compile(r"<tr\b[^>]*>(.*?)</tr>", re.S)
_TD = re.compile(r"<td\b[^>]*>(.*?)</td>", re.S)


def parse_roster(html: str) -> list[RosterEntry]:
    # regex e non BeautifulSoup: la pagina di un International pesa ~6 MB (bs4 ci mette 4 s)
    start = html.find("<table")
    if start < 0:
        return []
    table = html[start: html.find("</table>", start)]
    heads = [norm(_text(h)) for h in _TH.findall(table)]

    def col(*names: str) -> int | None:
        for n in names:
            if n in heads:
                return heads.index(n)
        return None

    i_first, i_last = col("first name"), col("last name")
    i_country, i_div = col("country"), col("division")
    if i_first is None or i_last is None:
        return []
    out = []
    for tr in _TR.findall(table):
        tds = [_text(td) for td in _TD.findall(tr)]
        if len(tds) <= max(i_first, i_last):
            continue
        name = re.sub(r"\s+", " ", f"{tds[i_first]} {tds[i_last]}").strip()
        country = tds[i_country].upper() if i_country is not None and i_country < len(tds) else ""
        division = tds[i_div] if i_div is not None and i_div < len(tds) else ""
        if name:
            out.append(RosterEntry(name, country, division))
    return out


def pod_for_division(division: str, info: TournamentInfo | None) -> int | None:
    key = norm(division)[:3]
    if not key:
        return None
    if info:
        for num, pod in info.pods.items():
            if norm(pod.division)[:3] == key:
                return num
    return next((v for k, v in DEFAULT_PODS.items() if k.startswith(key)), None)


# ----------------------------------------------------------------------------- client HTTP

class RK9:
    """Client RK9 con cache dei round già conclusi (non cambiano più)."""

    def __init__(self, timeout: float = 20):
        self.s = requests.Session()
        self.s.headers.update(HEADERS)
        self.timeout = timeout
        self._cache: dict[tuple[str, int, int], list[Match]] = {}

    def _get(self, url: str, retries: int = 2) -> str:
        last: Exception | None = None
        for attempt in range(retries + 1):
            try:
                r = self.s.get(url, timeout=self.timeout)
                if r.status_code == 200:
                    return r.text
                last = RuntimeError(f"HTTP {r.status_code}")
                if r.status_code < 500 and r.status_code != 429:
                    break
            except requests.RequestException as e:
                last = e
            if attempt < retries:
                time.sleep(1.5 * (attempt + 1))
        raise RuntimeError(f"{url}: {last}")

    def info(self, tid: str) -> TournamentInfo:
        return parse_info(tid, self._get(f"{BASE}/pairings/{tid}"))

    def roster(self, tid: str) -> list[RosterEntry]:
        return parse_roster(self._get(f"{BASE}/roster/{tid}"))

    def round(self, tid: str, pod: int, rnd: int, final: bool = False) -> list[Match] | None:
        """Tavoli del round, oppure None se non è ancora pubblicato.
        final=True: il round è concluso, si può usare/riempire la cache."""
        key = (tid, pod, rnd)
        if final and key in self._cache:
            return self._cache[key]
        body = self._get(f"{BASE}/pairings/{tid}?pod={pod}&rnd={rnd}")
        if not body.strip():
            return None
        matches = parse_round(body)
        if not matches:
            return None
        if final:
            if len(self._cache) > 80:
                self._cache.pop(next(iter(self._cache)))
            self._cache[key] = matches
        return matches


# ----------------------------------------------------------------------------- CLI

def main(argv: list[str]) -> int:
    if len(argv) < 3:
        print(__doc__.strip().splitlines()[-1].strip())
        return 2
    found = find_tournament_id(argv[1])
    if not found:
        print("Link/id torneo RK9 non riconosciuto")
        return 2
    tid = found[0]
    name, country = split_name_country(argv[2])
    rk9 = RK9()
    info = rk9.info(tid)
    print(f"{info.title}  ({tid})")
    pods = sorted(info.pods.items())
    for num, pod in pods:
        last = pod.rounds
        rows = []
        for r in range(1, last + 1):
            matches = rk9.round(tid, num, r, final=r < last) or []
            rows.append((r, find_player(matches, name, country)))
        if not any(hit for _, hit in rows):
            continue
        print(f"\n{pod.division}:")
        for r, hit in rows:
            if not hit:
                print(f"  R{r:>2}  -")
                continue
            m, me, opp = hit
            vs = f"{opp.label} ({opp.record_str})" if opp else "nessun avversario"
            print(f"  R{r:>2}  tav.{m.table or '-':>4}  {me.result or '?'}  vs {vs}")
        return 0
    print(f"'{argv[2]}' non trovato nei pairing")
    return 1


if __name__ == "__main__":
    sys.exit(main(sys.argv))
