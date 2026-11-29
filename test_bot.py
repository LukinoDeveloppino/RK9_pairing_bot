"""Test senza rete: HTML sintetico con la stessa struttura di RK9, Telegram e RK9 finti.

    python -m unittest -v
"""
from __future__ import annotations

import subprocess
import tempfile
import unittest
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

import rk9
from bot import Bot
from rk9 import Pod, TournamentInfo
from store import FileStore, GitBranchStore

TID = "XX001-abcdefghij"
START = datetime(2027, 2, 20, 9, 0, tzinfo=ZoneInfo("Europe/London"))
T0 = START.timestamp() + 3600  # un'ora dopo l'inizio


# ----------------------------------------------------------------------------- HTML finto

def cell(pod, rnd, idx, side, player, cls=""):
    if player is None:
        return f'<div id="cell-{pod}-{rnd}-{idx}-{side}" class="col-5 text-center player player{side}     "></div>'
    first, last, cc, rec = player
    pts = rec[0] * 3 + rec[2]
    return (
        f'<div id="cell-{pod}-{rnd}-{idx}-{side}" class="col-5 text-center player player{side} {cls}  ">'
        f'<span class="name">{first}<br> {last} [{cc}]<br></span> ({rec[0]}-{rec[1]}-{rec[2]}) {pts} pts <br></div>'
    )


def round_html(pod, rnd, tables):
    """tables: lista di (tavolo, p1, p2, esito) con p=(nome, cognome, nazione, record), esito '1','2','T' o ''."""
    out = []
    for i, (table, p1, p2, res) in enumerate(tables):
        c1 = {"1": "winner", "2": "loser", "T": "tie"}.get(res, "")
        c2 = {"1": "loser", "2": "winner", "T": "tie"}.get(res, "")
        mid = (
            f'<div id="cell-{pod}-{rnd}-{table}-3" class="col-2 text-center  "> Table<br>'
            f'<span class="tablenumber "> {table} </span><br></div>'
            if table else f'<div id="cell-{pod}-{rnd}-0-3" class="col-2 text-center  "></div>'
        )
        out.append(
            '<div class="row row-cols-3 match no-gutter complete">'
            + cell(pod, rnd, table, 1, p1, c1) + mid + cell(pod, rnd, table, 2, p2, c2)
            + "</div>"
        )
    return "".join(out)


MARIO = ("Mario", "Rossi", "IT", (0, 0, 0))
LUIGI = ("Luigi", "Verdi", "IT", (0, 0, 0))
ANNA = ("Anna", "Bianchi", "FR", (0, 0, 0))
PIERRE = ("Pierre", "Dupont", "FR", (0, 0, 0))


class FakeRK9:
    def __init__(self):
        self.rounds: dict[tuple[int, int], list] = {}
        self.calls = 0
        self.start = START
        self.roster_entries = [
            rk9.RosterEntry("Mario Rossi", "IT", "Masters"),
            rk9.RosterEntry("Luigi Verdi", "IT", "Masters"),
            rk9.RosterEntry("Anna Bianchi", "FR", "Masters"),
            rk9.RosterEntry("Anna Bianchi", "US", "Masters"),
            rk9.RosterEntry("Pierre Dupont", "FR", "Masters"),
        ]

    def publish(self, pod, rnd, tables):
        self.rounds[(pod, rnd)] = rk9.parse_round(round_html(pod, rnd, tables))

    def info(self, tid):
        if tid != TID:
            raise RuntimeError("HTTP 500")
        published = [r for (p, r) in self.rounds if p == 2]
        return TournamentInfo(tid, "Test International Championships", self.start,
                              {2: Pod("Masters", max(published, default=0))})

    def roster(self, tid):
        return list(self.roster_entries)

    def round(self, tid, pod, rnd, final=False):
        self.calls += 1
        return self.rounds.get((pod, rnd))


