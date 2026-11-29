#!/usr/bin/env python3
"""
Bot Telegram: ti scrive tavolo e avversario appena escono su RK9 i pairing di ogni turno.

In chat col bot:
  1. manda il link dei pairing RK9 del torneo (https://www.rk9.gg/pairings/<id>)
  2. manda nome e cognome come compaiono su RK9 (con omonimi: "Mario Rossi [IT]")
  /stato  /storico  /stop  /annulla  /help

Come trova i round nuovi: chiede a RK9 ogni POLL_SEC secondi il round successivo all'ultimo visto
(?pod=P&rnd=N+1). Finché non esce la risposta è vuota (0 byte), quindi costa nulla a noi e a RK9,
e il bot arriva prima della ressa di chi ricarica la pagina dopo l'annuncio al megafono.

Variabili d'ambiente:
  TELEGRAM_BOT_TOKEN  (obbligatoria) token dato da @BotFather
  STATE_BACKEND       "file" (default: JSON in state.local.json) oppure
                      "git" (cifrato nel branch bot-state del repo: per GitHub Actions)
  STATE_KEY           chiave per cifrare lo stato (obbligatoria con STATE_BACKEND=git)
  POLL_SEC            ogni quanti secondi controllare il round successivo durante un torneo (default 20)
  EXIT_WHEN_IDLE      "true" = esci se non c'è un torneo in corso e nessuno sta scrivendo (GitHub Actions)
  ALWAYS_ON_DAYS      N > 0 = modalità "sempre acceso" per N giorni (anche con EXIT_WHEN_IDLE), 0 = disattiva
  MAX_RUNTIME_MIN     esci dopo N minuti (GitHub Actions: un job dura al massimo 6 ore); 0 = mai

PRIVACY: i log di GitHub Actions di un repo pubblico sono pubblici. Qui non si stampano MAI
nomi, chat id o testo dei messaggi: solo id torneo (pubblico) e conteggi.
"""
from __future__ import annotations

import difflib
import html
import os
import queue
import re
import signal
import sys
import threading
import time
from datetime import datetime, timezone

import requests

from rk9 import (
    RK9,
    Match,
    Player,
    Pod,
    TournamentInfo,
    find_player,
    find_tournament_id,
    norm,
    pod_for_division,
    same_player,
    split_name_country,
)
import store as storemod

HOT_BEFORE = 3 * 3600        # un torneo è "in corso" da 3 ore prima dell'inizio...
HOT_AFTER = 4 * 86400        # ...a 4 giorni dopo (Day 1, Day 2, top cut)
RECENT_ROUND = 16 * 3600     # oppure se è uscito un round nelle ultime 16 ore (data non leggibile)
IDLE_PROBE = 600             # fuori dai giorni di torneo: un controllo ogni 10 minuti
RECHECK_WINDOW = 600         # dopo l'uscita di un round, per 10 minuti...
RECHECK_EVERY = 90           # ...lo riscarico ogni 90 s per accorgermi di pairing corretti
IDLE_GRACE = 600             # resto acceso 10 minuti dopo l'ultimo messaggio ricevuto
STARTUP_GRACE = 5
SAVE_EVERY = 20
MAX_SUBS_PER_CHAT = 5
PENDING_TTL = 86400
STOP_TTL = 1800              # dopo /stop aspetto il numero per 30 minuti
HISTORY_COOLDOWN = 20
KEEP_AFTER_END = 86400       # le iscrizioni restano 1 giorno dopo la fine (per /storico)

RESULT_ICON = {"W": "✅", "L": "❌", "T": "🤝", "": "⏳"}


def log(msg: str) -> None:
    print(f"[{datetime.now(timezone.utc):%Y-%m-%d %H:%M:%S}Z] {msg}", flush=True)


def esc(text: str) -> str:
    return html.escape(text, quote=False)


# ----------------------------------------------------------------------------- Telegram

class TelegramError(Exception):
    def __init__(self, code: int, description: str):
        super().__init__(f"{code} {description}")
        self.code = code


class Telegram:
    """Client minimo per la Bot API (getUpdates + sendMessage). Non logga mai l'URL: contiene il token."""

    def __init__(self, token: str):
        self.base = f"https://api.telegram.org/bot{token}/"
        self.s = requests.Session()

    def call(self, method: str, payload: dict, timeout: float = 30):
        for attempt in range(3):
            try:
                r = self.s.post(self.base + method, json=payload, timeout=timeout)
            except requests.RequestException as e:
                if attempt == 2:
                    raise TelegramError(0, type(e).__name__) from None
                time.sleep(2 * (attempt + 1))
                continue
            try:
                data = r.json()
            except ValueError:
                data = {}
            if data.get("ok"):
                return data["result"]
            if r.status_code == 429:
                time.sleep(min(60, (data.get("parameters") or {}).get("retry_after", 5)))
                continue
            raise TelegramError(r.status_code, str(data.get("description", ""))[:200])
        raise TelegramError(429, "troppe richieste")

    def updates(self, offset: int, timeout: int) -> list[dict]:
        try:
            return self.call(
                "getUpdates",
                {"offset": offset, "timeout": timeout, "allowed_updates": ["message"]},
                timeout=timeout + 15,
            )
        except TelegramError as e:
            if e.code == 409:
                log("[warn] Telegram 409: un'altra istanza del bot sta leggendo i messaggi")
            elif e.code in (401, 404):
                raise SystemExit("ERRORE: TELEGRAM_BOT_TOKEN non valido") from None
            else:
                log(f"[warn] getUpdates: {e}")
            time.sleep(5)
            return []

    def send(self, chat: int, text: str) -> str:
        """'ok', 'blocked' (l'utente ha bloccato il bot / chat sparita) o 'error'."""
        try:
            self.call(
                "sendMessage",
                {"chat_id": chat, "text": text, "parse_mode": "HTML", "link_preview_options": {"is_disabled": True}},
            )
            return "ok"
        except TelegramError as e:
            if e.code in (400, 403) and ("blocked" in str(e) or "not found" in str(e) or "deactivated" in str(e)):
                return "blocked"
            log(f"[warn] sendMessage: {e.code}")
            return "error"


