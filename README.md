# 🃏 RK9 Pairings Bot

![Python](https://img.shields.io/badge/python-3.12-3776AB?logo=python&logoColor=white)
![Telegram](https://img.shields.io/badge/Telegram-bot-26A5E4?logo=telegram&logoColor=white)
![GitHub Actions](https://img.shields.io/badge/gira%20su-GitHub%20Actions-2088FF?logo=githubactions&logoColor=white)

Bot Telegram per i tornei Pokémon gestiti su [RK9](https://rk9.gg): ti scrive **tavolo e avversario** appena escono i pairing di ogni turno, così al torneo non devi ricaricare la pagina insieme a tutto il padiglione.

```
🆕 Round 5 · Masters
👤 Mario Rossi
🪑 Tavolo 344
⚔️ vs Luigi Verdi [IT] · 4-0-0
📊 Il tuo record: 3-1-0
```

## Indice

- [Funzionalità](#funzionalità)
- [Usare il bot](#usare-il-bot)
- [Come funziona](#come-funziona)
- [Installazione su GitHub Actions](#installazione-su-github-actions)
- [Eseguirlo in locale](#eseguirlo-in-locale)
- [Configurazione](#configurazione)
- [Struttura del progetto](#struttura-del-progetto)
- [Privacy](#privacy)
- [Limiti e cose da sapere](#limiti-e-cose-da-sapere)

## Funzionalità

- **Notifica a ogni turno** con tavolo, avversario e record, di solito prima dell'annuncio al megafono.
- **Pairing corretti**: se i judge cambiano un tavolo nei minuti dopo l'uscita del round, arriva un ⚠️ *Pairing aggiornato*.
- **Bye**: segnalato come tale, senza tavolo.
- **Taglio e drop**: quando il giocatore non compare più nei pairing, il bot lo dice e smette di seguirlo.
- **Round pubblicati in ritardo**: se RK9 mostra due round insieme (succede nel top cut), quello saltato arriva in un riepilogo invece di perdersi.
- **Più giocatori**: fino a 5 per chat, per seguire anche gli amici.
- **Storico**: tutti i turni giocati finora; con un torneo già finito ricevi direttamente lo storico completo.
- **Gratis**: gira su GitHub Actions, senza server.

## Usare il bot

1. Manda al bot il link dei pairing del torneo, es. `https://www.rk9.gg/pairings/LA001-jHlXupaysix7HO` (va bene anche il link `/tournament/…`).
2. Manda nome e cognome come compaiono su RK9. Con omonimi aggiungi la nazione: `Mario Rossi [IT]`.
   Puoi anche mandare tutto in un messaggio: `https://www.rk9.gg/pairings/… - Mario Rossi`.
3. Fatto: a ogni turno ricevi un messaggio.

| Comando | Cosa fa |
|---|---|
| `/stato` | chi stai seguendo e l'ultimo turno di ognuno |
| `/storico` | tutti i turni giocati finora (`/storico 2` solo il secondo giocatore) |
| `/stop` | mostra l'elenco numerato e aspetta il numero di chi togliere, oppure `tutti`; vanno bene anche `/stop 2` e `/stop 1 3` |
| `/annulla` | annulla l'inserimento in corso (link → nome, o la scelta dopo `/stop`) |
| `/help` | istruzioni |

<details>
<summary>Esempi degli altri messaggi</summary>

```
🆕 Round 15 · Masters
👤 Mario Rossi
🍀 BYE: nessun avversario, nessun tavolo
✅ Turno vinto a tavolino
📊 Il tuo record: 12-1-2
```

```
⚠️ Pairing aggiornato! Round 5 · Masters
👤 Mario Rossi
🪑 Tavolo 351
⚔️ vs Anna Bianchi [FR] · 4-0-0
📊 Il tuo record: 3-1-0
```

```
⏪ Usciti su RK9 insieme al Round 18 · Masters
👤 Mario Rossi
R17 · tav. 302 · ❌ Luigi Verdi [IT]
```

```
🏁 Mario Rossi non compare nei pairing del Round 18 (Masters): fuori dal taglio o ritirato.
Smetto di seguirlo per questo torneo. GG! /storico per il riepilogo.
```

</details>

## Come funziona

```mermaid
flowchart LR
    U["📱 Telegram"] -->|"link + nome"| B["🤖 bot.py<br/>(GitHub Actions)"]
    B -->|"ogni 20 s: c'è il round N+1?"| R[("RK9")]
    R -->|"risposta vuota finché il round non esce"| B
    B -->|"tavolo e avversario"| U
    B <-->|"iscrizioni cifrate"| S[("branch bot-state")]
```

- **Non aspetta l'annuncio.** Ogni 20 s chiede a RK9 solo il round successivo (`/pairings/<id>?pod=P&rnd=N+1`). Finché il round non esce la risposta è **vuota (0 byte)**: costa praticamente nulla, a noi e a RK9. Appena compare, il bot trova il tavolo e scrive.
- **Non dipende dalla rete del padiglione.** Il bot gira su GitHub; al telefono arriva solo un messaggio Telegram di poche centinaia di byte, invece dei ~650 KB della pagina RK9.
- **Un solo programma per tutte le chat.** Se 50 persone seguono lo stesso torneo, RK9 riceve le stesse richieste che con una: il round si scarica una volta e poi parte un messaggio per ciascuno (0,1–0,3 s l'uno: con qualche decina di persone arrivano tutti in pochi secondi).
- **Correzioni.** Per 10 minuti dopo l'uscita di un round il bot lo riscarica ogni 90 s, per accorgersi di pairing corretti.
- **Round conclusi in cache.** Un round finito non cambia più, quindi per lo storico si scarica una volta sola.

## Installazione su GitHub Actions

> [!IMPORTANT]
> Il repo deve essere **pubblico**: sui repo privati i minuti gratuiti di Actions (2.000 al mese) finiscono in poco più di un giorno di bot sempre acceso. Sui repo pubblici sono illimitati, e lo stato del bot è cifrato proprio per questo.

1. **Fai un fork** di questo repo (o copialo nel tuo account). In un fork le Actions sono disattivate: apri la tab **Actions** e abilitale.
2. **Crea il bot Telegram**: scrivi a [@BotFather](https://t.me/BotFather), poi `/newbot`, scegli nome e username e copia il **token**.
   Facoltativo, per avere il menu dei comandi: `/setcommands` e incolla
   ```
   stato - chi stai seguendo
   storico - tutti i turni giocati finora
   stop - smetti di seguire qualcuno
   annulla - annulla l'inserimento in corso
   help - istruzioni
   ```
3. **Aggiungi i secret** in *Settings → Secrets and variables → Actions → Secrets*:

   | Secret | Valore |
   |---|---|
   | `TELEGRAM_BOT_TOKEN` | il token di BotFather |
   | `STATE_KEY` | una stringa casuale lunga, es. l'output di `python -c "import secrets; print(secrets.token_urlsafe(32))"` |

   Facoltativo, in *Variables*: `POLL_SEC` per cambiare ogni quanti secondi controllare RK9 (default 20).
4. **Avvia il bot**: *Actions → Pairings bot → Run workflow*, branch `main`, e nel campo **giorni** per quanti giorni deve restare sempre acceso (default 3).
5. Scrivi `/start` al bot.

### Modalità di funzionamento

Un job di GitHub dura al massimo 6 ore: dopo ~5h35 il bot salva, esce e **si rilancia da solo** (pochi secondi di pausa, i messaggi arrivati nel frattempo non si perdono).

| Modalità | Quando | Cosa fa |
|---|---|---|
| **Sempre acceso** | *Run workflow* con `giorni = N` | resta in ascolto per N giorni e risponde subito. `giorni = 0` torna automatico |
| **Torneo** | qualcuno segue un torneo: da 3 ore prima dell'inizio a 4 giorni dopo (la data la legge da RK9) | resta acceso da solo e controlla RK9 ogni 20 s. Al torneo non devi toccare niente: basta essersi iscritti prima |
| **Riposo** | tutto il resto | il cron parte ogni 10 minuti, risponde ai messaggi arrivati, resta acceso 10 minuti se qualcuno sta scrivendo, poi esce. Le risposte possono arrivare dopo 10–20 minuti |

### Aggiornare il codice

Il bot già acceso continua con la versione vecchia fino al prossimo rilancio (al massimo ~5h35). Per usare subito quella nuova, dopo il push:

1. *Actions → Pairings bot → Run workflow* (branch `main`, giorni a scelta): il nuovo run resta in attesa.
2. Apri il run **in corso** e clicca *Cancel workflow run*: il bot salva lo stato ed esce, e parte quello nuovo.

> [!TIP]
> Fai prima il punto 1 e poi il 2: annullando per primo, al suo posto può partire un run del cron già in coda.

## Eseguirlo in locale

Su un PC o un Raspberry il codice è lo stesso. Senza `EXIT_WHEN_IDLE` resta acceso per sempre e risponde subito; lo stato va in `state.local.json`.

```bash
pip install -r requirements.txt
TELEGRAM_BOT_TOKEN=123:abc python bot.py
```

<details>
<summary>Windows (PowerShell)</summary>

```powershell
pip install -r requirements.txt
$env:TELEGRAM_BOT_TOKEN = "123:abc"
python bot.py
```

</details>

> [!WARNING]
> Telegram consegna i messaggi a **una sola istanza** del bot. Prima di lanciarlo in locale disattiva il workflow (*Actions → Pairings bot → ⋯ → Disable workflow*).

Solo lo storico di un giocatore, da terminale e senza Telegram:

```bash
python rk9.py https://www.rk9.gg/pairings/LA001-jHlXupaysix7HO "Nome Cognome"
```

Test (senza rete: RK9 e Telegram finti, più righe HTML vere copiate da RK9):

```bash
python -m unittest -v
```

## Configurazione

Variabili d'ambiente lette da `bot.py` e `store.py` (il workflow imposta già quelle per GitHub):

| Variabile | Default | Cosa fa |
|---|---|---|
| `TELEGRAM_BOT_TOKEN` | — | **obbligatoria**, il token di BotFather |
| `STATE_BACKEND` | `file` | `file` = JSON in chiaro su disco; `git` = cifrato nel branch `bot-state` |
| `STATE_FILE` | `state.local.json` | file dello stato con `STATE_BACKEND=file` |
| `STATE_KEY` | — | chiave per cifrare lo stato, obbligatoria con `STATE_BACKEND=git` |
| `STATE_BRANCH` | `bot-state` | branch dello stato con `STATE_BACKEND=git` |
| `POLL_SEC` | `20` | ogni quanti secondi controllare RK9 durante un torneo |
| `EXIT_WHEN_IDLE` | — | `true` = esci quando non c'è un torneo in corso e nessuno scrive |
| `ALWAYS_ON_DAYS` | — | `N` > 0 = sempre acceso per N giorni, `0` = disattiva |
| `MAX_RUNTIME_MIN` | `0` | esci dopo N minuti (`0` = mai); su Actions è 335 |

## Struttura del progetto

| File | Cosa fa |
|---|---|
| [`bot.py`](bot.py) | il bot: conversazione, polling dei round, notifiche, correzioni, storico |
| [`rk9.py`](rk9.py) | legge RK9 (pagina pairing, round, roster) senza login; CLI per lo storico |
| [`store.py`](store.py) | stato su file JSON (locale) o cifrato nel branch `bot-state` (GitHub) |
| [`test_bot.py`](test_bot.py) | test senza rete |
| [`.github/workflows/pairings-bot.yml`](.github/workflows/pairings-bot.yml) | il workflow: cron ogni 10 minuti, *Run workflow* e rilancio automatico |

## Privacy

- I log delle Actions di un repo pubblico sono pubblici: il bot **non stampa mai** nomi, chat id o testo dei messaggi, solo l'id del torneo (che è pubblico) e dei conteggi.
- Le iscrizioni (chat id, nomi, ultimo round) stanno nel branch `bot-state`, in un file **cifrato** con `STATE_KEY`. Il branch ha un solo commit, sovrascritto a ogni salvataggio, quindi non resta una storia.
- Se cambi `STATE_KEY` il bot si ferma con un errore invece di cancellare le iscrizioni. Per ripartire da zero cancella il branch `bot-state`.
- Il bot è aperto a chiunque lo trovi su Telegram: non c'è una lista di utenti ammessi.

## Limiti e cose da sapere

- **Dipende da RK9.** Il bot vede un round quando lo vede RK9: se l'organizzazione carica i pairing in ritardo (capita nel top cut), il messaggio arriva in ritardo.
- **Taglio o drop.** "Non compare nei pairing" vuol dire fuori dal taglio *oppure* ritirato: dai pairing non si distinguono.
- **Termini di GitHub.** I termini di Actions escludono gli usi "non legati al progetto", tra cui il *serverless computing*: un bot sulle Actions sta in zona grigia. Usa il *sempre acceso* nei giorni attorno al torneo, non per mesi di fila, oppure fallo girare in locale.
- **Workflow disattivati.** GitHub disattiva i workflow schedulati dei repo pubblici dopo **60 giorni senza attività**. Prima di un torneo controlla in *Actions* che *Pairings bot* sia attivo; se non lo è, basta *Enable workflow* o un commit qualsiasi.

---

Progetto amatoriale, non affiliato a RK9 Labs né a The Pokémon Company. Usa solo le pagine pubbliche di RK9, senza login.