class FakeTelegram:
    def __init__(self):
        self.sent: list[tuple[int, str]] = []
        self.inbox: list[dict] = []
        self.blocked: set[int] = set()
        self._id = 0

    def say(self, chat, text):
        self._id += 1
        self.inbox.append({"update_id": self._id,
                           "message": {"chat": {"id": chat, "type": "private"}, "text": text}})

    def updates(self, offset, timeout):
        out = [u for u in self.inbox if u["update_id"] >= offset]
        self.inbox = []
        return out

    def send(self, chat, text):
        if chat in self.blocked:
            return "blocked"
        self.sent.append((chat, text))
        return "ok"

    def last(self, chat=None):
        msgs = [t for c, t in self.sent if chat is None or c == chat]
        return msgs[-1] if msgs else ""


class MemStore:
    def __init__(self, data=None):
        self.data = data or {}
        self.saves = 0

    def load(self):
        return dict(self.data)

    def save(self, data):
        self.saves += 1
        self.data = data


class Clock:
    def __init__(self, t):
        self.t = t

    def __call__(self):
        return self.t


def make_bot(rk=None, tg=None, store=None, t=T0):
    rk, tg, clock = rk or FakeRK9(), tg or FakeTelegram(), Clock(t)
    bot = Bot(tg, rk, store or MemStore(), poll_sec=20, clock=clock, mono=clock)
    return bot, rk, tg, clock


def chat_with(bot, tg, chat, *texts):
    for t in texts:
        tg.say(chat, t)
        for u in tg.updates(0, 0):
            bot.state["offset"] = u["update_id"] + 1
            bot.handle(u)


def advance(bot, clock, seconds):
    clock.t += seconds
    bot.tick()


# ----------------------------------------------------------------------------- parser