# ----------------------------------------------------------------------------- testi

def help_text(slow_when_idle: bool) -> str:
    t = (
        "👋 Ti scrivo <b>tavolo e avversario</b> appena escono su RK9 i pairing di ogni turno, "
        "così non devi ricaricare la pagina insieme a tutto il padiglione.\n\n"
        "1️⃣ Mandami il link dei pairing del torneo\n"
        "    es. <code>https://www.rk9.gg/pairings/XXXX</code>\n"
        "2️⃣ Mandami nome e cognome come compaiono su RK9\n"
        "    (con omonimi aggiungi la nazione: <code>Mario Rossi [IT]</code>)\n\n"
        f"Puoi seguire anche gli amici (fino a {MAX_SUBS_PER_CHAT} giocatori).\n\n"
        "/stato – chi stai seguendo\n"
        "/storico – tutti i turni giocati finora\n"
        "/stop – smetti di seguire qualcuno (ti mostro l'elenco e mi mandi il numero)\n"
        "/annulla – annulla l'inserimento in corso"
    )
    if slow_when_idle:
        t += "\n\n⏱️ Fuori dai giorni di torneo posso metterci qualche minuto a rispondere."
    return t


def fmt_pairing(name: str, division: str, rnd: int, m: Match, me: Player, opp: Player | None, kind: str) -> str:
    """kind: 'new' (round appena uscito), 'fix' (pairing corretto), 'now' (round in corso all'iscrizione)."""
    div = f" · {esc(division)}" if division else ""
    head = {
        "new": f"🆕 <b>Round {rnd}</b>{div}",
        "fix": f"⚠️ <b>Pairing aggiornato!</b> Round {rnd}{div}",
        "now": f"📍 <b>Round {rnd}</b> (ultimo pubblicato){div}",
    }[kind]
    lines = [head, f"👤 {esc(name)}"]
    if opp is None:
        # su RK9 il bye è una riga senza avversario e SENZA numero di tavolo
        lines.append("🍀 <b>BYE</b>: nessun avversario, nessun tavolo")
        if me.result == "W":
            lines.append("✅ Turno vinto a tavolino")
    else:
        lines.append(f"🪑 <b>Tavolo {m.table}</b>" if m.table else "🪑 Tavolo non indicato")
        cc = f" [{esc(opp.country)}]" if opp.country else ""
        lines.append(f"⚔️ vs <b>{esc(opp.name)}</b>{cc} · {opp.record_str}")
    if me.record:
        lines.append(f"📊 Il tuo record: {me.record_str}")
    return "\n".join(lines)


def round_row(rnd: int, m: Match, me: Player, opp: Player | None) -> str:
    """Riga di riepilogo: 'R5 · tav. 12 · ✅ Mario Rossi [IT]' oppure 'R5 · ✅ BYE'."""
    icon = RESULT_ICON.get(me.result, "")
    if opp is None:
        return f"R{rnd} · {icon} BYE"
    tav = f"tav. {m.table} · " if m.table else ""
    return f"R{rnd} · {tav}{icon} {esc(opp.label)}"


def close_names(name: str, candidates: list[tuple[str, str]], country: str = "", n: int = 3) -> list[str]:
    """Nomi più simili a `name` tra (nome, nazione); se la nazione è nota preferisce quella."""
    pool = [c for c in candidates if not country or not c[1] or c[1] == country] or candidates
    by_norm: dict[str, str] = {}
    for nm, cc in pool:
        by_norm.setdefault(norm(nm), f"{nm} [{cc}]" if cc else nm)
    hits = difflib.get_close_matches(norm(name), list(by_norm), n=n, cutoff=0.6)
    return [by_norm[h] for h in hits]


# ----------------------------------------------------------------------------- bot

class Bot:
    def __init__(
        self,
        tg,
        rk9,
        store,
        *,
        poll_sec: float = 20,
        exit_when_idle: bool = False,
        max_runtime: float = 0,
        history_clients: tuple | None = None,
        clock=time.time,
        mono=time.monotonic,
    ):
        self.tg, self.rk9, self.store = tg, rk9, store
        self.poll_sec, self.exit_when_idle, self.max_runtime = poll_sec, exit_when_idle, max_runtime
        self.clock, self.mono = clock, mono

        st = store.load()
        st.setdefault("offset", 0)
        st.setdefault("subs", [])
        st.setdefault("tournaments", {})
        st.setdefault("pending", {})
        st.setdefault("stop_wait", {})
        self.state = st
        self.dirty = False
        self.last_save = -1e9
        self.stopping = False
        self.relaunch = False  # True = a fine job il workflow deve rilanciarmi
        self.next_check: dict[str, float] = {}
        self.next_expire = 0.0
        self.roster_cache: dict[str, tuple[float, list]] = {}
        self.history_last: dict[int, float] = {}

        self.jobs: queue.Queue = queue.Queue()
        self.threaded = history_clients is not None
        if self.threaded:
            threading.Thread(target=self._history_worker, args=history_clients, daemon=True).start()

    # ------------------------------------------------------------------ stato

    @property
    def subs(self) -> list[dict]:
        return self.state["subs"]

    @property
    def tours(self) -> dict[str, dict]:
        return self.state["tournaments"]

    def touch(self) -> None:
        self.dirty = True

    def persist(self, force: bool = False) -> None:
        if not self.dirty or (not force and self.mono() - self.last_save < SAVE_EVERY):
            return
        try:
            self.store.save(self.state)
            self.dirty = False
            self.last_save = self.mono()
        except Exception as e:  # noqa: BLE001 — riprovo al prossimo giro
            log(f"[warn] salvataggio stato fallito: {type(e).__name__}")

    def start_ts(self, tid: str) -> float | None:
        s = self.tours.get(tid, {}).get("start")
        return datetime.fromisoformat(s).timestamp() if s else None

    def hot(self, tid: str, now: float) -> bool:
        st = self.start_ts(tid)
        if st is not None and st - HOT_BEFORE <= now <= st + HOT_AFTER:
            return True
        pods = self.tours.get(tid, {}).get("pods", {})
        return any(now - p.get("seen", 0) < RECENT_ROUND for p in pods.values())

    def tracked(self) -> list[str]:
        return sorted({s["tid"] for s in self.subs if s["active"]})

    def any_hot(self) -> bool:
        now = self.clock()
        return any(self.hot(t, now) for t in self.tracked())

    def set_always_on(self, raw: str | None) -> None:
        """Input 'giorni' di Run workflow: N > 0 = resta acceso N giorni, 0 = torna alla modalità
        automatica, altro (vuoto, '-') = non cambiare (run dal cron o rilancio automatico)."""
        raw = (raw or "").strip().replace(",", ".")
        try:
            days = float(raw)
        except ValueError:
            return
        if days > 0:
            self.state["always_on_until"] = self.clock() + days * 86400
            log(f"modalità sempre acceso: {days:g} giorni")
        else:
            self.state.pop("always_on_until", None)
            log("modalità sempre acceso disattivata: torno automatico")
        self.touch()

    def stay_on(self) -> bool:
        """Resta acceso se c'è un torneo in corso o se è attiva la modalità sempre acceso."""
        return self.clock() < self.state.get("always_on_until", 0) or self.any_hot()

    def remember(self, info: TournamentInfo) -> None:
        """Registra/aggiorna un torneo. I round già noti NON vengono toccati: se RK9 è più avanti
        ci pensa il polling, che così avvisa anche chi lo segue già."""
        t = self.tours.setdefault(info.tid, {"pods": {}})
        t["title"] = info.title
        t["start"] = info.start.isoformat() if info.start else None
        for num, pod in info.pods.items():
            ps = t["pods"].get(str(num))
            if ps is None:
                t["pods"][str(num)] = {"round": pod.rounds, "seen": 0, "division": pod.division}
            elif pod.division:
                ps["division"] = pod.division
        self.touch()

    def division(self, tid: str, pod: int | None) -> str:
        if pod is None:
            return ""
        return self.tours.get(tid, {}).get("pods", {}).get(str(pod), {}).get("division", "")

    def send(self, chat: int, text: str) -> None:
        if self.tg.send(chat, text) == "blocked":
            before = len(self.subs)
            self.state["subs"] = [s for s in self.subs if s["chat"] != chat]
            self.state["pending"].pop(str(chat), None)
            self.state["stop_wait"].pop(str(chat), None)
            if len(self.subs) != before:
                log(f"chat sparita/bloccata: rimosse {before - len(self.subs)} iscrizioni")
            self.touch()

    # ------------------------------------------------------------------ ciclo principale

    def run(self) -> None:
        t0 = self.mono()
        idle_until = t0 + STARTUP_GRACE
        log(f"avvio: {sum(s['active'] for s in self.subs)} iscrizioni attive, {len(self.tracked())} tornei")
        try:
            while not self.stopping:
                now_m = self.mono()
                if self.max_runtime and now_m - t0 >= self.max_runtime:
                    self.relaunch = self.stay_on()
                    log("tempo massimo del job raggiunto: esco" + (" e mi rilancio" if self.relaunch else ""))
                    break
                try:
                    self.tick()
                except Exception as e:  # noqa: BLE001 — un errore imprevisto non deve fermare il bot
                    log(f"[warn] errore nel controllo dei round: {type(e).__name__}: {str(e)[-160:]}")
                hot = self.stay_on()
                if self.exit_when_idle and not hot and now_m >= idle_until and self.jobs.unfinished_tasks == 0:
                    log("nessun torneo in corso e nessuno che scrive: esco")
                    break
                wait = min(25.0, self.seconds_to_next_check())
                if self.exit_when_idle and not hot:
                    wait = min(wait, idle_until - now_m)
                for u in self.tg.updates(self.state["offset"], int(max(1, wait))):
                    self.state["offset"] = u["update_id"] + 1
                    self.touch()
                    idle_until = self.mono() + IDLE_GRACE
                    try:
                        self.handle(u)
                    except Exception as e:  # noqa: BLE001 — un messaggio storto non deve fermare il bot
                        log(f"[warn] errore gestendo un messaggio: {type(e).__name__}")
                self.persist()
        finally:
            try:  # conferma a Telegram i messaggi già gestiti, così il prossimo run non li rilegge
                self.tg.updates(self.state["offset"], 0)
            except BaseException:  # noqa: BLE001
                pass
            self.persist(force=True)

    def seconds_to_next_check(self) -> float:
        now_m = self.mono()
        return min((self.next_check.get(t, 0) - now_m for t in self.tracked()), default=25.0)

    def tick(self) -> None:
        now, now_m = self.clock(), self.mono()
        if now_m >= self.next_expire:
            self.expire(now)
            self.next_expire = now_m + 300
        for tid in self.tracked():
            if now_m >= self.next_check.get(tid, 0):
                self.poll(tid)
                self.next_check[tid] = self.mono() + (self.poll_sec if self.hot(tid, self.clock()) else IDLE_PROBE)

    def expire(self, now: float) -> None:
        def ended(s: dict) -> bool:
            st = self.start_ts(s["tid"])
            if st is not None:
                return now > st + HOT_AFTER + KEEP_AFTER_END
            return now > s["created"] + 7 * 86400

        keep = [s for s in self.subs if not ended(s)]
        if len(keep) != len(self.subs):
            log(f"iscrizioni scadute (torneo finito): {len(self.subs) - len(keep)}")
            self.state["subs"] = keep
            self.touch()
        used = {s["tid"] for s in self.subs}
        for tid in [t for t in self.tours if t not in used]:
            del self.tours[tid]
            self.touch()
        for chat, p in list(self.state["pending"].items()):
            if now - p.get("at", 0) > PENDING_TTL:
                del self.state["pending"][chat]
                self.touch()
        for chat, w in list(self.state["stop_wait"].items()):
            if now - w.get("at", 0) > STOP_TTL:
                del self.state["stop_wait"][chat]
                self.touch()

    # ------------------------------------------------------------------ RK9

    def poll(self, tid: str) -> None:
        t = self.tours.get(tid)
        if not t:
            return
        active = [s for s in self.subs if s["active"] and s["tid"] == tid]
        pods = {s["pod"] for s in active}
        if None in pods:  # qualcuno senza divisione nota: guardo tutte
            pods = (pods - {None}) | {int(k) for k in t["pods"]} | {0, 1, 2}
        now = self.clock()
        for pod in sorted(pods):
            ps = t["pods"].setdefault(str(pod), {"round": 0, "seen": 0, "division": ""})
            r, new = ps["round"], []
            try:
                while r - ps["round"] < 30:
                    nxt = self.rk9.round(tid, pod, r + 1)
                    if nxt is None:
                        break
                    r += 1
                    new.append((r, nxt))
            except Exception as e:  # noqa: BLE001
                log(f"[warn] RK9 {tid} pod {pod}: {str(e)[-160:]}")
            if new:
                latest = new[-1][1]
                ps.update(round=r, seen=now, checked=now)
                self.touch()
                # più round in un colpo solo (es. top cut caricato su RK9 a due round per volta):
                # quelli prima dell'ultimo NON vanno persi
                sent = self.on_round(tid, pod, r, latest, fresh=True, earlier=new[:-1])
                also = ", insieme a " + ", ".join(f"R{x}" for x, _ in new[:-1]) if len(new) > 1 else ""
                log(f"{tid} pod {pod}: uscito il round {r} ({len(latest)} tavoli{also}) → {sent} messaggi")
            elif ps["round"] and now - ps["seen"] < RECHECK_WINDOW and now - ps.get("checked", 0) >= RECHECK_EVERY:
                ps["checked"] = now
                try:
                    again = self.rk9.round(tid, pod, ps["round"])
                except Exception as e:  # noqa: BLE001
                    log(f"[warn] RK9 {tid} pod {pod} (ricontrollo): {str(e)[-160:]}")
                    continue
                if again:
                    sent = self.on_round(tid, pod, ps["round"], again, fresh=False)
                    if sent:
                        log(f"{tid} pod {pod}: round {ps['round']} corretto → {sent} messaggi")

    def on_round(self, tid: str, pod: int, rnd: int, matches: list[Match], fresh: bool,
                 earlier: list[tuple[int, list[Match]]] = ()) -> int:
        """Avvisa chi segue il torneo. fresh=False: ricontrollo dello stesso round (solo correzioni).
        earlier: round usciti nello stesso controllo prima di `rnd`, in ordine."""
        sent = 0
        for s in [s for s in self.subs if s["active"] and s["tid"] == tid and s["pod"] in (pod, None)]:
            if earlier:
                n, out = self.catch_up(s, tid, pod, rnd, earlier)
                sent += n
                if out:
                    continue
            hit = find_player(matches, s["name"], s["country"])
            if hit:
                m, me, opp = hit
                if s["pod"] is None:
                    s["pod"] = pod
                    s["division"] = self.division(tid, pod)
                key = {"round": rnd, "table": m.table, "opp": opp.label if opp else ""}
                last = s.get("last")
                if last == key or (last and last["round"] > rnd):
                    continue
                kind = "fix" if last and last["round"] == rnd else "new"
                self.send(s["chat"], fmt_pairing(s["name"], s["division"], rnd, m, me, opp, kind))
                s["last"], s["found"] = key, True
                sent += 1
                self.touch()
            elif fresh and s["pod"] == pod:
                if s["found"] and (s.get("last") or {}).get("round", 0) < rnd:
                    self.eliminated(s, rnd)
                    sent += 1
                elif not s["found"] and not s.get("warned"):
                    players = [(p.name, p.country) for x in matches for p in (x.p1, x.p2) if p]
                    sugg = close_names(s["name"], players, s["country"])
                    txt = (
                        f"❓ È uscito il <b>Round {rnd}</b> ma non trovo <b>{esc(s['name'])}</b> nei pairing.\n"
                    )
                    if sugg:
                        txt += "Nomi simili: " + ", ".join(f"<b>{esc(x)}</b>" for x in sugg) + "\n"
                    txt += "Se il nome è sbagliato: /stop e poi rimandami link e nome giusto."
                    self.send(s["chat"], txt)
                    s["warned"] = True
                    sent += 1
                    self.touch()
        return sent

    def catch_up(self, s: dict, tid: str, pod: int, rnd: int,
                 earlier: list[tuple[int, list[Match]]]) -> tuple[int, bool]:
        """Round usciti insieme al Round `rnd`: un solo messaggio di riepilogo, e se il giocatore
        sparisce in uno di questi è fuori lì. Ritorna (messaggi inviati, True se è fuori)."""
        rows, out_at = [], None
        for r, matches in earlier:
            if (s.get("last") or {}).get("round", 0) >= r:
                continue
            hit = find_player(matches, s["name"], s["country"])
            if hit:
                m, me, opp = hit
                if s["pod"] is None:
                    s["pod"], s["division"] = pod, self.division(tid, pod)
                rows.append(round_row(r, m, me, opp))
                s["last"] = {"round": r, "table": m.table, "opp": opp.label if opp else ""}
                s["found"] = True
                self.touch()
            elif s["found"] and s["pod"] == pod:
                out_at = r
                break
        sent = 0
        if rows:
            div = f" · {esc(s['division'])}" if s["division"] else ""
            head = f"⏪ <b>Usciti su RK9 insieme al Round {rnd}</b>{div}"
            self.send(s["chat"], "\n".join([head, f"👤 {esc(s['name'])}", *rows]))
            sent += 1
        if out_at is not None:
            self.eliminated(s, out_at)
            sent += 1
        return sent, out_at is not None

    def eliminated(self, s: dict, rnd: int) -> None:
        self.send(
            s["chat"],
            f"🏁 <b>{esc(s['name'])}</b> non compare nei pairing del <b>Round {rnd}</b>"
            f" ({esc(s['division'] or 'divisione')}): fuori dal taglio o ritirato.\n"
            "Smetto di seguirlo per questo torneo. GG! /storico per il riepilogo.",
        )
        s["active"] = False
        self.touch()

    def roster(self, tid: str) -> list:
        hit = self.roster_cache.get(tid)
        if hit and self.mono() - hit[0] < 1800:
            return hit[1]
        try:
            entries = self.rk9.roster(tid)
        except Exception as e:  # noqa: BLE001
            log(f"[warn] roster {tid}: {str(e)[-160:]}")
            entries = []
        if entries:
            self.roster_cache[tid] = (self.mono(), entries)
        return entries

    # ------------------------------------------------------------------ messaggi

    def handle(self, update: dict) -> None:
        msg = update.get("message") or {}
        chat_info = msg.get("chat") or {}
        text = (msg.get("text") or "").strip()
        if chat_info.get("type") != "private" or not text:
            return
        chat = chat_info["id"]

        if text.startswith("/"):
            cmd, _, arg = text.partition(" ")
            cmd = cmd.split("@")[0].lower()
            if cmd in ("/start", "/help", "/aiuto"):
                self.send(chat, help_text(self.exit_when_idle))
            elif cmd == "/stato":
                self.cmd_status(chat)
            elif cmd == "/storico":
                self.cmd_history(chat, arg.strip())
            elif cmd == "/stop":
                self.cmd_stop(chat, arg.strip())
            elif cmd == "/annulla":
                self.state["pending"].pop(str(chat), None)
                self.state["stop_wait"].pop(str(chat), None)
                self.touch()
                self.send(chat, "Ok, annullato.")
            else:
                self.send(chat, "Comando sconosciuto. /help per le istruzioni.")
            return

        found = find_tournament_id(text)
        if found:
            self.state["stop_wait"].pop(str(chat), None)
            self.touch()
            tid, rest = found
            if self.choose_tournament(chat, tid) and rest:
                self.choose_name(chat, rest)
            return
        shown = self.stop_shown(chat)
        if shown is not None:  # dopo /stop: aspetto il numero di chi togliere
            if self.stop_choice(chat, text, shown):
                return
            if str(chat) not in self.state["pending"]:
                self.send(chat, "Mandami il <b>numero</b> di chi non vuoi più seguire (vedi sopra), "
                                "<code>tutti</code>, oppure /annulla.")
                return
        if str(chat) in self.state["pending"]:
            self.choose_name(chat, text)
        else:
            self.send(
                chat,
                "Mandami prima il link dei pairing RK9 del torneo, es.\n"
                "<code>https://www.rk9.gg/pairings/XXXX</code>\n/help per le istruzioni.",
            )

    def choose_tournament(self, chat: int, tid: str) -> bool:
        try:
            info = self.rk9.info(tid)
        except Exception as e:  # noqa: BLE001
            log(f"[warn] info {tid}: {str(e)[-160:]}")
            self.send(chat, "Non riesco ad aprire i pairing di quel torneo su RK9 (link giusto? RK9 lento?). Riprova tra poco.")
            return False
        if not info.title or info.title == tid:
            self.send(chat, "Quel link non sembra una pagina pairing di RK9. Controlla e rimandamelo.")
            return False
        now = self.clock()
        finished = info.start is not None and now > info.start.timestamp() + HOT_AFTER
        self.state["pending"][str(chat)] = {
            "tid": tid,
            "title": info.title,
            "start": info.start.isoformat() if info.start else None,
            "pods": {str(k): [p.division, p.rounds] for k, p in info.pods.items()},
            "finished": finished,
            "at": now,
            "rejected": None,
        }
        self.touch()
        txt = f"🏆 <b>{esc(info.title)}</b>\n"
        if finished:
            txt += "Questo torneo è già finito: posso mostrarti lo storico di un giocatore.\n"
        elif info.start and info.start.timestamp() > now:
            txt += f"🗓️ Inizia il {info.start:%d/%m/%Y alle %H:%M} (ora locale)\n"
        txt += "\nOra mandami <b>nome e cognome</b> come compaiono su RK9 (es. <code>Mario Rossi</code>)."
        self.send(chat, txt)
        return True

    def choose_name(self, chat: int, text: str) -> None:
        p = self.state["pending"].get(str(chat))
        if not p:
            return
        name, country = split_name_country(text)
        if len(norm(name)) < 3 or len(text) > 80 or len(name.split()) > 8:
            self.send(chat, "Non mi sembra un nome valido: mandami nome e cognome come su RK9.")
            return
        tid = p["tid"]
        info = TournamentInfo(tid, p["title"], datetime.fromisoformat(p["start"]) if p["start"] else None)
        for k, (div, rounds) in p["pods"].items():
            info.pods[int(k)] = Pod(div, rounds)

        roster = self.roster(tid)
        hits = list({(e.name, e.country, e.division): e for e in roster
                     if same_player(e.name, e.country, name, country)}.values())
        pod, division, note = None, "", ""
        if len(hits) > 1:
            lst = "\n".join(f"• {esc(e.label)} · {esc(e.division)}" for e in hits[:8])
            self.send(
                chat,
                f"Ci sono più giocatori con questo nome:\n{lst}\n\n"
                "Rimandamelo aggiungendo la nazione, es. <code>Mario Rossi [IT]</code>",
            )
            return
        if hits:
            e = hits[0]
            name, country, division = e.name, e.country, e.division
            pod = pod_for_division(e.division, info)
        elif roster and p.get("rejected") != norm(text):
            p["rejected"] = norm(text)
            self.touch()
            sugg = close_names(name, [(e.name, e.country) for e in roster], country)
            txt = f"Non trovo <b>{esc(text)}</b> tra gli iscritti."
            if sugg:
                txt += "\nForse intendevi: " + ", ".join(f"<code>{esc(x)}</code>" for x in sugg) + "?"
            txt += (
                "\n\nSe sei sicuro che sia scritto giusto (ad es. iscrizione fatta in sede), "
                "rimandamelo <b>uguale</b> e lo seguo lo stesso."
            )
            self.send(chat, txt)
            return
        else:
            note = "\n(Non l'ho trovato tra gli iscritti: lo cerco in tutte le divisioni.)"

        if p["finished"]:
            del self.state["pending"][str(chat)]
            self.touch()
            pods = [pod] if pod is not None else sorted(info.pods)
            self.request_history(chat, [history_job(chat, tid, name, country,
                                                    {q: info.pods[q] for q in pods if q in info.pods})])
            return
        self.subscribe(chat, info, name, country, pod, division, note)

    def subscribe(self, chat: int, info: TournamentInfo, name: str, country: str,
                  pod: int | None, division: str, note: str) -> None:
        tid = info.tid
        mine = [s for s in self.subs if s["chat"] == chat]
        if any(s["tid"] == tid and s["active"] and same_player(s["name"], s["country"], name, country) for s in mine):
            self.state["pending"].pop(str(chat), None)
            self.touch()
            self.send(chat, f"Stai già seguendo <b>{esc(name)}</b> in questo torneo. /stato")
            return
        if len([s for s in mine if s["active"]]) >= MAX_SUBS_PER_CHAT:
            self.send(chat, f"Puoi seguire al massimo {MAX_SUBS_PER_CHAT} giocatori. /stop per toglierne qualcuno.")
            return
        self.remember(info)
        if pod is not None and not division:
            division = self.division(tid, pod)
        s = {
            "chat": chat, "tid": tid, "name": name, "country": country, "pod": pod, "division": division,
            "active": True, "found": False, "warned": False, "last": None, "created": self.clock(),
        }
        self.subs.append(s)
        self.state["pending"].pop(str(chat), None)
        self.next_check[tid] = 0  # controlla subito
        self.touch()
        self.persist(force=True)
        log(f"nuova iscrizione su {tid} (attive: {sum(x['active'] for x in self.subs)})")

        label = f"{esc(name)}" + (f" [{esc(country)}]" if country else "")
        div = f" · {esc(division)}" if division else ""
        self.send(
            chat,
            f"✅ Seguo <b>{label}</b>{div}\n🏆 {esc(info.title)}\n\n"
            f"Ti scrivo appena escono i pairing di ogni turno.{note}",
        )
        # torneo già iniziato: mando subito il round in corso
        rnd = self.tours[tid]["pods"].get(str(pod), {}).get("round", 0) if pod is not None else 0
        if rnd:
            try:
                matches = self.rk9.round(tid, pod, rnd)
            except Exception:  # noqa: BLE001
                matches = None
            hit = find_player(matches or [], name, country)
            if hit:
                m, me, opp = hit
                self.send(chat, fmt_pairing(name, division, rnd, m, me, opp, "now"))
                s["last"] = {"round": rnd, "table": m.table, "opp": opp.label if opp else ""}
                s["found"] = True
            elif matches:
                self.send(chat, f"Nell'ultimo round pubblicato (Round {rnd}) <b>{label}</b> non compare.")
            self.touch()

    # ------------------------------------------------------------------ comandi

    def cmd_status(self, chat: int) -> None:
        mine = [s for s in self.subs if s["chat"] == chat]
        if not mine:
            self.send(chat, "Non stai seguendo nessuno. Mandami il link dei pairing di un torneo per iniziare.")
            return
        lines = ["<b>Stai seguendo:</b>"]
        for i, s in enumerate(mine, 1):
            cc = f" [{esc(s['country'])}]" if s["country"] else ""
            div = f" · {esc(s['division'])}" if s["division"] else ""
            title = self.tours.get(s["tid"], {}).get("title", s["tid"])
            lines.append(f"\n{i}. <b>{esc(s['name'])}</b>{cc}{div}\n    🏆 {esc(title)}")
            last = s.get("last")
            if not s["active"]:
                lines.append("    🏁 non più in gara")
            elif last:
                vs = f"tavolo {last['table']} vs {esc(last['opp'])}" if last["opp"] else "BYE"
                lines.append(f"    ultimo: Round {last['round']} · {vs}")
            else:
                lines.append("    in attesa del primo turno")
        lines.append("\n/stop per smettere di seguire qualcuno.")
        self.send(chat, "\n".join(lines))

    def cmd_stop(self, chat: int, arg: str) -> None:
        """/stop: elenco numerato e attesa del numero. /stop 2, /stop 1 3, /stop tutti: subito."""
        mine = [s for s in self.subs if s["chat"] == chat]
        self.state["stop_wait"].pop(str(chat), None)
        self.touch()
        if not mine:
            self.send(chat, "Non stai seguendo nessuno.")
            return
        if arg:
            if not self.stop_choice(chat, arg, mine):
                self.send(chat, f"Numero non valido: scegli tra 1 e {len(mine)} (vedi /stato).")
            return
        lines = ["Chi non vuoi più seguire? Mandami il <b>numero</b>:\n"]
        for i, s in enumerate(mine, 1):
            cc = f" [{esc(s['country'])}]" if s["country"] else ""
            out = " · 🏁 non più in gara" if not s["active"] else ""
            lines.append(f"{i}. <b>{esc(s['name'])}</b>{cc}{out}")
        lines.append("\n<code>tutti</code> per toglierli tutti, /annulla per lasciare tutto com'è.")
        # salvo chi ho mostrato e in che ordine: i numeri restano validi anche se nel frattempo cambia qualcosa
        self.state["stop_wait"][str(chat)] = {"at": self.clock(), "subs": [[s["tid"], s["name"], s["country"]] for s in mine]}
        self.send(chat, "\n".join(lines))

    def stop_shown(self, chat: int) -> list[dict | None] | None:
        """Le iscrizioni elencate dall'ultimo /stop, nello stesso ordine (None = non c'è più).
        None se non sto aspettando un numero da questa chat."""
        w = self.state["stop_wait"].get(str(chat))
        if not w or self.clock() - w["at"] > STOP_TTL:
            return None
        shown: list[dict | None] = []
        for key in w["subs"]:
            shown.append(next((s for s in self.subs if s["chat"] == chat
                               and [s["tid"], s["name"], s["country"]] == list(key)
                               and not any(s is x for x in shown)), None))
        return shown

    def stop_choice(self, chat: int, text: str, shown: list[dict | None]) -> bool:
        """Applica la scelta: 'tutti' oppure numeri ('2', '1 3', '1, 3'). False = non è una scelta."""
        t = norm(text)
        if t in ("tutti", "tutto", "all"):
            gone = [s for s in shown if s]
        elif re.fullmatch(r"\d+(?: (?:e )?\d+)*", t):
            nums = list(dict.fromkeys(int(x) for x in t.split() if x.isdigit()))
            if not all(1 <= n <= len(shown) for n in nums):
                self.send(chat, f"Numero non valido: scegli tra 1 e {len(shown)}.")
                return True  # resto in attesa
            gone = [shown[n - 1] for n in nums if shown[n - 1]]
        else:
            return False
        self.state["stop_wait"].pop(str(chat), None)
        self.state["subs"] = [s for s in self.subs if not any(s is g for g in gone)]
        self.touch()
        self.persist(force=True)
        if gone:
            names = ", ".join(f"<b>{esc(g['name'])}</b>" for g in gone)
            self.send(chat, f"Ok, non seguo più {names}.")
        else:
            self.send(chat, "Non lo stavo già più seguendo.")
        return True

    def cmd_history(self, chat: int, arg: str) -> None:
        mine = [s for s in self.subs if s["chat"] == chat]
        if arg.isdigit() and 1 <= int(arg) <= len(mine):
            mine = [mine[int(arg) - 1]]
        if not mine:
            self.send(
                chat,
                "Non stai seguendo nessuno. Per lo storico di un torneo (anche finito) "
                "mandami il link dei pairing e poi il nome.",
            )
            return
        jobs = []
        for s in mine[:MAX_SUBS_PER_CHAT]:
            t = self.tours.get(s["tid"], {})
            pods = [s["pod"]] if s["pod"] is not None else sorted(int(k) for k in t.get("pods", {}))
            info_pods = {
                q: Pod(ps.get("division", ""), ps.get("round", 0))
                for q in pods
                if (ps := t.get("pods", {}).get(str(q)))
            }
            jobs.append(history_job(chat, s["tid"], s["name"], s["country"], info_pods))
        self.request_history(chat, jobs)

    def request_history(self, chat: int, jobs: list[dict]) -> None:
        now_m = self.mono()
        if now_m - self.history_last.get(chat, -1e9) < HISTORY_COOLDOWN and self.jobs.unfinished_tasks:
            self.send(chat, "Sto ancora recuperando lo storico, un attimo…")
            return
        self.history_last[chat] = now_m
        for job in jobs:
            if not self.threaded:
                self.tg.send(chat, history_text(self.rk9, job))
                continue
            if sum(r for _, r in job["pods"].values()) > 3:
                self.send(chat, f"⏳ Recupero lo storico di <b>{esc(job['name'])}</b>…")
            self.jobs.put(job)

    def _history_worker(self, rk9c, tgc) -> None:
        while True:
            job = self.jobs.get()
            try:
                tgc.send(job["chat"], history_text(rk9c, job))
            except Exception as e:  # noqa: BLE001
                log(f"[warn] storico: {type(e).__name__}")
                tgc.send(job["chat"], "Errore nel recuperare lo storico da RK9, riprova più tardi.")
            finally:
                self.jobs.task_done()