class ParserTest(unittest.TestCase):
    def test_parse_round(self):
        html = round_html(2, 3, [
            (12, MARIO, LUIGI, "1"),
            (13, ANNA, PIERRE, "T"),
            (0, ("Solo", "Soletto", "DE", (2, 0, 0)), None, ""),
        ])
        ms = rk9.parse_round(html)
        self.assertEqual(len(ms), 3)
        self.assertEqual(ms[0].table, 12)
        self.assertEqual(ms[0].p1.label, "Mario Rossi [IT]")
        self.assertEqual((ms[0].p1.result, ms[0].p2.result), ("W", "L"))
        self.assertEqual(ms[1].p1.result, "T")
        self.assertEqual((ms[2].table, ms[2].p2), (0, None))
        hit = rk9.find_player(ms, "luigi VERDI")
        self.assertEqual(hit[2].name, "Mario Rossi")

    def test_empty_round(self):
        self.assertEqual(rk9.parse_round(""), [])

    def test_real_rk9_rows_star_table_and_bye(self):
        # righe copiate da RK9 (Stuttgart 2026, Masters): tavoli con la stella e bye del top cut
        html = (
            '<div class="row row-cols-3 match no-gutter complete"><div id="cell-2-1-319-1" class="col-5 text-center player player1 loser "><span class="name">Kay<br> Schaarschmidt [DE]<br></span> (0-1-0) 0 pts <br></div>'
            '<div id="cell-2-1-319-3" class="col-2 text-center "> Table<br><span class="tablenumber "> &#9733; 319 </span><br></div>'
            '<div id="cell-2-1-319-2" class="col-5 text-center player player2 winner "><span class="name">Hendrik<br> König [DE]<br></span> (1-0-0) 3 pts <br></div></div>'
            '<div class="row row-cols-3 match no-gutter complete"><div id="cell-2-1-1317-1" class="col-5 text-center player player1 loser "><span class="name">Margaux<br> Adam [FR]<br></span> (0-1-0) 0 pts <br></div>'
            '<div id="cell-2-1-1317-3" class="col-2 text-center "> Table<br><span class="tablenumber "> &#9733; 1317 &#9733; </span><br></div>'
            '<div id="cell-2-1-1317-2" class="col-5 text-center player player2 winner "><span class="name">Philipp<br> Knapp [DE]<br></span> (1-0-0) 3 pts <br></div></div>'
            '<div class="row row-cols-3 match no-gutter complete"><div id="cell-2-15-0-1" class="col-5 text-center player player1 winner    "><span class="name">Alberto<br> Conti [IT]<br></span> (12-1-2) <br></div>'
            '<div id="cell-2-15-0-3" class="col-2 text-center  "></div><div id="cell-2-15-0-2" class="col-5 text-center player player2     "></div></div>'
        )
        ms = rk9.parse_round(html)
        self.assertEqual([m.table for m in ms], [319, 1317, 0])
        self.assertEqual((ms[2].p1.label, ms[2].p1.result, ms[2].p2), ("Alberto Conti [IT]", "W", None))

    def test_names(self):
        self.assertEqual(rk9.split_name_country("Mario Rossi [it]"), ("Mario Rossi", "IT"))
        self.assertEqual(rk9.split_name_country("  Mario   Rossi (IT) "), ("Mario Rossi", "IT"))
        self.assertTrue(rk9.same_player("Ignacio Oyarzún Alonzo", "CL", "ignacio oyarzun alonzo", ""))
        self.assertTrue(rk9.same_player("Rossi Mario", "IT", "Mario Rossi", "IT"))
        self.assertTrue(rk9.same_player("Pedro A.", "", "Pedro A.", "BR"))  # nazione assente nei pairing
        self.assertFalse(rk9.same_player("Mario Rossi", "IT", "Mario Rossi", "FR"))
        self.assertFalse(rk9.same_player("Mario Rossini", "IT", "Mario Rossi", ""))

    def test_tournament_id(self):
        f = rk9.find_tournament_id
        self.assertEqual(f("https://www.rk9.gg/pairings/LA001-jHlXupaysix7HO?pod=2 Mario Rossi [IT]"),
                         ("LA001-jHlXupaysix7HO", "Mario Rossi [IT]"))
        self.assertEqual(f("https://rk9.gg/tournament/WCS02wi0zpmUDdrwWkd1"), ("WCS02wi0zpmUDdrwWkd1", ""))
        self.assertEqual(f("LA001-jHlXupaysix7HO")[0], "LA001-jHlXupaysix7HO")
        self.assertEqual(f("https://www.rk9.gg/pairings/LA001-jHlXupaysix7HO - Calvin Connor")[1], "Calvin Connor")
        self.assertEqual(f("https://www.rk9.gg/pairings/LA001-jHlXupaysix7HO\nCalvin Connor")[1], "Calvin Connor")
        self.assertIsNone(f("Maria Rossi-Bianchi"))
        self.assertIsNone(f("ciao"))

    def test_parse_info(self):
        html = (
            '<h4 class="mb-0">2027 Test Pokémon TCG International Championships</h4>'
            '<h5 class="my-0 px-3">February 20, 2027 at 09:00<br><small><span class="badge">'
            'Time zone: Europe/London +00</span></small></h5>'
            '<a class="nav-link" data-toggle="tab" href="#P2">Masters in Round 2</a>'
            '<a class="nav-link" data-toggle="tab" href="#P2R1">R1</a>'
            '<a class="nav-link" data-toggle="tab" href="#P2R2">R2</a>'
            '<a class="nav-link" data-toggle="tab" href="#P2-standings">Standings</a>'
        )
        info = rk9.parse_info("X", html)
        self.assertEqual(info.title, "2027 Test Pokémon TCG International Championships")
        self.assertEqual(info.start, START)
        self.assertEqual((info.pods[2].division, info.pods[2].rounds), ("Masters", 2))

    def test_parse_roster(self):
        html = (
            "<table><thead><tr><th>Player ID</th><th>First name</th><th>Last name</th>"
            "<th>Country</th><th>Division</th></tr></thead><tbody>"
            "<tr><td>1....2</td><td>Mario</td><td>\n  Rossi \n</td><td>IT</td><td>Masters</td></tr>"
            "</tbody></table>"
        )
        self.assertEqual(rk9.parse_roster(html), [rk9.RosterEntry("Mario Rossi", "IT", "Masters")])
        self.assertEqual(rk9.pod_for_division("Masters", None), 2)


# ----------------------------------------------------------------------------- bot

class BotTest(unittest.TestCase):
    def subscribe_mario(self, bot, tg, chat=1):
        chat_with(bot, tg, chat, f"https://www.rk9.gg/pairings/{TID}", "mario rossi")

    def test_subscribe_and_new_round(self):
        bot, rk, tg, clock = make_bot()
        self.subscribe_mario(bot, tg)
        self.assertIn("Seguo <b>Mario Rossi [IT]</b> · Masters", tg.last())
        bot.tick()
        self.assertEqual(len(tg.sent), 2)  # nessun round ancora: nessun messaggio in più

        rk.publish(2, 1, [(7, LUIGI, MARIO, ""), (8, ANNA, PIERRE, "")])
        advance(bot, clock, 21)
        msg = tg.last()
        self.assertIn("Round 1", msg)
        self.assertIn("Tavolo 7", msg)
        self.assertIn("Luigi Verdi", msg)

        advance(bot, clock, 21)  # stesso round: niente doppioni
        self.assertEqual(tg.last(), msg)

    def test_correction_and_elimination(self):
        bot, rk, tg, clock = make_bot()
        self.subscribe_mario(bot, tg)
        rk.publish(2, 1, [(7, LUIGI, MARIO, "")])
        advance(bot, clock, 21)
        rk.publish(2, 1, [(9, ANNA, MARIO, "")])  # il TO corregge il round
        advance(bot, clock, 100)
        self.assertIn("Pairing aggiornato", tg.last())
        self.assertIn("Tavolo 9", tg.last())

        rk.publish(2, 2, [(1, LUIGI, ANNA, "")])  # Mario non c'è più
        advance(bot, clock, 21)
        self.assertIn("non compare", tg.last())
        self.assertFalse(bot.subs[0]["active"])

    def test_bye_message(self):
        bot, rk, tg, clock = make_bot()
        self.subscribe_mario(bot, tg)
        rk.publish(2, 1, [(0, ("Mario", "Rossi", "IT", (1, 0, 0)), None, "1"), (4, LUIGI, ANNA, "")])
        advance(bot, clock, 21)
        msg = tg.last()
        self.assertIn("Round 1", msg)
        self.assertIn("BYE", msg)
        self.assertIn("nessun tavolo", msg)
        self.assertIn("vinto a tavolino", msg)
        self.assertNotIn("Tavolo", msg)

    def test_catch_up_summary_then_latest(self):
        bot, rk, tg, clock = make_bot()
        self.subscribe_mario(bot, tg)
        n = len(tg.sent)
        for r, opp in ((1, LUIGI), (2, ANNA), (3, PIERRE)):
            rk.publish(2, r, [(r, MARIO, opp, "")])
        advance(bot, clock, 21)
        self.assertEqual(len(tg.sent), n + 2)  # un riepilogo dei round saltati + l'ultimo
        summary, latest = tg.sent[n][1], tg.sent[n + 1][1]
        self.assertIn("insieme al Round 3", summary)
        self.assertIn("R1 · tav. 1 ·", summary)
        self.assertIn("R2 · tav. 2 ·", summary)
        self.assertIn("🆕 <b>Round 3</b>", latest)
        advance(bot, clock, 21)
        self.assertEqual(len(tg.sent), n + 2)  # niente doppioni

    def test_top_cut_rounds_published_in_pairs_are_not_lost(self):
        # Stuttgart 2026: su RK9 il Round 15 (con i bye) è comparso solo insieme al 16, e il 17 insieme al 18
        bot, rk, tg, clock = make_bot()
        self.subscribe_mario(bot, tg)
        chat_with(bot, tg, 1, f"https://www.rk9.gg/pairings/{TID} - Luigi Verdi")
        rk.publish(2, 1, [(1, MARIO, ANNA, "1"), (2, LUIGI, PIERRE, "2")])
        advance(bot, clock, 21)

        n = len(tg.sent)
        rk.publish(2, 2, [(0, MARIO, None, "1"), (5, ANNA, PIERRE, "1")])  # Mario bye, Luigi fuori dal taglio
        rk.publish(2, 3, [(7, MARIO, PIERRE, "")])
        advance(bot, clock, 21)
        new = [t for _, t in tg.sent[n:]]
        self.assertEqual(len(new), 3, new)
        self.assertIn("R2 · ✅ BYE", new[0])
        self.assertIn("🆕 <b>Round 3</b>", new[1])
        self.assertIn("Tavolo 7", new[1])
        self.assertIn("Luigi Verdi</b> non compare nei pairing del <b>Round 2</b>", new[2])

        n = len(tg.sent)
        rk.publish(2, 3, [(7, MARIO, PIERRE, "2")])
        rk.publish(2, 4, [(3, MARIO, ANNA, "2")])  # semifinale persa...
        rk.publish(2, 5, [(1, ANNA, PIERRE, "")])  # ...e finale senza Mario, usciti insieme
        advance(bot, clock, 4000)
        new = [t for _, t in tg.sent[n:]]
        self.assertEqual(len(new), 2, new)
        self.assertIn("R4 · tav. 3 · ❌ Anna Bianchi [FR]", new[0])
        self.assertIn("Mario Rossi</b> non compare nei pairing del <b>Round 5</b>", new[1])

    def test_subscribe_mid_tournament_sends_current_round(self):
        bot, rk, tg, clock = make_bot()
        rk.publish(2, 1, [(5, MARIO, LUIGI, "")])
        self.subscribe_mario(bot, tg)
        self.assertIn("Round 1</b> (ultimo pubblicato)", tg.last())
        advance(bot, clock, 21)
        self.assertNotIn("🆕", tg.last())  # non lo ripete come "nuovo"

    def test_second_subscriber_does_not_skip_round_for_first(self):
        bot, rk, tg, clock = make_bot()
        self.subscribe_mario(bot, tg, chat=1)
        bot.tick()
        rk.publish(2, 1, [(4, MARIO, LUIGI, "")])
        # prima che il polling lo veda, un secondo utente si iscrive (info dice già round 1)
        chat_with(bot, tg, 2, f"https://www.rk9.gg/pairings/{TID}", "Luigi Verdi")
        advance(bot, clock, 21)
        self.assertTrue(any(c == 1 and "Tavolo 4" in t for c, t in tg.sent))

    def test_many_chats_interleaved_share_polling(self):
        bot, rk, tg, clock = make_bot()
        link = f"https://www.rk9.gg/pairings/{TID}"
        # tre persone scrivono in contemporanea, messaggi intrecciati
        chat_with(bot, tg, 10, link)
        chat_with(bot, tg, 20, link)
        chat_with(bot, tg, 30, link)
        chat_with(bot, tg, 20, "Luigi Verdi")
        chat_with(bot, tg, 10, "Mario Rossi")
        chat_with(bot, tg, 30, "Pierre Dupont")
        self.assertEqual({s["chat"]: s["name"] for s in bot.subs},
                         {10: "Mario Rossi", 20: "Luigi Verdi", 30: "Pierre Dupont"})
        bot.tick()
        rk.publish(2, 1, [(1, MARIO, LUIGI, ""), (2, PIERRE, ANNA, "")])
        calls = rk.calls
        advance(bot, clock, 21)
        self.assertEqual(rk.calls - calls, 2)  # round 1 + controllo del round 2: uguale con 1 o 100 utenti
        self.assertIn("vs <b>Luigi Verdi</b>", tg.last(10))
        self.assertIn("vs <b>Mario Rossi</b>", tg.last(20))
        self.assertIn("vs <b>Anna Bianchi</b>", tg.last(30))

    def test_homonyms_ask_country(self):
        bot, rk, tg, clock = make_bot()
        chat_with(bot, tg, 1, f"https://www.rk9.gg/pairings/{TID}", "Anna Bianchi")
        self.assertIn("più giocatori", tg.last())
        chat_with(bot, tg, 1, "Anna Bianchi [FR]")
        self.assertIn("Seguo <b>Anna Bianchi [FR]</b>", tg.last())

    def test_unknown_name_needs_confirmation(self):
        bot, rk, tg, clock = make_bot()
        chat_with(bot, tg, 1, f"https://www.rk9.gg/pairings/{TID}", "Mario Rosi")
        self.assertIn("Non trovo", tg.last())
        self.assertIn("Mario Rossi [IT]", tg.last())  # suggerimento
        chat_with(bot, tg, 1, "Mario Rosi")
        self.assertIn("Seguo <b>Mario Rosi</b>", tg.last())
        self.assertIsNone(bot.subs[0]["pod"])  # cercato in tutte le divisioni
        rk.publish(2, 1, [(3, ("Mario", "Rosi", "IT", (0, 0, 0)), LUIGI, "")])
        advance(bot, clock, 21)
        self.assertIn("Tavolo 3", tg.last())
        self.assertEqual(bot.subs[0]["pod"], 2)

    def test_not_found_warns_with_suggestions(self):
        bot, rk, tg, clock = make_bot()
        rk.roster_entries.append(rk9.RosterEntry("Gabi Horta", "BR", "Masters"))
        chat_with(bot, tg, 1, f"https://www.rk9.gg/pairings/{TID}", "Gabi Horta")
        rk.publish(2, 1, [(1, ("Gabriela", "Horta", "BR", (0, 0, 0)), LUIGI, "")])
        advance(bot, clock, 21)
        self.assertIn("non trovo", tg.last())
        self.assertIn("Gabriela Horta [BR]", tg.last())
        self.assertTrue(bot.subs[0]["active"])

    def test_finished_tournament_gives_history(self):
        rk = FakeRK9()
        rk.publish(2, 1, [(5, MARIO, LUIGI, "1")])
        rk.publish(2, 2, [(6, ANNA, MARIO, "1")])
        rk.publish(2, 3, [(1, LUIGI, ANNA, "")])
        bot, rk, tg, clock = make_bot(rk=rk, t=START.timestamp() + 10 * 86400)
        chat_with(bot, tg, 1, f"https://www.rk9.gg/pairings/{TID} Mario Rossi")
        msg = tg.last()
        self.assertIn("📜", msg)
        self.assertIn("R1 · tav. 5 · ✅ Luigi Verdi [IT]", msg)
        self.assertIn("R2 · tav. 6 · ❌ Anna Bianchi [FR]", msg)
        self.assertNotIn("R3", msg)  # round dopo l'eliminazione tolti
        self.assertEqual(bot.subs, [])

    def test_stop_status_and_blocked(self):
        bot, rk, tg, clock = make_bot()
        self.subscribe_mario(bot, tg)
        chat_with(bot, tg, 1, f"https://www.rk9.gg/pairings/{TID}", "Luigi Verdi")
        chat_with(bot, tg, 1, "/stato")
        self.assertIn("1. <b>Mario Rossi</b>", tg.last())
        self.assertIn("2. <b>Luigi Verdi</b>", tg.last())
        chat_with(bot, tg, 1, "/stop 1")
        self.assertEqual([s["name"] for s in bot.subs], ["Luigi Verdi"])
        tg.blocked.add(1)
        rk.publish(2, 1, [(2, LUIGI, ANNA, "")])
        advance(bot, clock, 21)
        self.assertEqual(bot.subs, [])

    def test_stop_lists_and_waits_for_number(self):
        bot, rk, tg, clock = make_bot()
        self.subscribe_mario(bot, tg)
        chat_with(bot, tg, 1, f"https://www.rk9.gg/pairings/{TID} - Luigi Verdi")
        chat_with(bot, tg, 1, f"https://www.rk9.gg/pairings/{TID} - Pierre Dupont")
        chat_with(bot, tg, 1, "/stop")
        self.assertIn("1. <b>Mario Rossi</b>", tg.last())
        self.assertIn("2. <b>Luigi Verdi</b>", tg.last())
        self.assertIn("3. <b>Pierre Dupont</b>", tg.last())
        self.assertEqual(len(bot.subs), 3)  # /stop da solo non toglie nessuno

        chat_with(bot, tg, 1, "Luigi Verdi")  # non è un numero: lo ricorda
        self.assertIn("numero", tg.last())
        chat_with(bot, tg, 1, "7")
        self.assertIn("Numero non valido", tg.last())
        chat_with(bot, tg, 1, "2")
        self.assertIn("non seguo più <b>Luigi Verdi</b>", tg.last())
        self.assertEqual([s["name"] for s in bot.subs], ["Mario Rossi", "Pierre Dupont"])

        chat_with(bot, tg, 1, "1")  # finita l'attesa, un numero non toglie più nessuno
        self.assertIn("link", tg.last())
        self.assertEqual(len(bot.subs), 2)

        chat_with(bot, tg, 1, "/stop", "/annulla", "1")
        self.assertEqual(len(bot.subs), 2)
        chat_with(bot, tg, 1, "/stop", "tutti")
        self.assertEqual(bot.subs, [])

    def test_stop_wait_expires(self):
        bot, rk, tg, clock = make_bot()
        self.subscribe_mario(bot, tg)
        chat_with(bot, tg, 1, "/stop")
        clock.t += 3600
        chat_with(bot, tg, 1, "1")
        self.assertEqual(len(bot.subs), 1)

    def test_bad_link_and_plain_text(self):
        bot, rk, tg, clock = make_bot()
        chat_with(bot, tg, 1, "ciao")
        self.assertIn("Mandami prima il link", tg.last())
        chat_with(bot, tg, 1, "https://www.rk9.gg/pairings/ZZ999-nonesiste")
        self.assertIn("Non riesco ad aprire", tg.last())

    def test_idle_polling_is_slow_and_hot_is_fast(self):
        bot, rk, tg, clock = make_bot(t=START.timestamp() - 5 * 86400)  # 5 giorni prima
        self.subscribe_mario(bot, tg)
        bot.tick()
        calls = rk.calls
        advance(bot, clock, 60)
        self.assertEqual(rk.calls, calls)  # fuori torneo: niente polling ogni 20 s
        self.assertFalse(bot.any_hot())
        clock.t = START.timestamp() - 3600
        bot.next_check.clear()
        bot.tick()
        self.assertTrue(bot.any_hot())

    def test_always_on(self):
        bot, rk, tg, clock = make_bot(t=START.timestamp() - 30 * 86400)  # nessun torneo vicino
        self.assertFalse(bot.stay_on())
        bot.set_always_on("3")
        self.assertTrue(bot.stay_on())
        bot.set_always_on("-")   # rilancio automatico / cron: non cambia niente
        bot.set_always_on("")
        self.assertTrue(bot.stay_on())
        clock.t += 3 * 86400 + 1
        self.assertFalse(bot.stay_on())  # scaduto
        bot.set_always_on("2")
        bot.set_always_on("0")
        self.assertFalse(bot.stay_on())

    def test_expiry(self):
        bot, rk, tg, clock = make_bot()
        self.subscribe_mario(bot, tg)
        clock.t = START.timestamp() + 6 * 86400
        bot.expire(clock.t)
        self.assertEqual(bot.subs, [])
        self.assertEqual(bot.tours, {})