def history_job(chat: int, tid: str, name: str, country: str, pods: dict[int, Pod]) -> dict:
    return {"chat": chat, "tid": tid, "name": name, "country": country,
            "pods": {q: (p.division, p.rounds) for q, p in pods.items()}}


def history_text(rk9c, job: dict) -> str:
    name, country, tid = job["name"], job["country"], job["tid"]
    for pod, (division, upto) in sorted(job["pods"].items()):
        rows, last_me = [], None
        for r in range(1, upto + 1):
            try:
                matches = rk9c.round(tid, pod, r, final=r < upto) or []
            except Exception:  # noqa: BLE001
                rows.append(f"R{r} · errore RK9")
                continue
            hit = find_player(matches, name, country)
            if not hit:
                rows.append(f"R{r} · —")
                continue
            m, me, opp = hit
            last_me = me
            rows.append(round_row(r, m, me, opp))
        if last_me is None:
            continue
        while rows and rows[-1].endswith("—"):  # round dopo l'eliminazione: inutili
            rows.pop()
        cc = f" [{esc(country)}]" if country else ""
        div = f" · {esc(division)}" if division else ""
        head = f"📜 <b>{esc(name)}</b>{cc}{div}"
        return "\n".join([head, *rows, f"📊 Record: {last_me.record_str}"])
    return f"Non trovo <b>{esc(name)}</b> in nessun round pubblicato."


# ----------------------------------------------------------------------------- main

def main() -> int:
    token = os.getenv("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("ERRORE: manca TELEGRAM_BOT_TOKEN (il token che ti dà @BotFather)")
    bot = Bot(
        Telegram(token),
        RK9(),
        storemod.from_env(),
        poll_sec=float(os.getenv("POLL_SEC", "").strip() or 20),
        exit_when_idle=os.getenv("EXIT_WHEN_IDLE", "").strip().lower() == "true",
        max_runtime=float(os.getenv("MAX_RUNTIME_MIN", "").strip() or 0) * 60,
        history_clients=(RK9(), Telegram(token)),
    )
    bot.set_always_on(os.getenv("ALWAYS_ON_DAYS"))

    def stop(*_):  # GitHub annulla i job con SIGINT/SIGTERM: esci dal ciclo e salva lo stato
        raise KeyboardInterrupt

    signal.signal(signal.SIGTERM, stop)
    try:
        bot.run()
    except KeyboardInterrupt:
        pass
    out = os.getenv("GITHUB_OUTPUT")
    if out:  # su GitHub Actions: dice allo step successivo se rilanciare il workflow
        with open(out, "a") as f:
            f.write(f"relaunch={'true' if bot.relaunch else 'false'}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