# ----------------------------------------------------------------------------- stato

class StoreTest(unittest.TestCase):
    def test_file_store(self):
        with tempfile.TemporaryDirectory() as d:
            s = FileStore(Path(d) / "s.json")
            self.assertEqual(s.load(), {})
            s.save({"a": "è"})
            self.assertEqual(s.load(), {"a": "è"})

    def test_git_branch_store_roundtrip_and_wrong_key(self):
        with tempfile.TemporaryDirectory() as d:
            remote, work = Path(d) / "remote.git", Path(d) / "work"
            subprocess.run(["git", "init", "-q", "--bare", str(remote)], check=True)
            subprocess.run(["git", "init", "-q", str(work)], check=True)
            subprocess.run(["git", "-C", str(work), "remote", "add", "origin", str(remote)], check=True)

            s = GitBranchStore("chiave-segreta", repo_dir=str(work))
            self.assertEqual(s.load(), {})  # branch non ancora esistente
            s.save({"subs": [{"name": "Mario Rossi"}]})
            s.save({"subs": [{"name": "Luigi Verdi"}]})
            self.assertEqual(s.load(), {"subs": [{"name": "Luigi Verdi"}]})

            raw = subprocess.run(["git", "-C", str(remote), "show", "bot-state:state.enc"],
                                 capture_output=True, check=True).stdout
            self.assertNotIn(b"Luigi", raw)  # cifrato
            commits = subprocess.run(["git", "-C", str(remote), "rev-list", "--count", "bot-state"],
                                     capture_output=True, check=True, text=True).stdout.strip()
            self.assertEqual(commits, "1")  # niente storia

            with self.assertRaises(SystemExit):
                GitBranchStore("chiave-sbagliata", repo_dir=str(work)).load()


if __name__ == "__main__":
    unittest.main()
